from __future__ import annotations

import os
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from types import MappingProxyType

from draft.diagnostic_codes import (
    CheckCode,
    NavigationReason,
    PageRoleReason,
    ReplacementStatusReason,
    RootMissingKind,
)
from draft.errors import DraftError
from draft.graph import (
    CONCLUSIONS_PAGE,
    INTERNAL_DIR,
    MARKER_PATH,
    PAGES_DIR,
    ROOT_PAGE,
    DraftGraph,
    MarkerState,
    WikiPageProtocol,
    load_graph_tolerant,
    resolve_local_destination,
)
from draft.handoff_claim import read_handoff_claim
from draft.link_index_maintenance import LINK_INDEX_STAGED_FILE_NAME
from draft.models import (
    CheckIssue,
    CheckReport,
    IssueSeverity,
    OperationKind,
    OperationPhase,
    RootState,
)
from draft.observations import EntryKind
from draft.operations import (
    Journal,
    TrashDeadlines,
    has_handoff_failure,
    is_empty_allocation_residue,
    operation_journal_path,
    validate_journal_transition,
    validate_restore_trash_relations,
)
from draft.paths import physical_parent, resolve_draft_root
from draft.trash_package import OUTGOING_RELATIVE, load_verified_package
from draft.vocabulary import ConclusionsState, RelationCode, StatusCode

CAPACITY_LINES = 600
CAPACITY_BYTES = 60 * 1024


def _error(
    code: CheckCode, path: Path | None, line: int | None = None, *details: str
) -> CheckIssue:
    return CheckIssue(
        code=code.value, severity=IssueSeverity.ERROR, path=path, line=line, details=details
    )


def _warning(code: CheckCode, path: Path | None, *details: str) -> CheckIssue:
    return CheckIssue(
        code=code.value, severity=IssueSeverity.WARNING, path=path, line=None, details=details
    )


def _info(code: CheckCode, path: Path | None, *details: str) -> CheckIssue:
    return CheckIssue(
        code=code.value, severity=IssueSeverity.INFO, path=path, line=None, details=details
    )


def _review(code: CheckCode, path: Path | None, *details: str) -> CheckIssue:
    return CheckIssue(
        code=code.value, severity=IssueSeverity.REVIEW, path=path, line=None, details=details
    )


def _sort_key(issue: CheckIssue) -> tuple[str, int, str]:
    return ("" if issue.path is None else str(issue.path), issue.line or 0, issue.code)


# 加载期（marker 与页面解析）issue 的报告顺序分组；分组顺序即报告顺序，
# 组内按 _sort_key 排序。未归入任何分组的加载期诊断不丢弃，追加保留在已知分组之后。
_LOAD_MARKER_ISSUES = frozenset(
    {
        CheckCode.FORMAT_MISSING,
        CheckCode.FORMAT_INVALID,
        CheckCode.FORMAT_UNSUPPORTED,
        CheckCode.PATH_SYMLINK_ESCAPE,
    }
)
_LOAD_PAGE_ISSUES = frozenset(
    {
        CheckCode.PAGE_UNMANAGED_PATH,
        CheckCode.PAGE_MISSING_TITLE,
        CheckCode.PAGE_MISSING_MACHINE_BLOCK,
        CheckCode.PAGE_MISSING_STATUS,
        CheckCode.PAGE_DUPLICATE_STATUS,
        CheckCode.PAGE_UNKNOWN_LABEL,
        CheckCode.PAGE_INVALID_STATUS,
        CheckCode.PAGE_INVALID_RELATION,
        CheckCode.PAGE_PARSE_ERROR,
        CheckCode.PAGE_CAPACITY,
    }
)
_LOAD_LINK_ISSUES = frozenset(
    {
        CheckCode.LINK_MISSING,
        CheckCode.LINK_INVALID,
        CheckCode.LINK_UNAVAILABLE,
        CheckCode.LINK_ESCAPE,
    }
)
_LOAD_ISSUE_GROUPS = (
    _LOAD_MARKER_ISSUES,
    _LOAD_PAGE_ISSUES,
    _LOAD_LINK_ISSUES,
)
_LOAD_KNOWN_ISSUE_VALUES: frozenset[str] = frozenset(
    code.value for group in _LOAD_ISSUE_GROUPS for code in group
)


def _load_issues_in(
    issues: list[CheckIssue], group: frozenset[CheckCode] | None
) -> list[CheckIssue]:
    if group is None:
        return [issue for issue in issues if issue.code not in _LOAD_KNOWN_ISSUE_VALUES]
    values = {code.value for code in group}
    return [issue for issue in issues if issue.code in values]


def _canonical_cycle(cycle: list[Path]) -> tuple[Path, ...]:
    smallest = min(range(len(cycle)), key=lambda index: cycle[index])
    return tuple(cycle[smallest:] + cycle[:smallest])


def _find_cycles(edges: Mapping[Path, tuple[Path, ...]]) -> list[tuple[Path, ...]]:
    """Iterative color-marked DFS returning each cycle once, canonically rotated."""
    color: dict[Path, int] = {}
    cycles: set[tuple[Path, ...]] = set()
    for start in sorted(edges):
        if color.get(start, 0) != 0:
            continue
        color[start] = 1
        stack: list[tuple[Path, int]] = [(start, 0)]
        path: list[Path] = [start]
        while stack:
            node, next_index = stack[-1]
            neighbors = edges.get(node, ())
            if next_index < len(neighbors):
                stack[-1] = (node, next_index + 1)
                neighbor = neighbors[next_index]
                state = color.get(neighbor, 0)
                if state == 0:
                    color[neighbor] = 1
                    stack.append((neighbor, 0))
                    path.append(neighbor)
                elif state == 1:
                    begin = path.index(neighbor)
                    cycles.add(_canonical_cycle(path[begin:]))
            else:
                color[node] = 2
                stack.pop()
                path.pop()
    return sorted(cycles)


def _multi_edges(graph: DraftGraph, label: RelationCode) -> dict[Path, tuple[Path, ...]]:
    edges: dict[Path, set[Path]] = {}
    for source, target, _line in graph.relations.get(label, ()):
        edges.setdefault(source, set()).add(target)
    return {source: tuple(sorted(targets)) for source, targets in edges.items()}


def _relation_lines(
    graph: DraftGraph, label: RelationCode
) -> dict[tuple[Path, Path], tuple[int, ...]]:
    """Group relation edges by (source, target) and retain each declaration line.

    Cycle detection only needs the edge set (``_multi_edges``); pair and self
    checks need the original source lines, so they read from this grouping.
    """
    grouped: dict[tuple[Path, Path], list[int]] = {}
    for source, target, line in graph.relations.get(label, ()):
        grouped.setdefault((source, target), []).append(line)
    return {edge: tuple(sorted(lines)) for edge, lines in grouped.items()}


def _cycle_details(cycle: tuple[Path, ...]) -> tuple[str, ...]:
    """Ordered closed path as POSIX strings, with the first node repeated at the end."""
    return tuple(path.as_posix() for path in (*cycle, cycle[0]))


def _check_relation_duplicates(graph: DraftGraph) -> list[CheckIssue]:
    """同一来源页的同一标签重复指向同一规范化目标（父主题由基数检查覆盖）。"""
    issues: list[CheckIssue] = []
    for label in RelationCode:
        if label is RelationCode.PARENT:
            continue
        seen = _relation_lines(graph, label)
        for (source, target), lines in sorted(seen.items()):
            if len(lines) > 1:
                issues.append(
                    _error(
                        CheckCode.RELATION_DUPLICATE,
                        source,
                        lines[1],
                        label.value,
                        target.as_posix(),
                    )
                )
    return issues


def _body_links_to(graph: DraftGraph, source: Path) -> set[Path]:
    """Ordinary (non-relation, non-image) resolved targets of one page's links."""
    page = graph.pages.get(source)
    if page is None:
        return set()
    relation_spans = {relation.link.whole_span for relation in page.relations}
    targets: set[Path] = set()
    for link in graph.parent_navigation_links(source):
        if link.is_image or link.whole_span in relation_spans:
            continue
        try:
            target, _anchor = resolve_local_destination(source, link.destination, graph.root)
        except DraftError:
            continue
        targets.add(target)
    return targets


