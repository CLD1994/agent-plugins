"""只读查证整批插件字段，不运行插件、不修改 Wiki 或授权记录。"""

from __future__ import annotations

import json
from pathlib import Path

from draft.errors import DraftError
from draft.models import MutationKind, OperationKind, OperationPhase, RootState
from draft.operations import PUBLIC_CHANGED_PATHS_KEY, read_settled_journal
from draft.plugin_host.contracts import (
    EffectStatus,
    InvocationOutcome,
    MetadataEffectOutcome,
    RunStatus,
)


def inspect_metadata_batches(wiki: Path, receipt: InvocationOutcome) -> list[dict[str, object]]:
    evidence: list[dict[str, object]] = []
    for effect in receipt.effects:
        if (
            not isinstance(effect, MetadataEffectOutcome)
            or effect.status is not EffectStatus.UNCONFIRMED
        ):
            continue
        state = "unconfirmed"
        try:
            journal = read_settled_journal(wiki, effect.operation_id)
        except (DraftError, OSError):
            journal = None
        if (
            journal is not None
            and journal.kind is OperationKind.PLUGIN_METADATA
            and journal.root_state is RootState.REGISTERED
            and journal.metadata.get("plugin_id") == receipt.plugin_id
            and journal.metadata.get("invocation_id") == receipt.invocation_id
            and journal.metadata.get("metadata_targets") == json.dumps(effect.targets)
            and all(
                mutation.path.as_posix() in effect.targets and mutation.kind is MutationKind.WRITE
                for mutation in journal.mutations
            )
        ):
            if journal.phase is OperationPhase.ROLLED_BACK:
                state = "batch_rolled_back"
            elif not journal.mutations:
                state = "batch_unchanged"
            elif journal.metadata.get(PUBLIC_CHANGED_PATHS_KEY) == json.dumps(
                [mutation.path.as_posix() for mutation in journal.mutations]
            ):
                # 已完成的恢复已用当前字节核对全部变更；applied 是中途记录，不是完成凭证。
                state = "batch_confirmed"
        evidence.append(
            {"operation_id": effect.operation_id, "targets": effect.targets, "state": state}
        )
    return evidence


def recover_metadata_before_write(wiki: Path, invocation: str, operation: str) -> InvocationOutcome:
    """只结案有证据证明未进入写入的批次，不重新执行插件。"""
    from draft.operations import (
        operation_journal_path,
        read_lock,
        validate_operation_id,
    )
    from draft.plugin_host import metadata_records, registry
    from draft.plugin_host.running import claim_plugin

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
        directory = registry.state_directory()
        if (
            receipt.status is not RunStatus.UNCONFIRMED
            or not metadata_records.was_before_metadata_write(
                directory, identity, receipt.plugin_id, invocation, effect
            )
        ):
            raise DraftError("plugin.metadata_unconfirmed")
        # 持有原调用使用的运行锁；旧编号也不能再次启动插件。只处理核心尚未登记的批次。
        operation_directory = operation_journal_path(wiki, operation).parent
        try:
            operation_directory.lstat()
        except FileNotFoundError:
            if read_lock(wiki) == operation:
                raise DraftError("plugin.metadata_unconfirmed") from None
        else:
            raise DraftError("plugin.metadata_unconfirmed")
        metadata_records.settle_metadata_effect(
            directory,
            identity,
            receipt.plugin_id,
            invocation,
            MetadataEffectOutcome(effect.targets, operation, EffectStatus.NOT_WRITTEN),
        )
    return registry.read_receipt(wiki, invocation)
