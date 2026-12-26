"""只读核对派生页的文件操作；不补登记归属，也不重跑插件。"""

from __future__ import annotations

from pathlib import Path

from draft.errors import DraftError
from draft.models import MutationKind, OperationKind, OperationPhase, RootState
from draft.operations import read_settled_journal
from draft.plugin_host.contracts import EffectStatus, InvocationOutcome


def inspect_publications(wiki: Path, receipt: InvocationOutcome) -> list[dict[str, str]]:
    evidence: list[dict[str, str]] = []
    for effect in receipt.effects:
        if effect.status is not EffectStatus.UNCONFIRMED:
            continue
        state = "unconfirmed"
        try:
            journal = read_settled_journal(wiki, effect.operation_id)
        except (DraftError, OSError):
            journal = None
        if (
            journal is not None
            and journal.kind is OperationKind.PLUGIN_PUBLISH
            and journal.root_state is RootState.REGISTERED
            and journal.metadata.get("plugin_id") == receipt.plugin_id
            and journal.metadata.get("invocation_id") == receipt.invocation_id
        ):
            target = next((m for m in journal.mutations if m.path == Path(effect.path)), None)
            if target is not None and target.kind is MutationKind.WRITE:
                if journal.phase is OperationPhase.COMPLETED and target.applied:
                    state = "file_write_confirmed"
                elif journal.phase is OperationPhase.ROLLED_BACK:
                    state = "file_write_rolled_back"
        evidence.append(
            {"operation_id": effect.operation_id, "target": effect.path, "state": state}
        )
    return evidence
