from dataclasses import replace
from pathlib import Path

import pytest

from draft.errors import DraftError
from draft.frontmatter import FrontmatterMetadata, rewrite_frontmatter
from draft.models import StatusValue
from draft.vocabulary import StatusCode
from draft.yaml_page_io import make_yaml_page, read_yaml_page


@pytest.mark.parametrize("newline", ["\n", "\r\n", "\r"])
def test_uses_body_links_and_reports_positions_in_whole_page(newline: str) -> None:
    lines = (
        "---",
        "status: proposed",
        'note: "[Ignore](omitted.md)"',
        "parent: index.md",
        "---",
        "# 标题",
        "",
        "[正文](visible.md)",
        "",
    )
    text = newline.join(lines)
    data = read_yaml_page(Path("pages/a.md"), text)

    assert data.metadata is not None
    assert data.metadata.note == "[Ignore](omitted.md)"
    assert data.body == newline.join(lines[5:])
    (link,) = data.links
    assert link.destination == "visible.md"
    assert link.line == 8
    assert text[link.destination_span.start : link.destination_span.end] == "visible.md"


def test_reads_visible_title_without_reinterpreting_code_or_entities() -> None:
    text = "---\nstatus: proposed\nparent: index.md\n---\n# **字** `<x>` &amp; &lt;y&gt;\n"
    data = read_yaml_page(Path("pages/a.md"), text)

    assert data.title == "字 <x> & <y>"


@pytest.mark.parametrize(
    "heading, reason",
    [
        ("# [正文](other.md)", "inline_structure"),
        ("# [正文](other.md) <b>不允许</b>", "raw_html"),
        ("# ![图片](picture.png)", "inline_structure"),
    ],
)
def test_title_diagnostics_have_full_file_line_and_precedence(heading: str, reason: str) -> None:
    text = f"---\nstatus: proposed\nparent: index.md\n---\n{heading}\n"
    with pytest.raises(DraftError) as error:
        read_yaml_page(Path("pages/a.md"), text)

    assert error.value.code == "page.title_invalid"
    assert error.value.details == (reason,)
    assert error.value.line == 5


def test_invalid_header_does_not_contribute_body_facts() -> None:
    text = "---\nstatus: impossible\nparent: index.md\n---\n# 标题\n[正文](visible.md)\n"
    data = read_yaml_page(Path("pages/a.md"), text)

    assert data.metadata is None
    assert data.body is None and data.links == ()
    assert any(d.line == 2 for d in data.diagnostics)


def test_rewrite_metadata_preserves_non_ascii_body_bytes() -> None:
    path = Path("pages/a.md")
    text = "---\r\nstatus: proposed\r\nparent: index.md\r\n---\r\n# 标题\r\n\r\n字  \n"
    data = read_yaml_page(path, text)
    assert data.metadata is not None
    edited = rewrite_frontmatter(
        text, path, replace(data.metadata, status=StatusValue(StatusCode.PENDING, None))
    )
    after = read_yaml_page(path, edited)

    assert after.body == "# 标题\r\n\r\n字  \n"
    assert after.metadata is not None and after.metadata.status.code is StatusCode.PENDING


def test_builds_yaml_page_with_literal_title_and_unchanged_body() -> None:
    path = Path("pages/a.md")
    metadata = FrontmatterMetadata(StatusValue(StatusCode.PENDING, None), Path("index.md"), ())
    title = "A [标题](not-a-link) <b> &amp; *literal*"
    body = "\n[资源](file.txt)  \r\n"

    page = make_yaml_page(path, metadata, title, body)
    data = read_yaml_page(path, page)

    assert data.title == title
    assert data.metadata is not None and data.metadata.parent == Path("index.md")
    assert data.body is not None and data.body.endswith(body)
    assert [link.destination for link in data.links] == ["file.txt"]


def test_status_edit_in_yaml_updates_state_and_keeps_body_bytes() -> None:
    from draft.graph import WikiPageProtocol
    from draft.page_metadata import replace_page_status

    path = Path("pages/a.md")
    text = (
        "---\r\nstatus: proposed\r\nnote: 旧说明\r\nparent: index.md\r\n---\r\n# 标题\r\n正文  \n"
    )
    before = read_yaml_page(path, text)
    edited = replace_page_status(WikiPageProtocol.YAML, path, text, StatusCode.PENDING, None)
    after = read_yaml_page(path, edited)

    assert after.body == before.body
    assert after.metadata is not None
    assert after.metadata.status == StatusValue(StatusCode.PENDING, "旧说明")
    cleared = read_yaml_page(
        path, replace_page_status(WikiPageProtocol.YAML, path, edited, StatusCode.PENDING, "")
    )
    assert cleared.metadata is not None and cleared.metadata.note is None
    assert cleared.body == before.body
