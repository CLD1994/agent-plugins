"""页面状态与关系元数据的幂等修改与最终图验证。"""

from __future__ import annotations

import unicodedata
from dataclasses import replace
from pathlib import Path

from draft.errors import DraftError
from draft.graph import DraftGraph, MarkerSnapshot, WikiPageProtocol, read_managed_page
from draft.markdown import locate_status_value_span, rewrite_link_destinations
from draft.models import (
    FileMutation,
    MutationKind,
    OperationKind,
    OperationPhase,
    OperationPlan,
    OperationResult,
    PageDocument,
    Relation,
    StatusCode,
    StatusValue,
)
from draft.observations import (
    EMPTY_OBSERVATIONS,
    ObservationManifest,
    file_digest_observation,
    marker_observation,
)
from draft.operations import operation_protocol_metadata, sha256_bytes
from draft.plan_effects import PlanAction, PlanEffect
from draft.vocabulary import (
    EditableRelationCode,
    RelationCode,
    relation_label,
    status_label,
)


def _target_marker_observations(
    page: Path, page_digest: str, marker: MarkerSnapshot
) -> ObservationManifest:
    """status set 的自有事实闭包：目标页（实际字节摘要）与 marker 所有权（round-15 H1）。

    marker 观察由调用方持有的 snapshot 直接生成，不访问 marker 文件系统路径。
    """
    return ObservationManifest(
        entries=(file_digest_observation(page, page_digest), marker_observation(marker))
    )


def _require_status_note(explanation: str | None) -> None:
    if explanation is not None and any(
        character in ("\r", "\n") or unicodedata.category(character).startswith("C")
        for character in explanation
    ):
        raise DraftError("status.invalid_note")


def replace_page_status(
    protocol: WikiPageProtocol,
    page: Path,
    text: str,
    code: StatusCode,
    explanation: str | None,
) -> str:
    """按 Wiki 登记选定的格式修改状态字段；不改正文。"""
    if protocol is WikiPageProtocol.BLOCKQUOTE:
        return replace_status(text, code, explanation)

    from draft.frontmatter import parse_frontmatter, rewrite_frontmatter

    _require_status_note(explanation)
    current = parse_frontmatter(text, page)
    if current.metadata is None:
        first = current.diagnostics[0]
        raise DraftError(first.code, page, details=first.details, line=first.line)
    note = current.metadata.note if explanation is None else (explanation or None)
    if current.metadata.status == StatusValue(code, note):
        return text
    metadata = replace(current.metadata, status=StatusValue(code, note))
    return rewrite_frontmatter(text, page, metadata)


def replace_status(text: str, code: StatusCode, explanation: str | None) -> str:
    """替换状态值；explanation 为 None 时保留，为空字符串时清除。"""
    _require_status_note(explanation)
    span = locate_status_value_span(text)
    current = text[span.start : span.end]
    inner = current[1:-1]
    has_explanation = "：" in inner
    old_explanation = inner.split("：", 1)[1] if has_explanation else None
    if explanation is not None:
        new_inner = f"{status_label(code)}：{explanation}" if explanation else status_label(code)
    elif has_explanation:
        new_inner = f"{status_label(code)}：{old_explanation}"
    else:
        new_inner = status_label(code)
    replacement = f"`{new_inner}`"
    return rewrite_link_destinations(text, {span: replacement})


def append_machine_relation(text: str, code: RelationCode, target: Path, *, source: Path) -> str:
    """在开头机器区域末尾插入一条引用关系行。"""
    from draft.markdown import parse_page
    from draft.paths import relative_markdown_destination

    document = parse_page(source, text)
    machine_lines = _machine_line_spans(text, document)
    if not machine_lines:
        raise DraftError("relation.machine_block_missing")
    _last_start, _last_end = machine_lines[-1]
    lines = text.split("\n")
    anchor_line = text[:_last_end].count("\n")
    label = relation_label(code)
    relative = relative_markdown_destination(document.path, target, None)
    entry = f"> {label}：[{label}]({relative})"
    lines.insert(anchor_line + 1, entry)
    return "\n".join(lines)


