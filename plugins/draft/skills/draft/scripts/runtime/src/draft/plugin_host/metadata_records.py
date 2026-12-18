"""保存字段批次的意图和结果，不把缺少结果解释为未写入。"""

from __future__ import annotations

import hashlib
from contextlib import suppress
from dataclasses import asdict
from pathlib import Path
from typing import cast

from draft.errors import DraftError
from draft.plugin_host.call_record_files import CALL_ID, create_record, read_record, record_path
from draft.plugin_host.contracts import EffectStatus, MetadataEffectOutcome
from draft.plugin_host.paths import validate_relative

_TERMINAL = frozenset({EffectStatus.UPDATED, EffectStatus.UNCHANGED, EffectStatus.REJECTED})


def _path(directory: Path, wiki: str, plugin: str, invocation: str, *, settled: bool) -> Path:
    layer = "settled" if settled else "pending"
    plugin_key = hashlib.sha256(plugin.encode()).hexdigest()
    return record_path(directory, wiki, f"metadata-batches/{plugin_key}/{layer}", invocation)


def _read(
    path: Path, wiki: str, plugin: str, invocation: str, *, settled: bool
) -> MetadataEffectOutcome | None:
    value = read_record(path)
    if value is None:
        return None
    operation, error, targets = value.get("operation_id"), value.get("error"), value.get("targets")
    try:
        status = EffectStatus(value.get("status"))
    except (ValueError, TypeError) as exc:
        raise DraftError("plugin.state_invalid") from exc
    if (
        set(value)
        != {"version", "wiki", "plugin", "invocation", "targets", "operation_id", "status", "error"}
        or type(value["version"]) is not int
        or value["version"] != 1
        or (value["wiki"], value["plugin"], value["invocation"]) != (wiki, plugin, invocation)
        or not isinstance(operation, str)
        or not CALL_ID.fullmatch(operation)
        or (status not in _TERMINAL if settled else status is not EffectStatus.UNCONFIRMED)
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
    return MetadataEffectOutcome(paths, operation, status, cast(str | None, error))


def read_metadata_effect(
    directory: Path, wiki: str, plugin: str, invocation: str
) -> MetadataEffectOutcome | None:
    pending = _path(directory, wiki, plugin, invocation, settled=False)
    intent = _read(pending, wiki, plugin, invocation, settled=False)
    decided = _path(directory, wiki, plugin, invocation, settled=True)
    final = _read(decided, wiki, plugin, invocation, settled=True)
    if (
        final is not None
        and intent is not None
        and (final.targets, final.operation_id) != (intent.targets, intent.operation_id)
    ):
        raise DraftError("plugin.state_invalid")
    return final if final is not None else intent


def _record(
    wiki: str, plugin: str, invocation: str, effect: MetadataEffectOutcome
) -> dict[str, object]:
    return {
        "version": 1,
        "wiki": wiki,
        "plugin": plugin,
        "invocation": invocation,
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
    if not create_record(directory, path, _record(wiki, plugin, invocation, effect)):
        raise DraftError("plugin.metadata_batch_already_requested")


def settle_metadata_effect(
    directory: Path, wiki: str, plugin: str, invocation: str, effect: MetadataEffectOutcome
) -> None:
    pending = _path(directory, wiki, plugin, invocation, settled=False)
    intent = _read(pending, wiki, plugin, invocation, settled=False)
    if (
        intent is None
        or (effect.targets, effect.operation_id) != (intent.targets, intent.operation_id)
        or effect.status not in _TERMINAL
    ):
        raise DraftError("plugin.state_invalid")
    path = _path(directory, wiki, plugin, invocation, settled=True)
    if not create_record(directory, path, _record(wiki, plugin, invocation, effect)):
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
