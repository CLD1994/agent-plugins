from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import cast

import pytest
from pytest_mock import MockerFixture

import draft.cli as cli
from draft.graph import DraftGraph
from draft.link_index import (
    Backlink,
    IndexedFile,
    LinkIndex,
    LinkIndexContent,
    LinkIndexScan,
    LinkIndexScanStats,
    LinkSpan,
    OutboundEdge,
)
from draft.link_index_maintenance import (
    LinkIndexAuthority,
    LinkIndexBaseline,
    LinkIndexMaintenanceResult,
    PreparedLinkIndexUpdate,
)
from draft.markdown import parse_page
from draft.models import (
    LinkIndexResult,
    PageDocument,
    RelationCode,
    ResultWarning,
    RootState,
    StatusCode,
)
from draft.paths import ResolvedPath
from draft.query import (
    LocalPageSnapshot,
    OpportunisticIndexResult,
    PageSummary,
    TolerantView,
    backlinks,
    backlinks_from_index,
    incoming_relations,
    known_documents_from_graph,
    maintain_link_index_for_query,
    outgoing_relations,
    page_links,
    page_summary,
    pages_with_status,
)
from draft.resources import (
    HostOS,
    ProbeState,
    ResourceIdentity,
    ResourceKind,
    ResourceReference,
    ResourceScope,
    TargetState,
    resolve_page_resources,
)
from tests.support.cli import stub_managed_command

ROOT = Path("/draft")


class SimpleGraph:
    """受真实接口约束的查询图替身：只暴露查询函数需要的只读事实。"""

    def __init__(
        self,
        *,
        pages: Mapping[Path, PageDocument],
        body_resources: Mapping[Path, tuple[ResourceReference, ...]],
        relations: Mapping[RelationCode, tuple[tuple[Path, Path, int], ...]],
        parents: Mapping[Path, Path],
    ) -> None:
        self.root = ROOT
        self.pages = dict(pages)
        self.body_resources = dict(body_resources)
        self.relations = dict(relations)
        self.parents = dict(parents)


def _graph_like(
    pages: Mapping[Path, PageDocument],
    body_resources: Mapping[Path, tuple[ResourceReference, ...]],
    *,
    relations: Mapping[RelationCode, tuple[tuple[Path, Path, int], ...]] | None = None,
    parents: Mapping[Path, Path] | None = None,
) -> SimpleGraph:
    return SimpleGraph(
        pages=pages,
        body_resources=body_resources,
        relations=relations or {},
        parents=parents or {},
    )


def _probe(states: Mapping[Path, ProbeState] | None = None):
    resolved = dict(states or {})

    def probe(target: Path) -> ProbeState:
        return resolved.get(target, ProbeState.MISSING)

    return probe


A = Path("pages/a.md")
B = Path("pages/b.md")
INDEX = Path("index.md")


def _make_graph():
    a_text = (
        "# A\n\n> 状态：`待讨论`\n>\n> 父主题：[根](../index.md)\n\n"
        "见 [乙](b.md) 与 [图](../asset.png) 与 [乙的章节](b.md#节) 与 [外部](https://example.com/x)。\n"
    )
    b_text = (
        "# B\n\n> 状态：`当前提案`\n>\n> 父主题：[根](../index.md)\n>\n"
        "> 依赖：[甲](a.md)\n\n提到 [甲](a.md)。\n"
    )
    pages = {
        A: parse_page(A, a_text),
        B: parse_page(B, b_text),
        INDEX: parse_page(INDEX, "# 根\n\n> 状态：`已关闭`\n"),
    }
    states = {
        ROOT / "asset.png": ProbeState.FILE,
        ROOT / "pages/a.md": ProbeState.FILE,
        ROOT / "pages/b.md": ProbeState.FILE,
    }
    body_resources = {
        path: resolve_page_resources(ROOT, page, host_os=HostOS.LINUX, target_probe=_probe(states))
        for path, page in pages.items()
    }
    relations = {
        RelationCode.PARENT: ((A, INDEX, 5), (B, INDEX, 5)),
        RelationCode.DEPENDS_ON: ((B, A, 7),),
    }
    parents = {A: INDEX, B: INDEX}
    return _graph_like(pages, body_resources, relations=relations, parents=parents)


