"""只读查证整批插件字段，不运行插件、不修改 Wiki 或授权记录。"""

from __future__ import annotations

import json
from pathlib import Path

from draft.errors import DraftError
from draft.models import MutationKind, OperationKind, OperationPhase, RootState
from draft.operations import PUBLIC_CHANGED_PATHS_KEY, read_settled_journal
from draft.plugin_host.contracts import EffectStatus, InvocationOutcome, MetadataEffectOutcome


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