def _check_parents(graph: DraftGraph) -> list[CheckIssue]:
    issues: list[CheckIssue] = []
    parent_edges = _multi_edges(graph, RelationCode.PARENT)
    single_edges = {source: targets for source, targets in parent_edges.items()}

    for path, page in graph.pages.items():
        header = graph.yaml_metadata.get(path)
        declared = (
            [
                relation.link.line
                for relation in page.relations
                if relation.code is RelationCode.PARENT
            ]
            if header is None
            else ([header.parent_line] if header.parent is not None else [])
        )
        if path == ROOT_PAGE:
            if declared:
                issues.append(_error(CheckCode.PARENT_ROOT_DECLARED, path, declared[0]))
            continue
        if not declared:
            issues.append(_error(CheckCode.PARENT_MISSING, path))
        elif len(declared) > 1:
            issues.append(_error(CheckCode.PARENT_MULTIPLE, path, declared[1]))
        elif len(single_edges.get(path, ())) == 1:
            physical = physical_parent(path)
            declared_target = single_edges[path][0]
            if physical is not None and declared_target != physical:
                issues.append(
                    _error(
                        CheckCode.LAYOUT_PARENT_MISMATCH,
                        path,
                        declared[0],
                        declared_target.as_posix(),
                        physical.as_posix(),
                    )
                )

    cycles = _find_cycles({source: targets for source, targets in parent_edges.items()})
    cycle_members = {member for cycle in cycles for member in cycle}
    for cycle in cycles:
        issues.append(_error(CheckCode.PARENT_CYCLE, cycle[0], None, *_cycle_details(cycle)))

    reachable: set[Path] = set()
    frontier = [ROOT_PAGE]
    while frontier:
        current = frontier.pop()
        if current in reachable:
            continue
        reachable.add(current)
        frontier.extend(graph.children.get(current, ()))
    for path in graph.pages:
        if graph.page_protocol is WikiPageProtocol.YAML and path == CONCLUSIONS_PAGE:
            continue  # 结论保留项不属于直接子页面。
        if path == ROOT_PAGE or path in reachable or path in cycle_members:
            continue
        issues.append(_error(CheckCode.PARENT_UNREACHABLE, path))

    if graph.page_protocol is WikiPageProtocol.YAML:
        issues.extend(_check_yaml_navigation(graph))
    else:
        for child, parent in sorted(graph.parents.items()):
            if parent in graph.pages and child not in _body_links_to(graph, parent):
                issues.append(
                    _error(CheckCode.PARENT_NAVIGATION_MISSING, parent, None, child.as_posix())
                )
        for path in graph.pages:
            if path.name == ROOT_PAGE.name and path != ROOT_PAGE and not graph.children.get(path):
                issues.append(_error(CheckCode.HUB_EMPTY, path))
    return issues


def _check_yaml_navigation(graph: DraftGraph) -> list[CheckIssue]:
    """核对真实栏目与直接子页；结论保留项由结论页检查单独核对。"""
    issues: list[CheckIssue] = []
    for path, facts in graph.yaml_navigation.items():
        if path == CONCLUSIONS_PAGE:
            continue
        expected = set(graph.children.get(path, ()))
        if path == PAGES_DIR / ROOT_PAGE:
            issues.append(
                _error(CheckCode.PAGE_ROLE_INVALID, path, None, PageRoleReason.RESERVED_PATH)
            )
            continue
        if path.name != ROOT_PAGE.name:
            if facts.heading_line is not None or expected:
                issues.append(
                    _error(
                        CheckCode.PAGE_ROLE_INVALID,
                        path,
                        facts.heading_line,
                        PageRoleReason.LEAF_HAS_CHILDREN,
                    )
                )
            continue
        if facts.heading_line is None:
            issues.append(
                _error(CheckCode.NAVIGATION_INVALID, path, None, NavigationReason.SECTION_MISSING)
            )
            continue
        if facts.problems:
            issues.extend(
                _error(CheckCode.NAVIGATION_INVALID, path, line, reason)
                for reason, line in facts.problems
            )
            if any(reason is NavigationReason.SECTION_DUPLICATE for reason, _ in facts.problems):
                # 无法认证栏目边界时不猜测哪一项缺少。
                continue
        if path != ROOT_PAGE and not expected:
            issues.append(
                _error(
                    CheckCode.PAGE_ROLE_INVALID,
                    path,
                    facts.heading_line,
                    PageRoleReason.EMPTY_NON_ROOT_HUB,
                )
            )
        seen: set[Path] = set()
        for link in facts.links:
            try:
                target, anchor = resolve_local_destination(path, link.destination, graph.root)
            except DraftError:
                issues.append(
                    _error(
                        CheckCode.NAVIGATION_INVALID,
                        path,
                        link.line,
                        NavigationReason.TARGET_INVALID,
                    )
                )
                continue
            if path == ROOT_PAGE and target == CONCLUSIONS_PAGE and anchor is None:
                continue
            if anchor is not None or target not in graph.pages:
                reason = NavigationReason.TARGET_INVALID
            elif target not in expected:
                reason = NavigationReason.UNEXPECTED_CHILD
            elif target in seen:
                reason = NavigationReason.CHILD_DUPLICATE
            elif link.label != graph.pages[target].title:
                reason = NavigationReason.TITLE_MISMATCH
            else:
                reason = None
            if target in expected:
                seen.add(target)
            if reason is not None:
                issues.append(_error(CheckCode.NAVIGATION_INVALID, path, link.line, reason))
        if expected - seen:
            issues.append(
                _error(
                    CheckCode.NAVIGATION_INVALID,
                    path,
                    facts.heading_line,
                    NavigationReason.CHILD_MISSING,
                )
            )
    return issues


def _check_dependencies(graph: DraftGraph) -> list[CheckIssue]:
    issues: list[CheckIssue] = []
    edges = _multi_edges(graph, RelationCode.DEPENDS_ON)
    depends_lines = _relation_lines(graph, RelationCode.DEPENDS_ON)
    for (source, target), lines in sorted(depends_lines.items()):
        if source == target:
            issues.append(_error(CheckCode.DEPENDENCY_SELF, source, min(lines)))
    non_self = {
        source: tuple(target for target in targets if target != source)
        for source, targets in edges.items()
    }
    for cycle in _find_cycles(non_self):
        issues.append(_error(CheckCode.DEPENDENCY_CYCLE, cycle[0], None, *_cycle_details(cycle)))
    return issues


def _check_replacements(graph: DraftGraph) -> list[CheckIssue]:
    issues: list[CheckIssue] = []
    supersedes = _relation_lines(graph, RelationCode.SUPERSEDES)
    superseded_by = _relation_lines(graph, RelationCode.SUPERSEDED_BY)
    for (source, target), lines in sorted(supersedes.items()):
        if (target, source) not in superseded_by:
            issues.append(
                _error(
                    CheckCode.REPLACEMENT_PAIR_MISSING,
                    source,
                    min(lines),
                    target.as_posix(),
                    RelationCode.SUPERSEDED_BY.value,
                )
            )
    for (source, target), lines in sorted(superseded_by.items()):
        if (target, source) not in supersedes:
            issues.append(
                _error(
                    CheckCode.REPLACEMENT_PAIR_MISSING,
                    source,
                    min(lines),
                    target.as_posix(),
                    RelationCode.SUPERSEDES.value,
                )
            )
    for path, page in graph.pages.items():
        header = graph.yaml_metadata.get(path)
        superseded_by_relations = (
            [
                relation.link.line
                for relation in page.relations
                if relation.code is RelationCode.SUPERSEDED_BY
            ]
            if header is None
            else [
                relation.line
                for relation in header.relations
                if relation.code is RelationCode.SUPERSEDED_BY
            ]
        )
        declares_superseded_by = bool(superseded_by_relations)
        is_superseded = page.status.code is StatusCode.SUPERSEDED
        if declares_superseded_by and not is_superseded:
            line = min(superseded_by_relations)
            issues.append(
                _error(
                    CheckCode.REPLACEMENT_STATUS_MISMATCH,
                    path,
                    line,
                    ReplacementStatusReason.RELATION_REQUIRES_STATUS.value,
                )
            )
        if is_superseded and not declares_superseded_by:
            issues.append(
                _error(
                    CheckCode.REPLACEMENT_STATUS_MISMATCH,
                    path,
                    None,
                    ReplacementStatusReason.STATUS_REQUIRES_RELATION.value,
                )
            )
    edges = _multi_edges(graph, RelationCode.SUPERSEDES)
    for cycle in _find_cycles(edges):
        issues.append(_error(CheckCode.REPLACEMENT_CYCLE, cycle[0], None, *_cycle_details(cycle)))
    return issues


