from __future__ import annotations

import dataclasses
import json
import uuid
from datetime import datetime
from enum import StrEnum
from pathlib import Path

from draft.checker import check_draft
from draft.diagnostic_codes import OPERATION_PLAN_INVALID, CheckCode
from draft.errors import DraftError
from draft.graph import (
    CONCLUSIONS_PAGE,
    INTERNAL_DIR,
    ROOT_PAGE,
    DraftGraph,
    ManagedPageRead,
    MarkerSnapshot,
    WikiPageProtocol,
    load_graph,
    load_graph_tolerant,
    read_managed_page,
    resolve_local_destination,
)
from draft.markdown import (
    append_parent_navigation,
    canonical_parent_navigation,
    insert_navigation_before_conclusions,
    navigation_removal_edits,
    rewrite_link_destinations,
)
from draft.models import (
    FileMutation,
    MarkdownLink,
    MutationKind,
    OperationKind,
    OperationPhase,
    OperationPlan,
    OperationResult,
    RootState,
    SourceSpan,
    TrashResult,
)
from draft.observations import ObservationManifest, plan_empty_directories
from draft.operations import (
    LOCK_RELATIVE,
    WIKI_PAGE_PROTOCOL,
    Journal,
    RestoreTrashAction,
    RestoreTrashRelation,
    TrashDeadlines,
    _validate_locked_recovery_material,  # pyright: ignore[reportPrivateUsage]
    acquire_lock,
    build_recovery_preflight,
    clean_recovery_copies,
    execute_plan,
    execute_preallocated_plan,
    normalize_utc,
    operation_journal_path,
    operation_protocol_metadata,
    preallocate_journal,
    read_journal,
    read_lock,
    read_locked_recovery_snapshot,
    read_restore_trash_relation,
    release_lock,
    resolve_journal_pending,
    restore_trash_action_for_relation,
    sha256_bytes,
    sha256_file,
    validate_operation_id,
    verify_locked_terminal_operation,
    verify_operation_page_format,
    with_link_index_state,
    with_metadata,
    with_observations,
    with_phase,
    without_metadata,
    write_journal,
)
from draft.operations import (
    is_restore_preclaim_bootstrap as is_restore_preclaim_bootstrap,
)
from draft.paths import relative_markdown_destination, resolve_draft_root
from draft.plan_effects import PlanAction, PlanEffect
from draft.trash_package import (
    OUTGOING_RELATIVE,
    PACKAGE_VERSION,
    VerifiedTrashPackage,
    clean_authoritative_package,
    cleanup_authorization,
    load_verified_package,
)

OPERATIONS_RELATIVE = Path(INTERNAL_DIR) / "operations"


def _read_managed_text(root: Path, relative: Path) -> str:
    """受管理 Markdown 的字节保真读取：保留 CRLF，不触发通用换行规范化。

    通用文本读取会把 CRLF 规范化为 LF；任何参与编辑或摘要证明的页面读取都必须
    基于实际字节，否则未修改内容会被整页改写（只允许改写协议指定跨度）。
    """
    return (root / relative).read_bytes().decode("utf-8")


def _page_for_remap(protocol: WikiPageProtocol, path: Path, text: str) -> ManagedPageRead:
    parsed = read_managed_page(protocol, path, text)
    if parsed.document is None:
        first = parsed.issues[0]
        raise DraftError(first.code, path, details=first.details, line=first.line)
    return parsed


def _retarget_yaml_header(
    protocol: WikiPageProtocol, text: str, page: Path, before: Path, after: Path
) -> str:
    if protocol is WikiPageProtocol.BLOCKQUOTE:
        return text
    from draft.frontmatter import (
        FrontmatterRelationValue,
        remap_frontmatter_plugin_references,
        rewrite_frontmatter,
    )

    header = _page_for_remap(protocol, page, text).metadata
    assert header is not None
    text = remap_frontmatter_plugin_references(text, header, {before: after})
    if header.parent != before and not any(
        relation.target == before for relation in header.relations
    ):
        return text
    metadata = dataclasses.replace(
        header, parent=after if header.parent == before else header.parent
    )
    relations = tuple(
        FrontmatterRelationValue(
            relation.code, after if relation.target == before else relation.target
        )
        for relation in header.relations
    )
    return rewrite_frontmatter(text, page, metadata, relations=relations)


def _rebase_links(
    text: str,
    old_path: Path,
    new_path: Path,
    root: Path,
    *,
    protocol: WikiPageProtocol = WikiPageProtocol.BLOCKQUOTE,
) -> str:
    """Recompute every local destination of a page moved from old_path to new_path."""
    parsed = _page_for_remap(protocol, new_path, text)
    page = parsed.document
    assert page is not None
    edits: dict[SourceSpan, str] = {}
    for link in page.links:
        try:
            target, anchor = resolve_local_destination(old_path, link.destination, root)
        except DraftError:
            continue
        destination = relative_markdown_destination(new_path, target, anchor)
        if destination != link.destination:
            edits.setdefault(link.destination_span, destination)
    rebased = rewrite_link_destinations(text, edits)
    if parsed.metadata is not None:
        from draft.frontmatter import remap_frontmatter_plugin_references

        return remap_frontmatter_plugin_references(
            rebased, parsed.metadata, {old_path: new_path}
        )
    return rebased


def _retarget_links(
    text: str,
    from_page: Path,
    source_path: Path,
    target_path: Path,
    root: Path,
    *,
    protocol: WikiPageProtocol = WikiPageProtocol.BLOCKQUOTE,
) -> str:
    """把 from_page 中解析到 source_path 的链接目标重定向到 target_path（其余不变）。"""
    page = _page_for_remap(protocol, from_page, text).document
    assert page is not None
    edits: dict[SourceSpan, str] = {}
    for link in page.links:
        try:
            resolved, anchor = resolve_local_destination(from_page, link.destination, root)
        except DraftError:
            continue
        if resolved != source_path:
            continue
        destination = relative_markdown_destination(from_page, target_path, anchor)
        if destination != link.destination:
            edits.setdefault(link.destination_span, destination)
    remapped = rewrite_link_destinations(text, edits)
    return _retarget_yaml_header(protocol, remapped, from_page, source_path, target_path)


def _is_hub(path: Path) -> bool:
    return path.name == "index.md" and path != ROOT_PAGE


def _blockers(graph: DraftGraph, page: Path) -> tuple[str, ...]:
    canonical = canonical_parent_navigation(graph, page)
    blocked: list[tuple[str, int]] = []
    for source, link in graph.inbound_links.get(page, ()):
        if source == CONCLUSIONS_PAGE:
            # 机器结论列表允许过时：其中的入站链接不阻碍回收。
            continue
        if (
            canonical is not None
            and source == graph.parents[page]
            and link.whole_span == canonical.whole_span
        ):
            continue
        blocked.append((str(source), link.whole_span.start))
    for label, edges in graph.relations.items():
        for source, target, _line in edges:
            if target == page:
                blocked.append((f"{source}({label.value})", 0))
    for source, header in graph.yaml_metadata.items():
        if source == page or header.plugin_fields is None:
            continue
        blocked.extend(
            (source.as_posix(), reference.span.start)
            for reference in header.plugin_fields.references
            if reference.target == page
        )
    return tuple(f"{source}@{offset}" for source, offset in sorted(set(blocked)))