def _set_relation_presence(
    graph: DraftGraph,
    text: str,
    code: RelationCode,
    target: Path,
    *,
    source: Path,
    present: bool,
) -> str:
    if graph.page_protocol is WikiPageProtocol.BLOCKQUOTE:
        edit = append_machine_relation if present else remove_machine_relation
        return edit(text, code, target, source=source)

    from draft.frontmatter import FrontmatterRelationValue, parse_frontmatter, rewrite_frontmatter

    current = parse_frontmatter(text, source)
    if current.metadata is None:
        first = current.diagnostics[0]
        raise DraftError(first.code, source, details=first.details, line=first.line)
    relations: tuple[FrontmatterRelationValue, ...] = current.metadata.relations
    matches = tuple(
        relation for relation in relations if (relation.code, relation.target) == (code, target)
    )
    if bool(matches) == present:
        return text
    updated = (
        (*relations, FrontmatterRelationValue(code, target))
        if present
        else tuple(relation for relation in relations if relation not in matches)
    )
    return rewrite_frontmatter(text, source, current.metadata, relations=updated)


def _has_declared_relation(
    graph: DraftGraph, source: Path, code: RelationCode, target: Path
) -> bool:
    if graph.page_protocol is WikiPageProtocol.YAML:
        return any(
            relation.target == target and relation.code is code
            for relation in graph.yaml_metadata[source].relations
        )
    return any(
        relation.code is code and _resolves_to_page(graph, source, relation, target)
        for relation in graph.pages[source].relations
    )


def _has_other_replacement(graph: DraftGraph, target: Path, excluded: Path) -> bool:
    if graph.page_protocol is WikiPageProtocol.YAML:
        return any(
            relation.target != excluded and relation.code is RelationCode.SUPERSEDED_BY
            for relation in graph.yaml_metadata[target].relations
        )
    return any(
        relation.code is RelationCode.SUPERSEDED_BY
        and not _resolves_to_page(graph, target, relation, excluded)
        for relation in graph.pages[target].relations
    )


def _machine_line_spans(text: str, document: PageDocument) -> list[tuple[int, int]]:
    """返回机器块内所有非空引用行的 (start, end) 跨度。"""
    spans: list[tuple[int, int]] = []
    for relation in document.relations:
        whole = relation.link.whole_span
        line_start = text.rfind("\n", 0, whole.start) + 1
        line_end = text.find("\n", whole.end)
        if line_end == -1:
            line_end = len(text)
        spans.append((line_start, line_end))
    return spans


def remove_machine_relation(text: str, code: RelationCode, target: Path, *, source: Path) -> str:
    """删除完整引用关系行（含其空引用行）；不删除正文中目标相同的普通链接。"""
    from draft.graph import resolve_local_destination
    from draft.markdown import parse_page, rewrite_link_destinations
    from draft.models import SourceSpan

    document = parse_page(source, text)
    edits: dict[SourceSpan, str] = {}
    for relation in document.relations:
        if relation.code.value != code.value:
            continue
        try:
            resolved, _anchor = resolve_local_destination(
                document.path, relation.link.destination, Path("/")
            )
        except DraftError:
            continue
        if resolved != target:
            continue
        # 删除整行引用关系：行首到行尾（含换行）。若该行是机器块内的引用行，
        # 把整行置空；如果因此留下孤立空引用行，一并删除由后续解析容忍。
        line_start = text.rfind("\n", 0, relation.link.whole_span.start) + 1
        line_end = text.find("\n", relation.link.whole_span.end)
        end = line_end + 1 if line_end != -1 else len(text)
        edits[SourceSpan(line_start, end)] = ""
    if not edits:
        return text
    return rewrite_link_destinations(text, edits)


