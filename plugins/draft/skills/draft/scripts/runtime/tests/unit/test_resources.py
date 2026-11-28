from __future__ import annotations

from pathlib import Path

import pytest

from draft.markdown import parse_page
from draft.resources import (
    HostOS,
    ProbeState,
    ResolvedResource,
    ResourceIdentity,
    ResourceKind,
    ResourceScope,
    TargetProbe,
    TargetState,
    rebase_body_destination,
    resolve_body_resource,
    resolve_page_resources,
)

ROOT = Path("/draft")
SOURCE = Path("pages/a.md")


def _fake_probe(states: dict[Path, ProbeState]) -> TargetProbe:
    """受真实接口约束的目标探针伪实现；缺失路径默认 MISSING。"""

    def probe(target: Path) -> ProbeState:
        return states.get(target, ProbeState.MISSING)

    return probe


def _state(result: ResolvedResource) -> tuple[str, str, str]:
    return (result.kind.value, result.scope.value, result.target_state.value)


# 分类矩阵：词法命名空间决定 kind/scope，目标探针决定 target_state。
@pytest.mark.parametrize(
    ("destination", "host", "states", "expected"),
    [
        ("b.md#one", "linux", {"/draft/pages/b.md": ProbeState.FILE}, ("page", "draft", "present")),
        ("missing.md", "linux", {}, ("page", "draft", "missing")),
        ("../conclusions.md", "linux", {}, ("page", "draft", "missing")),
        (
            "../notes.md",
            "linux",
            {"/draft/notes.md": ProbeState.FILE},
            ("local", "draft", "present"),
        ),
        (
            "../../notes.md",
            "linux",
            {"/notes.md": ProbeState.FILE},
            ("local", "outside", "present"),
        ),
        (
            "b.md",
            "linux",
            {"/draft/pages/b.md": ProbeState.DIRECTORY},
            ("page", "draft", "invalid"),
        ),
        (
            "../asset.png",
            "linux",
            {"/draft/asset.png": ProbeState.FILE},
            ("local", "draft", "present"),
        ),
        ("../../shared.png", "linux", {}, ("local", "outside", "missing")),
        (
            r"..\asset.png",
            "linux",
            {"/draft/asset.png": ProbeState.FILE},
            ("local", "draft", "present"),
        ),
        (r"C:\docs\a.pdf", "linux", {}, ("local", "unknown", "unavailable")),
        (r"C:docs\a.pdf", "linux", {}, ("local", "unknown", "unavailable")),
        (r"\\server\share\a.pdf", "linux", {}, ("local", "unknown", "unavailable")),
        (
            "/opt/shared/a.pdf",
            "linux",
            {"/opt/shared/a.pdf": ProbeState.FILE},
            ("local", "outside", "present"),
        ),
        ("https://example.test/a#part", "linux", {}, ("external", "unknown", "unchecked")),
        ("%zz/invalid", "linux", {}, ("local", "unknown", "invalid")),
    ],
)
def test_body_resource_classification_matrix(
    destination: str, host: str, states: dict[str, ProbeState], expected: tuple[str, str, str]
) -> None:
    probe_states = {Path(path): state for path, state in states.items()}
    calls: list[Path] = []

    def probe(path: Path) -> ProbeState:
        calls.append(path)
        return probe_states.get(path, ProbeState.MISSING)

    result = resolve_body_resource(
        ROOT, SOURCE, destination, host_os=HostOS(host), target_probe=probe
    )

    assert _state(result) == expected
    if probe_states:
        assert calls == list(probe_states)
    elif result.scope is ResourceScope.UNKNOWN:
        assert calls == []


def test_page_kind_is_lexical_and_unaffected_by_existence() -> None:
    """目标从缺失变为存在时，kind 和 scope 不变，只更新 target_state。"""
    path = ROOT / "pages/notes.md"

    missing = resolve_body_resource(
        ROOT,
        SOURCE,
        "notes.md",
        host_os=HostOS.LINUX,
        target_probe=_fake_probe({}),
    )
    assert missing.kind is ResourceKind.PAGE
    assert missing.scope is ResourceScope.DRAFT
    assert missing.target_state is TargetState.MISSING

    present = resolve_body_resource(
        ROOT,
        SOURCE,
        "notes.md",
        host_os=HostOS.LINUX,
        target_probe=_fake_probe({path: ProbeState.FILE}),
    )
    assert present.kind is ResourceKind.PAGE
    assert present.scope is ResourceScope.DRAFT
    assert present.target_state is TargetState.PRESENT


