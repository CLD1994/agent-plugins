from __future__ import annotations

from pathlib import Path

import pytest

from draft.errors import DraftError
from draft.graph import (
    ROOT_PAGE,
    DraftGraph,
    MarkerSnapshot,
    MarkerState,
)
from draft.models import (
    FileMutation,
    MutationKind,
    OperationKind,
    OperationPlan,
    RootState,
)
from draft.observations import ObservationManifest, file_observation
from draft.operations import sha256_bytes
from draft.plan_effects import PlanAction, PlanEffect
from draft.structure import (
    plan_collapse,
    plan_move,
    plan_path_remap,
    plan_promote,
)
from draft.vocabulary import ConclusionsState, RelationCode
from tests.support.graphs import graph_from_texts

ROOT = Path("/draft")

# 合成图无真实文件系统：marker 观察使用显式构造的 snapshot（round-15 H1）。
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
    """合成图结构计划的读集观察：与 _plan(graph=...) 预期同源（默认 registered snapshot）。"""
    from draft.observations import graph_observations

    return graph_observations(graph, marker=marker)


# ---------------------------------------------------------------------------
# FileMutation 构造助手：从预期文本独立构造变更项，不复制被测渲染路径。
# ---------------------------------------------------------------------------


def _write(path: Path, before_text: str | None, after_text: str) -> FileMutation:
    after_bytes = after_text.encode("utf-8")
    before_bytes = before_text.encode("utf-8") if before_text is not None else None
    return FileMutation(
        path=path,
        kind=MutationKind.WRITE,
        before_sha256=sha256_bytes(before_bytes) if before_bytes is not None else None,
        after_sha256=sha256_bytes(after_bytes),
        content=after_bytes,
    )


def _delete(path: Path, before_text: str) -> FileMutation:
    before_bytes = before_text.encode("utf-8")
    return FileMutation(
        path=path,
        kind=MutationKind.DELETE,
        before_sha256=sha256_bytes(before_bytes),
        after_sha256=None,
        content=None,
    )


def _plan(
    kind: OperationKind,
    mutations: list[FileMutation],
    *,
    remove_empty: tuple[Path, ...] = (),
    metadata: dict[str, str] | None = None,
    effects: tuple[PlanEffect, ...] = (),
    graph: DraftGraph | None = None,
) -> OperationPlan:
    from draft.observations import graph_observations

    writes = sorted(
        (m for m in mutations if m.kind is MutationKind.WRITE),
        key=lambda m: str(m.path),
    )
    deletes = sorted(
        (m for m in mutations if m.kind is MutationKind.DELETE),
        key=lambda m: str(m.path),
    )
    observations = (
        graph_observations(graph, marker=_REGISTERED_SNAPSHOT)
        if graph is not None
        else ObservationManifest(entries=())
    )
    return OperationPlan(
        kind=kind,
        root=ROOT,
        mutations=tuple([*writes, *deletes]),
        root_state=RootState.REGISTERED,
        observations=observations,
        remove_empty_directories=remove_empty,
        metadata=metadata or {},
        effects=effects,
    )


# ---------------------------------------------------------------------------
# 页面文本：最小但合法的 Markdown，确保 parse_page 与 check_graph 一致。
# ---------------------------------------------------------------------------

_INDEX = """# 根

> 状态：`已关闭：纯导航页`

## 子主题

- [结论汇总](conclusions.md)
- [甲](pages/a.md)
"""

_CONCLUSIONS = """# 结论汇总

> 状态：`已确认`
>
> 父主题：[根](index.md)
"""

_A = """# 甲

> 状态：`待讨论`
>
> 父主题：[根](../index.md)

甲的正文。
"""

# 带入站链接的图：乙页正文链接到甲页
_INDEX_WITH_B = """# 根

> 状态：`已关闭：纯导航页`

## 子主题

- [结论汇总](conclusions.md)
- [甲](pages/a.md)
- [乙](pages/b.md)
"""

_B_LINKS_A = """# 乙

> 状态：`待讨论`
>
> 父主题：[根](../index.md)

提到 [甲](a.md)。
"""

# 枢纽图：子树移动与折叠
_HUB_INDEX = """# 根

> 状态：`已关闭：纯导航页`

## 子主题

- [结论汇总](conclusions.md)
- [旧枢纽](pages/old/index.md)
"""

