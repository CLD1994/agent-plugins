"""按原操作查证或恢复整批插件字段，不重新运行插件。"""

from __future__ import annotations

import json
from pathlib import Path

from draft.errors import DraftError
from draft.models import MutationKind, OperationKind, OperationPhase, RootState
from draft.operations import (
    PUBLIC_CHANGED_PATHS_KEY,
    Journal,
    operation_journal_path,
    read_lock,
    read_locked_recovery_snapshot,
    read_settled_journal,
    recover_locked_operation,
    validate_operation_id,
    verify_operation_page_format,
)
from draft.plugin_host import metadata_records, registry
from draft.plugin_host.call_admissions import read_admission
from draft.plugin_host.contracts import EffectStatus, InvocationOutcome, MetadataEffectOutcome
from draft.plugin_host.running import claim_plugin


def _matches(
    wiki: Path, plugin_id: str, invocation: str, effect: MetadataEffectOutcome, journal: Journal
) -> bool:
    verify_operation_page_format(wiki, journal.metadata)
    return (
        journal.operation_id == effect.operation_id
        and journal.kind is OperationKind.PLUGIN_METADATA
        and journal.root_state is RootState.REGISTERED
        and journal.metadata.get("plugin_id") == plugin_id
        and journal.metadata.get("invocation_id") == invocation
        and journal.metadata.get("metadata_targets") == json.dumps(effect.targets)
        and all(
            mutation.path.as_posix() in effect.targets and mutation.kind is MutationKind.WRITE
            for mutation in journal.mutations
        )
    )


def _settled_status(
    wiki: Path, plugin_id: str, invocation: str, effect: MetadataEffectOutcome
) -> EffectStatus:
    journal = read_settled_journal(wiki, effect.operation_id)
    if journal is None or not _matches(wiki, plugin_id, invocation, effect, journal):
        return EffectStatus.UNCONFIRMED
    if journal.phase is OperationPhase.ROLLED_BACK:
        return EffectStatus.ROLLED_BACK
    if not journal.mutations:
        return EffectStatus.UNCHANGED
    if journal.metadata.get(PUBLIC_CHANGED_PATHS_KEY) == json.dumps(
        [mutation.path.as_posix() for mutation in journal.mutations]
    ):
        return EffectStatus.UPDATED
    return EffectStatus.UNCONFIRMED


def read_metadata_receipt(wiki: Path, invocation: str, operation: str) -> dict[str, object]:
    """查证原批次的执行效果，不读取插件退出状态或修改证据。"""
    validate_operation_id(operation, code="plugin.metadata_effect_missing")
    identity = registry.wiki_identity(wiki)
    directory = registry.state_directory()
    admission = read_admission(directory, identity, invocation)
    if admission is None:
        raise DraftError("plugin.receipt_missing")
    effect = metadata_records.read_metadata_effect(
        directory, identity, admission.plugin, invocation
    )
    if effect is None or effect.operation_id != operation:
        raise DraftError("plugin.receipt_missing")

    status = effect.status
    if status is EffectStatus.UNCONFIRMED:
        # 宿主已记录意图时，核心可能还未创建操作目录。此时缺的是写入证据。
        try:
            operation_journal_path(wiki, operation).parent.lstat()
        except FileNotFoundError:
            pass
        else:
            status = _settled_status(wiki, admission.plugin, invocation, effect)
    registry.require_wiki_identity(wiki, identity)
    return _metadata_batch_payload(effect, status)


def _metadata_batch_payload(
    effect: MetadataEffectOutcome, status: EffectStatus
) -> dict[str, object]:
    payload: dict[str, object] = {
        "operation_id": effect.operation_id,
        "targets": effect.targets,
        "status": status,
    }
    if status is EffectStatus.UNCONFIRMED:
        payload["reason"] = "insufficient_evidence"
    elif status is EffectStatus.REJECTED:
        payload["reason"] = effect.error
    return payload