def _check_challenges(graph: DraftGraph) -> list[CheckIssue]:
    issues: list[CheckIssue] = []
    challenges = _relation_lines(graph, RelationCode.CHALLENGES)
    challenged_by = _relation_lines(graph, RelationCode.CHALLENGED_BY)
    for (source, target), lines in sorted(challenges.items()):
        if (target, source) not in challenged_by:
            issues.append(
                _error(
                    CheckCode.CHALLENGE_PAIR_MISSING,
                    source,
                    min(lines),
                    target.as_posix(),
                    RelationCode.CHALLENGED_BY.value,
                )
            )
    for (source, target), lines in sorted(challenged_by.items()):
        if (target, source) not in challenges:
            issues.append(
                _error(
                    CheckCode.CHALLENGE_PAIR_MISSING,
                    source,
                    min(lines),
                    target.as_posix(),
                    RelationCode.CHALLENGES.value,
                )
            )
    return issues


def _check_capacity(graph: DraftGraph) -> list[CheckIssue]:
    issues: list[CheckIssue] = []
    for path, page in graph.pages.items():
        if path == CONCLUSIONS_PAGE:
            continue
        lines = page.text.count("\n") + 1 if page.text else 0
        size = len(page.text.encode("utf-8"))
        if lines > CAPACITY_LINES or size > CAPACITY_BYTES:
            issues.append(_review(CheckCode.PAGE_CAPACITY, path, str(lines), str(size)))
    return issues


def check_graph(graph: DraftGraph) -> CheckReport:
    issues: list[CheckIssue] = []
    for pass_issues in (
        _check_parents(graph),
        _check_relation_duplicates(graph),
        _check_dependencies(graph),
        _check_replacements(graph),
        _check_challenges(graph),
        _check_capacity(graph),
    ):
        issues.extend(sorted(pass_issues, key=_sort_key))
    return CheckReport(issues=tuple(issues))


def _trash_package_issue(root: Path, journal_path: Path, journal: Journal) -> CheckIssue | None:
    """只读校验权威删除包：缺失或无法由 T 锚定验证即为 ERROR，否则返回 None。

    package 节点分类走共享稳定边界（round-13 M2）：只有 ENOENT（MISSING）产生
    ``trash.package_missing``；目录才进入 ``load_verified_package``；普通文件/链接/
    其他类型与 EACCES/EIO 分类失败统一产生 ``trash.package_corrupt``，不抛原始异常，
    也不把不可读/错误形状折叠成 missing。
    """
    from draft.observations import EntryKind
    from draft.operations import classify_node_or_error

    relative = journal_path.relative_to(root)
    package_dir = root / OUTGOING_RELATIVE / journal.operation_id
    try:
        kind = classify_node_or_error(
            package_dir, code=CheckCode.TRASH_PACKAGE_CORRUPT.value, code_path=package_dir
        )
    except DraftError:
        return _error(CheckCode.TRASH_PACKAGE_CORRUPT, relative, None, journal.operation_id)
    if kind is EntryKind.MISSING:
        return _error(CheckCode.TRASH_PACKAGE_MISSING, relative, None, journal.operation_id)
    if kind is not EntryKind.DIRECTORY:
        return _error(CheckCode.TRASH_PACKAGE_CORRUPT, relative, None, journal.operation_id)
    try:
        load_verified_package(root, journal)
    except DraftError:
        return _error(CheckCode.TRASH_PACKAGE_CORRUPT, relative, None, journal.operation_id)
    return None


_EVIDENCE_NAMES = frozenset(
    {"cleanup-evidence.json", "cleanup-evidence.json.pending", "cleanup-evidence.json.quarantine"}
)

# operation 目录"名字→顶层节点类型"的单一协议表（round-15 M1）。phase/role 只选择
# 允许的 key 集合（_OP_DIR_*_ALLOWED），名字是否允许与节点类型是正交维度：允许名字
# 下的错误类型同样报告，不存在专用分类器的 symlink 是路径错误，不得因名字合法而通过。
# 类型/内容诊断所有权：journal.json 由索引 reader（_build_operation_index 的
# read_journal）验证，evidence 三名由共享联合分类器验证；通用 pass 只负责名字与其余
# 顶层类型，避免同一节点产生重复等价诊断。
_OPERATION_ENTRY_KINDS: Mapping[str, EntryKind] = MappingProxyType(
    {
        "journal.json": EntryKind.FILE,
        "journal.json.pending": EntryKind.FILE,
        "originals": EntryKind.DIRECTORY,
        "staged": EntryKind.DIRECTORY,
        "attempt": EntryKind.DIRECTORY,
        LINK_INDEX_STAGED_FILE_NAME: EntryKind.FILE,
        "cleanup-evidence.json": EntryKind.FILE,
        "cleanup-evidence.json.pending": EntryKind.FILE,
        "cleanup-evidence.json.quarantine": EntryKind.FILE,
    }
)


def operation_entry_kind(name: str) -> EntryKind | None:
    """operation 目录登记名字的预期顶层节点类型；未知名字返回 None（round-15 M1）。"""
    return _OPERATION_ENTRY_KINDS.get(name)


_OP_DIR_ALLOWED_ENTRIES = frozenset(_OPERATION_ENTRY_KINDS)
_OP_DIR_TERMINAL_ALLOWED = frozenset({"journal.json"})
_OP_DIR_ALLOCATING_ALLOWED = frozenset(
    {"journal.json", "journal.json.pending", "originals", "staged"}
)


def _operation_dir_relative(operation_id: str) -> Path:
    """操作目录的根内相对路径（L1）：``.draft/operations/<id>/...``。"""
    return Path(INTERNAL_DIR) / "operations" / operation_id


class InternalDirectoryState(StrEnum):
    """内部目录扫描状态（round-13 M1）：MISSING 与 I/O 失败不得再同为 None。

    - MISSING：目录确实不存在（合法空状态）；
    - COMPLETE：目录存在且完整枚举成功；
    - INVALID：存在但是普通文件/链接（非法形状，已由形状诊断报告）；
    - UNAVAILABLE：存在但 lstat 分类或枚举失败（普通 I/O 失败，不能折叠成缺失）。
    """

    MISSING = "missing"
    COMPLETE = "complete"
    INVALID = "invalid"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True)
class InternalDirectoryListing:
    """稳定目录扫描结果：状态 + 枚举条目。"""

    state: InternalDirectoryState
    entries: tuple[Path, ...]


@dataclass(frozen=True)
class OperationCheckIndex:
    """一次性 operation 事实索引（round-13 M1）：owner 判定唯一事实来源。

    ``journals`` 只放成功解析的 journal；``unresolved_ids`` 放无法分类/无法读取的
    operation（EACCES/EIO/日志损坏），是"事实未知"而非"没有 owner"；``lock_known``
    区分"锁可读但无锁"与"锁不可读"。trash tree 只消费本索引，不再二次 read_journal
    建立第二份不一致事实。
    """

    listing_state: InternalDirectoryState
    journals: Mapping[str, Journal]
    unresolved_ids: frozenset[str]
    locked_operation: str | None
    lock_known: bool
    empty_residue_ids: frozenset[str] = frozenset()


class PackageOwnership(StrEnum):
    """trash 包所有权的三值结论（round-13 M1）：UNKNOWN 不得折叠为 ORPHAN/MISSING/成功。"""

    HELD = "held"
    ORPHAN = "orphan"
    UNKNOWN = "unknown"


class OperationDirectoryRole(StrEnum):
    """终态 operation 目录的三值角色（round-14 M1）。

    - ACTIVE：锁持有者，或由锁与 R/T 双向关系完整证明的 cleanup owner；
    - INACTIVE：完整事实证明与当前锁及 cleanup 关系无关的终态 operation；
    - UNKNOWN：lock 不可读或必要 R/journal 事实缺失，无法证明其角色。UNKNOWN 不是
      INACTIVE，不得用空集合或 None 表示；也不得成为关闭全部目录检查的全局开关。
    """

    ACTIVE = "active"
    INACTIVE = "inactive"
    UNKNOWN = "unknown"


