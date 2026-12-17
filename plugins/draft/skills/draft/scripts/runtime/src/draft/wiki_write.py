"""Create and guard updates to individual plain Markdown pages."""

from __future__ import annotations

import hashlib
import os
import re
import stat
import sys
import uuid
from contextlib import suppress
from pathlib import Path

from draft.errors import DraftError
from draft.wiki_move import _page_path  # pyright: ignore[reportPrivateUsage]
from draft.wiki_move_apply import WORKSPACE, _workspace  # pyright: ignore[reportPrivateUsage]
from draft.wiki_move_fs import FileEvidence, open_wiki_directory
from draft.wiki_move_intent import load_accepted_move

_SHA256 = re.compile(r"[a-f0-9]{64}")


def _read_evidence(
    directory: int, page: Path, *, include_bytes: bool = False
) -> tuple[FileEvidence, int, bytes | None]:
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
    try:
        descriptor = os.open(page.name, flags, dir_fd=directory)
    except FileNotFoundError as error:
        raise DraftError("wiki.write_page_missing", page) from error
    with os.fdopen(descriptor, "rb") as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode):
            raise DraftError("wiki.write_path_unverified", page)
        data = stream.read() if include_bytes else None
        digest = (
            hashlib.sha256(data) if data is not None else hashlib.file_digest(stream, "sha256")
        ).hexdigest()
        current = os.stat(page.name, dir_fd=directory, follow_symlinks=False)
        if (
            not os.path.samestat(before, current)
            or before.st_size != current.st_size
            or before.st_mtime_ns != current.st_mtime_ns
            or before.st_ctime_ns != current.st_ctime_ns
        ):
            raise DraftError("wiki.write_path_unverified", page)
    return (
        FileEvidence(before.st_dev, before.st_ino, digest),
        stat.S_IMODE(before.st_mode) & 0o777,
        data,
    )


def _observe(directory: int, page: Path) -> tuple[FileEvidence, int]:
    evidence, mode, _ = _read_evidence(directory, page)
    return evidence, mode


def _publish(directory: int, page: Path, data: bytes, expected_sha256: str | None) -> None:
    before = None
    mode = 0o600
    if expected_sha256 is not None:
        before, mode = _observe(directory, page)
        if before.sha256 != expected_sha256:
            raise DraftError("wiki.write_digest_mismatch", page)
    stage = f".draft-write-{uuid.uuid4().hex}.pending"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
    descriptor = os.open(stage, flags, 0o600, dir_fd=directory)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fchmod(stream.fileno(), mode)
        if before is None:
            try:
                os.link(stage, page.name, src_dir_fd=directory, dst_dir_fd=directory)
            except FileExistsError as error:
                raise DraftError("wiki.write_page_exists", page) from error
        else:
            if _observe(directory, page) != (before, mode):
                raise DraftError("wiki.write_digest_mismatch", page)
            os.replace(stage, page.name, src_dir_fd=directory, dst_dir_fd=directory)
    finally:
        with suppress(FileNotFoundError):
            os.unlink(stage, dir_fd=directory)


def _write(
    root: Path, path: str, content: str, expected_sha256: str | None, *, append: bool = False
) -> str:
    relative = _page_path(path)
    if expected_sha256 is not None and _SHA256.fullmatch(expected_sha256) is None:
        raise DraftError("wiki.write_digest_invalid", relative)
    try:
        data = content.encode("utf-8", errors="strict")
    except UnicodeEncodeError as error:
        raise DraftError("wiki.write_invalid_utf8", relative) from error

    root = root.absolute()
    page = root / relative
    try:
        if sys.platform == "win32":
            from draft.wiki_write_windows import write_windows_page

            return write_windows_page(root, page, data, expected_sha256, append=append)
        # Validate the parent before creating coordination metadata.
        with open_wiki_directory(page.parent):
            pass
        with _workspace(root, create=True) as workspace:
            if workspace is None:
                raise DraftError("wiki.write_path_unverified", root / WORKSPACE)
            if (
                load_accepted_move(workspace) is not None
                or load_accepted_move(workspace, completed=True) is not None
            ):
                raise DraftError("wiki.move_recovery_required", workspace)
            with open_wiki_directory(page.parent) as directory:
                if append:
                    evidence, _, original = _read_evidence(directory, page, include_bytes=True)
                    if evidence.sha256 != expected_sha256 or original is None:
                        raise DraftError("wiki.write_digest_mismatch", page)
                    try:
                        original.decode("utf-8", errors="strict")
                    except UnicodeDecodeError as error:
                        raise DraftError("wiki.write_invalid_utf8", page) from error
                    data = original + data
                _publish(directory, page, data, expected_sha256)
    except OSError as error:
        raise DraftError("wiki.write_filesystem_error", relative, details=(str(error),)) from error
    return hashlib.sha256(data).hexdigest()


def create_wiki_page(root: Path, path: str, content: str) -> str:
    """Create a new page in an existing directory and return its exact byte digest."""
    return _write(root, path, content, None)


def update_wiki_page(root: Path, path: str, content: str, *, expected_sha256: str) -> str:
    """Replace an existing page only if its byte digest matches the caller's read."""
    return _write(root, path, content, expected_sha256)


def append_wiki_page(root: Path, path: str, suffix: str, *, expected_sha256: str) -> str:
    """Append exact UTF-8 bytes only if the current page matches the supplied digest."""
    return _write(root, path, suffix, expected_sha256, append=True)
