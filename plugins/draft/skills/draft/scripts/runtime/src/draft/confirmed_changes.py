"""已确认事务的进程内变更依据；通知只向插件提供定位信息。"""

import json
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

from draft.diagnostic_codes import CheckCode
from draft.errors import DraftError
from draft.graph import MarkerState, WikiPageProtocol, resolve_local_destination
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
    marker: MarkerState | None = None

    @property
    def origin_plugin(self) -> str | None:
        if self.plan.kind is OperationKind.PLUGIN_METADATA:
            return self.plan.metadata.get("plugin_id")
        return None


@dataclass(frozen=True)
class RecoveredNotices:
    changes: tuple[ConfirmedChange, ...]
    origin_plugin: str | None


@dataclass
class _Collection:
    persist_for_maintenance: bool = False
    marker: MarkerState | None = None
    pending: dict[str, ConfirmedWrite] = field(default_factory=lambda: dict[str, ConfirmedWrite]())
    confirmed: list[ConfirmedWrite] = field(default_factory=lambda: list[ConfirmedWrite]())


_sink: ContextVar[_Collection | None] = ContextVar("confirmed_changes", default=None)
MAINTENANCE_CHANGES_KEY = "maintenance_changes"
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
        OperationKind.PLUGIN_METADATA,
    )
)


@contextmanager
def collect_confirmed_changes(
    *, persist_for_maintenance: bool = False, marker: MarkerState | None = None
) -> Generator[list[ConfirmedWrite], None, None]:
    collection = _Collection(persist_for_maintenance=persist_for_maintenance, marker=marker)
    token = _sink.set(collection)
    try:
        yield collection.confirmed
    finally:
        _sink.reset(token)


def _page(path: Path) -> bool:
    return path.suffix == ".md" and not any(part.startswith(".") for part in path.parts)


def stage_operation_changes(
    plan: OperationPlan, operation_id: str, originals: Mapping[int, bytes]
) -> str | None:
    """保存执行器已校验摘要的字节；此时尚不能发通知。"""
    sink = _sink.get()
    if sink is None or plan.kind not in _KINDS | {OperationKind.GENERATE_CONCLUSIONS}:
        return None
    before = {
        plan.mutations[index].path: body
        for index, body in originals.items()
        if _page(plan.mutations[index].path)
    }
    write = ConfirmedWrite(operation_id, plan, before, sink.marker)
    sink.pending[operation_id] = write
    if not sink.persist_for_maintenance:
        return None
    # 只留匹配订阅所需的类型和路径。prepared 记录不是通知，须等核心确认后才可用。
    try:
        changes = changes_for_write(write)
    except (DraftError, UnicodeError):
        # 扩展通知解析失败不能改变核心保存结果；即时通知入口仍单独报告错误。
        return None
    if not changes:
        return None
    return json.dumps([(change.kind, change.path) for change in changes], ensure_ascii=False)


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


def _links(
    path: Path, body: bytes | None, marker: MarkerState | None
) -> tuple[tuple[bool, str, str], ...]:
    if body is None:
        return ()
    text = body.decode("utf-8")
    if marker is not None and marker.page_protocol is WikiPageProtocol.YAML:
        from draft.link_index import extract_index_links

        extracted = extract_index_links(path, text, marker)
    else:
        extracted = extract_body_links(text)
    links: list[tuple[bool, str, str]] = []
    for link in extracted:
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
    if plan.kind is OperationKind.PLUGIN_METADATA:
        # 字段写入不会改变正文链接。不能把页头里的链接形字符串当成链接变更。
        return tuple(
            ConfirmedChange(write.operation_id, ChangeKind.UPDATED, path.as_posix())
            for path, mutation in sorted(mutations.items())
            if mutation.before_sha256 != mutation.after_sha256
        )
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
        if _links(source, before, write.marker) != _links(target, after, write.marker):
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
        if _links(path, before, write.marker) != _links(path, after, write.marker):
            changes.add((ChangeKind.LINKS, path))
    return tuple(
        ConfirmedChange(write.operation_id, kind, path.as_posix()) for kind, path in sorted(changes)
    )


def recoverable_maintenance_changes(
    root: Path, noticed: frozenset[str]
) -> tuple[RecoveredNotices, ...]:
    """只读找出已确认却未交给宿主的写入；不重放通知或恢复文件。"""
    from typing import cast

    from draft.operations import read_unnoticed_journals

    outstanding: list[RecoveredNotices] = []
    for journal in read_unnoticed_journals(root, noticed):
        if journal.kind not in _KINDS:
            continue
        raw = journal.metadata.get(MAINTENANCE_CHANGES_KEY)
        terminal = journal.phase is OperationPhase.COMPLETED or (
            journal.kind is OperationKind.TRASH
            and journal.phase
            in (
                OperationPhase.TRASH_RETAINED,
                OperationPhase.TRASH_HANDOFF_PENDING,
                OperationPhase.TRASH_HANDOFF_SUCCEEDED,
                OperationPhase.TRASH_PURGE_COMMITTED,
            )
        )
        if raw is None or not terminal:
            continue
        paths = {m.path.as_posix() for m in journal.mutations if _page(m.path)}
        try:
            data: object = json.loads(raw)
            if not isinstance(data, list):
                raise ValueError("expected changes")
            entries_with_scopes: list[ConfirmedChange] = []
            for pair in cast(list[object], data):
                if (
                    not isinstance(pair, list)
                    or len(cast(list[object], pair)) != 2
                    or not isinstance(pair[0], str)
                    or not isinstance(pair[1], str)
                    or pair[1] not in paths
                ):
                    raise ValueError("invalid change")
                entries_with_scopes.append(
                    ConfirmedChange(journal.operation_id, ChangeKind(pair[0]), pair[1])
                )
        except (ValueError, RecursionError) as error:
            raise DraftError(
                CheckCode.OPERATION_JOURNAL_CORRUPT.value, journal.directory
            ) from error
        if entries_with_scopes:
            origin = (
                journal.metadata.get("plugin_id")
                if journal.kind is OperationKind.PLUGIN_METADATA
                else None
            )
            outstanding.append(RecoveredNotices(tuple(entries_with_scopes), origin))
    return tuple(outstanding)
