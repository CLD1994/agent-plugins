"""按 Wiki 和调用编号保存插件的启动记录。"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path

from draft.errors import DraftError
from draft.plugin_host.call_record_files import CALL_ID, create_record, read_record, record_path
from draft.plugin_host.contracts import InvocationRequest

_FINGERPRINT = re.compile("[0-9a-f]{64}")
_MAX_RECORD = 4096


@dataclass(frozen=True)
class Admission:
    plugin: str
    fingerprint: str
    generation: str | None


def read_admission(directory: Path, wiki: str, invocation: str) -> Admission | None:
    path = record_path(directory, wiki, "admissions", invocation)
    record = read_record(path, max_bytes=_MAX_RECORD)
    if record is None:
        return None
    plugin, fingerprint, generation = (
        record.get("plugin"),
        record.get("fingerprint"),
        record.get("generation"),
    )
    if (
        set(record) != {"version", "wiki", "invocation", "plugin", "fingerprint", "generation"}
        or type(record["version"]) is not int
        or record["version"] != 1
        or record["wiki"] != wiki
        or record["invocation"] != invocation
        or not isinstance(plugin, str)
        or not plugin
        or not isinstance(fingerprint, str)
        or not _FINGERPRINT.fullmatch(fingerprint)
        or (
            generation is not None
            and (not isinstance(generation, str) or not CALL_ID.fullmatch(generation))
        )
    ):
        raise DraftError("plugin.state_invalid")
    return Admission(plugin, fingerprint, generation)


def record_admission(
    directory: Path,
    wiki: str,
    request: InvocationRequest,
    digest: str,
    generation: str | None,
) -> bool:
    # 包版本、实际命令、参数和通知必须同时相同，才是同一次调用。
    invocation = asdict(request)
    if request.takeover is None:
        del invocation["takeover"]
    stamp = json.dumps({"request": invocation, "digest": digest}, sort_keys=True)
    expected = Admission(request.plugin_id, hashlib.sha256(stamp.encode()).hexdigest(), generation)
    path = record_path(directory, wiki, "admissions", request.invocation_id)
    record: dict[str, object] = {
        "version": 1,
        "wiki": wiki,
        "invocation": request.invocation_id,
        **asdict(expected),
    }
    prior = read_admission(directory, wiki, request.invocation_id)
    if prior is None:
        if create_record(directory, path, record):
            return True
        prior = read_admission(directory, wiki, request.invocation_id)
    if prior != expected:
        raise DraftError("plugin.invocation_conflict")
    return False
