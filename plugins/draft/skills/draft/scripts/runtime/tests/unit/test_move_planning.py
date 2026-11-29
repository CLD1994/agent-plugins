from __future__ import annotations

from pathlib import Path

import pytest

from draft.errors import DraftError
from draft.graph import DraftGraph, MarkerSnapshot, MarkerState
from draft.markdown import extract_body_links
from draft.models import (
    MutationKind,
    OperationKind,
    RootState,
)
from draft.move_closure import MoveClosure, UnmanagedFile
from draft.move_operands import MoveRequest, MoveSource, MoveTarget, SourceKind, TargetKind
from draft.observations import (
    EMPTY_OBSERVATIONS,
    ObservationManifest,
    file_observation,
    graph_observations,
)
from draft.operations import sha256_bytes
from draft.plan_effects import PlanAction, PlanEffect
from draft.resources import (
    ProbeState,
    ResourceReference,
    resolve_body_resource,
)
from draft.structure import plan_move_request
from draft.vocabulary import ConclusionsState
from tests.support.graphs import graph_from_texts

ROOT = Path("/draft")


def _present(_path: Path) -> ProbeState:
    return ProbeState.FILE


def _unmanaged(source: Path, text: str) -> UnmanagedFile:
    references = tuple(
        ResourceReference(
            link=link,
            resource=resolve_body_resource(ROOT, source, link.destination, target_probe=_present),
        )
        for link in extract_body_links(text)
    )
    return UnmanagedFile(text, references, sha256_bytes(text.encode("utf-8")))


_REGISTERED_BYTES = (
    b'{"format_version":1,"root_state":"registered","conclusions_state":"not_generated"}'
)
_REGISTERED_SNAPSHOT = MarkerSnapshot(
    state=MarkerState(
        version=1,
        root_state=RootState.REGISTERED,
        conclusions_state=ConclusionsState.NOT_GENERATED,
    ),
    raw_bytes=_REGISTERED_BYTES,
)
_CANDIDATE_BYTES = (
    b'{"format_version":1,"root_state":"candidate","conclusions_state":"not_generated"}'
)
_CANDIDATE_SNAPSHOT = MarkerSnapshot(
    state=MarkerState(
        version=1,
        root_state=RootState.CANDIDATE,
        conclusions_state=ConclusionsState.NOT_GENERATED,
    ),
    raw_bytes=_CANDIDATE_BYTES,
)


def _structure_observations(
    graph: DraftGraph, *, marker: MarkerSnapshot = _REGISTERED_SNAPSHOT
) -> ObservationManifest:
    return graph_observations(graph, marker=marker)


_INDEX = """# 根

> 状态：`已关闭：纯导航页`

## 子主题

- [结论汇总](conclusions.md)
- [甲](pages/a.md)
"""


def test_plan_move_request_unmanaged_move_rewrites_managed_linkers() -> None:
    """纯未受管理移动经公开入口：受管理链接者指向移动目标的正文链接被重写（round-1 L11）。"""
    page_a = (
        "# 页面 A\n\n> 状态：`已确认：说明`\n>\n"
        "> 父主题：[根索引](../index.md)\n\n"
        "参考 [旧稿](../00-bg.md)。\n"
    )
    graph = graph_from_texts({Path("index.md"): _INDEX, Path("pages/a.md"): page_a})
    source = Path("00-bg.md")
    text = "前文 [目标](other.md) 后文\n"
    closure = MoveClosure(unmanaged={source: _unmanaged(source, text)}, blocking=())
    request = MoveRequest(
        sources=(MoveSource(source, SourceKind.UNMANAGED_FILE, (source,)),),
        target=MoveTarget(Path("pages"), TargetKind.PREFIX),
        results={source: Path("pages/00-bg.md")},
    )

    plan = plan_move_request(
        graph, closure, request, marker=_CANDIDATE_SNAPSHOT, observations=EMPTY_OBSERVATIONS
    )

    by_path = {m.path: m for m in plan.mutations}
    linker_write = by_path[Path("pages/a.md")]
    assert linker_write.content is not None
    rewritten = linker_write.content.decode("utf-8")
    assert "[旧稿](00-bg.md)" in rewritten  # 按 pages/a.md 新基址重算
    assert "../00-bg.md" not in rewritten


# ---------------------------------------------------------------------------
# plan_move_request: 双类型批量的统一编排
# ---------------------------------------------------------------------------

_LEAF_A = """# 甲

> 状态：`待讨论`
>
> 父主题：[根](../index.md)

甲的正文。
"""