def trash_plan(
    graph: DraftGraph,
    page: Path,
    *,
    root_state: RootState,
    observations: ObservationManifest,
) -> tuple[OperationPlan, Path]:
    if page in (ROOT_PAGE, CONCLUSIONS_PAGE):
        raise DraftError("trash.protected", page)
    if page not in graph.pages:
        raise DraftError("structure.unknown_page", page)
    if graph.children.get(page):
        raise DraftError("trash.has_children", page)
    blocked = _blockers(graph, page)
    if blocked:
        raise DraftError("trash.inbound_reference", page, details=blocked)

    parent = graph.parents[page]
    parent_page = graph.pages[parent]
    canonical = canonical_parent_navigation(graph, page)
    parent_edits: dict[SourceSpan, str] = {}
    if canonical is not None and graph.page_protocol is WikiPageProtocol.YAML:
        from draft.yaml_page_io import remove_yaml_navigation_entry

        parent_after = remove_yaml_navigation_entry(parent_page.text, canonical)
    else:
        if canonical is not None:
            parent_edits = navigation_removal_edits(parent_page.text, canonical)
        parent_after = rewrite_link_destinations(parent_page.text, parent_edits)

    operation_id = uuid.uuid4().hex
    package_relative = OUTGOING_RELATIVE / operation_id
    payload_relative = package_relative / "payload" / page
    mutations: list[FileMutation] = []

    collapsed_hub: Path | None = None
    parent_final = parent
    parent_final_text = parent_after
    extra_writes: dict[Path, str] = {}
    if (
        _is_hub(parent)
        and len(graph.children.get(parent, ())) == 1
        and graph.children[parent] == (page,)
    ):
        collapsed_hub = parent
        leaf = parent.parent.parent / f"{parent.parent.name}.md"
        parent_final = leaf
        if graph.page_protocol is WikiPageProtocol.YAML:
            from draft.yaml_page_io import remove_empty_yaml_subtopics

            parent_after = remove_empty_yaml_subtopics(parent, parent_after)
        parent_final_text = _rebase_links(
            parent_after, parent, leaf, graph.root, protocol=graph.page_protocol
        )

    # 权威包保存页面实际字节：CRLF 页面恢复后必须逐字节一致。
    page_bytes = graph.pages[page].text.encode("utf-8")
    package = {
        "version": PACKAGE_VERSION,
        "operation_id": operation_id,
        "page_path": page.as_posix(),
        "page_sha256": sha256_bytes(page_bytes),
        "parent_path": parent_final.as_posix(),
        "parent_sha256": sha256_bytes(parent_final_text.encode("utf-8")),
        "collapsed": collapsed_hub is not None,
        "hub_path": collapsed_hub.as_posix() if collapsed_hub is not None else None,
        "payload": payload_relative.relative_to(package_relative).as_posix(),
    }
    package_bytes = (json.dumps(package, ensure_ascii=False, indent=2) + "\n").encode("utf-8")

    mutations.append(
        FileMutation(
            package_relative / "package.json",
            MutationKind.WRITE,
            None,
            sha256_bytes(package_bytes),
            package_bytes,
        )
    )
    mutations.append(
        FileMutation(
            payload_relative,
            MutationKind.WRITE,
            None,
            sha256_bytes(page_bytes),
            page_bytes,
        )
    )

    if collapsed_hub is not None:
        leaf_bytes = parent_final_text.encode("utf-8")
        mutations.append(
            FileMutation(
                parent_final, MutationKind.WRITE, None, sha256_bytes(leaf_bytes), leaf_bytes
            )
        )
        mutations.append(
            FileMutation(
                collapsed_hub, MutationKind.DELETE, graph.page_digest(collapsed_hub), None, None
            )
        )
        for other_path, other_page in graph.pages.items():
            if other_path in (page, collapsed_hub):
                continue
            edits: dict[SourceSpan, str] = {}
            for link in other_page.links:
                try:
                    target, anchor = resolve_local_destination(
                        other_path, link.destination, graph.root
                    )
                except DraftError:
                    continue
                if target != collapsed_hub:
                    continue
                destination = relative_markdown_destination(other_path, parent_final, anchor)
                if destination != link.destination:
                    edits.setdefault(link.destination_span, destination)
            rendered = _retarget_yaml_header(
                graph.page_protocol,
                rewrite_link_destinations(other_page.text, edits),
                other_path,
                collapsed_hub,
                parent_final,
            )
            if rendered != other_page.text:
                extra_writes[other_path] = rendered
    else:
        extra_writes[parent] = parent_after

    for path, text in extra_writes.items():
        before = graph.pages[path].text.encode("utf-8")
        after = text.encode("utf-8")
        if before == after:
            continue
        mutations.append(
            FileMutation(
                path,
                MutationKind.WRITE,
                graph.page_digest(path),
                sha256_bytes(after),
                after,
            )
        )
    mutations.append(FileMutation(page, MutationKind.DELETE, sha256_bytes(page_bytes), None, None))

    writes = sorted(
        (mutation for mutation in mutations if mutation.kind is MutationKind.WRITE),
        key=lambda mutation: str(mutation.path),
    )
    deletes = sorted(
        (mutation for mutation in mutations if mutation.kind is MutationKind.DELETE),
        key=lambda mutation: str(mutation.path),
    )
    effects: list[PlanEffect] = []
    effects.append(PlanEffect(action=PlanAction.REMOVE, path=page))
    if collapsed_hub is not None:
        effects.append(PlanEffect(action=PlanAction.REMOVE, path=collapsed_hub))
    for path, _text in sorted(extra_writes.items()):
        effects.append(PlanEffect(action=PlanAction.MODIFY, path=path))
    plan = OperationPlan(
        kind=OperationKind.TRASH,
        root=graph.root,
        mutations=tuple([*writes, *deletes]),
        root_state=root_state,
        observations=observations,
        remove_empty_directories=plan_empty_directories(
            {collapsed_hub.parent} if collapsed_hub is not None else set(),
            {mutation.path for mutation in deletes},
            observations,
        ),
        metadata={"operation_id": operation_id, **operation_protocol_metadata(graph.page_protocol)},
        effects=tuple(effects),
        additional_page_moves=((collapsed_hub, parent_final),) if collapsed_hub else (),
    )
    return plan, package_relative


def require_retained_restore_window(journal: Journal, now: datetime) -> TrashDeadlines:
    """验证 T 仍为 trash_retained、期限完整且当前仍在恢复窗口内。"""
    if (
        journal.kind is not OperationKind.TRASH
        or journal.phase is not OperationPhase.TRASH_RETAINED
    ):
        raise DraftError("trash.restore_expired", journal.directory)
    deadlines = TrashDeadlines.parse(journal.metadata)
    if now >= deadlines.restore_expires_at:
        raise DraftError("trash.restore_expired", journal.directory)
    return deadlines


def abandon_unlinked_restore(
    root: Path, restore_id: str, *, release_owned_lock: bool = False
) -> None:
    """把调用方尚未关联的 R=allocating 耐久转为 rolled_back，清理分配材料。

    round-13 H1：只有严格 pre-claim bootstrap（尚未写 T claim、无任何规划产物）才能
    被异常清理放弃，与公开恢复共用同一 ``is_restore_preclaim_bootstrap``，避免两处
    形成不同规则。形状无法证明（无 backref、backref 非法、或任一维度偏离 bootstrap）
    时零写入保留现场（不写 R、不清理、不解锁），交由公开恢复或一致拒绝。
    """
    journal_path = operation_journal_path(root, restore_id)
    pending_path = journal_path.with_name("journal.json.pending")
    if not journal_path.is_file() and not pending_path.is_file():
        return
    current_snapshot, pending_snapshot = read_locked_recovery_snapshot(root, restore_id)
    _validate_locked_recovery_material(
        root,
        restore_id,
        current_snapshot,
        pending_snapshot,
    )
    resolve_journal_pending(journal_path)
    if not journal_path.is_file():
        return
    journal = read_journal(journal_path)
    back_reference = journal.metadata.get("restores_trash_operation")
    if not isinstance(back_reference, str):
        return
    try:
        trash_id = validate_operation_id(back_reference, code=OPERATION_PLAN_INVALID)
    except DraftError:
        return
    if not is_restore_preclaim_bootstrap(journal, trash_id):
        return
    write_journal(with_phase(journal, OperationPhase.ROLLED_BACK))
    clean_recovery_copies(journal)
    if release_owned_lock and read_lock(root) == restore_id:
        release_lock(root, restore_id)


def require_no_existing_restore_claim(root: Path, journal: Journal, restore_id: str) -> None:
    """锁内重读 T：已有他方恢复认领不是良性并发，保留 T 与 R1 原样。"""
    existing = journal.metadata.get("restore_operation_id")
    if existing is None:
        return
    if existing == restore_id:
        raise DraftError(CheckCode.OPERATION_INCONSISTENT_STATE.value, journal.directory)
    r1_id = validate_operation_id(existing)
    r1_path = operation_journal_path(root, r1_id)
    if not r1_path.is_file():
        raise DraftError(CheckCode.OPERATION_INCONSISTENT_STATE.value, journal.directory)
    r1 = read_journal(r1_path)
    if r1.kind is not OperationKind.RESTORE or (
        r1.metadata.get("restores_trash_operation") != journal.operation_id
    ):
        raise DraftError(CheckCode.OPERATION_INCONSISTENT_STATE.value, journal.directory)
    # T <-> R1 合法可恢复关联，但 R1 不是本次 R：交给显式恢复。
    raise DraftError(CheckCode.OPERATION_RECOVERY_REQUIRED.value, journal.directory)