_HUB_CONCLUSIONS = """# 结论汇总

> 状态：`已确认`
>
> 父主题：[根](index.md)
"""

_OLD_HUB = """# 旧枢纽

> 状态：`已关闭：纯导航页`
>
> 父主题：[根](../../index.md)

## 子主题

- [甲](a.md)
"""

_OLD_HUB_CHILD = """# 甲

> 状态：`待讨论`
>
> 父主题：[旧枢纽](index.md)

甲的正文。
"""

# 空枢纽（无子页）：折叠专用
_EMPTY_HUB_INDEX = """# 根

> 状态：`已关闭：纯导航页`

## 子主题

- [结论汇总](conclusions.md)
- [空枢纽](pages/sub/index.md)
"""

_EMPTY_HUB = """# 空枢纽

> 状态：`已关闭：纯导航页`
>
> 父主题：[根](../../index.md)
"""

# 升格图
_PROMOTE_INDEX = """# 根

> 状态：`已关闭：纯导航页`

## 子主题

- [结论汇总](conclusions.md)
- [主题](pages/topic.md)
- [甲](pages/child-a.md)
- [乙](pages/child-b.md)
"""

_PROMOTE_TOPIC = """# 主题

> 状态：`待讨论`
>
> 父主题：[根](../index.md)

主题的正文。
"""

_PROMOTE_CHILD_A = """# 甲

> 状态：`待讨论`
>
> 父主题：[根](../index.md)

甲的正文。
"""

_PROMOTE_CHILD_B = """# 乙

> 状态：`待讨论`
>
> 父主题：[根](../index.md)

乙的正文。
"""

# ===========================================================================
# plan_move: 叶页移动与入站链接重定向
# ===========================================================================


def test_plan_move_leaf_rewrites_inbound_links() -> None:
    """叶页移动：父导航重写、入站链接重定向、未变页面省略，比较完整 OperationPlan。"""
    graph = graph_from_texts(
        {
            Path("index.md"): _INDEX_WITH_B,
            Path("conclusions.md"): _CONCLUSIONS,
            Path("pages/a.md"): _A,
            Path("pages/b.md"): _B_LINKS_A,
        }
    )

    plan = plan_move(
        graph,
        Path("pages/a.md"),
        Path("pages/c.md"),
        marker=_REGISTERED_SNAPSHOT,
        observations=_structure_observations(graph),
    )

    expected_index = _INDEX_WITH_B.replace("pages/a.md", "pages/c.md")
    expected_b = _B_LINKS_A.replace("](a.md)", "](c.md)")
    expected = _plan(
        OperationKind.MOVE,
        [
            _write(Path("index.md"), _INDEX_WITH_B, expected_index),
            _write(Path("pages/b.md"), _B_LINKS_A, expected_b),
            _write(Path("pages/c.md"), None, _A),
            _delete(Path("pages/a.md"), _A),
        ],
        effects=(
            PlanEffect(action=PlanAction.MODIFY, path=Path("index.md")),
            PlanEffect(
                action=PlanAction.MOVE, from_path=Path("pages/a.md"), to_path=Path("pages/c.md")
            ),
            PlanEffect(action=PlanAction.MODIFY, path=Path("pages/b.md")),
        ),
        graph=graph,
    )
    assert plan == expected


def test_plan_move_leaf_to_same_directory_omits_unchanged_pages() -> None:
    """同目录叶页移动：移动页内容不变，只有父导航和移动路径变化。"""
    graph = graph_from_texts(
        {
            Path("index.md"): _INDEX,
            Path("conclusions.md"): _CONCLUSIONS,
            Path("pages/a.md"): _A,
        }
    )

    plan = plan_move(
        graph,
        Path("pages/a.md"),
        Path("pages/b.md"),
        marker=_REGISTERED_SNAPSHOT,
        observations=_structure_observations(graph),
    )

    expected_index = _INDEX.replace("pages/a.md", "pages/b.md")
    expected = _plan(
        OperationKind.MOVE,
        [
            _write(Path("index.md"), _INDEX, expected_index),
            _write(Path("pages/b.md"), None, _A),
            _delete(Path("pages/a.md"), _A),
        ],
        effects=(
            PlanEffect(action=PlanAction.MODIFY, path=Path("index.md")),
            PlanEffect(
                action=PlanAction.MOVE, from_path=Path("pages/a.md"), to_path=Path("pages/b.md")
            ),
        ),
        graph=graph,
    )
    assert plan == expected
    # conclusions.md 未变化：不出现在 mutations 中
    mutation_paths = {m.path for m in plan.mutations}
    assert Path("conclusions.md") not in mutation_paths