def plan_set_status(
    root: Path,
    page: Path,
    code: StatusCode,
    *,
    note: str | None = None,
    clear_note: bool = False,
) -> OperationPlan:
    """构造状态修改计划；最终内存图验证通过才产生变更。

    candidate 根按操作级门禁：只拒绝目标页不可判定，不要求全根健康。
    """
    from draft.operation_facts import load_operation_facts
    from draft.paths import resolve_draft_root
    from draft.query import PAGE_NOT_FOUND

    if note is not None and clear_note:
        raise DraftError("status.note_conflict")
    resolved = resolve_draft_root(root)
    facts = load_operation_facts(resolved)
    graph = facts.graph
    if page in set(facts.blocking_paths):
        raise DraftError(PAGE_NOT_FOUND, page)
    document = graph.pages.get(page)
    if document is None:
        raise DraftError(PAGE_NOT_FOUND, page)
    if code is document.status.code and note is None and not clear_note:
        return OperationPlan(
            kind=OperationKind.STATUS_SET,
            root=resolved,
            mutations=(),
            root_state=facts.root_state,
            observations=EMPTY_OBSERVATIONS,
            effects=(),
        )

    if clear_note:
        explanation: str | None = ""
    else:
        explanation = note if note is not None else document.status.explanation
    new_text = replace_page_status(graph.page_protocol, page, document.text, code, explanation)
    if new_text == document.text:
        return OperationPlan(
            kind=OperationKind.STATUS_SET,
            root=resolved,
            mutations=(),
            root_state=facts.root_state,
            observations=EMPTY_OBSERVATIONS,
            effects=(),
        )

    _validate_final_status(graph.page_protocol, page, new_text)

    after = new_text.encode("utf-8")
    plan = OperationPlan(
        kind=OperationKind.STATUS_SET,
        root=resolved,
        mutations=(
            FileMutation(
                page,
                MutationKind.WRITE,
                graph.page_digest(page),
                sha256_bytes(after),
                after,
            ),
        ),
        root_state=facts.root_state,
        observations=_target_marker_observations(page, graph.page_digest(page), facts.marker),
        effects=(PlanEffect(action=PlanAction.MODIFY, path=page),),
        metadata=operation_protocol_metadata(graph.page_protocol),
    )
    return plan


def _validate_final_status(protocol: WikiPageProtocol, page: Path, new_text: str) -> None:
    """验证目标页最终状态：superseded 当且仅当声明 superseded_by。"""
    parsed = read_managed_page(protocol, page, new_text)
    document = parsed.document
    if document is None:
        first = parsed.issues[0]
        raise DraftError(first.code, page, details=first.details, line=first.line)
    declared = document.relations if parsed.metadata is None else parsed.metadata.relations
    declares_superseded_by = any(
        relation.code is RelationCode.SUPERSEDED_BY for relation in declared
    )
    if declares_superseded_by != (document.status.code is StatusCode.SUPERSEDED):
        raise DraftError("status.invalid_final_state", page)


def plan_add_relation(
    root: Path,
    source: Path,
    code: EditableRelationCode,
    target: Path,
) -> OperationPlan:
    """构造关系添加计划：depends_on 单向，supersedes/challenges 双向原子。

    candidate 根按操作级门禁：两端可判定即可，不要求全根健康。
    """
    from draft.operation_facts import load_operation_facts
    from draft.paths import resolve_draft_root
    from draft.query import PAGE_NOT_FOUND

    resolved = resolve_draft_root(root)
    facts = load_operation_facts(resolved)
    graph = facts.graph
    blocking = set(facts.blocking_paths)
    if source not in graph.pages or source in blocking:
        raise DraftError(PAGE_NOT_FOUND, source)
    if target not in graph.pages or target in blocking:
        raise DraftError(PAGE_NOT_FOUND, target)
    if source == target:
        raise DraftError("relation.self_reference", source)

    if code is EditableRelationCode.DEPENDS_ON:
        return _single_relation_plan(
            resolved,
            graph,
            source,
            EditableRelationCode.DEPENDS_ON,
            target,
            marker=facts.marker,
            observations=facts.observations,
        )
    if code is EditableRelationCode.CHALLENGES:
        return _pair_relation_plan(
            resolved,
            graph,
            source,
            EditableRelationCode.CHALLENGES,
            RelationCode.CHALLENGED_BY,
            target,
            marker=facts.marker,
            observations=facts.observations,
        )
    if code is EditableRelationCode.SUPERSEDES:
        return _supersedes_plan(
            resolved,
            graph,
            source,
            target,
            marker=facts.marker,
            observations=facts.observations,
        )
    raise DraftError("relation.unsupported", source)


