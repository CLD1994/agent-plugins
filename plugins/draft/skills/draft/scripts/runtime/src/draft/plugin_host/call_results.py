"""保存调用结果；成功的维护结果本身也是该次维护的完成依据。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import cast

from draft.errors import DraftError
from draft.plugin_host.call_admissions import Admission, read_admission
from draft.plugin_host.call_record_files import CALL_ID, create_record, read_record, record_path
from draft.plugin_host.contracts import InvocationOutcome, RunStatus


@dataclass(frozen=True)
class CallResult:
    invocation: str
    status: RunStatus
    error: str | None
    notices: tuple[dict[str, str], ...]
    details: tuple[str, ...]


def _read_result(path: Path, wiki: str, plugin: str, generation: str | None) -> CallResult | None:
    record = read_record(path)
    if record is None:
        return None
    details = record.get("details", [])
    invocation, error, value = record.get("invocation"), record.get("error"), record.get("notices")
    try:
        status = RunStatus(record.get("status"))
    except (TypeError, ValueError) as exc:
        raise DraftError("plugin.state_invalid") from exc
    if (
        set(record) - {"details"}
        != {"version", "wiki", "plugin", "invocation", "generation", "status", "error", "notices"}
        or type(record["version"]) is not int
        or record["version"] != 1
        or record["wiki"] != wiki
        or record["plugin"] != plugin
        or record["generation"] != generation
        or not isinstance(invocation, str)
        or not CALL_ID.fullmatch(invocation)
        or status is RunStatus.BUSY
        or (error is not None and not isinstance(error, str))
        or not isinstance(value, list)
    ):
        raise DraftError("plugin.state_invalid")
    notices: list[dict[str, str]] = []
    for entry in cast(list[object], value):
        if not isinstance(entry, dict):
            raise DraftError("plugin.state_invalid")
        fields = cast(dict[object, object], entry)
        if not all(isinstance(k, str) and isinstance(v, str) for k, v in fields.items()):
            raise DraftError("plugin.state_invalid")
        notices.append(cast(dict[str, str], fields))
    if not isinstance(details, list) or not all(
        isinstance(item, str) for item in cast(list[object], details)
    ):
        raise DraftError("plugin.state_invalid")
    return CallResult(invocation, status, error, tuple(notices), tuple(cast(list[str], details)))


def completed_maintenance(
    directory: Path, wiki: str, plugin: str, generation: str
) -> CallResult | None:
    path = record_path(directory, wiki, "maintenance-results", generation)
    outcome = _read_result(path, wiki, plugin, generation)
    if outcome is not None:
        admission = read_admission(directory, wiki, outcome.invocation)
        if (
            outcome.status is not RunStatus.COMPLETED
            or admission is None
            or admission.plugin != plugin
            or admission.generation != generation
        ):
            raise DraftError("plugin.state_invalid")
    return outcome


def read_result(
    directory: Path, wiki: str, invocation: str, admission: Admission
) -> CallResult | None:
    path = record_path(directory, wiki, "invocation-results", invocation)
    outcome = _read_result(path, wiki, admission.plugin, admission.generation)
    if outcome is not None:
        if outcome.invocation != invocation or (
            admission.generation is not None and outcome.status is RunStatus.COMPLETED
        ):
            raise DraftError("plugin.state_invalid")
        return outcome
    if admission.generation is None:
        return None
    outcome = completed_maintenance(directory, wiki, admission.plugin, admission.generation)
    return outcome if outcome is not None and outcome.invocation == invocation else None


def save_result(
    directory: Path, wiki: str, outcome: InvocationOutcome, generation: str | None
) -> None:
    admission = read_admission(directory, wiki, outcome.invocation_id)
    if (
        admission is None
        or admission.plugin != outcome.plugin_id
        or admission.generation != generation
    ):
        raise DraftError("plugin.state_invalid")
    if generation is not None and outcome.status is RunStatus.COMPLETED:
        path = record_path(directory, wiki, "maintenance-results", generation)
    else:
        path = record_path(directory, wiki, "invocation-results", outcome.invocation_id)
    value: dict[str, object] = {
        "version": 1,
        "wiki": wiki,
        "plugin": outcome.plugin_id,
        "invocation": outcome.invocation_id,
        "generation": generation,
        "status": outcome.status,
        "error": outcome.error,
        "notices": outcome.notices,
        "details": outcome.details,
    }
    if not create_record(directory, path, value):
        raise DraftError("plugin.state_invalid")