# ===========================================================================
# plan_move: 子树移动
# ===========================================================================


def test_plan_move_subtree_relocates_complete_subtree() -> None:
    """枢纽子树移动：枢纽及子页路径更新，链接相对重写，空目录清理。"""
    graph = graph_from_texts(
        {
            Path("index.md"): _HUB_INDEX,
            Path("conclusions.md"): _HUB_CONCLUSIONS,
            Path("pages/old/index.md"): _OLD_HUB,
            Path("pages/old/a.md"): _OLD_HUB_CHILD,
        }
    )

    plan = plan_move(
        graph,
        Path("pages/old/index.md"),
        Path("pages/archive/index.md"),
        marker=_REGISTERED_SNAPSHOT,
        observations=_structure_observations(graph),
    )

    assert [(m.kind, m.path) for m in plan.mutations] == [
        (MutationKind.WRITE, Path("index.md")),
        (MutationKind.WRITE, Path("pages/archive/a.md")),
        (MutationKind.WRITE, Path("pages/archive/index.md")),
        (MutationKind.DELETE, Path("pages/old/a.md")),
        (MutationKind.DELETE, Path("pages/old/index.md")),
    ]
    assert plan.remove_empty_directories == (Path("pages/old"),)


# ===========================================================================
# plan_move: 错误分支
# ===========================================================================


def test_plan_move_missing_source_raises_unknown_page() -> None:
    graph = graph_from_texts(
        {
            Path("index.md"): _INDEX,
            Path("conclusions.md"): _CONCLUSIONS,
            Path("pages/a.md"): _A,
        }
    )
    with pytest.raises(DraftError) as caught:
        plan_move(
            graph,
            Path("pages/missing.md"),
            Path("pages/b.md"),
            marker=_REGISTERED_SNAPSHOT,
            observations=_structure_observations(graph),
        )
    assert caught.value.code == "structure.unknown_page"


def test_plan_move_target_outside_pages_raises_invalid_target() -> None:
    graph = graph_from_texts(
        {
            Path("index.md"): _INDEX,
            Path("conclusions.md"): _CONCLUSIONS,
            Path("pages/a.md"): _A,
        }
    )
    with pytest.raises(DraftError) as caught:
        plan_move(
            graph,
            Path("pages/a.md"),
            Path("other.md"),
            marker=_REGISTERED_SNAPSHOT,
            observations=_structure_observations(graph),
        )
    assert caught.value.code == "structure.invalid_target"


def test_plan_move_target_already_exists_raises_target_exists() -> None:
    graph = graph_from_texts(
        {
            Path("index.md"): _INDEX_WITH_B,
            Path("conclusions.md"): _CONCLUSIONS,
            Path("pages/a.md"): _A,
            Path("pages/b.md"): _B_LINKS_A,
        }
    )
    with pytest.raises(DraftError) as caught:
        plan_move(
            graph,
            Path("pages/a.md"),
            Path("pages/b.md"),
            marker=_REGISTERED_SNAPSHOT,
            observations=_structure_observations(graph),
        )
    assert caught.value.code == "structure.target_exists"


def test_plan_move_into_descendant_raises_descendant() -> None:
    graph = graph_from_texts(
        {
            Path("index.md"): _HUB_INDEX,
            Path("conclusions.md"): _HUB_CONCLUSIONS,
            Path("pages/old/index.md"): _OLD_HUB,
            Path("pages/old/a.md"): _OLD_HUB_CHILD,
        }
    )
    with pytest.raises(DraftError) as caught:
        plan_move(
            graph,
            Path("pages/old/index.md"),
            Path("pages/old/sub/index.md"),
            marker=_REGISTERED_SNAPSHOT,
            observations=_structure_observations(graph),
        )
    assert caught.value.code == "structure.descendant"


def test_plan_move_protected_root_raises_protected() -> None:
    graph = graph_from_texts(
        {
            Path("index.md"): _INDEX,
            Path("conclusions.md"): _CONCLUSIONS,
            Path("pages/a.md"): _A,
        }
    )
    with pytest.raises(DraftError) as caught:
        plan_move(
            graph,
            ROOT_PAGE,
            Path("pages/b.md"),
            marker=_REGISTERED_SNAPSHOT,
            observations=_structure_observations(graph),
        )
    assert caught.value.code == "structure.protected"