def _proven_unapplied_restore(root: Path, journal: Journal) -> bool:
    """证明 R 未应用任何变更且所有受管理文件仍为 before 态。"""
    if any(mutation.applied for mutation in journal.mutations):
        return False
    for mutation in journal.mutations:
        if sha256_file(root / mutation.path) != mutation.before_sha256:
            return False
    return True


def restore_unapplied_fact(root: Path, journal: Journal) -> bool:
    """仅限 R=ALLOCATING/PREPARED 的未应用证明边界；无法证明返回 False，不泄漏 OSError。

    目标被目录化、读取失败（EACCES/EIO）等都属于"无法证明当前仍全部处于 before 态"，
    在该布尔事实边界安全折叠为 False，由纯决策表得到 INCONSISTENT（保留 R/T、锁与
    材料），不得把 IsADirectoryError/PermissionError 泄漏给调用方（round-12 M1）。
    符号链接目标保持更精确的 ``path.symlink_escape``（稳定领域错误）。不要在纯决策
    函数内读取文件：本 helper 是 I/O 事实采集与纯表之间的唯一转换点。
    """
    try:
        return _proven_unapplied_restore(root, journal)
    except OSError:
        return False


class RestoreLinkState(StrEnum):
    """R/T 关联状态（第十二轮 H1：区分 T 未认领与身份冲突）。

    ABANDON 先耐久删除 T 的 ``restore_operation_id`` 再清理 R 材料，因此程序自己写出的
    ``TRASH_UNCLAIMED`` 是合法耐久中间状态，不得与 CONFLICT（T 指向其他 R/身份不可证明）
    折叠为同一个布尔 false。
    """

    MATCHED = "matched"
    TRASH_UNCLAIMED = "trash_unclaimed"
    CONFLICT = "conflict"


class RestoreRecoveryAction(StrEnum):
    """R/T 双日志恢复决策结果（第十轮 H2，第十一轮 H1/M1 闭合，第十二轮 H1，
    第十三轮 H1 前认领 bootstrap 扩展）。"""

    VERIFY_AND_COMMIT_CLEANUP = "verify_and_commit_cleanup"
    RESUME_COMMITTED_CLEANUP = "resume_committed_cleanup"
    RESUME_FORWARD = "resume_forward"
    RESUME_ROLLBACK = "resume_rollback"
    ABANDON_UNAPPLIED = "abandon_unapplied"
    FINISH_ABANDON_CLEANUP = "finish_abandon_cleanup"
    ABANDON_UNCLAIMED_BOOTSTRAP = "abandon_unclaimed_bootstrap"
    INCONSISTENT = "inconsistent"


def restore_recovery_decision(
    *,
    restore_phase: OperationPhase,
    trash_phase: OperationPhase,
    link_state: RestoreLinkState,
    preclaim_bootstrap: bool,
    proven_unapplied: bool,
) -> RestoreRecoveryAction:
    """restore 双日志恢复决策（纯函数，唯一权威 R/T 决策来源）。

    完整分区见计划"行为契约一"：关联为 CONFLICT 一律 INCONSISTENT；TRASH_UNCLAIMED
    只在两个分区返回非 INCONSISTENT：``rolled_back × trash_retained`` 返回
    FINISH_ABANDON_CLEANUP（ABANDON 后半段幂等清理）；``allocating × trash_retained``
    仅在 ``preclaim_bootstrap`` 为 true（严格前认领初始日志）时返回
    ABANDON_UNCLAIMED_BOOTSTRAP，否则 INCONSISTENT——同值 unclaimed 在认领前与放弃后
    是两个不同恢复阶段，必须结合 R 形状区分（round-13 H1）。只有显式列出的合法
    (R, T, link_state) 分区才返回对应动作。中段相位（applying/validating/rolling_back）
    不再是 INCONSISTENT，而是交给公开 recovery 入口复用通用 mutation 恢复；RESUME_*
    动作只能由显式恢复路径执行，正常业务调用不得因 phase 可恢复而吞掉原错误。未列组合
    （如 R=rolled_back,T=rolled_back）一律 INCONSISTENT，不在后续 journal 写入时才暴露
    （第十一轮 M1）。
    """
    if link_state is RestoreLinkState.CONFLICT:
        return RestoreRecoveryAction.INCONSISTENT
    pair = (restore_phase, trash_phase)
    if link_state is RestoreLinkState.TRASH_UNCLAIMED:
        if pair == (OperationPhase.ALLOCATING, OperationPhase.TRASH_RETAINED):
            return (
                RestoreRecoveryAction.ABANDON_UNCLAIMED_BOOTSTRAP
                if preclaim_bootstrap
                else RestoreRecoveryAction.INCONSISTENT
            )
        if pair == (OperationPhase.ROLLED_BACK, OperationPhase.TRASH_RETAINED):
            return RestoreRecoveryAction.FINISH_ABANDON_CLEANUP
        return RestoreRecoveryAction.INCONSISTENT
    if pair in (
        (OperationPhase.APPLYING, OperationPhase.TRASH_RETAINED),
        (OperationPhase.VALIDATING, OperationPhase.TRASH_RETAINED),
        # 三个链接索引 phase 都是严格前向阶段（spec §5）：复用通用锁内恢复
        # （recover_locked_operation retain_terminal_lock=True）先收敛索引结果，
        # 再重读 R/T 按提交前/后分支继续协调。
        (OperationPhase.LINK_INDEX_UPDATING, OperationPhase.TRASH_RETAINED),
        (OperationPhase.LINK_INDEX_PUBLISHED, OperationPhase.TRASH_RETAINED),
        (OperationPhase.LINK_INDEX_REBUILD_REQUIRED, OperationPhase.TRASH_RETAINED),
    ):
        return RestoreRecoveryAction.RESUME_FORWARD
    if pair == (OperationPhase.ROLLING_BACK, OperationPhase.TRASH_RETAINED):
        return RestoreRecoveryAction.RESUME_ROLLBACK
    if pair == (OperationPhase.COMPLETED, OperationPhase.TRASH_RETAINED):
        return RestoreRecoveryAction.VERIFY_AND_COMMIT_CLEANUP
    if pair == (OperationPhase.COMPLETED, OperationPhase.ROLLED_BACK):
        return RestoreRecoveryAction.RESUME_COMMITTED_CLEANUP
    if pair == (OperationPhase.ROLLED_BACK, OperationPhase.TRASH_RETAINED):
        return RestoreRecoveryAction.ABANDON_UNAPPLIED
    if (
        restore_phase in (OperationPhase.ALLOCATING, OperationPhase.PREPARED)
        and trash_phase is OperationPhase.TRASH_RETAINED
        and proven_unapplied
    ):
        return RestoreRecoveryAction.ABANDON_UNAPPLIED
    return RestoreRecoveryAction.INCONSISTENT


@dataclasses.dataclass(frozen=True)
class RestoreRecoveryFacts:
    """恢复专用 R/T 全图事实及其唯一 owner/action。

    ``relation``、``owner_id``、``participant_ids`` 和 ``ownership_action`` 都由
    ``read_restore_trash_relation`` 的完整 effective graph 派生。旧的
    ``RestoreLinkState`` 仅是 phase decision 的输入，不是恢复所有权来源。
    """

    restore: Journal
    trash: Journal
    relation: RestoreTrashRelation
    owner_id: str
    participant_ids: tuple[str, str]
    ownership_action: RestoreTrashAction


def load_restore_recovery_facts(root: Path, restore_id: str) -> RestoreRecoveryFacts:
    """匹配 R lock 下重读完整 effective graph 并返回唯一 restore capability。"""
    if read_lock(root) != restore_id:
        raise DraftError(CheckCode.OPERATION_INCONSISTENT_STATE.value, root / LOCK_RELATIVE)
    facts = read_restore_trash_relation(root, restore_id)
    restore_journal = facts.restore
    trash_journal = facts.trash
    if (
        restore_journal is None
        or restore_journal.kind is not OperationKind.RESTORE
        or trash_journal is None
        or trash_journal.kind is not OperationKind.TRASH
    ):
        raise DraftError(CheckCode.OPERATION_INCONSISTENT_STATE.value, root / OPERATIONS_RELATIVE)
    if (
        facts.owner_id != restore_id
        or facts.participant_ids != (restore_id, trash_journal.operation_id)
        or facts.action is None
        or facts.relation
        not in {
            RestoreTrashRelation.MATCHED,
            RestoreTrashRelation.PRECLAIM,
            RestoreTrashRelation.POST_UNCLAIM_CLEANUP,
        }
    ):
        raise DraftError(CheckCode.OPERATION_INCONSISTENT_STATE.value, restore_journal.directory)
    owner_id = facts.owner_id
    ownership_action = facts.action
    if owner_id is None or ownership_action is None:
        raise DraftError(CheckCode.OPERATION_INCONSISTENT_STATE.value, restore_journal.directory)
    return RestoreRecoveryFacts(
        restore=restore_journal,
        trash=trash_journal,
        relation=facts.relation,
        owner_id=owner_id,
        participant_ids=(restore_id, trash_journal.operation_id),
        ownership_action=ownership_action,
    )


