"""在同一隔离 Wiki 核对导航诊断的原因、行号和只读行为。"""

from pathlib import Path

import pytest

from draft.checker import check_draft
from draft.diagnostic_codes import CheckCode
from draft.diagnostics import issue_payload
from draft.graph import WikiPageProtocol, marker_bytes, read_marker_snapshot
from draft.lifecycle import initialize
from draft.models import RootState


@pytest.mark.parametrize(
    ("body", "reason", "line"),
    [
        ("正文提到 [甲](pages/a.md) 。\n", "section_missing", None),
        ("## 子主题\n- [甲](pages/a.md)\n\n## 子主题\n", "section_duplicate", 10),
        ("## 子主题\n不要把正文当导航。\n- [甲](pages/a.md)\n", "content_invalid", 8),
        ("## 子主题\n- [甲](pages/a.md#正文)\n", "target_invalid", 8),
        ('## 子主题\n- [甲](pages/a.md "提示")\n', "content_invalid", 8),
        ("## 子主题\n- [甲](pages/a.md)\n- [甲](pages/a.md)\n", "child_duplicate", 9),
        ("## 子主题\n- [甲的别名](pages/a.md)\n", "title_mismatch", 8),
        ("## 子主题\n", "child_missing", 7),
        (
            "## 子主题\n- [甲](pages/a.md)\n- [结论汇总](conclusions.md)\n",
            "conclusions_entry_invalid",
            None,
        ),
    ],
)
def test_yaml_navigation_reports_the_responsible_fact(
    tmp_path: Path, body: str, reason: str, line: int | None
) -> None:
    root = tmp_path / "wiki"
    initialize(root)
    marker_path = root / ".draft/draft.json"
    marker_path.write_bytes(marker_bytes(RootState.REGISTERED, protocol=WikiPageProtocol.YAML))
    marker = read_marker_snapshot(root, allow_yaml=True)
    root_text = "---\nstatus: closed\nnote: 导航\n---\n# 入口\n\n" + body
    (root / "index.md").write_text(root_text)
    (root / "pages/a.md").write_text("---\nstatus: proposed\nparent: index.md\n---\n# 甲\n")
    before_paths = {p.relative_to(root) for p in root.rglob("*")}

    issues = check_draft(root, marker_state=marker.state).errors
    applicable = [issue for issue in issues if issue.code == CheckCode.NAVIGATION_INVALID.value]
    assert applicable and any(
        issue_payload(issue)["details"] == {"reason": reason} and issue.line == line
        for issue in applicable
    )
    assert (root / "index.md").read_text() == root_text
    assert marker_path.read_bytes() == marker.raw_bytes
    assert {p.relative_to(root) for p in root.rglob("*")} == before_paths


def test_yaml_explicit_collapse_preserves_other_headings_and_source_examples(
    tmp_path: Path,
) -> None:
    from draft.graph import load_graph
    from draft.models import OperationPhase
    from draft.observations import graph_observations
    from draft.operations import execute_plan
    from draft.structure import plan_collapse

    root = tmp_path / "wiki"
    initialize(root)
    (root / ".draft/draft.json").write_bytes(
        marker_bytes(RootState.REGISTERED, protocol=WikiPageProtocol.YAML)
    )
    (root / "index.md").write_text(
        "---\nstatus: closed\nnote: 导航\n---\n# 入口\n\n"
        "## 子主题\n- [分区](pages/group/index.md)\n"
    )
    hub = Path("pages/group/index.md")
    (root / hub.parent).mkdir()
    prefix = "---\nstatus: proposed\nparent: index.md\n---\n# 分区\n\n```\n## 子主题\n```\n\n"
    suffix = "\n## 正文\n不应重写。\n"
    (root / hub).write_text(prefix + "## 子主题\n" + suffix)
    marker = read_marker_snapshot(root, allow_yaml=True)
    assert any(
        issue_payload(issue).get("details") == {"reason": "empty_non_root_hub"}
        for issue in check_draft(root, marker_state=marker.state).errors
    )
    graph = load_graph(root, marker_state=marker.state)
    plan = plan_collapse(
        graph, hub, marker=marker, observations=graph_observations(graph, marker=marker)
    )
    assert execute_plan(plan).phase is OperationPhase.COMPLETED
    assert not (root / hub).exists()
    assert (root / "pages/group.md").read_text() == prefix + suffix
    assert not check_draft(root, marker_state=marker.state).errors