# ===========================================================================
# 非父正式关系目标重写决策表（规格 §9.1 "全部可受影响链接一致"）
# ===========================================================================
#
# 被测合同：move/promote/collapse 的重写器必须把所有非父关系目标指向被移动集合
# （含声明页自身移动）的链接重新定位；四种移动组合分别断言。预期目标字符串从
# 根相对路径的几何关系独立推导，不复制生产重写算法。

_RELATION_TEXTS: dict[RelationCode, str] = {
    RelationCode.DEPENDS_ON: "依赖",
    RelationCode.SUPERSEDES: "取代",
    RelationCode.SUPERSEDED_BY: "被取代",
    RelationCode.CHALLENGES: "质疑",
    RelationCode.CHALLENGED_BY: "被质疑",
}


def _relation_declarer(code: RelationCode, *, destination: str = "b.md") -> str:
    label = _RELATION_TEXTS[code]
    return f"""# 甲

> 状态：`待讨论`
>
> 父主题：[枢纽](index.md)
>
> {label}：[{label}]({destination})

甲的正文。
"""


_RELATION_INDEX = """# 根

> 状态：`已关闭：纯导航页`

## 子主题

- [结论汇总](conclusions.md)
- [枢纽](pages/sub/index.md)
"""

_RELATION_HUB = """# 枢纽

> 状态：`已关闭：纯导航页`
>
> 父主题：[根](../../index.md)

## 子主题

- [甲](a.md)
- [乙](b.md)
- [丙](c.md)
"""

_RELATION_TARGET = """# 乙

> 状态：`待讨论`
>
> 父主题：[枢纽](index.md)

乙的正文。
"""

_RELATION_OTHER = """# 丙

> 状态：`待讨论`
>
> 父主题：[枢纽](index.md)

丙的正文。
"""


def _relation_graph(code: RelationCode) -> DraftGraph:
    """声明页 a（子枢纽内）声明到 b 的关系；c 供无关移动场景使用。"""
    return graph_from_texts(
        {
            Path("index.md"): _RELATION_INDEX,
            Path("conclusions.md"): _CONCLUSIONS,
            Path("pages/sub/index.md"): _RELATION_HUB,
            Path("pages/sub/a.md"): _relation_declarer(code),
            Path("pages/sub/b.md"): _RELATION_TARGET,
            Path("pages/sub/c.md"): _RELATION_OTHER,
        }
    )


# 场景表：(移动映射, 父变化映射, 重写后的关系目标字符串)。
#   source_same:   声明页同深度移动（目标未动）   -> 几何不变，不产生编辑
#   source_cross:  声明页跨深度上移（目标未动）   -> b.md -> sub/b.md
#   target_same:   目标页同深度移动（声明页未动） -> b.md -> b2.md
#   target_cross:  目标页跨深度上移（声明页未动） -> b.md -> ../b.md
#   both_same:     两端同深度同向移动             -> 几何不变
#   both_split:    声明页跨深度、目标同深度       -> 仍重新定位
#   both_cross:    两端同向跨深度上移             -> 几何不变（平行迁移）
#   neither:       无关页移动                     -> 声明页不产生任何编辑
_RELATION_SCENARIOS: dict[str, tuple[dict[Path, Path], dict[Path, Path], str]] = {
    "source_same": (
        {Path("pages/sub/a.md"): Path("pages/sub/a2.md")},
        {},
        "b.md",
    ),
    "source_cross": (
        {Path("pages/sub/a.md"): Path("pages/a.md")},
        {Path("pages/sub/a.md"): Path("index.md")},
        "sub/b.md",
    ),
    "target_same": (
        {Path("pages/sub/b.md"): Path("pages/sub/b2.md")},
        {},
        "b2.md",
    ),
    "target_cross": (
        {Path("pages/sub/b.md"): Path("pages/b.md")},
        {Path("pages/sub/b.md"): Path("index.md")},
        "../b.md",
    ),
    "both_same": (
        {
            Path("pages/sub/a.md"): Path("pages/sub/a2.md"),
            Path("pages/sub/b.md"): Path("pages/sub/b2.md"),
        },
        {},
        "b2.md",
    ),
    "both_split": (
        {
            Path("pages/sub/a.md"): Path("pages/a.md"),
            Path("pages/sub/b.md"): Path("pages/sub/b2.md"),
        },
        {Path("pages/sub/a.md"): Path("index.md")},
        "sub/b2.md",
    ),
    "both_cross": (
        {
            Path("pages/sub/a.md"): Path("pages/a.md"),
            Path("pages/sub/b.md"): Path("pages/b.md"),
        },
        {
            Path("pages/sub/a.md"): Path("index.md"),
            Path("pages/sub/b.md"): Path("index.md"),
        },
        "b.md",
    ),
    "neither": (
        {Path("pages/sub/c.md"): Path("pages/sub/c2.md")},
        {},
        "b.md",
    ),
}