def _preflight_restore_recovery(
    root: Path,
    restore_id: str,
    trash_id: str,
    *,
    validate_retained_package: bool = False,
) -> RestoreRecoveryFacts:
    """在 matching R lock 内重读全图并验证整个 R/T participant closure。"""
    facts = load_restore_recovery_facts(root, restore_id)
    if facts.trash.operation_id != trash_id:
        raise DraftError(CheckCode.OPERATION_INCONSISTENT_STATE.value, facts.restore.directory)
    # The relation reader supplies the owner/closure/action; the shared preflight then proves
    # every participant's current/pending materials from that same matching-lock boundary.
    build_recovery_preflight(
        root,
        restore_id,
        effect="relation_update",
        validate_retained_package=validate_retained_package,
    )
    return facts


def restore_recovery_decision_from_facts(
    root: Path,
    facts: RestoreRecoveryFacts,
) -> RestoreRecoveryAction:
    """消费全图 capability action，在该 action 的 phase 子集内选择细化动作。"""
    expected_action = restore_trash_action_for_relation(facts.relation)
    if expected_action is not facts.ownership_action:
        raise DraftError(CheckCode.OPERATION_INCONSISTENT_STATE.value, facts.restore.directory)

    if facts.ownership_action is RestoreTrashAction.RECOVER_PRECLAIM:
        link_state = RestoreLinkState.TRASH_UNCLAIMED
        allowed_actions = frozenset({RestoreRecoveryAction.ABANDON_UNCLAIMED_BOOTSTRAP})
    elif facts.ownership_action is RestoreTrashAction.RECOVER_MATCHED:
        link_state = RestoreLinkState.MATCHED
        allowed_actions = frozenset(
            {
                RestoreRecoveryAction.VERIFY_AND_COMMIT_CLEANUP,
                RestoreRecoveryAction.RESUME_COMMITTED_CLEANUP,
                RestoreRecoveryAction.RESUME_FORWARD,
                RestoreRecoveryAction.RESUME_ROLLBACK,
                RestoreRecoveryAction.ABANDON_UNAPPLIED,
            }
        )
    elif facts.ownership_action is RestoreTrashAction.CLEANUP_POST_UNCLAIM:
        link_state = RestoreLinkState.TRASH_UNCLAIMED
        allowed_actions = frozenset({RestoreRecoveryAction.FINISH_ABANDON_CLEANUP})
    else:
        raise DraftError(CheckCode.OPERATION_INCONSISTENT_STATE.value, facts.restore.directory)

    needs_proof = facts.restore.phase in (OperationPhase.ALLOCATING, OperationPhase.PREPARED)
    decision = restore_recovery_decision(
        restore_phase=facts.restore.phase,
        trash_phase=facts.trash.phase,
        link_state=link_state,
        preclaim_bootstrap=is_restore_preclaim_bootstrap(facts.restore, facts.trash.operation_id),
        proven_unapplied=restore_unapplied_fact(root, facts.restore) if needs_proof else False,
    )
    if decision not in allowed_actions:
        raise DraftError(CheckCode.OPERATION_INCONSISTENT_STATE.value, facts.restore.directory)
    return decision


def build_restore_plan(
    root: Path, restore_id: str, package: VerifiedTrashPackage, *, marker: MarkerSnapshot
) -> OperationPlan:
    """构造恢复计划：页面回写、父/枢纽导航恢复；冲突在此以 operation.* 抛出。

    规划阶段边界把受管页面读取失败（删除、目录化、非 UTF-8）统一转换为
    ``operation.external_change``：规划前的外部变化可安全回滚，进入统一 resolver
    证明 R 未应用后映射为 ``trash.restore_conflict``、解关联并释放锁。不把原始
    FileNotFoundError/IsADirectoryError/UnicodeDecodeError 泄漏给调用方。
    marker 为调用方在 preallocate 前一次读取的 snapshot（round-15 H1），本函数
    不再重新读取 marker。
    """
    try:
        return _build_restore_plan_impl(root, restore_id, package, marker)
    except DraftError:
        raise
    except (OSError, UnicodeDecodeError) as exc:
        raise DraftError("operation.external_change", package.page_path) from exc


def _add_restored_navigation(
    protocol: WikiPageProtocol, text: str, parent: Path, title: str, destination: str
) -> str:
    if protocol is WikiPageProtocol.YAML:
        from draft.yaml_page_io import add_yaml_parent_navigation

        return add_yaml_parent_navigation(parent, text, title, destination)
    if parent == ROOT_PAGE:
        inserted = insert_navigation_before_conclusions(
            text, title, destination, conclusions_target=CONCLUSIONS_PAGE
        )
        if inserted != text:
            return inserted
    return append_parent_navigation(text, title, destination)


def _build_restore_plan_impl(
    root: Path, restore_id: str, package: VerifiedTrashPackage, marker: MarkerSnapshot
) -> OperationPlan:
    """构造恢复计划：页面回写、父/枢纽导航恢复；冲突在此以 operation.* 抛出。

    registered 根在规划前通过完整健康门禁；candidate 根按操作级契约恢复，不要求
    全根健康，但折叠恢复需要重写全部指向叶页的入站链接，不可解析页面仍须阻止。
    """
    from draft.models import RootState
    from draft.query import load_tolerant_view

    resolved = resolve_draft_root(root)
    root_state = marker.state.root_state
    page_path = package.page_path
    parent_path = package.parent_path
    hub_path = package.hub_path
    collapsed = package.collapsed
    page_hash = package.page_sha256
    parent_hash = package.parent_sha256
    page_bytes = package.page_bytes

    if (resolved / page_path).exists():
        raise DraftError("operation.validation_failed", page_path, details=("restore_conflict",))
    if sha256_file(resolved / parent_path) != parent_hash:
        raise DraftError("operation.validation_failed", parent_path, details=("restore_conflict",))
    if root_state is RootState.REGISTERED:
        report = check_draft(resolved, include_operation_state=False, marker_state=marker.state)
        if report.errors:
            codes = tuple(issue.code for issue in report.errors)
            raise DraftError("operation.validation_failed", resolved, details=codes)
        graph = load_graph(resolved, marker_state=marker.state)
    else:
        view = load_tolerant_view(resolved, marker_state=marker.state)
        graph = view.graph
        if view.blocking_paths and collapsed:
            # 折叠恢复需重写所有指向叶页的入站链接：不可解析页面可能隐藏链接。
            details = tuple(path.as_posix() for path in view.blocking_paths)
            raise DraftError("operation.validation_failed", resolved, details=details)
    protocol = graph.page_protocol
    restored_page = _page_for_remap(protocol, page_path, page_bytes.decode("utf-8")).document
    assert restored_page is not None
    page_title = restored_page.title

    mutations: list[FileMutation] = []
    mutations.append(FileMutation(page_path, MutationKind.WRITE, None, page_hash, page_bytes))
    if collapsed:
        if hub_path is None:
            raise DraftError(CheckCode.TRASH_PACKAGE_CORRUPT.value, package.directory)
        leaf_text = _read_managed_text(root, parent_path)
        hub_text = _rebase_links(leaf_text, parent_path, hub_path, root, protocol=protocol)
        navigation = relative_markdown_destination(hub_path, page_path, None)
        hub_text = _add_restored_navigation(protocol, hub_text, hub_path, page_title, navigation)
        hub_bytes = hub_text.encode("utf-8")
        mutations.append(
            FileMutation(hub_path, MutationKind.WRITE, None, sha256_bytes(hub_bytes), hub_bytes)
        )
        mutations.append(FileMutation(parent_path, MutationKind.DELETE, parent_hash, None, None))
        for other_path, other_page in graph.pages.items():
            if other_path == parent_path:
                continue
            edits: dict[SourceSpan, str] = {}
            for link in other_page.links:
                try:
                    target, anchor = resolve_local_destination(
                        other_path, link.destination, graph.root
                    )
                except DraftError:
                    continue
                if target != parent_path:
                    continue
                destination = relative_markdown_destination(other_path, hub_path, anchor)
                if destination != link.destination:
                    edits.setdefault(link.destination_span, destination)
            rendered = _retarget_yaml_header(
                protocol,
                rewrite_link_destinations(other_page.text, edits),
                other_path,
                parent_path,
                hub_path,
            )
            if rendered != other_page.text:
                after = rendered.encode("utf-8")
                mutations.append(
                    FileMutation(
                        other_path,
                        MutationKind.WRITE,
                        graph.page_digest(other_path),
                        sha256_bytes(after),
                        after,
                    )
                )
    else:
        parent_text = _read_managed_text(root, parent_path)
        navigation = relative_markdown_destination(parent_path, page_path, None)
        restored_text = _add_restored_navigation(
            protocol, parent_text, parent_path, page_title, navigation
        )
        restored_bytes = restored_text.encode("utf-8")
        mutations.append(
            FileMutation(
                parent_path,
                MutationKind.WRITE,
                parent_hash,
                sha256_bytes(restored_bytes),
                restored_bytes,
            )
        )

    writes = sorted(
        (mutation for mutation in mutations if mutation.kind is MutationKind.WRITE),
        key=lambda mutation: str(mutation.path),
    )
    deletes = sorted(
        (mutation for mutation in mutations if mutation.kind is MutationKind.DELETE),
        key=lambda mutation: str(mutation.path),
    )
    observations = _restore_observations(package, graph, marker)
    return OperationPlan(
        kind=OperationKind.RESTORE,
        root=resolved,
        mutations=tuple([*writes, *deletes]),
        root_state=root_state,
        observations=observations,
        metadata={"operation_id": restore_id, **operation_protocol_metadata(protocol)},
        additional_page_moves=(
            ((parent_path, hub_path),) if hub_path is not None and collapsed else ()
        ),
    )