_MOVE_DIR_INDEX = """# 根

> 状态：`已关闭：纯导航页`

## 子主题

- [归档](pages/archive/index.md)
- [主题](pages/topic/index.md)
"""

_MOVE_DIR_ARCHIVE = """# 归档

> 状态：`已关闭：纯导航页`
>
> 父主题：[根](../../index.md)
"""

_MOVE_DIR_TOPIC = """# 主题

> 状态：`已关闭：纯导航页`
>
> 父主题：[根](../../index.md)

## 子主题

- [甲](a.md)
"""

_MOVE_DIR_TOPIC_A = """# 甲

> 状态：`待讨论`
>
> 父主题：[主题](index.md)

甲的正文。
"""


def test_plan_move_request_moves_managed_file_and_rewrites_navigation() -> None:
    """单个受管理页移动时保留内容，并更新父页导航。"""
    graph = graph_from_texts({Path("index.md"): _INDEX, Path("pages/a.md"): _LEAF_A})
    marker = _REGISTERED_SNAPSHOT
    observations = _structure_observations(graph)
    request = MoveRequest(
        sources=(MoveSource(Path("pages/a.md"), SourceKind.MANAGED_PAGE, (Path("pages/a.md"),)),),
        target=MoveTarget(Path("pages/c.md"), TargetKind.FILE),
        results={Path("pages/a.md"): Path("pages/c.md")},
    )

    plan = plan_move_request(
        graph,
        MoveClosure(unmanaged={}, blocking=()),
        request,
        marker=marker,
        observations=observations,
    )
    assert [(m.kind, m.path, m.content) for m in plan.mutations] == [
        (MutationKind.WRITE, Path("index.md"), _INDEX.replace("pages/a.md", "pages/c.md").encode()),
        (MutationKind.WRITE, Path("pages/c.md"), _LEAF_A.encode()),
        (MutationKind.DELETE, Path("pages/a.md"), None),
    ]
    assert plan.effects == (
        PlanEffect(action=PlanAction.MODIFY, path=Path("index.md")),
        PlanEffect(PlanAction.MOVE, from_path=Path("pages/a.md"), to_path=Path("pages/c.md")),
    )
    assert plan.remove_empty_directories == ()
    assert plan.root_state is RootState.REGISTERED
    assert set(plan.observations.entries) == set(observations.entries)


def test_plan_move_request_prefix_unmanaged_file_produces_write_delete() -> None:
    """未受管理文件 + 前缀目标：WRITE+DELETE 形态，状态与观察原样传递。"""
    graph = graph_from_texts({Path("index.md"): _INDEX, Path("pages/a.md"): _LEAF_A})
    source = Path("stray.md")
    text = "前文 [目标](other.md) 后文\n"
    closure = MoveClosure(unmanaged={source: _unmanaged(source, text)}, blocking=())
    request = MoveRequest(
        sources=(MoveSource(source, SourceKind.UNMANAGED_FILE, (source,)),),
        target=MoveTarget(Path("pages"), TargetKind.PREFIX),
        results={source: Path("pages/stray.md")},
    )

    plan = plan_move_request(
        graph, closure, request, marker=_CANDIDATE_SNAPSHOT, observations=EMPTY_OBSERVATIONS
    )

    assert [(m.kind, m.path, m.content) for m in plan.mutations] == [
        (MutationKind.WRITE, Path("pages/stray.md"), "前文 [目标](../other.md) 后文\n".encode()),
        (MutationKind.DELETE, source, None),
    ]
    assert plan.effects == (
        PlanEffect(PlanAction.MOVE, from_path=source, to_path=Path("pages/stray.md")),
    )
    assert plan.kind is OperationKind.MOVE
    assert plan.root_state is RootState.CANDIDATE
    assert plan.observations == ObservationManifest(
        entries=(file_observation(source, text.encode("utf-8")),)
    )