@pytest.mark.parametrize("code", [c for c in RelationCode if c is not RelationCode.PARENT])
@pytest.mark.parametrize("scenario", sorted(_RELATION_SCENARIOS))
def test_plan_rewrites_relation_destination_by_decision_table(
    code: RelationCode, scenario: str
) -> None:
    """非父关系目标按 声明页/目标页 四种移动组合与同/跨深度重写（决策表）。"""
    mapping, parent_changes, expected_dest = _RELATION_SCENARIOS[scenario]
    graph = _relation_graph(code)
    declarer = Path("pages/sub/a.md")
    final_declarer = mapping.get(declarer, declarer)
    plan = plan_path_remap(
        graph,
        mapping,
        parent_changes,
        kind=OperationKind.MOVE,
        marker=_REGISTERED_SNAPSHOT,
        observations=_structure_observations(graph),
    )
    writes = {
        mutation.path: mutation.content.decode("utf-8")
        for mutation in plan.mutations
        if mutation.kind is MutationKind.WRITE and mutation.content is not None
    }
    label = _RELATION_TEXTS[code]
    expected_line = f"{label}：[{label}]({expected_dest})"
    if scenario == "neither":
        # 与被移动集合无关的声明页：内容零变化，不应产生任何写操作。
        assert final_declarer not in writes
        return
    assert final_declarer in writes
    content = writes[final_declarer]
    assert expected_line in content
    if expected_dest != "b.md":
        assert f"{label}：[{label}](b.md)" not in content


# ===========================================================================
# plan_promote: 选定子页升格与未选子页保留
# ===========================================================================


def test_plan_promote_creates_hub_and_reparents_selected_children() -> None:
    """升格：主题页变为枢纽，选定子页移入子目录，根索引导航更新。"""
    graph = graph_from_texts(
        {
            Path("index.md"): _PROMOTE_INDEX,
            Path("conclusions.md"): _CONCLUSIONS,
            Path("pages/topic.md"): _PROMOTE_TOPIC,
            Path("pages/child-a.md"): _PROMOTE_CHILD_A,
            Path("pages/child-b.md"): _PROMOTE_CHILD_B,
        }
    )

    plan = plan_promote(
        graph,
        Path("pages/topic.md"),
        (Path("pages/child-a.md"), Path("pages/child-b.md")),
        marker=_REGISTERED_SNAPSHOT,
        observations=_structure_observations(graph),
    )

    mutation_paths = {m.path for m in plan.mutations}
    # 升格后的枢纽与子页路径
    assert Path("pages/topic/index.md") in mutation_paths
    assert Path("pages/topic/child-a.md") in mutation_paths
    assert Path("pages/topic/child-b.md") in mutation_paths
    # 原路径删除
    assert Path("pages/topic.md") in mutation_paths
    assert Path("pages/child-a.md") in mutation_paths
    assert Path("pages/child-b.md") in mutation_paths
    # 根索引导航更新
    assert Path("index.md") in mutation_paths
    assert plan.kind == "promote"


def test_plan_promote_preserves_unselected_children() -> None:
    """升格只选定部分子页：未选子页保留在原位，不出现在变更中。"""
    graph = graph_from_texts(
        {
            Path("index.md"): _PROMOTE_INDEX,
            Path("conclusions.md"): _CONCLUSIONS,
            Path("pages/topic.md"): _PROMOTE_TOPIC,
            Path("pages/child-a.md"): _PROMOTE_CHILD_A,
            Path("pages/child-b.md"): _PROMOTE_CHILD_B,
        }
    )

    plan = plan_promote(
        graph,
        Path("pages/topic.md"),
        (Path("pages/child-a.md"),),
        marker=_REGISTERED_SNAPSHOT,
        observations=_structure_observations(graph),
    )

    mutation_paths = {m.path for m in plan.mutations}
    # 选定子页移入子目录
    assert Path("pages/topic/child-a.md") in mutation_paths
    assert Path("pages/child-a.md") in mutation_paths
    # 未选子页保留：不出现在变更中
    assert Path("pages/child-b.md") not in mutation_paths
    assert Path("pages/topic/child-b.md") not in mutation_paths


