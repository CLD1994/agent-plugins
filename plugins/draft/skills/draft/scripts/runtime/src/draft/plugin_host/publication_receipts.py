"""查证与恢复派生页发布；两种操作都不重新执行插件。"""

from __future__ import annotations

from pathlib import Path

from draft.errors import DraftError
from draft.models import MutationKind, OperationKind, OperationPhase, RootState
from draft.observations import EntryKind, FilesystemObservationProbe
from draft.operations import Journal, read_settled_journal
from draft.plugin_host import registry
from draft.plugin_host.contracts import EffectOutcome, EffectStatus, InvocationOutcome
from draft.plugin_host.ownership import publication_lock, require_publication_page
from draft.plugin_host.paths import checked_path


def _matching_journal(
    wiki: Path, receipt: InvocationOutcome, effect: EffectOutcome
) -> Journal | None:
    try:
        journal = read_settled_journal(wiki, effect.operation_id)
    except (DraftError, OSError):
        return None
    if (
        journal is None
        or journal.kind is not OperationKind.PLUGIN_PUBLISH
        or journal.root_state is not RootState.REGISTERED
        or journal.metadata.get("plugin_id") != receipt.plugin_id
        or journal.metadata.get("invocation_id") != receipt.invocation_id
    ):
        return None
    target = next((m for m in journal.mutations if m.path == Path(effect.path)), None)
    if (
        target is None
        or target.kind is not MutationKind.WRITE
        or (journal.phase is OperationPhase.COMPLETED and not target.applied)
    ):
        return None
    return journal


def inspect_publications(wiki: Path, receipt: InvocationOutcome) -> list[dict[str, str]]:
    evidence: list[dict[str, str]] = []
    for effect in receipt.effects:
        if not isinstance(effect, EffectOutcome) or effect.status is not EffectStatus.UNCONFIRMED:
            continue
        state = "unconfirmed"
        journal = _matching_journal(wiki, receipt, effect)
        if journal is not None:
            state = (
                "file_write_confirmed"
                if journal.phase is OperationPhase.COMPLETED
                else "file_write_rolled_back"
            )
        evidence.append(
            {"operation_id": effect.operation_id, "target": effect.path, "state": state}
        )
    return evidence


def recover_publication(wiki: Path, invocation_id: str, operation_id: str) -> InvocationOutcome:
    """只补登记这次已提交的发布；当前目标不是原派生页时保持未确认。"""
    identity = registry.wiki_identity(wiki)
    with publication_lock(identity):
        receipt = registry.read_receipt(wiki, invocation_id)
        matched = [
            effect
            for effect in receipt.effects
            if isinstance(effect, EffectOutcome) and effect.operation_id == operation_id
        ]
        if len(matched) != 1:
            raise DraftError("plugin.publication_effect_missing")
        effect = matched[0]
        if effect.status is EffectStatus.PUBLISHED:
            return receipt
        if effect.status is not EffectStatus.UNCONFIRMED:
            raise DraftError("plugin.publication_effect_not_recoverable")
        journal = _matching_journal(wiki, receipt, effect)
        if journal is None or journal.phase is not OperationPhase.COMPLETED:
            raise DraftError("plugin.publish_unconfirmed")
        plugin = registry.select_plugin(wiki, receipt.plugin_id)
        registry.require_authorized(plugin)
        if effect.path not in plugin.publishes:
            raise DraftError("plugin.permission_denied")

        with registry.database() as db:
            assert db is not None
            owner = db.execute(
                "SELECT plugin, operation FROM ownership WHERE wiki=? AND target=?",
                (identity, effect.path),
            ).fetchone()
        previous = journal.metadata.get("previous_publication")
        if previous is None:
            if owner is not None:
                raise DraftError("plugin.target_unowned")
        elif owner is None or (owner["plugin"], owner["operation"]) != (
            receipt.plugin_id,
            previous,
        ):
            raise DraftError("plugin.target_unowned")

        path = checked_path(wiki, effect.path)
        current = FilesystemObservationProbe(wiki).observe(path)
        if current.kind is not EntryKind.FILE or current.sha256 is None:
            raise DraftError("plugin.target_unowned")
        require_publication_page(wiki, path, current.sha256, operation_id)

        with registry.database(write=True) as db:
            assert db is not None
            db.execute(
                "INSERT INTO ownership VALUES (?,?,?,?) ON CONFLICT(wiki,target) "
                "DO UPDATE SET operation=excluded.operation",
                (identity, effect.path, receipt.plugin_id, operation_id),
            )
            db.execute(
                "UPDATE effects SET status=?, error=NULL "
                "WHERE wiki=? AND invocation=? AND operation=?",
                (EffectStatus.PUBLISHED, identity, invocation_id, operation_id),
            )
    return registry.read_receipt(wiki, invocation_id)
