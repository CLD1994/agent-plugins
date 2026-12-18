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
from draft.plugin_host.contracts import EffectStatus, InvocationOutcome, MetadataEffectOutcome
from draft.plugin_host.running import claim_plugin


def _matches(
    wiki: Path, receipt: InvocationOutcome, effect: MetadataEffectOutcome, journal: Journal
) -> bool:
    verify_operation_page_format(wiki, journal.metadata)
    return (
        journal.operation_id == effect.operation_id
        and journal.kind is OperationKind.PLUGIN_METADATA
        and journal.root_state is RootState.REGISTERED
        and journal.metadata.get("plugin_id") == receipt.plugin_id
        and journal.metadata.get("invocation_id") == receipt.invocation_id
        and journal.metadata.get("metadata_targets") == json.dumps(effect.targets)
        and all(
            mutation.path.as_posix() in effect.targets and mutation.kind is MutationKind.WRITE
            for mutation in journal.mutations
        )
    )


def _settled_status(
    wiki: Path, receipt: InvocationOutcome, effect: MetadataEffectOutcome
) -> EffectStatus:
    journal = read_settled_journal(wiki, effect.operation_id)
    if journal is None or not _matches(wiki, receipt, effect, journal):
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
            status = _settled_status(wiki, receipt, effect)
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
            _matches(wiki, receipt, effect, journal) for journal in journals if journal is not None
        ):
            raise DraftError("plugin.metadata_unconfirmed")
        recover_locked_operation(wiki, operation)
        return _settled_status(wiki, receipt, effect)

    try:
        operation_journal_path(wiki, operation).parent.lstat()
    except FileNotFoundError:
        # 没有日志不构成证据：还须核对写入许可未发出的耐久记录。
        if metadata_records.was_before_metadata_write(
            registry.state_directory(), identity, receipt.plugin_id, receipt.invocation_id, effect
        ):
            return EffectStatus.NOT_WRITTEN
        return EffectStatus.UNCONFIRMED
    return _settled_status(wiki, receipt, effect)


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
        effect = next(
            (
                effect
                for effect in receipt.effects
                if isinstance(effect, MetadataEffectOutcome) and effect.operation_id == operation
            ),
            None,
        )
        if effect is None:
            raise DraftError("plugin.metadata_effect_missing")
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