def package_ownership_decision(package_id: str, index: OperationCheckIndex) -> PackageOwnership:
    """trash 包所有权纯三值判定（round-13 M1）。

    只有 ORPHAN 才能产生 orphan 的 ``internal.unexpected_entry``；UNKNOWN 只保留导致
    未知的既有 operation/journal/lock 稳定诊断，不新增码也不误报。operations 明确缺失
    或完整枚举且证明同 id 无合法 owner -> ORPHAN；operations/journal/lock 任一必要事实
    不可读或未解析 -> UNKNOWN。
    """
    if index.listing_state is InternalDirectoryState.MISSING:
        # operations 目录从未创建：任何包都没有持有它的 journal，完整证明无 owner。
        return PackageOwnership.ORPHAN
    if index.listing_state is not InternalDirectoryState.COMPLETE:
        # INVALID/UNAVAILABLE：无法建立 owner 索引，未知不得解释为没有 owner。
        return PackageOwnership.UNKNOWN
    if package_id in index.unresolved_ids:
        return PackageOwnership.UNKNOWN
    journal = index.journals.get(package_id)
    if journal is None:
        return PackageOwnership.ORPHAN
    if journal.kind is not OperationKind.TRASH:
        return PackageOwnership.ORPHAN
    if journal.phase in (
        OperationPhase.TRASH_RETAINED,
        OperationPhase.TRASH_HANDOFF_PENDING,
    ):
        return PackageOwnership.HELD
    if journal.phase is not OperationPhase.ROLLED_BACK:
        return PackageOwnership.ORPHAN
    # rolled_back：只有由完整 R/T/lock 事实证明的 cleanup owner 才持有包。
    if not index.lock_known:
        return PackageOwnership.UNKNOWN
    if index.locked_operation is None:
        # 锁可读但明确无锁：不是锁内 cleanup owner，完整事实证明 journal 不再持有包。
        return PackageOwnership.ORPHAN
    referenced = journal.metadata.get("restore_operation_id")
    if referenced != index.locked_operation:
        # claim 指向的 R 不可读：无法证明其是否为 cleanup owner。
        if isinstance(referenced, str) and referenced in index.unresolved_ids:
            return PackageOwnership.UNKNOWN
        return PackageOwnership.ORPHAN
    if index.locked_operation in index.unresolved_ids:
        return PackageOwnership.UNKNOWN
    restore = index.journals.get(index.locked_operation)
    if (
        restore is not None
        and restore.kind is OperationKind.RESTORE
        and restore.phase is OperationPhase.COMPLETED
        and restore.metadata.get("restores_trash_operation") == package_id
    ):
        return PackageOwnership.HELD
    return PackageOwnership.ORPHAN


def operation_directory_role(
    operation_id: str,
    index: OperationCheckIndex,
) -> OperationDirectoryRole:
    """终态 operation 目录角色纯三值判定（round-14 M1）。

    对已经成功解析的终态 journal 从同一 ``OperationCheckIndex`` 判定：lock 不可读 ->
    UNKNOWN；锁可读但无锁 -> INACTIVE；锁持有者自身与完整证明的 cleanup owner T ->
    ACTIVE；T claim 指向的 R 不可读 -> UNKNOWN；其余完整证明与锁无关 -> INACTIVE。
    非终态 journal 由 phase 自身协议决定允许条目，不由本表放宽。缺 journal 返回
    UNKNOWN 是防御性总函数语义，调用方只对已解析 journal 使用，不据此扫描或写文件。
    """
    journal = index.journals.get(operation_id)
    if journal is None:
        return OperationDirectoryRole.UNKNOWN
    if not index.lock_known:
        return OperationDirectoryRole.UNKNOWN
    locked = index.locked_operation
    if locked is None:
        return OperationDirectoryRole.INACTIVE
    if locked == operation_id:
        return OperationDirectoryRole.ACTIVE
    if (
        journal.kind is OperationKind.TRASH
        and journal.phase is OperationPhase.ROLLED_BACK
        and journal.metadata.get("restore_operation_id") == locked
    ):
        if locked in index.unresolved_ids:
            return OperationDirectoryRole.UNKNOWN
        restore = index.journals.get(locked)
        if (
            restore is not None
            and restore.kind is OperationKind.RESTORE
            and restore.phase is OperationPhase.COMPLETED
            and restore.metadata.get("restores_trash_operation") == operation_id
        ):
            return OperationDirectoryRole.ACTIVE
    return OperationDirectoryRole.INACTIVE


def _list_internal_directory(
    root: Path,
    directory: Path,
    *,
    code: CheckCode,
    issues: list[CheckIssue],
) -> InternalDirectoryListing:
    """稳定分类/枚举内部目录（round-12 M2，round-13 M1 状态显式化）。

    ``classify_node_or_error``（lstat）把 EACCES/EIO 转 DraftError，不折叠成缺失/不
    存在；``os.scandir`` 直接枚举并在 OSError 时报告稳定诊断（Path.iterdir 在 3.12
    会静默吞掉 OSError，不能用来检测枚举失败）。缺失（MISSING）合法空状态不报错；
    普通文件/链接按内部命名空间非法形状报告（INVALID）；分类/枚举失败报告稳定诊断
    （UNAVAILABLE）。调用者按状态继续检查独立子树，不得在最外层捕获后停止全部检查。
    """
    from draft.observations import EntryKind
    from draft.operations import classify_node_or_error

    relative = directory.relative_to(root)
    try:
        node = classify_node_or_error(directory, code=code.value, code_path=directory)
    except DraftError as exc:
        issues.append(
            CheckIssue(code=exc.code, severity=IssueSeverity.ERROR, path=relative, line=None)
        )
        return InternalDirectoryListing(InternalDirectoryState.UNAVAILABLE, ())
    if node is not EntryKind.DIRECTORY:
        if node is EntryKind.SYMLINK:
            issues.append(_error(CheckCode.PATH_SYMLINK_ESCAPE, relative))
            return InternalDirectoryListing(InternalDirectoryState.INVALID, ())
        if node is EntryKind.MISSING:
            return InternalDirectoryListing(InternalDirectoryState.MISSING, ())
        issues.append(_error(CheckCode.INTERNAL_UNEXPECTED_ENTRY, relative))
        return InternalDirectoryListing(InternalDirectoryState.INVALID, ())
    try:
        with os.scandir(directory) as iterator:
            entries = tuple(sorted(Path(entry.path) for entry in iterator))
    except OSError:
        issues.append(_error(code, relative))
        return InternalDirectoryListing(InternalDirectoryState.UNAVAILABLE, ())
    return InternalDirectoryListing(InternalDirectoryState.COMPLETE, entries)


def _stable_child_kind(
    child: Path,
    issues: list[CheckIssue],
    relative: Path,
) -> EntryKind | None:
    """稳定分类 operation 目录的单个枚举 child；分类 I/O 已转稳定诊断并返回 None。

    调用既有 ``classify_node_or_error``（一次受保护 lstat），不吞 EACCES/EIO 也不泄漏
    原始异常；失败时按根内相对协议记录稳定 issue（L1），调用方不再补充第二条等价诊断。
    禁止改用 ``Path.is_*``/``DirEntry.is_*`` 重新折叠分类错误（round-15 M1）。
    """
    from draft.operations import classify_node_or_error

    try:
        return classify_node_or_error(
            child,
            code=CheckCode.INTERNAL_UNEXPECTED_ENTRY.value,
            code_path=child,
        )
    except DraftError as exc:
        issues.append(
            CheckIssue(
                code=exc.code,
                severity=IssueSeverity.ERROR,
                path=relative,
                line=None,
            )
        )
        return None