def test_images_and_links_to_same_resource_keep_distinct_references() -> None:
    text = (
        "# 标题\n\n> 状态：`待讨论`\n>\n> 父主题：[根](../index.md)\n\n"
        "[图](../asset.png) 与 ![图](../asset.png)\n"
    )
    page = parse_page(SOURCE, text)
    states = {ROOT / "asset.png": ProbeState.FILE}

    references = resolve_page_resources(
        ROOT,
        page,
        host_os=HostOS.LINUX,
        target_probe=_fake_probe(states),
    )

    # 两条声明各自保留，但身份相同（去重在查询层完成）。
    assert len(references) == 2
    assert [ref.resource.identity for ref in references] == [
        ResourceIdentity(ResourceKind.LOCAL, "asset.png"),
        ResourceIdentity(ResourceKind.LOCAL, "asset.png"),
    ]
    assert [ref.link.is_image for ref in references] == [False, True]
    assert [text[ref.link.whole_span.start : ref.link.whole_span.end] for ref in references] == [
        "[图](../asset.png)",
        "![图](../asset.png)",
    ]


def test_anchor_does_not_participate_in_identity() -> None:
    text = (
        "# 标题\n\n> 状态：`待讨论`\n>\n> 父主题：[根](../index.md)\n\n"
        "[甲](b.md#one) 与 [乙](b.md#two)\n"
    )
    page = parse_page(SOURCE, text)

    references = resolve_page_resources(
        ROOT,
        page,
        host_os=HostOS.LINUX,
        target_probe=_fake_probe({}),
    )

    identities = {ref.resource.identity for ref in references}
    assert len(identities) == 1
    (identity,) = identities
    assert identity.value == "pages/b.md"
    assert {ref.resource.anchor for ref in references} == {"one", "two"}


def test_page_resources_excludes_relation_link_positions() -> None:
    text = "# 标题\n\n> 状态：`待讨论`\n>\n> 父主题：[根](../index.md)\n\n正文 [链接](other.md)\n"
    page = parse_page(SOURCE, text)

    references = resolve_page_resources(
        ROOT,
        page,
        host_os=HostOS.LINUX,
        target_probe=_fake_probe({}),
    )

    # 只有正文链接 other.md 是资源；父主题声明不进入正文资源。
    assert [ref.resource.identity.value for ref in references] == ["pages/other.md"]


def test_relative_destination_keeps_anchor_and_posix_target() -> None:
    result = resolve_body_resource(
        ROOT,
        SOURCE,
        "b.md#边界",
        host_os=HostOS.LINUX,
        target_probe=_fake_probe({ROOT / "pages/b.md": ProbeState.FILE}),
    )

    assert result.target == "pages/b.md"
    assert result.anchor == "边界"
    assert result.was_relative is True
    assert result.local_absolute == str(ROOT / "pages/b.md")


def test_rebase_relative_target_follows_moved_source() -> None:
    """把 pages/a.md 移到 pages/sub/a.md 时，../shared.png 变为 ../../shared.png。"""
    old = resolve_body_resource(
        ROOT,
        Path("pages/a.md"),
        "../shared.png",
        host_os=HostOS.LINUX,
        target_probe=_fake_probe({}),
    )
    rewritten = rebase_body_destination(
        old,
        new_source=Path("pages/sub/a.md"),
        moved_targets={},
    )

    assert rewritten == "../../shared.png"
    new = resolve_body_resource(
        ROOT,
        Path("pages/sub/a.md"),
        rewritten,
        host_os=HostOS.LINUX,
        target_probe=_fake_probe({}),
    )
    assert new.identity == old.identity


