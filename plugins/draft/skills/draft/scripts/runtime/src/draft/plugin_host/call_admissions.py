"""按 Wiki 和调用编号保存插件的启动记录。"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import cast

from draft.errors import DraftError
from draft.plugin_host.contracts import InvocationRequest

_HEX_32 = re.compile("[0-9a-f]{32}")
_HEX_64 = re.compile("[0-9a-f]{64}")
_MAX_RECORD = 4096


@dataclass(frozen=True)
class Admission:
    plugin: str
    fingerprint: str


def _record_path(directory: Path, wiki: str, invocation: str) -> Path:
    if not _HEX_64.fullmatch(wiki) or not _HEX_32.fullmatch(invocation):
        raise DraftError("plugin.invocation_invalid")
    path = directory / "admissions" / wiki / f"{invocation}.json"
    if any(part.is_symlink() for part in (path, *path.parents)):
        raise DraftError("plugin.state_invalid")
    return path


def read_admission(directory: Path, wiki: str, invocation: str) -> Admission | None:
    path = _record_path(directory, wiki, invocation)
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            raise ValueError("admission must be a regular file")
        with path.open("rb") as handle:
            data = handle.read(_MAX_RECORD + 1)
        if len(data) > _MAX_RECORD:
            raise ValueError("admission too large")
        value: object = json.loads(data)
        if not isinstance(value, dict):
            raise ValueError("invalid admission")
        record = cast(dict[str, object], value)
        plugin, fingerprint = record.get("plugin"), record.get("fingerprint")
        if (
            set(record) != {"version", "wiki", "invocation", "plugin", "fingerprint"}
            or type(record["version"]) is not int
            or record["version"] != 1
            or record["wiki"] != wiki
            or record["invocation"] != invocation
            or not isinstance(plugin, str)
            or not plugin
            or not isinstance(fingerprint, str)
            or not _HEX_64.fullmatch(fingerprint)
        ):
            raise ValueError("invalid admission")
        return Admission(plugin, fingerprint)
    except FileNotFoundError:
        return None
    except (OSError, ValueError, RecursionError) as error:
        raise DraftError("plugin.state_invalid") from error


def _sync_directories(path: Path, stop: Path) -> None:
    for directory in (path, *path.parents):
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        if directory == stop:
            return


def record_admission(directory: Path, wiki: str, request: InvocationRequest, digest: str) -> bool:
    # 包版本、实际命令、参数和通知必须同时相同，才是同一次调用。
    stamp = json.dumps({"request": asdict(request), "digest": digest}, sort_keys=True)
    expected = Admission(request.plugin_id, hashlib.sha256(stamp.encode()).hexdigest())
    path = _record_path(directory, wiki, request.invocation_id)
    record = {
        "version": 1,
        "wiki": wiki,
        "invocation": request.invocation_id,
        **asdict(expected),
    }
    prior = read_admission(directory, wiki, request.invocation_id)
    if prior is None:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        pending: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                dir=path.parent, prefix=".admission-", delete=False
            ) as handle:
                pending = Path(handle.name)
                handle.write(json.dumps(record).encode())
                handle.flush()
                os.fsync(handle.fileno())
            try:
                os.link(pending, path)
            except FileExistsError:
                prior = read_admission(directory, wiki, request.invocation_id)
            else:
                _sync_directories(path.parent, directory)
                return True
        finally:
            if pending is not None:
                pending.unlink(missing_ok=True)
    if prior != expected:
        raise DraftError("plugin.invocation_conflict")
    return False