def _reject_dependency_cycle(graph: DraftGraph, source: Path, target: Path) -> None:
    """添加 source->target 依赖后是否会形成环。"""
    if _would_form_cycle(graph, RelationCode.DEPENDS_ON, source, target):
        raise DraftError("relation.dependency_cycle", source)


def _reject_replacement_cycle(graph: DraftGraph, source: Path, target: Path) -> None:
    if _would_form_cycle(graph, RelationCode.SUPERSEDES, source, target):
        raise DraftError("relation.replacement_cycle", source)


def _would_form_cycle(graph: DraftGraph, code: RelationCode, source: Path, target: Path) -> bool:
    """把 source->target 新边加入现有图中，判断是否出现有向环。"""
    adjacency: dict[Path, set[Path]] = {path: set() for path in graph.pages}
    for src, dst, _line in graph.relations.get(code, ()):
        adjacency[src].add(dst)
    # 新边是 source → target：加入该边后是否出现有向环。
    adjacency[source].add(target)
    color: dict[Path, int] = {}
    for start in sorted(adjacency):
        if color.get(start, 0) != 0:
            continue
        color[start] = 1
        stack: list[tuple[Path, int]] = [(start, 0)]
        while stack:
            node, next_index = stack[-1]
            neighbors = sorted(adjacency.get(node, ()))
            if next_index < len(neighbors):
                stack[-1] = (node, next_index + 1)
                neighbor = neighbors[next_index]
                state = color.get(neighbor, 0)
                if state == 0:
                    color[neighbor] = 1
                    stack.append((neighbor, 0))
                elif state == 1:
                    return True
            else:
                color[node] = 2
                stack.pop()
    return False


def _single_relation_plan(
    root: Path,
    graph: DraftGraph,
    source: Path,
    code: EditableRelationCode,
    target: Path,
    *,
    marker: MarkerSnapshot,
    observations: ObservationManifest,
) -> OperationPlan:
    """单向关系添加：若已存在则幂等无变化。"""
    document = graph.pages[source]
    existing = _has_declared_relation(graph, source, RelationCode(code.value), target)
    if existing:
        return OperationPlan(
            kind=OperationKind.RELATION_ADD,
            root=root,
            mutations=(),
            root_state=marker.state.root_state,
            observations=EMPTY_OBSERVATIONS,
            effects=(),
        )
    if code is EditableRelationCode.DEPENDS_ON:
        _reject_dependency_cycle(graph, source, target)
    new_text = _set_relation_presence(
        graph, document.text, RelationCode(code.value), target, source=source, present=True
    )
    return _write_plan(
        root,
        OperationKind.RELATION_ADD,
        source,
        document.text,
        new_text,
        graph,
        marker=marker,
        observations=observations,
    )


def _pair_relation_plan(
    root: Path,
    graph: DraftGraph,
    source: Path,
    code: EditableRelationCode,
    reverse: RelationCode,
    target: Path,
    *,
    marker: MarkerSnapshot,
    observations: ObservationManifest,
) -> OperationPlan:
    """双向关系添加：补齐缺失的一边；双方都存在则幂等。"""
    src_doc = graph.pages[source]
    tgt_doc = graph.pages[target]
    forward = _has_declared_relation(graph, source, RelationCode(code.value), target)
    backward = _has_declared_relation(graph, target, RelationCode(reverse.value), source)
    edits: dict[Path, tuple[str, str]] = {}
    if not forward:
        edits[source] = (
            src_doc.text,
            _set_relation_presence(
                graph, src_doc.text, RelationCode(code.value), target, source=source, present=True
            ),
        )
    if not backward:
        edits[target] = (
            tgt_doc.text,
            _set_relation_presence(
                graph, tgt_doc.text, reverse, source, source=target, present=True
            ),
        )
    if not edits:
        return OperationPlan(
            kind=OperationKind.RELATION_ADD,
            root=root,
            mutations=(),
            root_state=marker.state.root_state,
            observations=EMPTY_OBSERVATIONS,
            effects=(),
        )
    return _multi_write_plan(
        root,
        OperationKind.RELATION_ADD,
        edits,
        graph,
        marker=marker,
        observations=observations,
    )