def _restore_observations(
    package: VerifiedTrashPackage, graph: DraftGraph, marker: MarkerSnapshot
) -> ObservationManifest:
    """恢复读集观察：页面/目录/状态与权威删除包文件。

    恢复计划读取父/枢纽导航、受影响页面与权威包；并发修改其中任一都会改变读集，
    执行前复核必须拒绝（唯一权威包不变量）。权威包观察直接复用 load_verified_package
    的已验证快照，不重新扫描磁盘：验证后新增的未知条目不能进入基线、不能随整包
    递归删除（回归：验证—观察窗口的并发新增被复核发现并保留现场）。marker 观察
    由调用方持有的 snapshot 生成，不访问 marker 文件系统路径（round-15 H1）。
    """
    from draft.observations import (
        ObservationManifest,
        graph_observations,
    )

    entries = list(graph_observations(graph, marker=marker).entries)
    entries.extend(package.observations.entries)
    return ObservationManifest(entries=tuple(entries))


def verify_restore_after_state(
    root: Path,
    trash_journal: Journal,
    restore_journal: Journal,
    package: VerifiedTrashPackage,
) -> None:
    """逐项精确证明 R=completed 的变更与 T 结构变更对应、活文件匹配 after。

    提交后证明边界把受管页面读取失败（删除、目录化、非 UTF-8）统一转换为
    ``operation.inconsistent_state``：证明证据不足必须保留 completed R、关联与锁，
    不得把提交后证据不足误映射为普通恢复冲突。
    """
    try:
        _verify_restore_after_state_impl(root, trash_journal, restore_journal, package)
    except DraftError:
        raise
    except (OSError, UnicodeDecodeError) as exc:
        raise DraftError(
            CheckCode.OPERATION_INCONSISTENT_STATE.value, restore_journal.directory
        ) from exc


def _verify_restore_after_state_impl(
    root: Path,
    trash_journal: Journal,
    restore_journal: Journal,
    package: VerifiedTrashPackage,
) -> None:
    """逐项精确证明 R=completed 的变更与 T 结构变更对应、活文件匹配 after。

    R 必须与 T 的结构变更（受管理页面，排除内部 package/payload）逐项反向对应：
    - 无重复、无缺失、无额外路径；每项 kind 正确；
    - T 删除（页面/枢纽）-> R 以 WRITE 重建，before=None、after 锚定 T.before；
    - T 新建（collapsed 叶页，before=None）-> R 以 DELETE 移除，before 锚定 T.after、after=None；
    - T 改写（父页/回链重定向，before!=None）-> R 以 WRITE 还原，before 锚定 T.after，
      after 由活文件与结构校验约束（编辑类内容字节不可逆，故不锚定其 after 摘要）。
    最后逐项核对活文件与 after 摘要一致、删除文件不存在。
    """
    if restore_journal.metadata.get(WIKI_PAGE_PROTOCOL) != trash_journal.metadata.get(
        WIKI_PAGE_PROTOCOL
    ):
        raise DraftError(CheckCode.OPERATION_INCONSISTENT_STATE.value, restore_journal.directory)
    if restore_journal.metadata.get("restores_trash_operation") != package.operation_id:
        raise DraftError(CheckCode.OPERATION_INCONSISTENT_STATE.value, restore_journal.directory)
    if trash_journal.metadata.get("restore_operation_id") != restore_journal.operation_id:
        raise DraftError(CheckCode.OPERATION_INCONSISTENT_STATE.value, restore_journal.directory)

    internal = Path(INTERNAL_DIR)
    t_structural = [
        mutation
        for mutation in trash_journal.mutations
        if not mutation.path.is_relative_to(internal)
    ]
    actual = restore_journal.mutations
    actual_paths = [mutation.path for mutation in actual]
    if len(actual_paths) != len(set(actual_paths)) or len(actual) != len(t_structural):
        raise DraftError(CheckCode.OPERATION_INCONSISTENT_STATE.value, restore_journal.directory)
    actual_by_path = {mutation.path: mutation for mutation in actual}

    for t_mutation in t_structural:
        r_mutation = actual_by_path.get(t_mutation.path)
        if r_mutation is None:
            raise DraftError(
                CheckCode.OPERATION_INCONSISTENT_STATE.value, restore_journal.directory
            )
        if t_mutation.kind is MutationKind.DELETE:
            # T 删除 -> R 重建：WRITE，before=None。
            if r_mutation.kind is not MutationKind.WRITE or r_mutation.before_sha256 is not None:
                raise DraftError(
                    CheckCode.OPERATION_INCONSISTENT_STATE.value, restore_journal.directory
                )
            if (
                t_mutation.path == package.page_path
                and r_mutation.after_sha256 != t_mutation.before_sha256
            ):
                # 页面：after 锚定 T.before（=page_sha256，由包内字节给出）。
                raise DraftError(
                    CheckCode.OPERATION_INCONSISTENT_STATE.value, restore_journal.directory
                )
            # 枢纽（collapsed）：after 由独立证明覆盖（子导航追加位置不同，不锚定 T.before）。
        elif t_mutation.before_sha256 is None:
            # T 新建 -> R 移除：DELETE，before 锚定 T.after，after=None。
            if (
                r_mutation.kind is not MutationKind.DELETE
                or r_mutation.before_sha256 != t_mutation.after_sha256
                or r_mutation.after_sha256 is not None
            ):
                raise DraftError(
                    CheckCode.OPERATION_INCONSISTENT_STATE.value, restore_journal.directory
                )
        else:
            # T 改写 -> R 还原：WRITE，before 锚定 T.after。
            if (
                r_mutation.kind is not MutationKind.WRITE
                or r_mutation.before_sha256 != t_mutation.after_sha256
            ):
                raise DraftError(
                    CheckCode.OPERATION_INCONSISTENT_STATE.value, restore_journal.directory
                )

    for mutation in actual:
        if mutation.kind is MutationKind.WRITE and (
            mutation.after_sha256 is None
            or sha256_file(root / mutation.path) != mutation.after_sha256
        ):
            raise DraftError(
                CheckCode.OPERATION_INCONSISTENT_STATE.value, restore_journal.directory
            )
        if mutation.kind is MutationKind.DELETE and (root / mutation.path).exists():
            raise DraftError(
                CheckCode.OPERATION_INCONSISTENT_STATE.value, restore_journal.directory
            )

    # 独立证明父/枢纽还原结果：不依赖 R 自报 after 摘要，用包内 parent_sha256 复核。
    _prove_parent_restore(root, package, trash_journal)