def test_page_links_excludes_relations_dedupes_and_keeps_order() -> None:
    graph = _make_graph()
    links = page_links(graph, A)
    # 父主题是关系位置，不进入正文资源；b.md 与图去重排序按首次出现。
    assert [(link.target, link.kind, link.scope, link.target_state) for link in links] == [
        ("pages/b.md", ResourceKind.PAGE, ResourceScope.DRAFT, TargetState.PRESENT),
        ("asset.png", ResourceKind.LOCAL, ResourceScope.DRAFT, TargetState.PRESENT),
        (
            "https://example.com/x",
            ResourceKind.EXTERNAL,
            ResourceScope.UNKNOWN,
            TargetState.UNCHECKED,
        ),
    ]


def test_page_links_removes_anchor_from_target() -> None:
    text = "# A\n\n> 状态：`待讨论`\n>\n> 父主题：[根](../index.md)\n\n见 [乙](b.md#节)。\n"
    page = parse_page(A, text)
    body = resolve_page_resources(ROOT, page, host_os=HostOS.LINUX, target_probe=_probe())
    graph = _graph_like({A: page}, {A: body})
    links = page_links(graph, A)
    assert tuple(link.target for link in links) == ("pages/b.md",)


def test_backlinks_dedupes_and_sorts_by_source() -> None:
    b = parse_page(B, "# B\n\n> 状态：`待讨论`\n\n[甲](a.md) 和 [甲的章节](a.md#节)。\n")
    index = parse_page(INDEX, "# 根\n\n> 状态：`已关闭`\n\n见 [甲](pages/a.md)。\n")
    pages = {B: b, INDEX: index}
    body_resources = {
        path: resolve_page_resources(ROOT, page, host_os=HostOS.LINUX, target_probe=_probe())
        for path, page in pages.items()
    }
    graph = _graph_like(pages, body_resources)

    assert backlinks(graph, ResourceIdentity(ResourceKind.PAGE, A.as_posix())) == (INDEX, B)
    assert backlinks(graph, ResourceIdentity(ResourceKind.PAGE, "pages/missing.md")) == ()


def test_outgoing_relations_keep_declaration_order() -> None:
    graph = _make_graph()
    # 类型的枚举顺序与声明顺序不同；其他页面的声明不能混入。
    graph.relations = {
        RelationCode.PARENT: ((A, INDEX, 5), (B, INDEX, 7)),
        RelationCode.DEPENDS_ON: ((B, A, 5),),
    }

    out = outgoing_relations(graph, B)

    assert [(r.relation, r.page) for r in out] == [
        (RelationCode.DEPENDS_ON, A),
        (RelationCode.PARENT, INDEX),
    ]


def test_incoming_relations_sort_by_source_then_declaration_line() -> None:
    graph = _make_graph()
    graph.relations = {
        RelationCode.PARENT: ((B, A, 8),),
        RelationCode.DEPENDS_ON: ((B, A, 6), (INDEX, A, 9), (A, B, 5)),
    }

    inc = incoming_relations(graph, A)

    assert [(r.relation, r.page) for r in inc] == [
        (RelationCode.DEPENDS_ON, INDEX),
        (RelationCode.DEPENDS_ON, B),
        (RelationCode.PARENT, B),
    ]


def test_pages_with_status_filters_and_sorts_by_path() -> None:
    c = Path("pages/c.md")
    graph = _graph_like(
        {
            c: parse_page(c, "# C\n\n> 状态：`待讨论`\n"),
            B: parse_page(B, "# B\n\n> 状态：`当前提案`\n"),
            A: parse_page(A, "# A\n\n> 状态：`待讨论`\n"),
        },
        {},
    )

    assert pages_with_status(graph, StatusCode.PENDING) == (A, c)


def test_page_summary_counts_match_links_and_relations() -> None:
    graph = _make_graph()
    summary = page_summary(graph, A)
    assert isinstance(summary, PageSummary)
    assert summary.path == A
    assert summary.title == "A"
    assert summary.child_count == 0
    assert summary.status is StatusCode.PENDING
    assert summary.parent == INDEX
    assert summary.link_count == 3
    assert summary.outgoing_relation_count == 1  # parent
    assert summary.incoming_relation_count == 1  # B 的依赖
    assert summary.backlink_count == 1  # B 的正文链接


# ---------------------------------------------------------------------------
# Task 9：索引事实服务与机会式维护（spec §14/§16）
# ---------------------------------------------------------------------------


def _real_graph() -> DraftGraph:
    """受真实接口约束的 DraftGraph：page_digest 与 known_documents 复用需要。"""
    text = "# A\n\n> 状态：`待讨论`\n\n见 [乙](b.md)。\n"
    return DraftGraph(
        root=ROOT,
        pages={A: parse_page(A, text)},
        parents={},
        children={},
        inbound_links={},
        relations={},
    )