def _check_operation_directory_entries(
    root: Path,
    entry: Path,
    journal: Journal,
    issues: list[CheckIssue],
    *,
    role: OperationDirectoryRole,
) -> None:
    """按 phase 与三值目录角色校验操作目录允许的精确内部条目（随机 pending/错误
    evidence/终态残留可见）。

    ACTIVE（锁持有者 R 与锁内 RESTORE R 关联的 cleanup owner T）在完成清理前可能
    保留 originals/staged/attempt/evidence，使用完整允许集并总是运行 evidence 联合
    分类；INACTIVE 终态（completed/rolled_back）只允许 journal.json，任何
    originals/staged/attempt/evidence/pending/quarantine 都是残留并报告；UNKNOWN
    （lock 不可读或必要 R/journal 事实缺失）使用 ACTIVE 与 INACTIVE 允许集的并集，
    登记材料不因存在而报残留，但两种角色都不允许的名字/链接/错误节点类型仍报告，
    且不依赖角色的 evidence schema/节点验证继续运行——UNKNOWN 不是不检查目录。
    allocating 只允许 journal 与恢复副本目录；其余非终态阶段允许全部登记内部条目。
    evidence 合法性由共享只读分类 ``classify_cleanup_evidence_artifacts`` 判定，再
    调用 ``cleanup_evidence_protocol_corrupt``；任一损坏结果报告 trash.package_corrupt。
    checker 始终只读，不发布/恢复/消费任何 evidence 名；分类/枚举/读取的底层 OSError
    一律转为稳定诊断，不泄漏原始异常。所有 path 按根内相对协议输出（L1）。
    """
    from draft.trash_package import (
        classify_cleanup_evidence_artifacts,
        cleanup_evidence_protocol_corrupt,
    )

    phase = journal.phase
    if phase in (OperationPhase.COMPLETED, OperationPhase.ROLLED_BACK):
        # 终态目录：只有 INACTIVE 使用严格终态集合；ACTIVE 与 UNKNOWN 都允许登记材料
        # 存在（round-14 M1）。UNKNOWN 不是 ACTIVE：枚举与 type 保持区别，便于未来
        # 消费者不再次丢失完整性。
        allowed = (
            _OP_DIR_TERMINAL_ALLOWED
            if role is OperationDirectoryRole.INACTIVE
            else _OP_DIR_ALLOWED_ENTRIES
        )
    elif phase is OperationPhase.ALLOCATING:
        allowed = _OP_DIR_ALLOCATING_ALLOWED
    else:
        allowed = _OP_DIR_ALLOWED_ENTRIES
    operation_relative = _operation_dir_relative(journal.operation_id)
    try:
        with os.scandir(entry) as iterator:
            children = tuple(sorted(Path(child.path) for child in iterator))
    except OSError:
        # 目录枚举失败：不能折叠成 missing 或成功，稳定诊断保留现场。Path.iterdir
        # 在 3.12 会静默吞掉 OSError，必须用 os.scandir 才能检测枚举失败（M2）。
        issues.append(_error(CheckCode.OPERATION_JOURNAL_CORRUPT, operation_relative))
        return
    for child in children:
        relative = operation_relative / child.name
        if child.name not in allowed:
            # 未知名字：终态残留/未知条目；symlink 保留最具体路径诊断（round-15 M1）。
            kind = _stable_child_kind(child, issues, relative)
            if kind is None:
                continue  # 分类 I/O 已产生稳定诊断。
            issues.append(
                _error(
                    CheckCode.PATH_SYMLINK_ESCAPE
                    if kind is EntryKind.SYMLINK
                    else CheckCode.INTERNAL_UNEXPECTED_ENTRY,
                    relative,
                )
            )
            continue
        if child.name in _EVIDENCE_NAMES or child.name == "journal.json":
            # 类型/内容诊断所有权：evidence 由共享联合分类器、journal.json 由索引
            # reader 验证；通用 pass 不为同一节点重复报告（round-15 M1）。
            continue
        expected = operation_entry_kind(child.name)
        actual = _stable_child_kind(child, issues, relative)
        if actual is None:
            continue  # 分类 I/O 已产生稳定诊断。
        if actual is EntryKind.SYMLINK:
            issues.append(_error(CheckCode.PATH_SYMLINK_ESCAPE, relative))
        elif actual is not expected:
            issues.append(_error(CheckCode.INTERNAL_UNEXPECTED_ENTRY, relative))
    # evidence 联合分类在 evidence 名协议合法的角色运行（活动角色或非终态/非 allocating）；
    # 非 TRASH 操作目录出现 evidence 名也会被同一分类判为损坏（授权解析失败）。
    if allowed is _OP_DIR_ALLOWED_ENTRIES:
        evidence_relative = operation_relative / "cleanup-evidence.json"
        try:
            classified = classify_cleanup_evidence_artifacts(journal)
        except DraftError as error:
            # 共享分类的领域错误按原 code/path 生成 CheckIssue（M2：稳定诊断，不泄漏
            # 原始异常）；错误路径若在根内转根内相对，否则用预先计算的 evidence 路径
            # （L1：机器协议 path 不得依赖临时根）。
            error_path = error.paths[0] if error.paths else None
            if error_path is not None:
                try:
                    path = error_path.relative_to(root)
                except ValueError:
                    path = evidence_relative
            else:
                path = evidence_relative
            issues.append(
                CheckIssue(code=error.code, severity=IssueSeverity.ERROR, path=path, line=None)
            )
        except OSError:
            issues.append(_error(CheckCode.TRASH_PACKAGE_CORRUPT, evidence_relative))
        else:
            if classified is not None:
                final, pending, quarantine, same_pending, same_quarantine = classified
                if cleanup_evidence_protocol_corrupt(
                    final=final,
                    pending=pending,
                    quarantine=quarantine,
                    final_pending_same_node=same_pending,
                    final_quarantine_same_node=same_quarantine,
                ):
                    issues.append(_error(CheckCode.TRASH_PACKAGE_CORRUPT, evidence_relative))


def _is_valid_operation_id_name(name: str) -> bool:
    """operation 目录名是否为合法 operation id（owner 未知事实只对合法 id 记录）。"""
    from draft.operations import validate_operation_id

    try:
        validate_operation_id(name)
    except DraftError:
        return False
    return True


def _build_operation_index(
    root: Path,
    listing: InternalDirectoryListing,
    issues: list[CheckIssue],
    *,
    locked_operation: str | None,
    lock_known: bool,
) -> OperationCheckIndex:
    """第一遍稳定扫描：解析 journal 放 journals，不可读/不可解析放 unresolved_ids。

    已知非法形状（普通文件/链接/非合法 id 目录）由形状检查报告，不当作 I/O unknown；
    只有合法 id 且无法分类/读取的操作目录才是"owner 事实未知"。返回的索引供 trash
    tree 复用，不再二次 read_journal 建立第二份不一致事实（round-13 M1）。
    """
    from draft.observations import EntryKind
    from draft.operations import classify_node_or_error, read_optional_journal

    journals: dict[str, Journal] = {}
    unresolved: set[str] = set()
    empty_residues: set[str] = set()
    if listing.state is not InternalDirectoryState.COMPLETE:
        return OperationCheckIndex(
            listing_state=listing.state,
            journals=journals,
            unresolved_ids=frozenset(),
            locked_operation=locked_operation,
            lock_known=lock_known,
            empty_residue_ids=frozenset(),
        )
    for entry in listing.entries:
        relative = entry.relative_to(root)
        try:
            kind = classify_node_or_error(
                entry, code=CheckCode.OPERATION_JOURNAL_CORRUPT.value, code_path=entry
            )
        except DraftError as exc:
            # 分类失败（EACCES/EIO）：无法判断节点类型，保守记录为未知 owner 事实。
            issues.append(
                CheckIssue(code=exc.code, severity=IssueSeverity.ERROR, path=relative, line=None)
            )
            if _is_valid_operation_id_name(entry.name):
                unresolved.add(entry.name)
            continue
        if kind is EntryKind.SYMLINK:
            issues.append(_error(CheckCode.PATH_SYMLINK_ESCAPE, relative))
            continue
        if kind is not EntryKind.DIRECTORY:
            issues.append(_error(CheckCode.INTERNAL_UNEXPECTED_ENTRY, relative))
            continue
        journal_path = operation_journal_path(root, entry.name)
        pending_path = journal_path.with_name("journal.json.pending")
        try:
            journal = read_optional_journal(journal_path)
            pending = read_optional_journal(pending_path)
            if journal is None and pending is None:
                try:
                    with os.scandir(entry) as iterator:
                        member_names = tuple(item.name for item in iterator)
                except OSError:
                    member_names = ("<unavailable>",)
                is_empty_residue = is_empty_allocation_residue(set(member_names), None)
                if is_empty_residue and _is_valid_operation_id_name(entry.name):
                    empty_residues.add(entry.name)
                    continue
                raise DraftError(CheckCode.OPERATION_INCONSISTENT_STATE.value, journal_path)
            if pending is not None:
                validate_journal_transition(journal, pending, path=journal_path)
            # A pending journal is the effective read-only snapshot.  It is retained in the
            # directory facts below, but checker never resolves or removes it.
            effective = pending if pending is not None else journal
            assert effective is not None
            if effective.operation_id != entry.name:
                raise DraftError(CheckCode.OPERATION_JOURNAL_CORRUPT.value, journal_path)
        except DraftError as error:
            # 空 allocation residue 已在正常缺 journal 分支被识别。其余读取/解析错误
            # 保持 raw journal 的稳定诊断，不能被目录成员分类覆盖。
            issues.append(
                CheckIssue(
                    code=error.code,
                    severity=IssueSeverity.ERROR,
                    path=(error.paths[0] if error.paths else journal_path).relative_to(root),
                    line=None,
                    details=error.details,
                )
            )
            # Pending is an observable directory fact even when its bytes are invalid or its
            # node kind is wrong.  The effective index error must not hide the residual entry.
            try:
                pending_kind = classify_node_or_error(
                    pending_path,
                    code=CheckCode.OPERATION_JOURNAL_CORRUPT.value,
                    code_path=pending_path,
                )
            except DraftError as pending_error:
                issues.append(
                    CheckIssue(
                        code=pending_error.code,
                        severity=IssueSeverity.ERROR,
                        path=(
                            pending_error.paths[0] if pending_error.paths else pending_path
                        ).relative_to(root),
                        line=None,
                    )
                )
            else:
                if pending_kind is not EntryKind.MISSING:
                    issues.append(
                        _error(
                            CheckCode.INTERNAL_UNEXPECTED_ENTRY,
                            pending_path.relative_to(root),
                        )
                    )
            if _is_valid_operation_id_name(entry.name):
                unresolved.add(entry.name)
            continue
        journals[entry.name] = effective
    return OperationCheckIndex(
        listing_state=listing.state,
        journals=journals,
        unresolved_ids=frozenset(unresolved),
        locked_operation=locked_operation,
        lock_known=lock_known,
        empty_residue_ids=frozenset(empty_residues),
    )


