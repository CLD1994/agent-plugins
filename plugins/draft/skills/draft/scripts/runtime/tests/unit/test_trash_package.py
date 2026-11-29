from __future__ import annotations

from itertools import product
from typing import TypedDict

from draft.trash_package import (
    CleanupEvidenceAction as Action,
)
from draft.trash_package import (
    CleanupEvidenceIntent as Intent,
)
from draft.trash_package import (
    EvidenceNodeState as Node,
)
from draft.trash_package import (
    cleanup_evidence_actions,
    cleanup_evidence_protocol_corrupt,
)


class _EvidenceInputs(TypedDict):
    final: Node
    pending: Node
    quarantine: Node
    final_pending_same_node: bool
    final_quarantine_same_node: bool


# Only these name combinations can be produced by a single publish or quarantine
# step. An absent companion name does not require an identity proof.
_M = Node.MISSING
_V = Node.VALID
_ACCEPTED: dict[
    tuple[Node, Node, Node], tuple[str | None, tuple[Action, ...], tuple[Action, ...]]
] = {
    (_M, _M, _M): (None, (Action.READY,), (Action.DONE,)),
    (_V, _M, _M): (None, (Action.READY,), (Action.CONSUME_FINAL, Action.DONE)),
    (_M, _V, _M): (
        None,
        (Action.PUBLISH_PENDING, Action.READY),
        (Action.CONSUME_PENDING, Action.DONE),
    ),
    (_M, _M, _V): (
        None,
        (Action.RESTORE_QUARANTINE, Action.READY),
        (Action.CONSUME_QUARANTINE, Action.DONE),
    ),
    (_V, _V, _M): (
        "pending",
        (Action.CONSUME_PENDING, Action.READY),
        (Action.CONSUME_PENDING, Action.CONSUME_FINAL, Action.DONE),
    ),
    (_V, _M, _V): (
        "quarantine",
        (Action.CONSUME_QUARANTINE, Action.READY),
        (Action.CONSUME_FINAL, Action.CONSUME_QUARANTINE, Action.DONE),
    ),
}


def test_cleanup_actions_match_evidence_protocol_for_all_states() -> None:
    for final, pending, quarantine, same_pending, same_quarantine in product(
        Node, Node, Node, (False, True), (False, True)
    ):
        state = (final, pending, quarantine)
        inputs: _EvidenceInputs = {
            "final": final,
            "pending": pending,
            "quarantine": quarantine,
            "final_pending_same_node": same_pending,
            "final_quarantine_same_node": same_quarantine,
        }
        row = _ACCEPTED.get(state)
        proof: dict[str | None, bool] = {
            "pending": same_pending,
            "quarantine": same_quarantine,
            None: True,
        }
        context = (*state, same_pending, same_quarantine)
        if row is None or not proof[row[0]]:
            assert cleanup_evidence_actions(intent=Intent.KEEP, **inputs) == (Action.CORRUPT,), (
                context
            )
            assert cleanup_evidence_actions(intent=Intent.REMOVE, **inputs) == (Action.CORRUPT,), (
                context
            )
            assert cleanup_evidence_protocol_corrupt(**inputs), context
            continue

        _, keep, remove = row
        assert cleanup_evidence_actions(intent=Intent.KEEP, **inputs) == keep, context
        assert cleanup_evidence_actions(intent=Intent.REMOVE, **inputs) == remove, context
        assert not cleanup_evidence_protocol_corrupt(**inputs), context