def test_plan_move_request_directory_source_reparents_members_under_prefix() -> None:
    """受管理目录来源：成员逐成员显式映射并改父，渲染指向新物理父页。"""
    graph = graph_from_texts(
        {
            Path("index.md"): _MOVE_DIR_INDEX,
            Path("pages/archive/index.md"): _MOVE_DIR_ARCHIVE,
            Path("pages/topic/index.md"): _MOVE_DIR_TOPIC,
            Path("pages/topic/a.md"): _MOVE_DIR_TOPIC_A,
        }
    )
    request = MoveRequest(
        sources=(
            MoveSource(
                Path("pages/topic"),
                SourceKind.DIRECTORY,
                (Path("pages/topic/index.md"), Path("pages/topic/a.md")),
            ),
        ),
        target=MoveTarget(Path("pages/archive"), TargetKind.PREFIX),
        results={
            Path("pages/topic/index.md"): Path("pages/archive/topic/index.md"),
            Path("pages/topic/a.md"): Path("pages/archive/topic/a.md"),
        },
    )

    plan = plan_move_request(
        graph,
        MoveClosure(unmanaged={}, blocking=()),
        request,
        marker=_REGISTERED_SNAPSHOT,
        observations=_structure_observations(graph),
    )

    by_path = {m.path: m for m in plan.mutations}
    assert Path("pages/archive/topic/index.md") in by_path
    assert Path("pages/archive/topic/a.md") in by_path
    hub_mutation = by_path[Path("pages/archive/topic/index.md")]
    assert hub_mutation.content is not None
    hub = hub_mutation.content.decode("utf-8")
    assert "父主题：[根](../index.md)" in hub  # 新物理父页 pages/archive/index.md
    assert "- [甲](a.md)" in hub  # 子导航随批保留：旧父随批移动，不判为改父
    leaf_mutation = by_path[Path("pages/archive/topic/a.md")]
    assert leaf_mutation.content is not None
    leaf = leaf_mutation.content.decode("utf-8")
    assert "父主题：[主题](index.md)" in leaf  # 新物理父页 pages/archive/topic/index.md


_MOVE_BATCH_INDEX = """# 根

> 状态：`已关闭：纯导航页`

## 子主题

- [归档](pages/out/index.md)
- [主题](pages/topic/index.md)
"""

_MOVE_BATCH_OUT = """# 归档

> 状态：`已关闭：纯导航页`
>
> 父主题：[根](../../index.md)
"""


def test_plan_move_request_mixed_batch_bfs_expansion_collides_with_unmanaged() -> None:
    """混合批：受管理文件来源 BFS 展开目标与未受管理结果相同 → structure.conflict 点名双方。"""
    graph = graph_from_texts(
        {
            Path("index.md"): _MOVE_BATCH_INDEX,
            Path("pages/out/index.md"): _MOVE_BATCH_OUT,
            Path("pages/topic/index.md"): _MOVE_DIR_TOPIC,
            Path("pages/topic/a.md"): _MOVE_DIR_TOPIC_A,
        }
    )
    source = Path("a.md")  # 根级未受管理文件，与 BFS 展开的子页目标同名
    request = MoveRequest(
        sources=(
            MoveSource(
                Path("pages/topic/index.md"),
                SourceKind.MANAGED_PAGE,
                (Path("pages/topic/index.md"),),
            ),
            MoveSource(source, SourceKind.UNMANAGED_FILE, (source,)),
        ),
        target=MoveTarget(Path("pages/out/sub"), TargetKind.PREFIX),
        results={
            Path("pages/topic/index.md"): Path("pages/out/sub/index.md"),
            source: Path("pages/out/sub/a.md"),
        },
    )

    with pytest.raises(DraftError) as caught:
        plan_move_request(
            graph,
            MoveClosure(unmanaged={}, blocking=()),
            request,
            marker=_REGISTERED_SNAPSHOT,
            observations=_structure_observations(graph),
        )
    assert caught.value.code == "structure.conflict"
    assert caught.value.paths == (Path("pages/out/sub/a.md"),)
    assert set(caught.value.details) == {"a.md", "pages/topic/a.md"}


def test_plan_move_request_rejects_prefix_outside_pages() -> None:
    """结果校验穿透：非法前缀目标由 validate_results 拒绝。"""
    graph = graph_from_texts({Path("index.md"): _INDEX, Path("pages/a.md"): _LEAF_A})
    request = MoveRequest(
        sources=(MoveSource(Path("pages/a.md"), SourceKind.MANAGED_PAGE, (Path("pages/a.md"),)),),
        target=MoveTarget(Path("notes"), TargetKind.PREFIX),
        results={Path("pages/a.md"): Path("notes/a.md")},
    )

    with pytest.raises(DraftError) as caught:
        plan_move_request(
            graph,
            MoveClosure(unmanaged={}, blocking=()),
            request,
            marker=_REGISTERED_SNAPSHOT,
            observations=_structure_observations(graph),
        )
    assert caught.value.code == "structure.invalid_target"