def test_plan_promote_requires_at_least_one_child() -> None:
    graph = graph_from_texts(
        {
            Path("index.md"): _PROMOTE_INDEX,
            Path("conclusions.md"): _CONCLUSIONS,
            Path("pages/topic.md"): _PROMOTE_TOPIC,
            Path("pages/child-a.md"): _PROMOTE_CHILD_A,
            Path("pages/child-b.md"): _PROMOTE_CHILD_B,
        }
    )
    with pytest.raises(DraftError) as caught:
        plan_promote(
            graph,
            Path("pages/topic.md"),
            (),
            marker=_REGISTERED_SNAPSHOT,
            observations=_structure_observations(graph),
        )
    assert caught.value.code == "structure.missing_child"


def test_plan_promote_rejects_hub_operand() -> None:
    graph = graph_from_texts(
        {
            Path("index.md"): _HUB_INDEX,
            Path("conclusions.md"): _HUB_CONCLUSIONS,
            Path("pages/old/index.md"): _OLD_HUB,
            Path("pages/old/a.md"): _OLD_HUB_CHILD,
        }
    )
    with pytest.raises(DraftError) as caught:
        plan_promote(
            graph,
            Path("pages/old/index.md"),
            (Path("pages/old/a.md"),),
            marker=_REGISTERED_SNAPSHOT,
            observations=_structure_observations(graph),
        )
    assert caught.value.code == "structure.invalid_target"


# ===========================================================================
# plan_collapse: 空枢纽折叠与拒绝
# ===========================================================================


def test_plan_collapse_empty_hub_produces_leaf() -> None:
    """空枢纽折叠为叶页：父导航重写、枢纽链接相对重写、空目录清理。"""
    graph = graph_from_texts(
        {
            Path("index.md"): _EMPTY_HUB_INDEX,
            Path("conclusions.md"): _CONCLUSIONS,
            Path("pages/sub/index.md"): _EMPTY_HUB,
        }
    )

    plan = plan_collapse(
        graph,
        Path("pages/sub/index.md"),
        marker=_REGISTERED_SNAPSHOT,
        observations=_structure_observations(graph),
    )

    expected_index = _EMPTY_HUB_INDEX.replace("pages/sub/index.md", "pages/sub.md")
    expected_leaf = _EMPTY_HUB.replace("(../../index.md)", "(../index.md)")
    expected = _plan(
        OperationKind.COLLAPSE,
        [
            _write(Path("index.md"), _EMPTY_HUB_INDEX, expected_index),
            _write(Path("pages/sub.md"), None, expected_leaf),
            _delete(Path("pages/sub/index.md"), _EMPTY_HUB),
        ],
        remove_empty=(Path("pages/sub"),),
        effects=(
            PlanEffect(action=PlanAction.MODIFY, path=Path("index.md")),
            PlanEffect(
                action=PlanAction.MOVE,
                from_path=Path("pages/sub/index.md"),
                to_path=Path("pages/sub.md"),
            ),
        ),
        graph=graph,
    )
    assert plan == expected


def test_plan_collapse_rejects_non_empty_hub() -> None:
    graph = graph_from_texts(
        {
            Path("index.md"): _HUB_INDEX,
            Path("conclusions.md"): _HUB_CONCLUSIONS,
            Path("pages/old/index.md"): _OLD_HUB,
            Path("pages/old/a.md"): _OLD_HUB_CHILD,
        }
    )
    with pytest.raises(DraftError) as caught:
        plan_collapse(
            graph,
            Path("pages/old/index.md"),
            marker=_REGISTERED_SNAPSHOT,
            observations=_structure_observations(graph),
        )
    assert caught.value.code == "structure.hub_not_empty"