def _without_navigation(text: str, canonical: MarkdownLink) -> str:
    """只移除规范导航项（整行独占则去整行，否则只去链接标记），其余字节一律保留。"""
    return rewrite_link_destinations(text, navigation_removal_edits(text, canonical))


def _drop_blank_own_subtopic_section(text: str, canonical: MarkdownLink) -> str | None:
    """导航所在 ``## 子主题`` 小节在移除导航后全为空白时，返回连小节一并移除的文本。

    不做全页清洗：最多处理包含本次规范导航的那一个小节。判定前先对导航行应用移除
    编辑再检查剩余字节——导航与其他内容同行时剩余部分仍算小节内容，小节不得判空。
    小节不存在或移除导航后仍有内容时返回 None（不适用）。
    """
    import re as re_module

    subtopic_heading = re_module.compile(r"^## 子主题\s*$")
    lines = text.split("\n")
    nav_index = canonical.line - 1
    # 找规范导航所在的 ## 子主题 小节标题（导航行之前最近的子主题标题）。
    section_start: int | None = None
    for index in range(nav_index - 1, -1, -1):
        if index < 0 or index >= len(lines):
            break
        line = lines[index]
        if line.startswith("#"):
            if subtopic_heading.match(line):
                section_start = index
            break
    if section_start is None:
        return None
    section_end = len(lines)
    for index in range(section_start + 1, len(lines)):
        if lines[index].startswith("#"):
            section_end = index
            break
    # 该小节除规范导航外是否还有其他内容。导航行本身也要先应用移除编辑、再检查
    # 剩余字节：导航与其他内容同行时，剩余部分仍算小节内容，不得把小节判空。
    line_start = text.rfind("\n", 0, canonical.whole_span.start) + 1
    line_end = text.find("\n", canonical.whole_span.end)
    if line_end == -1:
        line_end = len(text)
    nav_line = text[line_start:line_end]
    edits = navigation_removal_edits(text, canonical)
    ((nav_span, nav_replacement),) = edits.items()
    rel_start = nav_span.start - line_start
    rel_end = nav_span.end - line_start
    remaining_nav_line = nav_line[:rel_start] + nav_replacement + nav_line[rel_end:]
    other_content = any(
        (remaining_nav_line if index == nav_index else lines[index]).strip()
        for index in range(section_start + 1, section_end)
    )
    if other_content:
        return None
    # 小节只有规范导航：连同小节标题一并移除（最多一个）。
    without_section = lines[:section_start] + lines[section_end:]
    return "\n".join(without_section)


def _parent_restore_candidates(
    path: Path, text: str, canonical: MarkdownLink, protocol: WikiPageProtocol
) -> tuple[str, ...]:
    """逆变换的确定性候选：append 复用已有小节（只去导航）或新建小节（连小节去掉）。

    append_parent_navigation 有 ``## 子主题`` 小节就复用、没有才新建，两种原貌都合法，
    因此逆变换必须按这两个（且仅这两个）确定性构造分别复核 T 耐久的 parent_sha256。
    """
    if protocol is WikiPageProtocol.YAML:
        from draft.yaml_page_io import yaml_navigation_restore_candidates

        return yaml_navigation_restore_candidates(path, text, canonical)
    without_nav = _without_navigation(text, canonical)
    stripped = _drop_blank_own_subtopic_section(text, canonical)
    if stripped is None:
        return (without_nav,)
    return (without_nav, stripped)


def _prove_parent_restore(
    root: Path, package: VerifiedTrashPackage, trash_journal: Journal
) -> None:
    """独立证明父/枢纽还原结果恰好是回收后内容 + 页面导航，不含任意额外内容。

    不依赖 R 自报的 after 摘要：从 live 父/枢纽按两个确定性候选逆变换（只去导航，
    或连 append 新建的空 ``## 子主题`` 小节一并去掉——append 有已存在小节时复用、
    没有才新建，两种原貌都合法）后重新摘要，必须等于 T 耐久记录的 parent_sha256
    （回收后的父/叶内容）。编辑字节不可逆，所以改为"移除导航后应回到回收后状态"
    这一可证等价式。折叠时被重定向的其他页面则逐页应用 T 的 hub->leaf 逆重定向复核。
    用容错加载：证明只依赖恢复相关页面，注册门禁已在规划时完成。
    """
    state = verify_operation_page_format(root, trash_journal.metadata)
    graph = load_graph_tolerant(root, marker_state=state).graph
    protocol = graph.page_protocol
    canonical = canonical_parent_navigation(graph, package.page_path)
    if canonical is None:
        raise DraftError(CheckCode.OPERATION_INCONSISTENT_STATE.value, package.parent_path)
    if package.collapsed:
        hub_path = package.hub_path
        if hub_path is None:
            raise DraftError(CheckCode.TRASH_PACKAGE_CORRUPT.value, package.directory)
        hub_text = _read_managed_text(root, hub_path)
        # 枢纽去掉页面导航（两种候选）后逆 rebase 回叶页，应回到回收后的叶内容。
        if not any(
            sha256_bytes(
                _rebase_links(
                    candidate, hub_path, package.parent_path, root, protocol=protocol
                ).encode("utf-8")
            )
            == package.parent_sha256
            for candidate in _parent_restore_candidates(hub_path, hub_text, canonical, protocol)
        ):
            raise DraftError(CheckCode.OPERATION_INCONSISTENT_STATE.value, hub_path)
        # 折叠时被重定向的其他页面：对每页应用 T 的 hub->leaf 逆重定向到 live 页，
        # 应回到 T 的 after（leaf 目标版本），不依赖 R 自报 after。
        internal = Path(INTERNAL_DIR)
        for t_mutation in trash_journal.mutations:
            if t_mutation.path.is_relative_to(internal):
                continue
            if t_mutation.path in (package.page_path, package.parent_path, hub_path):
                continue
            if t_mutation.kind is MutationKind.WRITE and t_mutation.before_sha256 is not None:
                live_text = _read_managed_text(root, t_mutation.path)
                rebased_back = _retarget_links(
                    live_text,
                    t_mutation.path,
                    hub_path,
                    package.parent_path,
                    root,
                    protocol=protocol,
                )
                if sha256_bytes(rebased_back.encode("utf-8")) != t_mutation.after_sha256:
                    raise DraftError(CheckCode.OPERATION_INCONSISTENT_STATE.value, t_mutation.path)
    else:
        parent_text = _read_managed_text(root, package.parent_path)
        if not any(
            sha256_bytes(candidate.encode("utf-8")) == package.parent_sha256
            for candidate in _parent_restore_candidates(
                package.parent_path, parent_text, canonical, protocol
            )
        ):
            raise DraftError(CheckCode.OPERATION_INCONSISTENT_STATE.value, package.parent_path)


def trash_page(root: Path, page: Path, *, now: datetime | None = None) -> TrashResult:
    """回收页面：创建权威删除包并落地为 7 天保留态，不立即移交系统回收站。"""
    from draft.operation_facts import load_operation_facts

    resolved = resolve_draft_root(root)
    normalized_now = normalize_utc(now)
    deadlines = TrashDeadlines.from_created_at(normalized_now)
    if read_lock(resolved) is not None:
        raise DraftError(CheckCode.OPERATION_RECOVERY_REQUIRED.value, resolved)
    facts = load_operation_facts(resolved)
    if facts.blocking_paths:
        details = tuple(path.as_posix() for path in facts.blocking_paths)
        raise DraftError("structure.dirty", resolved, details=details)
    plan, _package_relative = trash_plan(
        facts.graph, page, root_state=facts.root_state, observations=facts.observations
    )
    plan = dataclasses.replace(plan, metadata={**plan.metadata, **deadlines.to_metadata()})
    result = execute_plan(plan)
    journal = read_journal(operation_journal_path(resolved, plan.metadata["operation_id"]))
    verified = load_verified_package(resolved, journal)
    return TrashResult(
        operation_id=journal.operation_id,
        phase=OperationPhase.TRASH_RETAINED,
        package=verified.directory,
        restore_expires_at=deadlines.restore_expires_at,
        purge_eligible_at=deadlines.purge_eligible_at,
        changed_paths=result.changed_paths,
        # 底层 operation 的稳定索引 warning 投影到 index_warnings；trash 生命周期
        # 自己的 warnings 保持独立，不混入 handoff operation ID 或细节（spec §11）。
        index_warnings=result.warnings,
    )


