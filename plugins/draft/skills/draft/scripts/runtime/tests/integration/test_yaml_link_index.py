"""隔离 YAML Wiki 的索引和无索引查询使用相同的正文边界。"""

from pathlib import Path

from draft.graph import WikiPageProtocol, marker_bytes, read_marker_snapshot
from draft.lifecycle import initialize
from draft.link_index_maintenance import load_link_index_baseline, maintain_link_index
from draft.models import RootState
from draft.query import backlinks_from_index, backlinks_from_root
from draft.resources import ResourceIdentity, ResourceKind


def test_yaml_rebuild_discards_links_read_from_page_header_even_at_same_digest(
    tmp_path: Path,
) -> None:
    root = tmp_path / "wiki"
    initialize(root)
    (root / ".draft/draft.json").write_bytes(
        marker_bytes(RootState.REGISTERED, protocol=WikiPageProtocol.YAML)
    )
    (root / "index.md").write_text(
        "---\nstatus: closed\nnote: '[不是正文](pages/target.md)'\n---\n"
        "# 入口\n\n## 子主题\n- [目](pages/target.md)\n- [文](pages/ref.md)\n"
    )
    (root / "pages/target.md").write_text("---\nstatus: proposed\nparent: index.md\n---\n# 目\n")
    ref = Path("pages/ref.md")
    (root / ref).write_bytes(
        b"---\r\nstatus: proposed\r\nparent: index.md\r\n"
        b"note: '[not a backlink](target.md)'\r\n---\r\n"
        b"# Source\r\n\r\n[body](../asset.png)\r\n"
    )
    (root / "conclusions.md").write_text("# 不是结论产物\n\n[普通链接](pages/target.md)\n")
    old = maintain_link_index(root)
    assert old.index is not None
    target = ResourceIdentity(ResourceKind.PAGE, "pages/target.md")
    assert ref in backlinks_from_index(old.index, target)

    marker = read_marker_snapshot(root, allow_yaml=True).state
    scoped = maintain_link_index(root, marker_state=marker)
    assert scoped.published and scoped.index is not None
    baseline = load_link_index_baseline(root)
    assert baseline.index is not None and baseline.index == scoped.index
    assert baseline.index.files[ref].sha256 == old.index.files[ref].sha256
    expected = (Path("conclusions.md"), Path("index.md"))
    assert backlinks_from_index(baseline.index, target) == expected
    assert backlinks_from_root(root, target, marker_state=marker) == expected
    (edge,) = baseline.index.files[ref].outbound
    source = (root / ref).read_bytes().decode()
    assert source[edge.span.start : edge.span.end] == "../asset.png"
    assert not maintain_link_index(root, marker_state=marker).published