def _check_operation_state(root: Path) -> list[CheckIssue]:
    """Read-only diagnostics for lock and journal states; never mutates anything."""
    from draft.operations import read_lock

    issues: list[CheckIssue] = []
    operations = root / INTERNAL_DIR / "operations"
    lock_path = Path(INTERNAL_DIR) / "operation.lock"
    lock_known = True
    try:
        locked_operation = read_lock(root)
    except DraftError:
        issues.append(_error(CheckCode.OPERATION_JOURNAL_CORRUPT, lock_path))
        locked_operation = None
        lock_known = False

    # 一次扫描建立 operation 事实索引（round-13 M1）：journal 解析成功放 journals，
    # 不可读/不可解析放 unresolved_ids；trash tree 只消费同一份索引，不再二次重读。
    # 锁存在时仍扫描全部操作目录与 trash tree（round-12 H3）：锁只影响诊断/上下文，
    # 不得成为全局 early return。解析/分类失败的目录由索引构建报告损坏。
    listing = _list_internal_directory(
        root, operations, code=CheckCode.OPERATION_JOURNAL_CORRUPT, issues=issues
    )
    index = _build_operation_index(
        root, listing, issues, locked_operation=locked_operation, lock_known=lock_known
    )
    # R/T 图与 recovery 共用同一份全图分类优先级；checker 只投影稳定错误，不产生副作用。
    for operation_id, journal in sorted(index.journals.items()):
        if journal.kind not in (OperationKind.RESTORE, OperationKind.TRASH):
            continue
        try:
            validate_restore_trash_relations(index.journals, operation_id=operation_id)
        except DraftError as exc:
            issues.append(
                CheckIssue(
                    code=exc.code,
                    severity=IssueSeverity.ERROR,
                    path=operation_journal_path(root, operation_id).relative_to(root),
                    line=None,
                    details=exc.details,
                )
            )
    if locked_operation is not None:
        locked_journal = index.journals.get(locked_operation)
        if locked_journal is None:
            if (
                locked_operation not in index.unresolved_ids
                and locked_operation not in index.empty_residue_ids
            ):
                # 锁指向的操作目录是已知非法形状（普通文件/链接/无 journal 目录）；
                # 不可读 journal 已在索引构建时按 journal 路径报告。
                issues.append(_error(CheckCode.OPERATION_JOURNAL_CORRUPT, lock_path))
            if locked_operation in index.empty_residue_ids:
                issues.append(
                    _error(CheckCode.OPERATION_RECOVERY_REQUIRED, lock_path, None, locked_operation)
                )
        else:
            # 有锁操作目录仍校验内部条目形状（回归 H4）：持锁时完成清理前可能有
            # originals/staged/attempt/evidence；锁持有者角色 ACTIVE 使用完整允许集，
            # 但未知条目与错误 evidence 必须可见。锁目录只检查一次，不重复报告。
            locked_entry = operations / locked_operation
            _check_operation_directory_entries(
                root,
                locked_entry,
                locked_journal,
                issues,
                role=operation_directory_role(locked_operation, index),
            )
            issues.append(
                _error(CheckCode.OPERATION_RECOVERY_REQUIRED, lock_path, None, locked_operation)
            )

    for operation_id, journal in sorted(index.journals.items()):
        if operation_id == locked_operation:
            continue  # 锁目录已在上方检查一次，不重复报告。
        journal_path = operation_journal_path(root, operation_id)
        relative = journal_path.relative_to(root)
        phase = journal.phase
        # 操作目录也按 phase/三值角色校验内部条目（round-14 M1）：终态残留/随机
        # pending/错误 evidence 可见（回归 H4）；cleanup owner T 允许 evidence 并运行
        # 联合分类（round-12 H3）；lock/R 事实缺失的 UNKNOWN 不因登记材料误报残留。
        _check_operation_directory_entries(
            root,
            operations / operation_id,
            journal,
            issues,
            role=operation_directory_role(operation_id, index),
        )
        if phase is OperationPhase.ALLOCATING:
            issues.append(_review(CheckCode.OPERATION_ORPHAN_ALLOCATING, relative))
        elif phase in _MID_WRITE_PHASES:
            issues.append(
                _error(CheckCode.OPERATION_INCONSISTENT_STATE, relative, None, phase.value)
            )
        elif phase in (
            OperationPhase.TRASH_HANDOFF_SUCCEEDED,
            OperationPhase.TRASH_PURGE_COMMITTED,
        ):
            # 两类提交都必须持有匹配写锁；无锁出现即状态损坏。
            issues.append(
                _error(CheckCode.OPERATION_INCONSISTENT_STATE, relative, None, phase.value)
            )
        elif phase in (OperationPhase.COMPLETED, OperationPhase.ROLLED_BACK):
            pass  # 终态审计事实，原样保留。
        elif phase is OperationPhase.TRASH_RETAINED:
            issues.extend(_check_trash_retained(root, journal_path, journal, relative))
        elif phase is OperationPhase.TRASH_HANDOFF_PENDING:
            issues.extend(_check_trash_handoff_pending(root, journal_path, journal, relative))
    _check_trash_tree(root, issues, index=index)
    return issues


def _check_trash_tree(
    root: Path,
    issues: list[CheckIssue],
    *,
    index: OperationCheckIndex,
) -> None:
    """闭合 .draft/trash 树形协议（candidate 与 registered 共享）：

    ``.draft/trash/`` 只允许 ``outgoing/``，``outgoing/`` 只允许合法 operation_id
    包目录；包所有权由纯 ``package_ownership_decision`` 三值判定（round-13 M1）：
    只有 ORPHAN 才报 internal.unexpected_entry，UNKNOWN 不新增码、保留导致未知的既有
    operation/journal/lock 诊断。包自身的非法名字、节点类型和符号链接形状不依赖 owner
    事实，必须继续报告。全部枚举/分类走稳定边界（M2），不可读子树报告一次稳定诊断后
    继续扫描独立子树。
    """
    from draft.observations import EntryKind
    from draft.operations import classify_node_or_error, validate_operation_id
    from draft.trash_package import OUTGOING_RELATIVE

    trash_listing = _list_internal_directory(
        root,
        root / INTERNAL_DIR / "trash",
        code=CheckCode.INTERNAL_UNEXPECTED_ENTRY,
        issues=issues,
    )
    if trash_listing.state is InternalDirectoryState.COMPLETE:
        for entry in trash_listing.entries:
            if entry.name == "outgoing":
                continue
            relative = entry.relative_to(root)
            try:
                kind = classify_node_or_error(
                    entry, code=CheckCode.INTERNAL_UNEXPECTED_ENTRY.value, code_path=entry
                )
            except DraftError as exc:
                issues.append(
                    CheckIssue(
                        code=exc.code, severity=IssueSeverity.ERROR, path=relative, line=None
                    )
                )
                continue
            if kind is EntryKind.SYMLINK:
                issues.append(_error(CheckCode.PATH_SYMLINK_ESCAPE, relative))
            else:
                issues.append(_error(CheckCode.INTERNAL_UNEXPECTED_ENTRY, relative))
    outgoing = root / OUTGOING_RELATIVE
    outgoing_listing = _list_internal_directory(
        root, outgoing, code=CheckCode.INTERNAL_UNEXPECTED_ENTRY, issues=issues
    )
    if outgoing_listing.state is not InternalDirectoryState.COMPLETE:
        return
    for package in outgoing_listing.entries:
        relative = package.relative_to(root)
        try:
            kind = classify_node_or_error(
                package, code=CheckCode.INTERNAL_UNEXPECTED_ENTRY.value, code_path=package
            )
        except DraftError as exc:
            issues.append(
                CheckIssue(code=exc.code, severity=IssueSeverity.ERROR, path=relative, line=None)
            )
            continue
        if kind is EntryKind.SYMLINK:
            issues.append(_error(CheckCode.PATH_SYMLINK_ESCAPE, relative))
            continue
        if kind is not EntryKind.DIRECTORY:
            issues.append(_error(CheckCode.INTERNAL_UNEXPECTED_ENTRY, relative))
            continue
        try:
            validate_operation_id(package.name)
        except DraftError:
            issues.append(_error(CheckCode.INTERNAL_UNEXPECTED_ENTRY, relative))
            continue
        if package_ownership_decision(package.name, index) is PackageOwnership.ORPHAN:
            issues.append(_error(CheckCode.INTERNAL_UNEXPECTED_ENTRY, relative))