def _supersedes_plan(
    root: Path,
    graph: DraftGraph,
    source: Path,
    target: Path,
    *,
    marker: MarkerSnapshot,
    observations: ObservationManifest,
) -> OperationPlan:
    """取代：双向 supersedes/superseded_by + 目标状态 superseded。"""
    src_doc = graph.pages[source]
    tgt_doc = graph.pages[target]
    forward = _has_declared_relation(
        graph, source, RelationCode(RelationCode.SUPERSEDES.value), target
    )
    backward = _has_declared_relation(
        graph, target, RelationCode(RelationCode.SUPERSEDED_BY.value), source
    )
    target_retired = tgt_doc.status.code is StatusCode.SUPERSEDED
    # 完整关系的重试不重新判定历史；实际修改才需要来源已确认。
    if src_doc.status.code is not StatusCode.CONFIRMED and not (
        forward and backward and target_retired
    ):
        raise DraftError("relation.source_not_confirmed", source)

    edits: dict[Path, tuple[str, str]] = {}
    if not forward:
        _reject_replacement_cycle(graph, source, target)
        edits[source] = (
            src_doc.text,
            _set_relation_presence(
                graph, src_doc.text, RelationCode.SUPERSEDES, target, source=source, present=True
            ),
        )
    if not backward:
        tgt_new = _set_relation_presence(
            graph,
            tgt_doc.text,
            RelationCode.SUPERSEDED_BY,
            source,
            source=target,
            present=True,
        )
        edits[target] = (tgt_doc.text, tgt_new)
    # 目标状态改为 superseded（保留说明）。
    target_text = edits[target][1] if target in edits else tgt_doc.text
    if not target_retired:
        target_text = replace_page_status(
            graph.page_protocol,
            target,
            target_text,
            StatusCode.SUPERSEDED,
            tgt_doc.status.explanation,
        )
        edits[target] = (tgt_doc.text, target_text)
    if not edits:
        return OperationPlan(
            kind=OperationKind.RELATION_ADD,
            root=root,
            mutations=(),
            root_state=marker.state.root_state,
            observations=EMPTY_OBSERVATIONS,
            effects=(),
        )
    return _multi_write_plan(
        root,
        OperationKind.RELATION_ADD,
        edits,
        graph,
        marker=marker,
        observations=observations,
    )


def _resolves_to_page(graph: DraftGraph, source: Path, relation: Relation, target: Path) -> bool:
    from draft.graph import resolve_local_destination

    try:
        resolved, _anchor = resolve_local_destination(
            source,
            relation.link.destination,
            Path("/"),
        )
    except DraftError:
        return False
    return resolved == target


def _write_plan(
    root: Path,
    kind: OperationKind,
    path: Path,
    before: str,
    after: str,
    graph: DraftGraph,
    *,
    marker: MarkerSnapshot,
    observations: ObservationManifest,
) -> OperationPlan:
    return _multi_write_plan(
        root,
        kind,
        {path: (before, after)},
        graph,
        marker=marker,
        observations=observations,
    )


def _multi_write_plan(
    root: Path,
    kind: OperationKind,
    edits: dict[Path, tuple[str, str]],
    graph: DraftGraph,
    *,
    marker: MarkerSnapshot,
    observations: ObservationManifest,
) -> OperationPlan:
    """多页写计划：root_state 来自 snapshot，读集观察由调用方已构造的 facts 提供。

    不再在 planner 内重新读取 marker 或调用 graph_observations（round-15 H1）。
    """
    mutations = [
        FileMutation(
            path,
            MutationKind.WRITE,
            graph.page_digest(path),
            sha256_bytes(after.encode("utf-8")),
            after.encode("utf-8"),
        )
        for path, (_before, after) in sorted(edits.items(), key=lambda item: str(item[0]))
    ]
    effects = tuple(
        PlanEffect(action=PlanAction.MODIFY, path=path) for path in sorted(edits, key=str)
    )
    return OperationPlan(
        kind=kind,
        root=root,
        mutations=tuple(mutations),
        root_state=marker.state.root_state,
        observations=observations,
        effects=effects,
        metadata=operation_protocol_metadata(graph.page_protocol),
    )