def test_backlinks_from_index_dedupes_and_sorts_sources() -> None:
    """反向表来源去重并按来源路径排序（spec §14 完整索引事实）。"""
    identity = ResourceIdentity(ResourceKind.PAGE, "pages/a.md")
    content = LinkIndexContent(
        files={},
        backlinks={
            identity: (
                Backlink(Path("pages/b.md"), LinkSpan(10, 20)),
                Backlink(Path("index.md"), LinkSpan(5, 9)),
                Backlink(Path("pages/b.md"), LinkSpan(30, 40)),
            ),
        },
        directories={},
    )
    sources = backlinks_from_index(content, identity)
    assert [path.as_posix() for path in sources] == ["index.md", "pages/b.md"]


def test_backlinks_from_index_missing_target_is_empty() -> None:
    content = LinkIndexContent(files={}, backlinks={}, directories={})
    assert backlinks_from_index(content, ResourceIdentity(ResourceKind.PAGE, "pages/none.md")) == ()


def test_page_summary_injects_backlink_count() -> None:
    graph = _make_graph()
    summary = page_summary(graph, A, backlink_count=7)
    assert summary.backlink_count == 7


def test_known_documents_from_graph_extracts_path_digest_and_outbound() -> None:
    """上层已解析页面成为可验证 scan seed：path + sha256 + 出站边（spec §8.6）。"""
    graph = _real_graph()
    documents = known_documents_from_graph(ROOT, graph)
    assert len(documents) == 1
    document = documents[0]
    assert document.path == A
    assert document.sha256 == graph.page_digest(A)
    assert len(document.outbound) == 1
    edge = document.outbound[0]
    assert edge.resource_identity == ResourceIdentity(ResourceKind.PAGE, B.as_posix())
    assert graph.pages[A].text[edge.span.start : edge.span.end] == "b.md"


def _resolved(relative: str) -> ResolvedPath:
    return ResolvedPath(
        root=Path("/draft"),
        relative=Path(relative),
        absolute=Path("/draft") / relative,
    )


def _run_query(
    capsys: pytest.CaptureFixture[str], command: str, *operands: str
) -> tuple[int, dict[str, object]]:
    code = cli.main(
        ["query", command, "--root", str(ROOT), *operands, "--json"],
        environ={},
        get_cwd=lambda: Path("/"),
    )
    output = capsys.readouterr()
    assert output.err == ""
    return code, cast("dict[str, object]", json.loads(output.out))


def _tolerant_view() -> TolerantView:
    return TolerantView(graph=_real_graph(), blocking_paths=(), first_blocking=None)