def restore_retained_trash(
    root: Path,
    operation_id: str,
    *,
    now: datetime | None = None,
    marker: MarkerSnapshot | None = None,
) -> OperationResult:
    """恢复一个仍处于保留窗口内的权威删除包：一次耐久认领、一把锁、一个终态解决器。"""
    resolved = resolve_draft_root(root)
    normalized_now = normalize_utc(now)
    validate_operation_id(operation_id, code="operation.invalid_id")
    restore_id = uuid.uuid4().hex
    from draft.graph import read_marker_snapshot
    from draft.observations import EMPTY_OBSERVATIONS

    # preallocate 前一次读取 marker snapshot：恢复日志身份与规划/观察同源（round-15
    # H1）；snapshot 后 live 变化由锁内观察拒绝，不被重新采信。
    marker = marker if marker is not None else read_marker_snapshot(resolved)
    format_metadata = operation_protocol_metadata(marker.state.page_protocol)
    verify_operation_page_format(resolved, format_metadata)
    preallocate_journal(
        resolved,
        kind=OperationKind.RESTORE,
        operation_id=restore_id,
        root_state=marker.state.root_state,
        observations=EMPTY_OBSERVATIONS,
        metadata={"restores_trash_operation": operation_id, **format_metadata},
    )
    try:
        acquire_lock(resolved, restore_id)
    except DraftError:
        abandon_unlinked_restore(resolved, restore_id)
        raise
    try:
        trash_journal = read_journal(operation_journal_path(resolved, operation_id))
        if trash_journal.metadata.get(WIKI_PAGE_PROTOCOL) != format_metadata.get(
            WIKI_PAGE_PROTOCOL
        ):
            raise DraftError(CheckCode.OPERATION_INCONSISTENT_STATE.value, trash_journal.directory)
        require_retained_restore_window(trash_journal, normalized_now)
        require_no_existing_restore_claim(resolved, trash_journal, restore_id)
        # PRECLAIM is the first R/T-owned side effect.  Prove the complete closure immediately
        # before writing T's claim, after the retention and existing-claim checks have selected
        # the only valid target.
        build_recovery_preflight(
            resolved,
            restore_id,
            effect="relation_update",
            validate_retained_package=True,
        ).consume()
        package = load_verified_package(resolved, trash_journal)
    except DraftError:
        abandon_unlinked_restore(resolved, restore_id, release_owned_lock=True)
        raise
    linked_trash = with_metadata(trash_journal, {"restore_operation_id": restore_id})
    claim_preflight = build_recovery_preflight(
        resolved,
        restore_id,
        effect="relation_update",
    ).consume()
    write_journal(linked_trash, preflight=claim_preflight)
    try:
        # The claim transition invalidates the previous PRECLAIM relation facts.  Re-authorize
        # MATCHED before constructing the plan, while retaining the package snapshot that was
        # verified before the claim.  The package observation in that snapshot is deliberately
        # used to detect additions between verification and execution as restore_conflict.
        build_recovery_preflight(
            resolved,
            restore_id,
            effect="journal_write",
        ).consume()
        linked_trash = read_journal(operation_journal_path(resolved, operation_id))
        plan = build_restore_plan(resolved, restore_id, package, marker=marker)
        # 读集观察耐久写入预分配日志，供执行前复核与恢复使用。
        restore_journal = read_journal(operation_journal_path(resolved, restore_id))
        observations_preflight = build_recovery_preflight(
            resolved,
            restore_id,
            effect="journal_write",
        ).consume()
        write_journal(
            with_observations(restore_journal, plan.observations),
            preflight=observations_preflight,
        )
        build_recovery_preflight(
            resolved,
            restore_id,
            effect="journal_write",
        ).consume()
        execute_preallocated_plan(plan, retain_terminal_lock=True)
    except DraftError as error:
        action = _restore_recovery_action(resolved, restore_id, operation_id)
        if action in (
            RestoreRecoveryAction.RESUME_FORWARD,
            RestoreRecoveryAction.RESUME_ROLLBACK,
        ):
            # 正常业务调用捕获到明确执行错误：不得因 phase 可恢复就自动吞掉原错误，
            # 中段相位自动继续只属于用户调用的公开 recovery 路径（第十一轮 H1）。
            raise error
        return resolve_restore_execution(
            resolved,
            trash_id=operation_id,
            restore_id=restore_id,
            action=action,
            package=package,
            execution_error=error,
        )
    result = resolve_restore_execution(
        resolved,
        trash_id=operation_id,
        restore_id=restore_id,
        action=_restore_recovery_action(resolved, restore_id, operation_id),
        package=package,
        execution_error=None,
    )
    from draft.confirmed_changes import record_confirmed_changes

    record_confirmed_changes(plan, result)
    return result


def _restore_recovery_action(root: Path, restore_id: str, trash_id: str) -> RestoreRecoveryAction:
    """从 matching lock 内的全图 facts 取得唯一恢复决策。

    关系、owner 和 participant 只能来自 ``load_restore_recovery_facts``，它会重新读取
    effective current/pending graph。这里绝不调用 ``validate_restore_link``：该旧 helper
    会发布 pending，且只验证局部 R/T，不能为恢复授权。
    """
    facts = _preflight_restore_recovery(root, restore_id, trash_id)
    return restore_recovery_decision_from_facts(root, facts)


