"""Filesystem primitives for cooperative writers on Linux local filesystems."""

from __future__ import annotations

import hashlib
import os
import stat
import sys
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from draft.errors import DraftError


@dataclass(frozen=True)
class FileEvidence:
    device: int
    inode: int
    sha256: str


def _require_linux() -> None:
    if sys.platform != "linux":
        raise DraftError("wiki.move_filesystem_unsupported")


@contextmanager
def open_wiki_directory(path: Path) -> Generator[int]:
    """Pin each directory without following symlinks, including ancestors."""
    _require_linux()
    if not path.is_absolute() or ".." in path.parts:
        raise DraftError("wiki.move_path_unverified", path)
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    fd = os.open("/", flags)
    try:
        for part in path.parts[1:]:
            next_fd = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = next_fd
        yield fd
    finally:
        os.close(fd)


@contextmanager
def wiki_write_lock(path: Path) -> Generator[None]:
    """Lock a stable file in an existing private directory; never unlink it."""
    _require_linux()
    import fcntl

    flags = os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
    with open_wiki_directory(path.parent) as directory:
        fd = os.open(path.name, flags, 0o600, dir_fd=directory)
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
                raise DraftError("wiki.move_lock_unverified", path)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise DraftError("wiki.move_lock_busy", path) from error
            current = os.stat(path.name, dir_fd=directory, follow_symlinks=False)
            if not os.path.samestat(st, current):
                raise DraftError("wiki.move_lock_unverified", path)
            yield
        finally:
            os.close(fd)


def _inspect(directory: int, path: Path) -> FileEvidence:
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
    fd = os.open(path.name, flags, dir_fd=directory)
    with os.fdopen(fd, "rb") as stream:
        st = os.fstat(stream.fileno())
        if not stat.S_ISREG(st.st_mode):
            raise DraftError("wiki.move_path_unverified", path)
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
        after = os.fstat(stream.fileno())
        named = os.stat(path.name, dir_fd=directory, follow_symlinks=False)
        if (
            not os.path.samestat(after, named)
            or st.st_size != after.st_size
            or st.st_mtime_ns != after.st_mtime_ns
            or st.st_ctime_ns != after.st_ctime_ns
        ):
            raise DraftError("wiki.move_path_unverified", path)
        return FileEvidence(st.st_dev, st.st_ino, digest)


def inspect_wiki_file(path: Path) -> FileEvidence:
    """Read an existing regular file's inode identity and content digest."""
    with open_wiki_directory(path.parent) as directory:
        return _inspect(directory, path)


def publish_wiki_file(stage: Path, destination: Path, expected: FileEvidence) -> None:
    """Publish without replacement. Caller must own the lock and staged path.

    A post-link error may leave a destination; caller must keep recovery intent.
    This protects cooperating writers, not against arbitrary concurrent edits.
    """
    with (
        open_wiki_directory(stage.parent) as from_dir,
        open_wiki_directory(destination.parent) as to_dir,
    ):
        if _inspect(from_dir, stage) != expected:
            raise DraftError("wiki.move_stage_mismatch", stage)
        if os.fstat(to_dir).st_dev != expected.device:
            raise DraftError("wiki.move_filesystem_unsupported", destination)
        try:
            os.link(
                stage.name,
                destination.name,
                src_dir_fd=from_dir,
                dst_dir_fd=to_dir,
                follow_symlinks=False,
            )
        except FileExistsError as error:
            raise DraftError("wiki.move_destination_exists", destination) from error
        if _inspect(to_dir, destination) != expected:
            raise DraftError("wiki.move_destination_unverified", destination)
