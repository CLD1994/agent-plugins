"""Compare concrete violations without conflating line shifts or duplicates."""

from collections import Counter
from dataclasses import replace
from hashlib import sha256
from json import dumps
from pathlib import Path

from draft.checker import check_draft
from draft.errors import DraftError
from draft.models import CheckIssue, OperationPlan
from draft.operation_facts import OperationFacts

RELATION_REPAIR_RESULT = "relation_repair_result"


def _counts(issues: tuple[CheckIssue, ...]) -> Counter[str]:
    return Counter(
        dumps(
            [issue.code, issue.path.as_posix() if issue.path is not None else None, issue.details]
        )
        for issue in issues
    )


def _fingerprint(errors: tuple[CheckIssue, ...]) -> str:
    return sha256(dumps(sorted(_counts(errors).items())).encode()).hexdigest()


def validate_relation_repair(plan: OperationPlan, facts: OperationFacts) -> OperationPlan:
    """Run the same checker over proposed bytes before the transaction can write."""
    before = facts.repair_errors
    edits = {
        mutation.path: mutation.content.decode()
        for mutation in plan.mutations
        if mutation.content is not None
    }
    after = check_draft(plan.root, marker_state=facts.marker.state, page_edits=edits).errors
    old, new = _counts(before), _counts(after)
    if not edits or new - old or not old - new:
        first = before[0]
        raise DraftError(
            first.code, first.path or plan.root, details=first.details, line=first.line
        )
    return replace(
        plan,
        metadata={**plan.metadata, RELATION_REPAIR_RESULT: _fingerprint(after)},
        remaining_errors=after,
    )


def check_repair_result(root: Path, expected: str) -> None:
    """Recheck the planned outcome in both normal commit and recovery."""
    report = check_draft(root, include_operation_state=False)
    if _fingerprint(report.errors) != expected:
        raise DraftError("operation.validation_failed", root, details=("relation repair result",))