def test_rebase_preserves_windows_primary_separator() -> None:
    old = resolve_body_resource(
        ROOT,
        Path("pages/a.md"),
        r"..\shared.png",
        host_os=HostOS.LINUX,
        target_probe=_fake_probe({}),
    )
    rewritten = rebase_body_destination(
        old,
        new_source=Path("pages/sub/a.md"),
        moved_targets={},
    )

    assert rewritten == r"..\..\shared.png"


@pytest.mark.parametrize("destination", [r"..\assets/icons.png", r"../assets\icons.png"])
def test_rebase_mixed_separators_preserves_resource_identity(destination: str) -> None:
    old = resolve_body_resource(
        ROOT, SOURCE, destination, host_os=HostOS.LINUX, target_probe=_fake_probe({})
    )
    moved_source = Path("pages/sub/a.md")

    rewritten = rebase_body_destination(old, new_source=moved_source, moved_targets={})

    expected = ResourceIdentity(ResourceKind.LOCAL, "assets/icons.png")
    assert old.identity == expected
    assert (
        resolve_body_resource(
            ROOT, moved_source, rewritten, host_os=HostOS.LINUX, target_probe=_fake_probe({})
        ).identity
        == expected
    )


def test_rebase_leaves_absolute_windows_and_uri_targets_unchanged() -> None:
    unchanged = [
        "/opt/shared/a.pdf",
        r"C:\docs\a.pdf",
        r"\\server\share\a.pdf",
        "https://example.test/a#part",
    ]
    for destination in unchanged:
        old = resolve_body_resource(
            ROOT,
            Path("pages/a.md"),
            destination,
            host_os=HostOS.LINUX,
            target_probe=_fake_probe({}),
        )
        assert (
            rebase_body_destination(
                old,
                new_source=Path("pages/sub/a.md"),
                moved_targets={},
            )
            == destination
        )


def test_rebase_follows_moved_target_mapping() -> None:
    """相对链接指向同时移动的页面时，跟随最终目标映射。"""
    old = resolve_body_resource(
        ROOT,
        Path("pages/a.md"),
        "other.md",
        host_os=HostOS.LINUX,
        target_probe=_fake_probe({}),
    )
    target_identity = ResourceIdentity(ResourceKind.PAGE, "pages/other.md")
    moved = ResourceIdentity(ResourceKind.PAGE, "pages/moved/other.md")
    rewritten = rebase_body_destination(
        old,
        new_source=Path("pages/sub/a.md"),
        moved_targets={target_identity: moved},
    )

    assert rewritten == "../moved/other.md"


def test_rebase_reappends_anchor() -> None:
    old = resolve_body_resource(
        ROOT,
        Path("pages/a.md"),
        "b.md#细节",
        host_os=HostOS.LINUX,
        target_probe=_fake_probe({}),
    )
    rewritten = rebase_body_destination(
        old,
        new_source=Path("pages/sub/a.md"),
        moved_targets={},
    )

    assert rewritten == "../b.md#细节"


def test_pure_anchor_resolves_to_the_page_itself() -> None:
    """`#节` 指向当前页面内的锚点：身份是来源页面，目标必然存在。"""
    result = resolve_body_resource(
        ROOT,
        Path("pages/a.md"),
        "#节",
        host_os=HostOS.LINUX,
        target_probe=_fake_probe({}),
    )

    assert result.identity == ResourceIdentity(ResourceKind.PAGE, "pages/a.md")
    assert result.target == "pages/a.md"
    assert result.kind is ResourceKind.PAGE
    assert result.scope is ResourceScope.DRAFT
    assert result.target_state is TargetState.PRESENT
    assert result.anchor == "节"


def test_rebase_leaves_pure_anchor_unchanged_across_depth_change() -> None:
    """页面移入子目录时，页内锚点 `#节` 必须保持原文，不被当成相对路径重写。"""
    old = resolve_body_resource(
        ROOT,
        Path("pages/a.md"),
        "#节",
        host_os=HostOS.LINUX,
        target_probe=_fake_probe({}),
    )

    rewritten = rebase_body_destination(
        old,
        new_source=Path("pages/sub/a.md"),
        moved_targets={},
    )

    assert rewritten == "#节"