def plan_remove_relation(
    root: Path,
    source: Path,
    code: EditableRelationCode,
    target: Path,
    *,
    restored_status: StatusCode | None = None,
) -> OperationPlan:
    """构造关系删除计划：幂等删除，半对清理，取代关系恢复必要状态。"""
    from draft.operation_facts import load_operation_facts
    from draft.paths import resolve_draft_root
    from draft.query import PAGE_NOT_FOUND
    from draft.relation_repair import validate_relation_repair

    resolved = resolve_draft_root(root)
    facts = load_operation_facts(resolved, relation_repair=True)
    graph = facts.graph
    blocking = set(facts.blocking_paths)
    if source not in graph.pages or source in blocking:
        raise DraftError(PAGE_NOT_FOUND, source)
    if target in blocking or (target not in graph.pages and not facts.repair_errors):
        raise DraftError(PAGE_NOT_FOUND, target)

    if target not in graph.pages:
        # A dangling forward relation has no target page on which to repair a mirror or status.
        if restored_status is not None:
            raise DraftError(PAGE_NOT_FOUND, target)
        plan = _single_relation_remove(
            resolved,
            graph,
            source,
            RelationCode(code.value),
            target,
            marker=facts.marker,
            observations=facts.observations,
        )
    elif code is EditableRelationCode.DEPENDS_ON:
        plan = _single_relation_remove(
            resolved,
            graph,
            source,
            RelationCode.DEPENDS_ON,
            target,
            marker=facts.marker,
            observations=facts.observations,
        )
    elif code is EditableRelationCode.CHALLENGES:
        plan = _pair_relation_remove(
            resolved,
            graph,
            source,
            RelationCode.CHALLENGES,
            RelationCode.CHALLENGED_BY,
            target,
            marker=facts.marker,
            observations=facts.observations,
        )
    elif code is EditableRelationCode.SUPERSEDES:
        plan = _supersedes_remove(
            resolved,
            graph,
            source,
            target,
            restored_status=restored_status,
            marker=facts.marker,
            observations=facts.observations,
        )
    else:
        raise DraftError("relation.unsupported", source)
    if facts.repair_errors:
        return validate_relation_repair(plan, facts)
    return plan


def _single_relation_remove(
    root: Path,
    graph: DraftGraph,
    source: Path,
    code: RelationCode,
    target: Path,
    *,
    marker: MarkerSnapshot,
    observations: ObservationManifest,
) -> OperationPlan:
    document = graph.pages[source]
    existing = _has_declared_relation(graph, source, RelationCode(code.value), target)
    if not existing:
        return OperationPlan(
            kind=OperationKind.RELATION_REMOVE,
            root=root,
            mutations=(),
            root_state=marker.state.root_state,
            observations=EMPTY_OBSERVATIONS,
            effects=(),
        )
    new_text = _set_relation_presence(
        graph, document.text, code, target, source=source, present=False
    )
    return _write_plan(
        root,
        OperationKind.RELATION_REMOVE,
        source,
        document.text,
        new_text,
        graph,
        marker=marker,
        observations=observations,
    )


def _pair_relation_remove(
    root: Path,
    graph: DraftGraph,
    source: Path,
    code: RelationCode,
    reverse: RelationCode,
    target: Path,
    *,
    marker: MarkerSnapshot,
    observations: ObservationManifest,
) -> OperationPlan:
    src_doc = graph.pages[source]
    tgt_doc = graph.pages[target]
    edits: dict[Path, tuple[str, str]] = {}
    forward = _has_declared_relation(graph, source, RelationCode(code.value), target)
    backward = _has_declared_relation(graph, target, RelationCode(reverse.value), source)
    if forward:
        edits[source] = (
            src_doc.text,
            _set_relation_presence(graph, src_doc.text, code, target, source=source, present=False),
        )
    if backward:
        edits[target] = (
            tgt_doc.text,
            _set_relation_presence(
                graph, tgt_doc.text, reverse, source, source=target, present=False
            ),
        )
    if not edits:
        return OperationPlan(
            kind=OperationKind.RELATION_REMOVE,
            root=root,
            mutations=(),
            root_state=marker.state.root_state,
            observations=EMPTY_OBSERVATIONS,
            effects=(),
        )
    return _multi_write_plan(
        root,
        OperationKind.RELATION_REMOVE,
        edits,
        graph,
        marker=marker,
        observations=observations,
    )