_MID_WRITE_PHASES = (
    OperationPhase.PREPARED,
    OperationPhase.APPLYING,
    OperationPhase.VALIDATING,
    OperationPhase.ROLLING_BACK,
)


def _deadline_issue(journal: Journal, relative: Path) -> CheckIssue | None:
    """期限字段缺失/损坏即 ERROR：检查器必须能证明内部状态可恢复。"""
    try:
        TrashDeadlines.parse(journal.metadata)
    except DraftError:
        return _error(CheckCode.TRASH_DEADLINES_INVALID, relative, None, journal.operation_id)
    return None


def _check_trash_retained(
    root: Path, journal_path: Path, journal: Journal, relative: Path
) -> list[CheckIssue]:
    """trash_retained 诊断：期限与包有效即 INFO；任一无效即 ERROR。到期但未推进仍为合法 INFO。"""
    if journal.kind is not OperationKind.TRASH:
        return [_error(CheckCode.OPERATION_INCONSISTENT_STATE, relative, None, journal.phase.value)]
    deadline_issue = _deadline_issue(journal, relative)
    if deadline_issue is not None:
        return [deadline_issue]
    package_issue = _trash_package_issue(root, journal_path, journal)
    if package_issue is not None:
        return [package_issue]
    return [_info(CheckCode.TRASH_RETAINED, relative, journal.operation_id)]


def _check_trash_handoff_pending(
    root: Path, journal_path: Path, journal: Journal, relative: Path
) -> list[CheckIssue]:
    """trash_handoff_pending 诊断：期限有效且失败记录有效为 WARNING；其余为 ERROR。"""
    if journal.kind is not OperationKind.TRASH:
        return [_error(CheckCode.OPERATION_INCONSISTENT_STATE, relative, None, journal.phase.value)]
    deadline_issue = _deadline_issue(journal, relative)
    if deadline_issue is not None:
        return [deadline_issue]
    package_issue = _trash_package_issue(root, journal_path, journal)
    if package_issue is not None:
        return [package_issue]
    if read_handoff_claim(journal.metadata) is not None or has_handoff_failure(journal.metadata):
        return [_warning(CheckCode.TRASH_HANDOFF_PENDING, relative, journal.operation_id)]
    return [_error(CheckCode.TRASH_PENDING_UNEXPLAINED, relative, None, journal.operation_id)]


def _conclusions_unexpected(resolved: Path) -> bool:
    """not_generated 状态下磁盘是否意外出现普通结论页文件。"""
    candidate = resolved / CONCLUSIONS_PAGE
    return candidate.is_file() and not candidate.is_symlink()


def _check_conclusions_product(
    resolved: Path, graph: DraftGraph, state: ConclusionsState
) -> list[CheckIssue]:
    """结论机器产物的结构检查（规格 §12.6）。

    - ``not_generated`` 时意外出现 ``conclusions.md``；
    - ``generated`` 时结论页固定形状损坏；
    - 根导航结论链接缺失、重复、位置或目标错误。
    """
    from draft.conclusions import (
        is_conclusions_document,
        is_conclusions_nav_canonical,
        parse_yaml_conclusions,
        read_yaml_conclusions_navigation,
    )

    issues: list[CheckIssue] = []
    yaml = graph.page_protocol is WikiPageProtocol.YAML
    index = graph.pages.get(ROOT_PAGE)
    if state is ConclusionsState.NOT_GENERATED:
        if _conclusions_unexpected(resolved):
            issues.append(_error(CheckCode.CONCLUSIONS_UNEXPECTED_FILE, CONCLUSIONS_PAGE, None))
        if yaml and index is not None:
            try:
                unexpected = bool(read_yaml_conclusions_navigation(index.text, resolved).entries)
            except DraftError:
                unexpected = False  # 栏目结构问题已由页面导航检查报告。
            if unexpected:
                issues.append(
                    _error(
                        CheckCode.NAVIGATION_INVALID,
                        ROOT_PAGE,
                        None,
                        NavigationReason.CONCLUSIONS_ENTRY_INVALID,
                    )
                )
        return issues
    document = graph.pages.get(CONCLUSIONS_PAGE)
    if document is not None:
        valid = (
            parse_yaml_conclusions(document.text, resolved) is not None
            if yaml
            else is_conclusions_document(document, resolved)
        )
        if not valid:
            issues.append(_error(CheckCode.CONCLUSIONS_SHAPE_INVALID, CONCLUSIONS_PAGE, None))
    if index is not None:
        if yaml:
            try:
                valid_nav = read_yaml_conclusions_navigation(index.text, resolved).canonical
            except DraftError:
                valid_nav = False
        else:
            valid_nav = is_conclusions_nav_canonical(index.text, resolved)
        if not valid_nav:
            issues.append(
                _error(
                    CheckCode.NAVIGATION_INVALID,
                    ROOT_PAGE,
                    None,
                    NavigationReason.CONCLUSIONS_ENTRY_INVALID,
                )
                if yaml
                else _error(CheckCode.CONCLUSIONS_NAVIGATION_INVALID, ROOT_PAGE, None)
            )
    return issues


def _conclusions_state(state: MarkerState | None) -> ConclusionsState | None:
    """所有权状态；marker 缺失/无效时为 None（不在此处报错，由加载期 marker issue 报告）。"""
    if state is None:
        return None
    return state.conclusions_state


def _conclusions_required(state: MarkerState | None) -> bool:
    """conclusions.md 是否必须存在：标记有效时由所有权状态决定。

    标记缺失/无效时不在此处要求；对应诊断由加载期 marker issue 报告。
    """
    return state is not None and state.conclusions_state is ConclusionsState.GENERATED


_ALLOWED_INTERNAL_ENTRIES = frozenset(
    {
        MARKER_PATH,
        Path(INTERNAL_DIR) / "operation.lock",
        Path(INTERNAL_DIR) / "operations",
        Path(INTERNAL_DIR) / "trash",
        Path(INTERNAL_DIR) / "link-index.json",
        Path(INTERNAL_DIR) / "link-index-rebuild-required.flag",
    }
)

# 内部协议目录：operations 与 trash 必须是目录，普通文件是非法形状。
_ALLOWED_INTERNAL_DIRECTORIES = frozenset(
    {
        Path(INTERNAL_DIR) / "operations",
        Path(INTERNAL_DIR) / "trash",
    }
)

# 内部协议普通文件：只允许普通文件，目录/其他异常节点是非法形状（spec §10 flag 语义）。
_ALLOWED_INTERNAL_FILES = frozenset(
    {
        Path(INTERNAL_DIR) / "link-index.json",
        Path(INTERNAL_DIR) / "link-index-rebuild-required.flag",
    }
)


