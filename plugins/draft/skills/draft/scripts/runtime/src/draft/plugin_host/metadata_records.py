"""保存字段批次的意图和结果，不把缺少结果解释为未写入。"""

from __future__ import annotations

import hashlib
from contextlib import suppress
from dataclasses import asdict
from enum import StrEnum
from pathlib import Path
from typing import cast

from draft.errors import DraftError
from draft.plugin_host.call_record_files import (
    CALL_ID,
    create_record,
    read_record,
    record_path,
    replace_record,
)
from draft.plugin_host.contracts import EffectStatus, MetadataEffectOutcome
from draft.plugin_host.paths import validate_relative

_TERMINAL = frozenset(
    {
        EffectStatus.UPDATED,
        EffectStatus.UNCHANGED,
        EffectStatus.REJECTED,
        EffectStatus.NOT_WRITTEN,
        EffectStatus.ROLLED_BACK,
    }
)


class WriteGate(StrEnum):
    BEFORE_WRITE = "before_write"
    CORE_MAY_WRITE = "core_may_write"


def _path(directory: Path, wiki: str, plugin: str, invocation: str, *, settled: bool) -> Path:
    layer = "settled" if settled else "unsettled"
    plugin_key = hashlib.sha256(plugin.encode()).hexdigest()
    return record_path(directory, wiki, f"metadata-batches/{plugin_key}/{layer}", invocation)


def _read(
    path: Path, wiki: str, plugin: str, invocation: str, *, settled: bool
) -> tuple[MetadataEffectOutcome, WriteGate | None] | None:
    value = read_record(path)
    if value is None:
        return None
    operation, error, targets = value.get("operation_id"), value.get("error"), value.get("targets")
    try:
        status = EffectStatus(value.get("status"))
        phase = value.get("write_gate")
        gate = None if phase is None else WriteGate(phase)
    except (ValueError, TypeError) as exc:
        raise DraftError("plugin.state_invalid") from exc
    if (
        set(value)
        != {
            "version",
            "wiki",
            "plugin",
            "invocation",
            "targets",
            "operation_id",
            "status",
            "error",
            "write_gate",
        }
        or type(value["version"]) is not int
        or value["version"] != 1
        or (value["wiki"], value["plugin"], value["invocation"]) != (wiki, plugin, invocation)
        or not isinstance(operation, str)
        or not CALL_ID.fullmatch(operation)
        or (status not in _TERMINAL if settled else status is not EffectStatus.UNCONFIRMED)
        or (gate is not None if settled else gate is None)
        or (not isinstance(error, str) if status is EffectStatus.REJECTED else error is not None)
        or not isinstance(targets, list)
        or not targets
        or not all(isinstance(target, str) for target in cast(list[object], targets))
    ):
        raise DraftError("plugin.state_invalid")
    paths = tuple(cast(list[str], targets))
    if len(set(paths)) != len(paths):
        raise DraftError("plugin.state_invalid")
    for path_text in paths:
        validate_relative(path_text)
    return MetadataEffectOutcome(paths, operation, status, cast(str | None, error)), gate


def read_metadata_effect(
    directory: Path, wiki: str, plugin: str, invocation: str
) -> MetadataEffectOutcome | None:
    pending = _path(directory, wiki, plugin, invocation, settled=False)
    initial = _read(pending, wiki, plugin, invocation, settled=False)
    intent = None if initial is None else initial[0]
    decided = _path(directory, wiki, plugin, invocation, settled=True)
    terminal = _read(decided, wiki, plugin, invocation, settled=True)
    final = None if terminal is None else terminal[0]
    if (
        final is not None
        and intent is not None
        and (final.targets, final.operation_id) != (intent.targets, intent.operation_id)
    ):
        raise DraftError("plugin.state_invalid")
    return final if final is not None else intent


def _record(
    wiki: str, plugin: str, invocation: str, effect: MetadataEffectOutcome, gate: WriteGate | None
) -> dict[str, object]:
    return {
        "version": 1,
        "wiki": wiki,
        "plugin": plugin,
        "invocation": invocation,
        "write_gate": gate,
        **asdict(effect),
    }


def reserve_metadata_effect(
    directory: Path, wiki: str, plugin: str, invocation: str, effect: MetadataEffectOutcome
) -> None:
    if (
        effect.status is not EffectStatus.UNCONFIRMED
        or read_metadata_effect(directory, wiki, plugin, invocation) is not None
    ):
        raise DraftError("plugin.metadata_batch_already_requested")
    path = _path(directory, wiki, plugin, invocation, settled=False)
    if not create_record(
        directory, path, _record(wiki, plugin, invocation, effect, WriteGate.BEFORE_WRITE)
    ):
        raise DraftError("plugin.metadata_batch_already_requested")


def allow_core_metadata_write(
    directory: Path, wiki: str, plugin: str, invocation: str, effect: MetadataEffectOutcome
) -> None:
    # 调用方持有该插件的运行锁；确认之前核心不能执行任何一页的写入。
    pending = _path(directory, wiki, plugin, invocation, settled=False)
    if _read(pending, wiki, plugin, invocation, settled=False) != (effect, WriteGate.BEFORE_WRITE):
        raise DraftError("plugin.state_invalid")
    replace_record(
        directory, pending, _record(wiki, plugin, invocation, effect, WriteGate.CORE_MAY_WRITE)
    )


def was_before_metadata_write(
    directory: Path, wiki: str, plugin: str, invocation: str, effect: MetadataEffectOutcome
) -> bool:
    pending = _path(directory, wiki, plugin, invocation, settled=False)
    return _read(pending, wiki, plugin, invocation, settled=False) == (
        effect,
        WriteGate.BEFORE_WRITE,
    )


def settle_metadata_effect(
    directory: Path, wiki: str, plugin: str, invocation: str, effect: MetadataEffectOutcome
) -> None:
    pending = _path(directory, wiki, plugin, invocation, settled=False)
    initial = _read(pending, wiki, plugin, invocation, settled=False)
    intent = None if initial is None else initial[0]
    if (
        intent is None
        or (effect.targets, effect.operation_id) != (intent.targets, intent.operation_id)
        or effect.status not in _TERMINAL
    ):
        raise DraftError("plugin.state_invalid")
    path = _path(directory, wiki, plugin, invocation, settled=True)
    if not create_record(directory, path, _record(wiki, plugin, invocation, effect, None)):
        raise DraftError("plugin.state_invalid")
    # 清理只缩小补办时的查找范围；已写入的结果优先于留在这里的意图。
    with suppress(OSError):
        pending.unlink(missing_ok=True)


def unresolved_metadata_effects(directory: Path, wiki: str, plugin: str) -> set[str]:
    pending = _path(directory, wiki, plugin, "0" * 32, settled=False).parent
    unresolved: set[str] = set()
    try:
        entries = tuple(pending.iterdir())
    except FileNotFoundError:
        return unresolved
    for path in entries:
        if path.suffix != ".json":
            continue
        effect = read_metadata_effect(directory, wiki, plugin, path.stem)
        if effect is not None and effect.status is EffectStatus.UNCONFIRMED:
            unresolved.add(path.stem)
    return unresolved
