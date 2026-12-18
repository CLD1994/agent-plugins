"""将受管理 YAML 页的页头事实与正文链接分开读取。"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from pathlib import Path

from markdown_it.tree import SyntaxTreeNode

from draft.diagnostic_codes import CheckCode, NavigationReason
from draft.errors import DraftError
from draft.frontmatter import (
    FrontmatterDiagnostic,
    FrontmatterMetadata,
    parse_frontmatter,
    serialize_frontmatter,
)
from draft.markdown import COMMONMARK, extract_body_links
from draft.models import MarkdownLink, SourceSpan
from draft.visible_text import VisibleTextError, decode_visible_text, escape_visible_text

_LINE_BREAK = re.compile(r"\r\n?|\n")
_BARE_CR = re.compile(r"\r(?!\n)")


@dataclass(frozen=True)
class YamlNavigation:
    links: tuple[MarkdownLink, ...] = ()
    heading_line: int | None = None
    problems: tuple[tuple[NavigationReason, int], ...] = ()


@dataclass(frozen=True)
class YamlPageContent:
    title: str | None
    metadata: FrontmatterMetadata | None
    diagnostics: tuple[FrontmatterDiagnostic, ...]
    body: str | None
    links: tuple[MarkdownLink, ...]
    navigation: YamlNavigation = YamlNavigation()


def read_yaml_page(path: Path, text: str) -> YamlPageContent:
    """只在页头认证通过后读取正文；链接位置使用原文件坐标。"""
    header = parse_frontmatter(text, path)
    if not header.is_valid or header.body_start is None:
        return YamlPageContent(None, None, header.diagnostics, None, ())
    start = header.body_start
    body = text[start:]
    preceding_lines = len(_LINE_BREAK.findall(text[:start]))
    normalized = _BARE_CR.sub("\n", body)
    tokens = COMMONMARK.parse(normalized, {})
    if len(tokens) < 3 or tokens[0].type != "heading_open" or tokens[0].tag != "h1":
        raise DraftError(CheckCode.PAGE_MISSING_TITLE.value, path)
    line = preceding_lines + 1 + (tokens[0].map[0] if tokens[0].map else 0)
    title = decode_visible_text(tokens[1].children or ())
    if isinstance(title, VisibleTextError):
        raise DraftError("page.title_invalid", path, details=(title.value,), line=line)
    if not title.strip():
        raise DraftError(CheckCode.PAGE_MISSING_TITLE.value, path, line=line)

    def absolute(span: SourceSpan) -> SourceSpan:
        return SourceSpan(span.start + start, span.end + start)

    # Markdown 链接提取使用 LF 计行。替换单独的 CR 不改变字符位置。
    links = tuple(
        replace(
            link,
            line=link.line + preceding_lines,
            whole_span=absolute(link.whole_span),
            destination_span=absolute(link.destination_span),
        )
        for link in extract_body_links(normalized)
    )
    navigation = _read_navigation(SyntaxTreeNode(tokens), normalized, links, start, preceding_lines)
    return YamlPageContent(title, header.metadata, header.diagnostics, body, links, navigation)


def _subtopic_headings(document: SyntaxTreeNode) -> tuple[int, ...]:
    return tuple(
        index
        for index, node in enumerate(document.children)
        if node.type == "heading" and node.tag == "h2" and node.children[0].content == "子主题"
    )


def _read_navigation(
    document: SyntaxTreeNode,
    body: str,
    links: tuple[MarkdownLink, ...],
    offset: int,
    preceding_lines: int,
) -> YamlNavigation:
    """读取真实栏目和原文位置；不把非法条目静默当作缺失。"""
    headings = _subtopic_headings(document)
    if not headings:
        return YamlNavigation()
    first_heading, *duplicates = headings
    heading = document.children[first_heading].map
    assert heading is not None
    heading_line = heading[0] + preceding_lines + 1
    if duplicates:
        duplicate = document.children[duplicates[0]].map
        assert duplicate is not None
        return YamlNavigation(
            heading_line=heading_line,
            problems=((NavigationReason.SECTION_DUPLICATE, duplicate[0] + preceding_lines + 1),),
        )
    lines_ends = tuple(_LINE_BREAK.finditer(body))
    starts = (offset, *(offset + end.end() for end in lines_ends))
    ends = (*(offset + end.start() for end in lines_ends), offset + len(body))
    by_line: dict[int, list[MarkdownLink]] = {}
    for link in links:
        by_line.setdefault(link.line - preceding_lines - 1, []).append(link)
    found: list[MarkdownLink] = []
    problems: list[tuple[NavigationReason, int]] = []
    for node in document.children[first_heading + 1 :]:
        if node.type == "heading" and node.tag in ("h1", "h2"):
            break
        if node.type != "bullet_list":
            mapped = node.map
            position = mapped[0] + preceding_lines + 1 if mapped is not None else heading_line
            problems.append((NavigationReason.CONTENT_INVALID, position))
            continue
        for item in node.children:
            mapped = item.map
            position = mapped[0] + preceding_lines + 1 if mapped is not None else heading_line
            reason = NavigationReason.CONTENT_INVALID
            if len(item.children) != 1:
                problems.append((reason, position))
                continue
            paragraph = item.children[0]
            if paragraph.type != "paragraph" or paragraph.map is None:
                problems.append((reason, position))
                continue
            start, end = paragraph.map
            if end != start + 1 or len(paragraph.children) != 1:
                problems.append((reason, position))
                continue
            inline = paragraph.children[0].token
            parts = inline.children if inline is not None else None
            if (
                not parts
                or parts[0].type != "link_open"
                or parts[-1].type != "link_close"
                or parts[0].attrGet("title") is not None
            ):
                problems.append((reason, position))
                continue
            candidates = by_line.get(start, ())
            if len(candidates) != 1:
                problems.append((reason, position))
                continue
            (link,) = candidates
            if (
                link.is_image
                or link.reference_label is not None
                or link.whole_span.start != starts[start] + 2
                or body[starts[start] - offset : link.whole_span.start - offset] != "- "
                or link.whole_span.end != ends[start]
            ):
                problems.append((reason, position))
                continue
            if "#" in link.destination:
                problems.append((NavigationReason.TARGET_INVALID, position))
                continue
            label = decode_visible_text(parts[1:-1])
            if not isinstance(label, VisibleTextError) and label.strip():
                found.append(replace(link, label=label))
            else:
                problems.append((reason, position))
    return YamlNavigation(tuple(found), heading_line, tuple(problems))


def make_yaml_page(path: Path, metadata: FrontmatterMetadata, title: str, body: str) -> str:
    """生成新页；标题来自纯文本，正文原样追加在标题之后。"""
    if not title or title != title.strip() or "\r" in title or "\n" in title:
        raise DraftError("create.invalid_title", path)
    text = serialize_frontmatter(metadata, path, f"# {escape_visible_text(title)}\n{body}")
    if read_yaml_page(path, text).title != title:
        raise DraftError("create.title_roundtrip", path)
    return text


def add_yaml_parent_navigation(path: Path, text: str, title: str, destination: str) -> str:
    """追加到真实子主题栏目；根页的结论保留项仍排最后。"""
    from draft.graph import CONCLUSIONS_PAGE, ROOT_PAGE

    page = read_yaml_page(path, text)
    if page.body is None:
        raise DraftError(CheckCode.PAGE_FRONTMATTER_INVALID.value, path)
    tree = SyntaxTreeNode(COMMONMARK.parse(page.body, {}))
    headings = _subtopic_headings(tree)
    if page.navigation.problems:
        reason, position = page.navigation.problems[0]
        raise DraftError(
            CheckCode.NAVIGATION_INVALID.value, path, details=(reason.value,), line=position
        )
    line_breaks = tuple(_LINE_BREAK.finditer(page.body))
    ending = line_breaks[0].group() if line_breaks else "\n"
    entry = f"- [{escape_visible_text(title)}]({destination}){ending}"
    if not headings:
        separator = "" if text.endswith(("\n", "\r")) else ending
        return text + f"{separator}{ending}## 子主题{ending}{ending}{entry}"
    offset = len(text) - len(page.body)
    starts = (offset, *(offset + end.end() for end in line_breaks), len(text))
    last = tree.children[headings[0]].map
    assert last is not None
    for node in tree.children[headings[0] + 1 :]:
        if node.type == "heading" and node.tag in ("h1", "h2"):
            break
        if node.map is not None:
            last = node.map
    insertion = starts[last[1]]
    if path == ROOT_PAGE and page.navigation.links:
        last_link = page.navigation.links[-1]
        if last_link.destination == CONCLUSIONS_PAGE.as_posix():
            insertion = last_link.whole_span.start - 2
    if not text[:insertion].endswith(("\n", "\r")):
        entry = ending + entry
    return text[:insertion] + entry + text[insertion:]


def yaml_navigation_entry_span(text: str, link: MarkdownLink) -> SourceSpan:
    """定位已认证导航项的原始整行，包含原换行。"""
    boundaries = tuple(_LINE_BREAK.finditer(text))
    line_start = boundaries[link.line - 2].end() if link.line > 1 else 0
    line_end = boundaries[link.line - 1].end() if link.line <= len(boundaries) else len(text)
    return SourceSpan(line_start, line_end)


def remove_yaml_navigation_entry(text: str, link: MarkdownLink) -> str:
    span = yaml_navigation_entry_span(text, link)
    return text[: span.start] + text[span.end :]


def _empty_yaml_subtopic_span(path: Path, text: str) -> SourceSpan | None:
    page = read_yaml_page(path, text)
    if page.body is None:
        raise DraftError(CheckCode.PAGE_FRONTMATTER_INVALID.value, path)
    tree = SyntaxTreeNode(COMMONMARK.parse(page.body, {}))
    headings = _subtopic_headings(tree)
    if len(headings) != 1:
        return None
    (position,) = headings
    if position + 1 < len(tree.children):
        following = tree.children[position + 1]
        if following.type != "heading" or following.tag not in ("h1", "h2"):
            return None
    heading = tree.children[position]
    assert heading.map is not None
    offset = len(text) - len(page.body)
    starts = (offset, *(offset + end.end() for end in _LINE_BREAK.finditer(page.body)), len(text))
    start, end = heading.map
    return SourceSpan(starts[start], starts[end])


def remove_empty_yaml_subtopics(path: Path, text: str) -> str:
    """折叠为叶页时，只删除已经没有条目的真实导航标题。"""
    span = _empty_yaml_subtopic_span(path, text)
    if span is None:
        return text
    return text[: span.start] + text[span.end :]


def yaml_navigation_restore_candidates(
    path: Path, text: str, link: MarkdownLink
) -> tuple[str, ...]:
    """只生成能由同一追加接口恢复为当前字节的逆变换候选。"""
    without_entry = remove_yaml_navigation_entry(text, link)
    candidates = [without_entry]
    span = _empty_yaml_subtopic_span(path, without_entry)
    if span is not None:
        before, after = without_entry[: span.start], without_entry[span.end :]
        # 新栏目只可能追加在尾部，并且由接口写入一个空白行。
        if not after.strip():
            endings = tuple(_LINE_BREAK.finditer(before))
            candidates.extend(before[: ending.start()] for ending in endings[-2:])
    return tuple(
        candidate
        for candidate in candidates
        if add_yaml_parent_navigation(path, candidate, link.label, link.destination) == text
    )