def test_plan_collapse_rejects_non_hub_page() -> None:
    graph = graph_from_texts(
        {
            Path("index.md"): _INDEX,
            Path("conclusions.md"): _CONCLUSIONS,
            Path("pages/a.md"): _A,
        }
    )
    with pytest.raises(DraftError) as caught:
        plan_collapse(
            graph,
            Path("pages/a.md"),
            marker=_REGISTERED_SNAPSHOT,
            observations=_structure_observations(graph),
        )
    assert caught.value.code == "structure.not_hub"


def test_plan_collapse_rejects_root() -> None:
    graph = graph_from_texts(
        {
            Path("index.md"): _INDEX,
            Path("conclusions.md"): _CONCLUSIONS,
            Path("pages/a.md"): _A,
        }
    )
    with pytest.raises(DraftError) as caught:
        plan_collapse(
            graph,
            ROOT_PAGE,
            marker=_REGISTERED_SNAPSHOT,
            observations=_structure_observations(graph),
        )
    assert caught.value.code == "structure.protected"


# ===========================================================================
# plan_path_remap: 确定排序与未变页面省略
# ===========================================================================


def test_plan_path_remap_orders_writes_before_deletes_by_path() -> None:
    """变更项先写后删，各自按路径排序。"""
    graph = graph_from_texts(
        {
            Path("pages/b.md"): _B_LINKS_A,
            Path("pages/a.md"): _A,
            Path("index.md"): _INDEX_WITH_B,
            Path("conclusions.md"): _CONCLUSIONS,
        }
    )

    plan = plan_path_remap(
        graph,
        {Path("pages/b.md"): Path("pages/z.md"), Path("pages/a.md"): Path("pages/y.md")},
        {},
        kind=OperationKind.MOVE,
        marker=_REGISTERED_SNAPSHOT,
        observations=_structure_observations(graph),
    )

    assert [(m.kind, m.path) for m in plan.mutations] == [
        (MutationKind.WRITE, Path("index.md")),
        (MutationKind.WRITE, Path("pages/y.md")),
        (MutationKind.WRITE, Path("pages/z.md")),
        (MutationKind.DELETE, Path("pages/a.md")),
        (MutationKind.DELETE, Path("pages/b.md")),
    ]


def test_plan_path_remap_omits_unchanged_pages() -> None:
    """未移动且内容未变的页面不出现在变更中。"""
    graph = graph_from_texts(
        {
            Path("index.md"): _INDEX,
            Path("conclusions.md"): _CONCLUSIONS,
            Path("pages/a.md"): _A,
        }
    )

    plan = plan_path_remap(
        graph,
        {Path("pages/a.md"): Path("pages/b.md")},
        {},
        kind=OperationKind.MOVE,
        marker=_REGISTERED_SNAPSHOT,
        observations=_structure_observations(graph),
    )

    mutation_paths = {m.path for m in plan.mutations}
    # conclusions.md 未被移动、无入站链接到 a.md、内容未变：不出现
    assert Path("conclusions.md") not in mutation_paths


def test_plan_path_remap_carries_root_state() -> None:
    """结构计划必须携带传入的根状态，不能硬编码 registered。"""
    graph = graph_from_texts(
        {
            Path("index.md"): _INDEX,
            Path("conclusions.md"): _CONCLUSIONS,
            Path("pages/a.md"): _A,
        }
    )
    plan = plan_path_remap(
        graph,
        {Path("pages/a.md"): Path("pages/topic.md")},
        {},
        kind=OperationKind.MOVE,
        marker=_CANDIDATE_SNAPSHOT,
        observations=_structure_observations(graph, marker=_CANDIDATE_SNAPSHOT),
    )
    assert plan.root_state is RootState.CANDIDATE


def test_plan_move_passes_through_marker_and_observations() -> None:
    """结构 planner 直接使用调用方传入的 marker/observations，保留调用方读集与根状态。"""
    graph = graph_from_texts(
        {
            Path("index.md"): _INDEX,
            Path("conclusions.md"): _CONCLUSIONS,
            Path("pages/a.md"): _A,
        }
    )
    observed = file_observation(Path("pages/a.md"), _A.encode("utf-8"))
    manifest = ObservationManifest(entries=(observed,))
    plan = plan_move(
        graph,
        Path("pages/a.md"),
        Path("pages/b.md"),
        marker=_CANDIDATE_SNAPSHOT,
        observations=manifest,
    )
    assert plan.root_state is RootState.CANDIDATE
    assert plan.observations == manifest
