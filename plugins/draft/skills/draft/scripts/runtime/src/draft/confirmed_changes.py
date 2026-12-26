"""已确认事务的进程内变更依据；通知只向插件提供定位信息。"""

from collections.abc import Generator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

from draft.errors import DraftError
from draft.graph import resolve_local_destination
from draft.markdown import extract_body_links
from draft.models import MutationKind, OperationKind, OperationPhase, OperationPlan, OperationResult
from draft.plan_effects import PlanAction


class ChangeKind(StrEnum):
    CREATED = "page.created"
    UPDATED = "page.updated"
    MOVED = "page.moved"
    TRASHED = "page.trashed"
    RESTORED = "page.restored"
    LINKS = "links.changed"


@dataclass(frozen=True)
class ConfirmedChange:
    operation_id: str
    kind: ChangeKind
    path: str


@dataclass(frozen=True)
class ConfirmedWrite:
    operation_id: str
    plan: OperationPlan
    originals: Mapping[Path, bytes]


@dataclass
class _Collection:
    pending: dict[str, ConfirmedWrite] = field(default_factory=lambda: dict[str, ConfirmedWrite]())
    confirmed: list[ConfirmedWrite] = field(default_factory=lambda: list[ConfirmedWrite]())


_sink: ContextVar[_Collection | None] = ContextVar("confirmed_changes", default=None)
_KINDS = frozenset(
    (
        OperationKind.CREATE,
        OperationKind.STATUS_SET,
        OperationKind.RELATION_ADD,
        OperationKind.RELATION_REMOVE,
        OperationKind.MOVE,
        OperationKind.PROMOTE,
        OperationKind.COLLAPSE,
        OperationKind.TRASH,
        OperationKind.RESTORE,
    )
)


@contextmanager
def collect_confirmed_changes() -> Generator[list[ConfirmedWrite], None, None]:
    collection = _Collection()
    token = _sink.set(collection)
    try:
        yield collection.confirmed
    finally:
        _sink.reset(token)


def _page(path: Path) -> bool:
    return path.suffix == ".md" and not any(part.startswith(".") for part in path.parts)


def stage_operation_changes(
    plan: OperationPlan, operation_id: str, originals: Mapping[int, bytes]
) -> None:
    """保存执行器已校验摘要的字节；此时尚不能发通知。"""
    sink = _sink.get()
    if sink is None or plan.kind not in _KINDS | {OperationKind.GENERATE_CONCLUSIONS}:
        return
    before = {
        plan.mutations[index].path: body
        for index, body in originals.items()
        if _page(plan.mutations[index].path)
    }
    sink.pending[operation_id] = ConfirmedWrite(operation_id, plan, before)


def record_confirmed_changes(plan: OperationPlan, result: OperationResult) -> None:
    """只由已完成领域确认并释放锁的入口调用；失败或回滚不接受候选。"""
    sink = _sink.get()
    if sink is None:
        return
    expected = (
        OperationPhase.TRASH_RETAINED
        if plan.kind is OperationKind.TRASH
        else OperationPhase.COMPLETED
    )
    if result.phase is expected:
        write = sink.pending.pop(result.operation_id, None)
        if write is not None:
            sink.confirmed.append(write)


def _links(path: Path, body: bytes | None) -> tuple[tuple[bool, str, str], ...]:
    if body is None:
        return ()
    links: list[tuple[bool, str, str]] = []
    for link in extract_body_links(body.decode("utf-8")):
        try:
            target, anchor = resolve_local_destination(path, link.destination, Path("."))
            destination = target.as_posix() + ("#" + anchor if anchor is not None else "")
        except DraftError:
            # 外部 URL 或非本地可解析目标仍以原声明比较，不读取目标。
            destination = link.destination
        links.append((link.is_image, link.label, destination))
    return tuple(links)


def changes_for_write(write: ConfirmedWrite) -> tuple[ConfirmedChange, ...]:
    """锁外从同一笔事务的已核验字节分类，既不查现状也不把现状作为确认。"""
    plan = write.plan
    if plan.kind not in _KINDS:
        # 内置派生生成仅提供维护机会，不递归制造页面通知。
        return ()
    mutations = {mutation.path: mutation for mutation in plan.mutations if _page(mutation.path)}
    moves = {
        effect.from_path: effect.to_path
        for effect in plan.effects
        if effect.action is PlanAction.MOVE
    }
    moves.update(dict(plan.additional_page_moves))
    changes: set[tuple[ChangeKind, Path]] = set()
    relocated: set[Path] = set()
    for source, target in moves.items():
        if source not in mutations or target not in mutations:
            continue
        assert source is not None and target is not None
        before, after = write.originals.get(source), mutations[target].content
        relocated.update((source, target))
        changes.update(((ChangeKind.MOVED, source), (ChangeKind.MOVED, target)))
        if before != after:
            changes.add((ChangeKind.UPDATED, target))
        if _links(source, before) != _links(target, after):
            changes.add((ChangeKind.LINKS, target))
    for path, mutation in mutations.items():
        if path in relocated or mutation.before_sha256 == mutation.after_sha256:
            continue
        before, after = write.originals.get(path), mutation.content
        if mutation.kind is MutationKind.DELETE:
            if plan.kind is OperationKind.TRASH:
                changes.add((ChangeKind.TRASHED, path))
        elif mutation.before_sha256 is None:
            changes.add(
                (
                    ChangeKind.RESTORED
                    if plan.kind is OperationKind.RESTORE
                    else ChangeKind.CREATED,
                    path,
                )
            )
        else:
            changes.add((ChangeKind.UPDATED, path))
        if _links(path, before) != _links(path, after):
            changes.add((ChangeKind.LINKS, path))
    return tuple(
        ConfirmedChange(write.operation_id, kind, path.as_posix()) for kind, path in sorted(changes)
    )
