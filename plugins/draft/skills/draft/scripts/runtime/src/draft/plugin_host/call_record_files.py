"""以完整文件发布本机调用证据。"""

from __future__ import annotations

import json
import os
import re
import stat
import tempfile
from pathlib import Path
from typing import cast

from draft.errors import DraftError

CALL_ID = re.compile("[0-9a-f]{32}")
_WIKI_ID = re.compile("[0-9a-f]{64}")


def record_path(directory: Path, wiki: str, group: str, key: str) -> Path:
    if not _WIKI_ID.fullmatch(wiki) or not CALL_ID.fullmatch(key):
        raise DraftError("plugin.invocation_invalid")
    path = directory / group / wiki / f"{key}.json"
    if any(part.is_symlink() for part in (path, *path.parents)):
        raise DraftError("plugin.state_invalid")
    return path


def read_record(path: Path, *, max_bytes: int | None = None) -> dict[str, object] | None:
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            raise ValueError("call record must be a regular file")
        with path.open("rb") as handle:
            data = handle.read() if max_bytes is None else handle.read(max_bytes + 1)
        if max_bytes is not None and len(data) > max_bytes:
            raise ValueError("call record too large")
        value: object = json.loads(data)
        if not isinstance(value, dict):
            raise ValueError("invalid call record")
        return cast(dict[str, object], value)
    except FileNotFoundError:
        return None
    except (OSError, ValueError, RecursionError) as error:
        raise DraftError("plugin.state_invalid") from error


def create_record(directory: Path, path: Path, value: dict[str, object]) -> bool:
    return _publish_record(directory, path, value, replace_existing=False)


def replace_record(directory: Path, path: Path, value: dict[str, object]) -> None:
    _publish_record(directory, path, value, replace_existing=True)


def _publish_record(
    directory: Path, path: Path, value: dict[str, object], *, replace_existing: bool
) -> bool:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    pending: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=path.parent, prefix=".record-", delete=False
        ) as handle:
            pending = Path(handle.name)
            handle.write(json.dumps(value).encode())
            handle.flush()
            os.fsync(handle.fileno())
        if replace_existing:
            os.replace(pending, path)
        else:
            try:
                os.link(pending, path)
            except FileExistsError:
                return False
        for parent in (path.parent, *path.parent.parents):
            fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
            if parent == directory:
                break
        return True
    finally:
        if pending is not None:
            pending.unlink(missing_ok=True)