def resolve_restore_execution(
    root: Path,
    *,
    trash_id: str,
    restore_id: str,
    action: RestoreRecoveryAction,
    package: VerifiedTrashPackage | None,
    execution_error: DraftError | None,
) -> OperationResult:
    """只按已决策的 ``RestoreRecoveryAction`` 执行，不自行建立第二套 phase 表（第十一轮 M1）。

    action 只能由唯一权威 ``restore_recovery_decision`` 产生：调用方（restore_page /
    _recover_locked_restore）计算一次后传入。RESUME_* 只能由显式恢复路径先执行；若传到
    终态解决器视为控制流错误并保留现场。``package`` 可选：提交前分支缺失时按需加载，
    提交后分支不加载。``execution_error`` 只携带本次业务调用捕获的错误：ABANDON 分支在
    安全放弃后按既有映射返回或重新抛出；INCONSISTENT/RESUME_* 分支零副作用保留现场，
    有具体错误时返回该错误。

    关联事实由调用方采集后以 action 传入（M1）；解决器只按 ``trash_id`` 读取 T 日志，
    不再无条件 ``validate_restore_link``——ABANDON 已耐久删除 T claim 的合法中间状态
    （TRASH_UNCLAIMED）会因此被拒绝为 plan_invalid（第十二轮 H1）。释放锁前对
    ``rolled_back`` 复用保锁终态证明（H2），证明失败不写 T、不清理、不解锁。
    """
    facts = _preflight_restore_recovery(root, restore_id, trash_id)
    if restore_recovery_decision_from_facts(root, facts) is not action:
        raise DraftError(CheckCode.OPERATION_INCONSISTENT_STATE.value, facts.restore.directory)
    pending_preflight = build_recovery_preflight(
        root,
        restore_id,
        effect="pending_publish",
    ).consume()
    resolve_journal_pending(
        operation_journal_path(root, restore_id),
        preflight=pending_preflight,
    )
    facts = _preflight_restore_recovery(root, restore_id, trash_id)
    terminal_restore = facts.restore
    current_trash = facts.trash
    changed = tuple(mutation.path for mutation in terminal_restore.mutations)

    if action is RestoreRecoveryAction.VERIFY_AND_COMMIT_CLEANUP:
        if execution_error is not None:
            raise DraftError(
                CheckCode.OPERATION_INCONSISTENT_STATE.value, terminal_restore.directory
            )
        # 提交前：必须证明 restore 内容完整后才把 T 提交为 rolled_back。
        # rollback 路径禁止链接索引字段（规格 §4）：T 携带的既有索引结果随业务回滚
        # 作废，不再作为 authority 结果；下一次维护按根事实重新收敛。
        if package is None:
            package = load_verified_package(root, current_trash)
        verify_restore_after_state(root, current_trash, terminal_restore, package)
        relation_preflight = build_recovery_preflight(
            root,
            restore_id,
            effect="relation_update",
        ).consume()
        write_journal(
            with_link_index_state(
                with_phase(current_trash, OperationPhase.ROLLED_BACK),
                revision=None,
                result=None,
                sha256=None,
            ),
            preflight=relation_preflight,
        )
        facts = _preflight_restore_recovery(root, restore_id, trash_id)
        terminal_restore = facts.restore
        current_trash = facts.trash
        _commit_restore_cleanup(root, current_trash, restore_id, terminal_restore)
        return OperationResult(
            operation_id=restore_id,
            kind="restore",
            phase=OperationPhase.COMPLETED,
            changed_paths=changed,
        )

    if action is RestoreRecoveryAction.RESUME_COMMITTED_CLEANUP:
        if execution_error is not None:
            raise DraftError(
                CheckCode.OPERATION_INCONSISTENT_STATE.value, terminal_restore.directory
            )
        # 已提交清理：T=rolled_back 已耐久，凭 cleanup evidence 清理，不重新要求完整包。
        _commit_restore_cleanup(root, current_trash, restore_id, terminal_restore)
        return OperationResult(
            operation_id=restore_id,
            kind="restore",
            phase=OperationPhase.COMPLETED,
            changed_paths=changed,
        )

    if action is RestoreRecoveryAction.ABANDON_UNAPPLIED:
        # 安全回滚/未应用：释放锁前必须证明 R rolled_back 的 target 仍为 before（H2）。
        # 验证失败保留 R/T、锁、包与材料；ALLOCATING/PREPARED 用未应用证明（决策时已
        # 采集），只需耐久终态。
        if terminal_restore.phase is OperationPhase.ROLLED_BACK:
            verify_locked_terminal_operation(root, restore_id, expected=OperationPhase.ROLLED_BACK)
        else:
            terminal_restore = with_phase(terminal_restore, OperationPhase.ROLLED_BACK)
            journal_preflight = build_recovery_preflight(
                root,
                restore_id,
                effect="journal_write",
            ).consume()
            write_journal(terminal_restore, preflight=journal_preflight)
            facts = _preflight_restore_recovery(root, restore_id, trash_id)
            terminal_restore = facts.restore
            current_trash = facts.trash
        relation_preflight = build_recovery_preflight(
            root,
            restore_id,
            effect="relation_update",
        ).consume()
        write_journal(
            without_metadata(current_trash, "restore_operation_id"),
            preflight=relation_preflight,
        )
        facts = _preflight_restore_recovery(root, restore_id, trash_id)
        terminal_restore = facts.restore
        current_trash = facts.trash
        cleanup_preflight = build_recovery_preflight(
            root,
            restore_id,
            effect="material_cleanup",
        ).consume()
        clean_recovery_copies(terminal_restore, preflight=cleanup_preflight)
        release_preflight = build_recovery_preflight(
            root,
            restore_id,
            effect="release",
        ).consume()
        release_lock(root, restore_id, preflight=release_preflight)
        if execution_error is not None:
            if execution_error.code in (
                "operation.validation_failed",
                "operation.external_change",
            ):
                raise DraftError("trash.restore_conflict", current_trash.directory)
            raise execution_error
        return OperationResult(
            operation_id=restore_id,
            kind="restore",
            phase=OperationPhase.ROLLED_BACK,
            changed_paths=changed,
        )

    if action is RestoreRecoveryAction.FINISH_ABANDON_CLEANUP:
        # ABANDON 后半段（H1）：T 已解关联并耐久，R 材料待清理。只复核 R 终态、
        # 幂等清理 R 登记材料、释放 R 锁；不重写 T，不加载或删除权威包。释放锁前
        # 同样必须证明 target 仍为 before（H2），不得因 T 已解关联就跳过。
        verify_locked_terminal_operation(root, restore_id, expected=OperationPhase.ROLLED_BACK)
        cleanup_preflight = build_recovery_preflight(
            root,
            restore_id,
            effect="material_cleanup",
        ).consume()
        clean_recovery_copies(terminal_restore, preflight=cleanup_preflight)
        release_preflight = build_recovery_preflight(
            root,
            restore_id,
            effect="release",
        ).consume()
        release_lock(root, restore_id, preflight=release_preflight)
        if execution_error is not None:
            raise DraftError(
                CheckCode.OPERATION_INCONSISTENT_STATE.value, terminal_restore.directory
            )
        return OperationResult(
            operation_id=restore_id,
            kind="restore",
            phase=OperationPhase.ROLLED_BACK,
            changed_paths=changed,
        )

    if action is RestoreRecoveryAction.ABANDON_UNCLAIMED_BOOTSTRAP:
        # 前认领放弃（round-13 H1）：R 仍是严格初始日志、T 未认领（生产写序中
        # "取得锁但 claim 尚未耐久写入"的崩溃窗口）。锁内重读并复核锁仍属 R、T 仍是
        # trash_retained+unclaimed、R/T 指向与 bootstrap 事实，防止 stale action；
        # 然后 R=rolled_back 耐久 -> 幂等清理 R 登记材料 -> 释放 R 锁。不得写 T、
        # 加载 payload 或删除包。R=rolled_back 耐久后中断由既有 FINISH 收敛，不新增
        # 第三套后半段清理器。
        current_facts_valid = (
            read_lock(root) == restore_id
            and current_trash.kind is OperationKind.TRASH
            and current_trash.phase is OperationPhase.TRASH_RETAINED
            and current_trash.metadata.get("restore_operation_id") is None
            and is_restore_preclaim_bootstrap(terminal_restore, current_trash.operation_id)
        )
        if not current_facts_valid:
            raise DraftError(
                CheckCode.OPERATION_INCONSISTENT_STATE.value, terminal_restore.directory
            )
        terminal_restore = with_phase(terminal_restore, OperationPhase.ROLLED_BACK)
        journal_preflight = build_recovery_preflight(
            root,
            restore_id,
            effect="journal_write",
        ).consume()
        write_journal(terminal_restore, preflight=journal_preflight)
        facts = _preflight_restore_recovery(root, restore_id, trash_id)
        terminal_restore = facts.restore
        cleanup_preflight = build_recovery_preflight(
            root,
            restore_id,
            effect="material_cleanup",
        ).consume()
        clean_recovery_copies(terminal_restore, preflight=cleanup_preflight)
        release_preflight = build_recovery_preflight(
            root,
            restore_id,
            effect="release",
        ).consume()
        release_lock(root, restore_id, preflight=release_preflight)
        if execution_error is not None:
            raise DraftError(
                CheckCode.OPERATION_INCONSISTENT_STATE.value, terminal_restore.directory
            )
        return OperationResult(
            operation_id=restore_id,
            kind="restore",
            phase=OperationPhase.ROLLED_BACK,
            changed_paths=changed,
        )

    # RESUME_* 与 INCONSISTENT：零副作用保留现场（不写入、不清理、不解锁）。有本次
    # 业务捕获的具体错误时返回该更具体的既有领域错误，否则报 inconsistent_state。
    if execution_error is not None:
        raise execution_error
    raise DraftError(CheckCode.OPERATION_INCONSISTENT_STATE.value, terminal_restore.directory)


def _commit_restore_cleanup(
    root: Path,
    current_trash: Journal,
    restore_id: str,
    terminal_restore: Journal,
) -> None:
    """已提交 restore 的统一清理：授权包删除、R 恢复副本清理、释放 R 锁。

    M1：restore 清理授权从锁内重读的已提交 T journal 派生（rolled_back 已耐久写入）；
    当前锁属于 R 操作（restore_id），双向关联由共享 preflight 证明。每个清理动作
    都会丢弃前一轮快照并重新取得整组 capability。
    """
    preflight = build_recovery_preflight(root, restore_id, effect="material_cleanup").consume()
    trash_id = next(
        (
            participant_id
            for participant_id, journal in preflight.current
            if journal is not None and journal.kind is OperationKind.TRASH
        ),
        None,
    )
    restore = next(
        (
            journal
            for participant_id, journal in preflight.current
            if participant_id == restore_id and journal is not None
        ),
        None,
    )
    if trash_id is None or restore is None:
        raise DraftError(CheckCode.OPERATION_INCONSISTENT_STATE.value, root)
    clean_authoritative_package(
        root,
        cleanup_authorization(root, trash_id, lock_operation_id=restore_id),
        preflight=preflight,
    )
    preflight = build_recovery_preflight(root, restore_id, effect="material_cleanup").consume()
    restore = next(
        (
            journal
            for participant_id, journal in preflight.current
            if participant_id == restore_id and journal is not None
        ),
        None,
    )
    if restore is None:
        raise DraftError(CheckCode.OPERATION_INCONSISTENT_STATE.value, root)
    clean_recovery_copies(restore, preflight=preflight)
    release_preflight = build_recovery_preflight(root, restore_id, effect="release").consume()
    release_lock(root, restore_id, preflight=release_preflight)