def _supersedes_remove(
    root: Path,
    graph: DraftGraph,
    source: Path,
    target: Path,
    *,
    restored_status: StatusCode | None,
    marker: MarkerSnapshot,
    observations: ObservationManifest,
) -> OperationPlan:
    src_doc = graph.pages[source]
    tgt_doc = graph.pages[target]
    edits: dict[Path, tuple[str, str]] = {}
    forward = _has_declared_relation(
        graph, source, RelationCode(RelationCode.SUPERSEDES.value), target
    )
    backward = _has_declared_relation(
        graph, target, RelationCode(RelationCode.SUPERSEDED_BY.value), source
    )
    if forward:
        edits[source] = (
            src_doc.text,
            _set_relation_presence(
                graph, src_doc.text, RelationCode.SUPERSEDES, target, source=source, present=False
            ),
        )
    if backward:
        edits[target] = (
            tgt_doc.text,
            _set_relation_presence(
                graph,
                tgt_doc.text,
                RelationCode.SUPERSEDED_BY,
                source,
                source=target,
                present=False,
            ),
        )
    # 目标是否还有其他 superseded_by：无则恢复状态。
    if (
        not _has_other_replacement(graph, target, source)
        and tgt_doc.status.code is StatusCode.SUPERSEDED
    ):
        if restored_status is None:
            raise DraftError("relation.restored_status_required", target)
        if restored_status is StatusCode.SUPERSEDED:
            raise DraftError("relation.invalid_restored_status", target)
        target_text = edits[target][1] if target in edits else tgt_doc.text
        target_text = replace_page_status(
            graph.page_protocol, target, target_text, restored_status, tgt_doc.status.explanation
        )
        edits[target] = (tgt_doc.text, target_text)
    if not edits:
        return OperationPlan(
            kind=OperationKind.RELATION_REMOVE,
            root=root,
            mutations=(),
            root_state=marker.state.root_state,
            observations=EMPTY_OBSERVATIONS,
            effects=(),
        )
    return _multi_write_plan(
        root,
        OperationKind.RELATION_REMOVE,
        edits,
        graph,
        marker=marker,
        observations=observations,
    )


def _execute_or_empty(plan: OperationPlan, kind: OperationKind) -> OperationResult:
    if not plan.mutations:
        return OperationResult(
            operation_id="",
            kind=kind.value,
            phase=OperationPhase.COMPLETED,
            changed_paths=(),
        )
    from draft.operations import execute_plan

    return execute_plan(plan)


def set_status(
    root: Path,
    page: Path,
    code: StatusCode,
    *,
    note: str | None = None,
    clear_note: bool = False,
) -> OperationResult:
    """执行状态修改；前置推进由 CLI 编排统一完成。"""
    from draft.paths import resolve_draft_root

    resolved = resolve_draft_root(root)
    plan = plan_set_status(resolved, page, code, note=note, clear_note=clear_note)
    return _execute_or_empty(plan, OperationKind.STATUS_SET)


def add_relation(
    root: Path,
    source: Path,
    code: EditableRelationCode,
    target: Path,
) -> OperationResult:
    """执行关系添加；前置推进由 CLI 编排统一完成。"""
    from draft.paths import resolve_draft_root

    resolved = resolve_draft_root(root)
    plan = plan_add_relation(resolved, source, code, target)
    return _execute_or_empty(plan, OperationKind.RELATION_ADD)


def remove_relation(
    root: Path,
    source: Path,
    code: EditableRelationCode,
    target: Path,
    *,
    restored_status: StatusCode | None = None,
) -> OperationResult:
    """执行关系删除；前置推进由 CLI 编排统一完成。"""
    from draft.paths import resolve_draft_root

    resolved = resolve_draft_root(root)
    plan = plan_remove_relation(resolved, source, code, target, restored_status=restored_status)
    from dataclasses import replace

    result = _execute_or_empty(plan, OperationKind.RELATION_REMOVE)
    return replace(result, remaining_errors=plan.remaining_errors)
