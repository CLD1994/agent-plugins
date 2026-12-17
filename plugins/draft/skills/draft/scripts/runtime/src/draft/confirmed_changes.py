"""已提交写入的进程内通知；只携带定位信息。"""

from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

from draft.models import MutationKind, OperationKind, OperationPhase, OperationPlan, OperationResult


@dataclass(frozen=True)
class ConfirmedChange:
    operation_id: str
    kind: str
    path: str


_sink: ContextVar[list[ConfirmedChange] | None] = ContextVar("confirmed_changes", default=None)


@contextmanager
def collect_confirmed_changes() -> Generator[list[ConfirmedChange], None, None]:
    changes: list[ConfirmedChange] = []
    token = _sink.set(changes)
    try:
        yield changes
    finally:
        _sink.reset(token)


def record_confirmed_changes(plan: OperationPlan, result: OperationResult) -> None:
    sink = _sink.get()
    if sink is None or result.phase is not OperationPhase.COMPLETED:
        return
    if plan.kind not in (
        OperationKind.CREATE,
        OperationKind.STATUS_SET,
        OperationKind.RELATION_ADD,
        OperationKind.RELATION_REMOVE,
    ):
        return
    for mutation in plan.mutations:
        if (
            mutation.path.suffix == ".md"
            and mutation.kind is MutationKind.WRITE
            and mutation.before_sha256 != mutation.after_sha256
        ):
            sink.append(
                ConfirmedChange(
                    result.operation_id,
                    "page.created" if mutation.before_sha256 is None else "page.updated",
                    mutation.path.as_posix(),
                )
            )