def _check_internal_namespace(resolved: Path) -> list[CheckIssue]:
    """受管内部命名空间检查：candidate 与 registered 共享同一协议（规格 §5.4）。

    ``.draft/`` 顶层只允许 marker、operation.lock、operations 与 trash；未登记条目
    统一报告 internal.unexpected_entry。已知目录内部的非法形状由更具体的检查码报告，
    不在此处猜测。
    """
    issues: list[CheckIssue] = []
    internal = resolved / INTERNAL_DIR
    listing = _list_internal_directory(
        resolved, internal, code=CheckCode.INTERNAL_UNEXPECTED_ENTRY, issues=issues
    )
    if listing.state is not InternalDirectoryState.COMPLETE:
        return issues  # 缺失正常；普通文件/链接/不可读已由 helper 报告。
    from draft.observations import EntryKind
    from draft.operations import classify_node_or_error

    for entry in listing.entries:
        relative = entry.relative_to(resolved)
        try:
            kind = classify_node_or_error(
                entry, code=CheckCode.INTERNAL_UNEXPECTED_ENTRY.value, code_path=entry
            )
        except DraftError:
            # 分类失败（EACCES/EIO）：稳定根内相对诊断，不泄漏原始异常（M2），
            # 也不把不可读解释成缺失/错误节点类型。
            issues.append(_error(CheckCode.INTERNAL_UNEXPECTED_ENTRY, relative))
            continue
        if relative not in _ALLOWED_INTERNAL_ENTRIES:
            issues.append(_error(CheckCode.INTERNAL_UNEXPECTED_ENTRY, relative))
        elif kind is EntryKind.SYMLINK:
            issues.append(_error(CheckCode.PATH_SYMLINK_ESCAPE, relative))
        elif relative in _ALLOWED_INTERNAL_DIRECTORIES and kind is not EntryKind.DIRECTORY:
            # operations/trash 必须是目录：普通文件是内部命名空间非法形状。
            issues.append(_error(CheckCode.INTERNAL_UNEXPECTED_ENTRY, relative))
        elif relative in _ALLOWED_INTERNAL_FILES and kind is not EntryKind.FILE:
            # rebuild flag 只允许普通文件：目录/其他异常节点是内部状态错误（spec §10）。
            issues.append(_error(CheckCode.INTERNAL_UNEXPECTED_ENTRY, relative))
    return issues


# 已由 operation-state pass 报告的稳定状态错误：机会式维护失败不重复投影（spec §16
# 检查决策表只要求 operation error 出现一次；重复诊断会污染 code_counts 与 adopt
# 阻断判定）。维护新引入的耐久失败与制品矛盾不在此集合，由投影函数报告。
_INDEX_MAINTENANCE_PRE_REPORTED = frozenset(
    {
        CheckCode.OPERATION_JOURNAL_CORRUPT.value,
        CheckCode.OPERATION_JOURNAL_VERSION_UNSUPPORTED.value,
        CheckCode.OPERATION_RECOVERY_REQUIRED.value,
        CheckCode.PATH_SYMLINK_ESCAPE.value,
        CheckCode.INTERNAL_UNEXPECTED_ENTRY.value,
    }
)


def _project_index_maintenance_error(exc: DraftError) -> tuple[CheckIssue, ...]:
    """把维护失败投影为稳定 error issue（spec §16），不泄漏内部路径或异常文本。"""
    if exc.code in _INDEX_MAINTENANCE_PRE_REPORTED:
        return ()
    path = exc.paths[0] if exc.paths else None
    return (CheckIssue(code=exc.code, severity=IssueSeverity.ERROR, path=path, line=None),)


def check_link_index_maintenance(
    root: Path,
    graph: DraftGraph,
    root_state: RootState,
    *,
    marker_state: MarkerState | None = None,
) -> tuple[CheckIssue, ...]:
    """机会式维护并投影稳定 warning/error issue（spec §14/§16 检查决策表）。

    fresh（严格扫描证明磁盘索引当前）返回空；维护记录降级时投影对应 warning；
    journal 耐久失败与制品矛盾投影 error。调用方已持有同根图事实，seed 复用本次
    已解析页面，不新建第二套扫描。
    """
    from draft.link_index_maintenance import (
        commit_link_index_update,
        prepare_link_index_update,
    )
    from draft.query import known_documents_from_graph

    try:
        prepared = prepare_link_index_update(
            root, known_documents=known_documents_from_graph(root, graph), marker_state=marker_state
        )
        if prepared.scan is None and not prepared.requires_rebuild:
            return ()  # fresh：无需维护，无索引 issue。
        result = commit_link_index_update(root, prepared, root_state=root_state)
    except DraftError as exc:
        return _project_index_maintenance_error(exc)
    return tuple(
        CheckIssue(code=warning.code, severity=IssueSeverity.WARNING, path=None, line=None)
        for warning in result.warnings
    )


def check_draft(
    root: Path,
    *,
    include_operation_state: bool = True,
    marker_state: MarkerState | None = None,
    maintain_index: bool = False,
    page_edits: Mapping[Path, str] | None = None,
) -> CheckReport:
    from draft.graph import read_marker

    resolved = resolve_draft_root(root)
    # marker 事实单次读取：缺省时本函数读取一次并贯穿全部消费者；调用方已持有
    # 同根状态时必须传入，本函数不再读取（与 load_graph_tolerant 同一不变量）。
    state = marker_state
    if state is None:
        # marker 损坏记为 issue 由 tolerant 加载报出，此处不重复报错。
        with suppress(DraftError):
            state = read_marker(resolved)
    layout: list[CheckIssue] = []
    for required in (ROOT_PAGE,):
        candidate = resolved / required
        if not candidate.is_file() or candidate.is_symlink():
            layout.append(
                _error(
                    CheckCode.ROOT_MISSING_FILE,
                    None,
                    None,
                    RootMissingKind.FILE.value,
                    required.as_posix(),
                )
            )
    # conclusions.md 只在所有权为 generated 时要求存在；not_generated 允许缺失。
    conclusions_required = _conclusions_required(state)
    if conclusions_required:
        candidate = resolved / CONCLUSIONS_PAGE
        if not candidate.is_file() or candidate.is_symlink():
            layout.append(
                _error(
                    CheckCode.ROOT_MISSING_FILE,
                    None,
                    None,
                    RootMissingKind.FILE.value,
                    CONCLUSIONS_PAGE.as_posix(),
                )
            )
    pages_dir = resolved / "pages"
    if not pages_dir.is_dir() or pages_dir.is_symlink():
        layout.append(
            _error(
                CheckCode.ROOT_MISSING_FILE, None, None, RootMissingKind.DIRECTORY.value, "pages"
            )
        )

    result = load_graph_tolerant(resolved, marker_state=state, page_edits=page_edits)

    ordered: list[CheckIssue] = []
    ordered.extend(sorted(layout, key=_sort_key))
    ordered.extend(sorted(_load_issues_in(result.issues, _LOAD_MARKER_ISSUES), key=_sort_key))
    # candidate 与 registered 共享操作日志、锁、trash 与结论所有权检查。
    if include_operation_state:
        ordered.extend(sorted(_check_operation_state(resolved), key=_sort_key))
    ordered.extend(sorted(_load_issues_in(result.issues, _LOAD_PAGE_ISSUES), key=_sort_key))
    # 所有权为 generated 时，结论页自身的断链/无效链接是允许过时的机器列表事实，不报错。
    if conclusions_required:
        link_issues = [
            issue
            for issue in _load_issues_in(result.issues, _LOAD_LINK_ISSUES)
            if issue.path != CONCLUSIONS_PAGE
        ]
        ordered.extend(sorted(link_issues, key=_sort_key))
    else:
        ordered.extend(sorted(_load_issues_in(result.issues, _LOAD_LINK_ISSUES), key=_sort_key))
    ordered.extend(sorted(_load_issues_in(result.issues, None), key=_sort_key))
    ordered.extend(check_graph(result.graph).issues)
    ordered.extend(sorted(_check_internal_namespace(resolved), key=_sort_key))
    conclusions_state = _conclusions_state(state)
    if conclusions_state is ConclusionsState.NOT_GENERATED and _conclusions_unexpected(resolved):
        # not_generated 时意外出现的 conclusions.md 不是普通受管理页面：只报告
        # conclusions.unexpected_file，不把它的普通页面诊断（缺父主题/不可达等）当作噪声。
        ordered = [issue for issue in ordered if issue.path != CONCLUSIONS_PAGE]
    if conclusions_state is not None:
        ordered.extend(
            sorted(
                _check_conclusions_product(resolved, result.graph, conclusions_state),
                key=_sort_key,
            )
        )
    # 机会式维护：check/adopt 预检查入口触发；init 与内部验证检查保持只读（spec §14）。
    # marker 无效时 root_state 未知，不做维护。
    if maintain_index and state is not None and page_edits is None:
        ordered.extend(
            sorted(
                check_link_index_maintenance(
                    resolved, result.graph, state.root_state, marker_state=state
                ),
                key=_sort_key,
            )
        )
    return CheckReport(issues=tuple(ordered))