def test_query_backlinks_calls_opportunistic_maintenance(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    """query backlinks 入口尝试机会式维护（spec §14 路由决策表）。"""
    stub_managed_command(mocker, ROOT)
    mocker.patch(
        "draft.resources.resource_identity_from_operand",
        return_value=ResourceIdentity(ResourceKind.PAGE, "pages/a.md"),
    )
    view = _tolerant_view()
    mocker.patch("draft.query.load_tolerant_view", autospec=True, return_value=view)
    mocker.patch("draft.query.backlinks_from_root", autospec=True, return_value=())
    maintain = mocker.patch(
        "draft.query.maintain_link_index_for_query",
        return_value=OpportunisticIndexResult(None, ()),
    )
    exit_code, payload = _run_query(capsys, "backlinks", "pages/a.md")
    maintain.assert_called_once_with(
        Path("/draft"), view.graph, RootState.REGISTERED, marker_state=view.marker_state
    )
    assert exit_code == 0
    assert payload["result_type"] == "query.backlinks"
    assert "warnings" not in payload


def test_query_backlinks_uses_index_when_available(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    """索引可用时从已验证反向表读取（spec §14）。"""
    stub_managed_command(mocker, ROOT)
    target = ResourceIdentity(ResourceKind.PAGE, A.as_posix())
    other = ResourceIdentity(ResourceKind.PAGE, B.as_posix())
    resolve_target = mocker.patch(
        "draft.resources.resource_identity_from_operand", autospec=True, return_value=target
    )
    view = _tolerant_view()
    mocker.patch("draft.query.load_tolerant_view", autospec=True, return_value=view)
    span = LinkSpan(10, 20)
    index = LinkIndexContent(
        files={
            A: IndexedFile(A, "a" * 64, (OutboundEdge(other, span),)),
            B: IndexedFile(B, "b" * 64, (OutboundEdge(target, span),)),
        },
        backlinks={target: (Backlink(B, span),), other: (Backlink(A, span),)},
        directories={},
    )
    maintain = mocker.patch(
        "draft.query.maintain_link_index_for_query",
        autospec=True,
        return_value=OpportunisticIndexResult(index, ()),
    )
    from_root = mocker.patch("draft.query.backlinks_from_root", autospec=True)

    exit_code, payload = _run_query(capsys, "backlinks", A.as_posix())

    resolve_target.assert_called_once_with(ROOT, A.as_posix())
    maintain.assert_called_once_with(
        ROOT, view.graph, RootState.REGISTERED, marker_state=view.marker_state
    )
    from_root.assert_not_called()
    assert payload["items"] == [{"page": "pages/b.md"}]
    assert "warnings" not in payload
    assert exit_code == 0


def test_query_backlinks_uses_full_closure_when_degraded(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    """索引不可用（降级）时回退到全根 .md 完整闭包（spec §8/§14）。"""
    stub_managed_command(mocker, ROOT)
    target = ResourceIdentity(ResourceKind.PAGE, A.as_posix())
    mocker.patch(
        "draft.resources.resource_identity_from_operand", autospec=True, return_value=target
    )
    view = _tolerant_view()
    mocker.patch("draft.query.load_tolerant_view", autospec=True, return_value=view)
    mocker.patch(
        "draft.query.maintain_link_index_for_query",
        return_value=OpportunisticIndexResult(
            None, (ResultWarning("link_index.rebuild_required"),)
        ),
    )
    from_index = mocker.patch("draft.query.backlinks_from_index", autospec=True)
    from_root = mocker.patch(
        "draft.query.backlinks_from_root", autospec=True, return_value=(Path("notes.md"),)
    )
    exit_code, payload = _run_query(capsys, "backlinks", "pages/a.md")
    from_index.assert_not_called()
    from_root.assert_called_once_with(ROOT, target, marker_state=view.marker_state)
    assert payload["items"] == [{"page": "notes.md"}]
    assert payload["warnings"] == [{"code": "link_index.rebuild_required", "severity": "warning"}]
    assert exit_code == 0


def test_query_page_calls_opportunistic_maintenance(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    """query page 入口为 backlink count 尝试机会式维护（spec §14 路由决策表）。"""
    stub_managed_command(mocker, ROOT)
    mocker.patch(
        "draft.paths.resolve_page_operand", autospec=True, return_value=_resolved("pages/a.md")
    )
    view = _tolerant_view()
    mocker.patch("draft.query.load_tolerant_view", autospec=True, return_value=view)
    from_root = mocker.patch("draft.query.backlinks_from_root", autospec=True, return_value=(B,))
    maintain = mocker.patch(
        "draft.query.maintain_link_index_for_query",
        autospec=True,
        return_value=OpportunisticIndexResult(None, ()),
    )
    exit_code, payload = _run_query(capsys, "page", "pages/a.md")
    maintain.assert_called_once_with(
        Path("/draft"), view.graph, RootState.REGISTERED, marker_state=view.marker_state
    )
    from_root.assert_called_once_with(
        ROOT, ResourceIdentity(ResourceKind.PAGE, A.as_posix()), marker_state=view.marker_state
    )
    assert exit_code == 0
    assert payload["result_type"] == "query.page"
    assert payload["path"] == A.as_posix()
    assert payload["backlink_count"] == 1


@pytest.mark.parametrize(
    "operands",
    [
        ("links", "pages/a.md"),
        ("relations", "pages/a.md", "--direction", "outgoing"),
        ("status", "pending"),
        ("recoverable",),
    ],
    ids=["links", "relations-outgoing", "status", "recoverable"],
)
def test_query_without_index_dependency_skips_index_maintenance(
    operands: tuple[str, ...], mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    stub_managed_command(mocker, ROOT)
    maintain = mocker.patch("draft.query.maintain_link_index_for_query", autospec=True)
    mocker.patch(
        "draft.paths.resolve_page_operand", autospec=True, return_value=_resolved("pages/a.md")
    )
    view = _tolerant_view()
    mocker.patch("draft.query.load_tolerant_view", autospec=True, return_value=view)
    mocker.patch(
        "draft.query.load_registered_page",
        autospec=True,
        return_value=LocalPageSnapshot(
            document=view.graph.pages[A], body_resources=(), relations={}
        ),
    )
    mocker.patch("draft.trash_lifecycle.list_recoverable", autospec=True, return_value=())

    code, payload = _run_query(capsys, *operands)

    assert code == 0
    assert payload["result_type"] == "query." + operands[0]
    maintain.assert_not_called()


def _scan_with_changes() -> LinkIndexScan:
    return LinkIndexScan(
        content=LinkIndexContent(files={}, backlinks={}, directories={}),
        changed=True,
        stats=LinkIndexScanStats(read_files=0, read_bytes=0, parsed_files=0),
    )


def test_maintain_link_index_for_query_fresh_reuses_published_baseline(
    mocker: MockerFixture,
) -> None:
    """fresh：严格扫描证明磁盘索引当前后复用已发布制品，不重复 commit。"""
    graph = _real_graph()
    prepare = mocker.patch(
        "draft.link_index_maintenance.prepare_link_index_update",
        autospec=True,
        return_value=PreparedLinkIndexUpdate(
            observed_revision="1", scan=None, requires_rebuild=False
        ),
    )
    baseline = LinkIndexBaseline(
        authority=LinkIndexAuthority(
            revision="1", result=LinkIndexResult.PUBLISHED, sha256="a" * 64
        ),
        index=LinkIndex(revision="1", files={}, backlinks={}, directories={}),
    )
    load = mocker.patch(
        "draft.link_index_maintenance.load_link_index_baseline",
        autospec=True,
        return_value=baseline,
    )
    commit = mocker.patch("draft.link_index_maintenance.commit_link_index_update", autospec=True)
    result = maintain_link_index_for_query(ROOT, graph, RootState.REGISTERED)
    prepare.assert_called_once_with(
        ROOT, known_documents=known_documents_from_graph(ROOT, graph), marker_state=None
    )
    load.assert_called_once_with(ROOT)
    assert result.index is baseline.index
    assert result.warnings == ()
    commit.assert_not_called()


def test_maintain_link_index_for_query_uses_published_result(
    mocker: MockerFixture,
) -> None:
    """维护成功：使用已发布制品。"""
    graph = _real_graph()
    scan = _scan_with_changes()
    prepared = PreparedLinkIndexUpdate(observed_revision=None, scan=scan, requires_rebuild=False)
    mocker.patch(
        "draft.link_index_maintenance.prepare_link_index_update",
        autospec=True,
        return_value=prepared,
    )
    index = LinkIndex(revision="1", files={}, backlinks={}, directories={})
    commit = mocker.patch(
        "draft.link_index_maintenance.commit_link_index_update",
        autospec=True,
        return_value=LinkIndexMaintenanceResult(index=index, warnings=(), published=True),
    )
    result = maintain_link_index_for_query(ROOT, graph, RootState.REGISTERED)
    assert result.index is index
    commit.assert_called_once_with(ROOT, prepared, root_state=RootState.REGISTERED)


def test_maintain_link_index_for_query_keeps_full_scan_when_commit_unpublished(
    mocker: MockerFixture,
) -> None:
    """未发布（并发/锁持有）仍保留本次完整扫描事实（spec §14）。"""
    graph = _real_graph()
    scan = _scan_with_changes()
    mocker.patch(
        "draft.link_index_maintenance.prepare_link_index_update",
        return_value=PreparedLinkIndexUpdate(
            observed_revision="1", scan=scan, requires_rebuild=False
        ),
    )
    mocker.patch(
        "draft.link_index_maintenance.commit_link_index_update",
        return_value=LinkIndexMaintenanceResult(index=None, warnings=(), published=False),
    )
    result = maintain_link_index_for_query(ROOT, graph, RootState.REGISTERED)
    assert result.index is scan.content
    assert result.warnings == ()


def test_maintain_link_index_for_query_rebuild_required_returns_none_with_warnings(
    mocker: MockerFixture,
) -> None:
    """扫描失败（rebuild_required）：返回 None 与降级 warning，由调用方回退图内事实。"""
    graph = _real_graph()
    mocker.patch(
        "draft.link_index_maintenance.prepare_link_index_update",
        return_value=PreparedLinkIndexUpdate(
            observed_revision="1", scan=None, requires_rebuild=True
        ),
    )
    mocker.patch(
        "draft.link_index_maintenance.commit_link_index_update",
        return_value=LinkIndexMaintenanceResult(
            index=None,
            warnings=(ResultWarning("link_index.rebuild_required"),),
            published=False,
        ),
    )
    result = maintain_link_index_for_query(ROOT, graph, RootState.REGISTERED)
    assert result.index is None
    assert result.warnings == (ResultWarning("link_index.rebuild_required"),)