def inspect_metadata_batches(wiki: Path, receipt: InvocationOutcome) -> list[dict[str, object]]:
    evidence: list[dict[str, object]] = []
    labels = {
        EffectStatus.ROLLED_BACK: "batch_rolled_back",
        EffectStatus.UNCHANGED: "batch_unchanged",
        EffectStatus.UPDATED: "batch_confirmed",
    }
    for effect in receipt.effects:
        if (
            not isinstance(effect, MetadataEffectOutcome)
            or effect.status is not EffectStatus.UNCONFIRMED
        ):
            continue
        try:
            status = _settled_status(wiki, receipt.plugin_id, receipt.invocation_id, effect)
        except (DraftError, OSError):
            status = EffectStatus.UNCONFIRMED
        evidence.append(
            {
                "operation_id": effect.operation_id,
                "targets": effect.targets,
                "state": labels.get(status, "unconfirmed"),
            }
        )
    return evidence


def _prove_write_outcome(
    wiki: Path, identity: str, receipt: InvocationOutcome, effect: MetadataEffectOutcome
) -> EffectStatus:
    operation = effect.operation_id
    holder = read_lock(wiki)
    if holder == operation:
        journals = read_locked_recovery_snapshot(wiki, operation)
        if not all(
            _matches(wiki, receipt.plugin_id, receipt.invocation_id, effect, journal)
            for journal in journals
            if journal is not None
        ):
            raise DraftError("plugin.metadata_unconfirmed")
        recover_locked_operation(wiki, operation)
        return _settled_status(wiki, receipt.plugin_id, receipt.invocation_id, effect)

    try:
        operation_journal_path(wiki, operation).parent.lstat()
    except FileNotFoundError:
        # 没有日志不构成证据：还须核对写入许可未发出的耐久记录。
        if metadata_records.was_before_metadata_write(
            registry.state_directory(), identity, receipt.plugin_id, receipt.invocation_id, effect
        ):
            return EffectStatus.NOT_WRITTEN
        return EffectStatus.UNCONFIRMED
    return _settled_status(wiki, receipt.plugin_id, receipt.invocation_id, effect)


def _metadata_effect_for(receipt: InvocationOutcome, operation: str) -> MetadataEffectOutcome:
    for effect in receipt.effects:
        if isinstance(effect, MetadataEffectOutcome) and effect.operation_id == operation:
            return effect
    raise DraftError("plugin.metadata_effect_missing")


def recover_metadata(wiki: Path, invocation: str, operation: str) -> InvocationOutcome:
    validate_operation_id(operation, code="plugin.metadata_effect_missing")
    identity = registry.wiki_identity(wiki)
    original = registry.read_receipt(wiki, invocation)
    with claim_plugin(identity, original.plugin_id) as claimed:
        if not claimed:
            raise DraftError("plugin.busy")
        receipt = registry.read_receipt(wiki, invocation)
        if receipt.plugin_id != original.plugin_id or registry.wiki_identity(wiki) != identity:
            raise DraftError("plugin.state_invalid")
        effect = _metadata_effect_for(receipt, operation)
        if effect.status is not EffectStatus.UNCONFIRMED:
            return receipt
        status = _prove_write_outcome(wiki, identity, receipt, effect)
        if status is EffectStatus.UNCONFIRMED:
            raise DraftError("plugin.metadata_unconfirmed")
        metadata_records.settle_metadata_effect(
            registry.state_directory(),
            identity,
            receipt.plugin_id,
            invocation,
            MetadataEffectOutcome(effect.targets, operation, status),
        )
    return registry.read_receipt(wiki, invocation)


def recover_metadata_batch(wiki: Path, invocation: str, operation: str) -> dict[str, object]:
    """显式恢复原批次，只返回该批次的结果。"""
    receipt = recover_metadata(wiki, invocation, operation)
    effect = _metadata_effect_for(receipt, operation)
    return _metadata_batch_payload(effect, effect.status)
