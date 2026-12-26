"""按需生成结论页：固定机器产物形状的唯一生产权威来源。

所有权状态只从 not_generated 前进到 generated。生成器从导航树深度优先
收集 confirmed 页面，输出固定形状的结论页，并原子更新根导航与登记标记。
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Protocol

from markdown_it.tree import SyntaxTreeNode

from draft.diagnostic_codes import CheckCode, NavigationReason
from draft.errors import DraftError
from draft.graph import (
    CONCLUSIONS_PAGE,
    MARKER_PATH,
    PAGES_DIR,
    ROOT_PAGE,
    DraftGraph,
    MarkerSnapshot,
    MarkerState,
    WikiPageProtocol,
    marker_bytes,
    resolve_local_destination,
)
from draft.markdown import COMMONMARK, rewrite_link_destinations
from draft.models import (
    FileMutation,
    MarkdownLink,
    MutationKind,
    OperationKind,
    OperationPlan,
    OperationResult,
    PageDocument,
    RelationCode,
    ResultWarning,
    SourceSpan,
    StatusCode,
)
from draft.operations import operation_protocol_metadata, sha256_bytes
from draft.vocabulary import ConclusionsState, status_label


class ConclusionsView(Protocol):
    """生成器需要的只读图结构；DraftGraph 与内存替身都满足。"""

    @property
    def root(self) -> Path: ...

    @property
    def pages(self) -> Mapping[Path, PageDocument]: ...

    @property
    def parents(self) -> Mapping[Path, Path]: ...

    @property
    def children(self) -> Mapping[Path, tuple[Path, ...]]: ...


CONCLUSIONS_TITLE = "结论汇总"
CONCLUSIONS_HEADING = "## 已确认结论"
DISPUTED_HEADING = "## 受质疑结论"
_LINE_BREAK = re.compile(r"\r\n?|\n")

# 所有权状态由 vocabulary 权威定义；此处再导出方便生成器消费者统一导入。
__all__ = [
    "ConclusionsState",
    "GenerationResult",
    "GenerationPlan",
    "GenerationReason",
    "is_conclusions_document",
    "is_conclusions_nav_canonical",
    "plan_generation",
]

_SUBTOPIC_HEADING = re.compile(r"^## 子主题\s*$")


def is_canonical_conclusions_entry(line: str) -> bool:
    """单行是否为规范结论条目：``- [标题](相对路径)``，整行恰好一个非图片链接。

    规格 §12.4 的列表形状是“只包含标题和链接”的扁平条目。不靠文本正则近似，
    而是解析整行并校验：列表项标记恰为 ``-``，标记之后的内容恰好由一个非图片
    Markdown 链接组成，标签转义后与解析结果闭合，目标为允许的相对路径语法
    （无协议、绝对路径或 tooltip）。
    """
    from draft.errors import DraftError
    from draft.markdown import escape_link_label, list_item_content, parse_page

    content = list_item_content(line)
    if content is None:
        return False
    # 通用列表识别用于判断“是否列表项”；规范结论条目的标记必须恰为 ``-``。
    if not line.startswith("-"):
        return False
    content = content.strip()
    try:
        parsed = parse_page(Path("__entry__.md"), f"# x\n\n> 状态：`待讨论`\n\n{content}\n")
    except DraftError:
        return False
    links = [link for link in parsed.links if not link.is_image]
    if len(links) != 1:
        return False
    (link,) = links
    if not link.label.strip():
        return False
    if not _entry_destination_ok(link.destination):
        return False
    # 标签用与生成器相同的转义边界重新编码后必须与原文闭合（含 [ ] 转义标题）。
    return content == f"[{escape_link_label(link.label)}]({link.destination})"


def _entry_destination_ok(destination: str) -> bool:
    """允许的目标语法：非空、相对路径、无协议/绝对前缀。"""
    if not destination:
        return False
    if destination.startswith("/"):
        return False
    return ":" not in destination.split("/", 1)[0]


def is_conclusions_document(document: PageDocument, root: Path) -> bool:
    """结论页固定机器形状：一级标题、状态、父主题、章节标题与列表形状。

    生成、检查、页面创建和结构操作必须依据同一套形状定义识别结论页，
    不分别复制标题或链接字面量后各自判断（规格 §12.4）。

    状态允许生成器写出的 ``proposed`` 与规格 §12.5 允许机器所有权下由 Agent
    推进的 ``confirmed``；其余区域保持固定：唯一父主题指向根、唯一
    ``## 已确认结论`` 章节、无额外标题或段落，章节后只允许
    ``- [标题](路径)`` 扁平条目。
    """
    from draft.graph import resolve_local_destination

    if document.title != CONCLUSIONS_TITLE:
        return False
    if document.status.code not in (StatusCode.PROPOSED, StatusCode.CONFIRMED):
        return False
    parents = [r for r in document.relations if r.code is RelationCode.PARENT]
    if len(parents) != 1:
        return False
    try:
        target, _anchor = resolve_local_destination(
            document.path, parents[0].link.destination, root
        )
    except DraftError:
        return False
    if target != ROOT_PAGE:
        return False

    lines = document.text.splitlines()
    headings_1 = [line for line in lines if line.startswith("# ") and not line.startswith("##")]
    if len(headings_1) != 1 or headings_1[0].strip() != f"# {CONCLUSIONS_TITLE}":
        return False
    headings_2 = [
        index
        for index, line in enumerate(lines)
        if line.startswith("## ") and not line.startswith("###")
    ]
    if len(headings_2) != 1:
        return False
    heading_index = headings_2[0]
    if lines[heading_index].strip() != CONCLUSIONS_HEADING:
        return False
    if any(line.startswith("###") for line in lines):
        return False

    # 章节标题前的机器块：只允许状态行、空引用行与父主题行。
    machine: list[str] = []
    for line in lines[:heading_index]:
        stripped = line.strip()
        if not stripped or stripped == f"# {CONCLUSIONS_TITLE}":
            continue
        machine.append(stripped)
    if len(machine) != 3:
        return False
    if not machine[0].startswith("> 状态："):
        return False
    if machine[1] != ">":
        return False
    if not machine[2].startswith("> 父主题："):
        return False

    for line in lines[heading_index + 1 :]:
        stripped = line.strip()
        if not stripped:
            continue
        if not is_canonical_conclusions_entry(stripped):
            return False
    return True


def _subtopic_section(index_text: str) -> tuple[int, int] | None:
    """根索引 ``## 子主题`` 小节的行区间 ``[start, end)``；无该小节时返回 None。

    ``end`` 是下一个 ``#``/``##`` 级别标题的行号；更深小节（``###``）仍属于
    本小节，不提前截断。
    """
    lines = index_text.split("\n")
    start = next((index for index, line in enumerate(lines) if _SUBTOPIC_HEADING.match(line)), None)
    if start is None:
        return None
    end = len(lines)
    for index in range(start + 1, len(lines)):
        line = lines[index]
        if line.startswith("# ") or line.startswith("## "):
            end = index
            break
    return start, end


def _conclusions_nav_links(index_text: str, root: Path) -> list[MarkdownLink]:
    """``## 子主题`` 小节内指向结论页的链接；小节外链接不计入导航。"""
    from draft.graph import resolve_local_destination
    from draft.markdown import parse_page

    document = parse_page(ROOT_PAGE, index_text)
    section = _subtopic_section(index_text)
    if section is None:
        return []
    start, end = section
    links: list[MarkdownLink] = []
    for link in document.links:
        line_index = index_text.count("\n", 0, link.whole_span.start)
        if not (start < line_index < end):
            continue
        try:
            target, _anchor = resolve_local_destination(ROOT_PAGE, link.destination, root)
        except DraftError:
            continue
        if target == CONCLUSIONS_PAGE:
            links.append(link)
    return links


@dataclass(frozen=True)
class YamlConclusionsNavigation:
    entries: tuple[tuple[MarkdownLink, SourceSpan], ...]
    insertion: int
    line_ending: str
    section_exists: bool
    canonical: bool


def read_yaml_conclusions_navigation(text: str, root: Path) -> YamlConclusionsNavigation:
    """定位根导航的保留项；栏目外的普通引用不参与生成或修复。"""
    from draft.yaml_page_io import read_yaml_page

    page = read_yaml_page(ROOT_PAGE, text)
    if page.body is None:
        raise DraftError(CheckCode.CONCLUSIONS_NAVIGATION_INVALID.value, ROOT_PAGE)
    nodes = SyntaxTreeNode(COMMONMARK.parse(page.body, {})).children
    headings = [
        index
        for index, node in enumerate(nodes)
        if node.type == "heading" and node.tag == "h2" and node.children[0].content == "子主题"
    ]
    if len(headings) > 1:
        raise DraftError(CheckCode.CONCLUSIONS_NAVIGATION_INVALID.value, ROOT_PAGE)
    body_start = len(text) - len(page.body)
    breaks = tuple(_LINE_BREAK.finditer(page.body))
    eol = breaks[0].group() if breaks else "\n"
    if not headings:
        return YamlConclusionsNavigation((), len(text), eol, False, False)
    (heading,) = headings
    section: list[SyntaxTreeNode] = []
    for node in nodes[heading + 1 :]:
        if node.type == "heading" and node.tag in ("h1", "h2"):
            break
        section.append(node)
    starts = (body_start, *(body_start + match.end() for match in breaks), len(text))
    first_line = len(_LINE_BREAK.findall(text[:body_start])) + 1
    heading_lines = nodes[heading].map
    assert heading_lines is not None
    last = section[-1].map if section else heading_lines
    assert last is not None
    entries: list[tuple[MarkdownLink, SourceSpan]] = []
    links_by_line: dict[int, list[MarkdownLink]] = {}
    for link in page.links:
        links_by_line.setdefault(link.line - first_line, []).append(link)
    for node in section:
        if node.type not in ("bullet_list", "ordered_list"):
            continue
        for item in node.children:
            if item.map is None:
                continue
            start, end = item.map
            for link in (
                link for line in range(start, end) for link in links_by_line.get(line, ())
            ):
                try:
                    target, _anchor = resolve_local_destination(ROOT_PAGE, link.destination, root)
                except DraftError:
                    continue
                if target != CONCLUSIONS_PAGE or link.is_image:
                    continue
                line = link.line - first_line
                prefix = text[starts[line] : link.whole_span.start]
                suffix = text[link.whole_span.end : starts[line + 1]]
                if (
                    line != start
                    or not re.fullmatch(r"(?:[-+*]|[0-9]+[.)])[ \t]+", prefix)
                    or suffix.strip()
                    or len(item.children) != 1
                ):
                    raise DraftError(CheckCode.CONCLUSIONS_NAVIGATION_INVALID.value, ROOT_PAGE)
                entries.append((link, SourceSpan(starts[line], starts[line + 1])))
    insertion = starts[last[1]]
    canonical = (
        len(entries) == 1
        and entries[0][1].end == insertion
        and text[entries[0][1].start : insertion].rstrip("\r\n")
        == f"- [{CONCLUSIONS_TITLE}]({CONCLUSIONS_PAGE.as_posix()})"
    )
    return YamlConclusionsNavigation(tuple(entries), insertion, eol, True, canonical)


def _ensure_yaml_conclusions_nav(text: str, navigation: YamlConclusionsNavigation) -> str:
    if navigation.canonical:
        return text
    eol = navigation.line_ending
    entry = f"- [{CONCLUSIONS_TITLE}]({CONCLUSIONS_PAGE.as_posix()}){eol}"
    edits: dict[SourceSpan, str] = {span: "" for _link, span in navigation.entries}
    point = navigation.insertion
    prefix = "" if text[:point].endswith(("\r", "\n")) else eol
    if not navigation.section_exists:
        prefix += f"{eol}## 子主题{eol}{eol}"
    # 把追加点与最后一项删除合并，避免重叠跨度。
    ending = next((span for span in edits if span.end == point), None)
    if ending is not None:
        edits[ending] = entry
    else:
        edits[SourceSpan(point, point)] = prefix + entry
    return rewrite_link_destinations(text, edits)


def _is_last_list_item(index_text: str, link: MarkdownLink, section_end: int) -> bool:
    """链接是小节内最后一个列表项；其后到小节结束不允许再有任何列表项。

    与 markdown 模块的列表识别规则一致（``-``/``+``/``*``/有序），不只看 ``- [``。
    """
    from draft.markdown import list_item_content

    lines = index_text.split("\n")
    line_index = index_text.count("\n", 0, link.whole_span.start)
    return all(
        list_item_content(line.strip()) is None for line in lines[line_index + 1 : section_end]
    )


def is_conclusions_nav_canonical(index_text: str, root: Path) -> bool:
    """根导航结论链接唯一、规范（标签与字面目标）且位于 ``## 子主题`` 最后（规格 §12.4）。"""
    links = _conclusions_nav_links(index_text, root)
    if len(links) != 1:
        return False
    (link,) = links
    if link.label != CONCLUSIONS_TITLE:
        return False
    if link.destination != CONCLUSIONS_PAGE.as_posix():
        return False
    section = _subtopic_section(index_text)
    assert section is not None
    _, end = section
    return _is_last_list_item(index_text, link, end)


class GenerationReason(StrEnum):
    NO_CONFIRMED_PAGES = "no_confirmed_pages"


def _confirmed_pages(graph: ConclusionsView) -> tuple[Path, ...]:
    """按父导航深度优先顺序收集 confirmed 页面，排除根与结论页。

    导航声明顺序必须可确定：子页未在父导航中声明时生成失败，提示先运行 check，
    不能退回按路径排序的近似结果（规格 §12.4）。
    """
    navigated: set[Path] = set()

    def walk(path: Path, order: list[Path]) -> None:
        if (
            path != ROOT_PAGE
            and path != CONCLUSIONS_PAGE
            and graph.pages.get(path, None) is not None
        ):
            page = graph.pages[path]
            if page.status.code is StatusCode.CONFIRMED:
                order.append(path)
        for child in _children_in_declaration_order(graph, path):
            if child in navigated:
                continue
            navigated.add(child)
            walk(child, order)

    order: list[Path] = []
    walk(ROOT_PAGE, order)
    # 未被根导航遍历到达的受管理页面（孤儿或父关系断裂）：导航结构不合法，
    # 禁止退回路径排序的近似结果（规格 §12.4）。
    unreached = sorted(
        page
        for page in graph.pages
        if page not in navigated and page not in (ROOT_PAGE, CONCLUSIONS_PAGE)
    )
    if unreached:
        raise DraftError(
            "conclusions.invalid_navigation",
            graph.root,
            details=(unreached[0].as_posix(),),
        )
    return tuple(order)


def _children_in_declaration_order(graph: ConclusionsView, parent: Path) -> tuple[Path, ...]:
    """按父页面导航声明顺序返回子页。"""
    return graph.children.get(parent, ())


def _render_conclusions(graph: ConclusionsView, confirmed: tuple[Path, ...]) -> str:
    lines = [
        f"# {CONCLUSIONS_TITLE}",
        "",
        f"> 状态：`{status_label(StatusCode.PROPOSED)}`",
        ">",
        "> 父主题：[根索引](index.md)",
        "",
        CONCLUSIONS_HEADING,
        "",
    ]
    for page in confirmed:
        document = graph.pages[page]
        lines.append(_render_conclusions_entry(page, document.title))
    return "\n".join(lines) + "\n"


def render_yaml_conclusions(graph: DraftGraph) -> str:
    """投影已确认页面和质疑来源，不改变现有关系或成员资格。"""
    from draft.frontmatter import FrontmatterMetadata
    from draft.models import StatusValue
    from draft.paths import relative_markdown_destination
    from draft.visible_text import escape_visible_text
    from draft.yaml_page_io import make_yaml_page

    confirmed = _confirmed_pages(graph)
    members = frozenset(confirmed)
    challengers: dict[Path, list[Path]] = {}
    for conclusion, challenger, _line in graph.relations.get(RelationCode.CHALLENGED_BY, ()):
        if conclusion in members:
            challengers.setdefault(conclusion, []).append(challenger)

    def entry(path: Path, *, indent: str = "") -> str:
        title = escape_visible_text(graph.pages[path].title)
        destination = relative_markdown_destination(CONCLUSIONS_PAGE, path, None)
        return f"{indent}- [{title}]({destination})"

    def section(heading: str, lines: list[str]) -> str:
        return f"{heading}\n\n" + ("\n".join(lines) + "\n" if lines else "")

    disputed: list[str] = []
    for conclusion in confirmed:
        sources = challengers.get(conclusion)
        if sources:
            disputed.append(entry(conclusion))
            disputed.extend(entry(path, indent="  ") for path in sorted(sources, key=Path.as_posix))
    confirmed_body = section(CONCLUSIONS_HEADING, [entry(path) for path in confirmed])
    separator = "\n" if confirmed else ""
    body = "\n" + confirmed_body + separator + section(DISPUTED_HEADING, disputed)
    metadata = FrontmatterMetadata(StatusValue(StatusCode.PROPOSED, None), ROOT_PAGE, ())
    return make_yaml_page(CONCLUSIONS_PAGE, metadata, CONCLUSIONS_TITLE, body)


@dataclass(frozen=True)
class ConclusionEntry:
    target: Path
    label: str
    destination_span: SourceSpan


def _read_conclusion_entry(
    paragraph: SyntaxTreeNode,
    link: MarkdownLink | None,
    text: str,
    root: Path,
    *,
    indent: str,
    line_start: int,
    line_end: int,
) -> ConclusionEntry | None:
    from draft.visible_text import VisibleTextError, decode_visible_text

    if paragraph.type != "paragraph" or len(paragraph.children) != 1 or link is None:
        return None
    inline = paragraph.children[0]
    tokens = inline.token.children if inline.token is not None else None
    if (
        not tokens
        or tokens[0].type != "link_open"
        or tokens[-1].type != "link_close"
        or tokens[0].attrGet("title") is not None
        or link.is_image
        or link.reference_label is not None
        or link.whole_span.start != line_start + len(indent) + 2
        or link.whole_span.end != line_end
        or text[line_start : link.whole_span.start] != f"{indent}- "
        or not _entry_destination_ok(link.destination)
        or "#" in link.destination
        or text[link.destination_span.end : line_end] != ")"
    ):
        return None
    label = decode_visible_text(tokens[1:-1])
    if isinstance(label, VisibleTextError) or not label.strip():
        return None
    try:
        target, anchor = resolve_local_destination(CONCLUSIONS_PAGE, link.destination, root)
    except DraftError:
        return None
    if anchor is not None or PAGES_DIR not in target.parents or target.suffix != ".md":
        return None
    return ConclusionEntry(target, label, link.destination_span)


def parse_yaml_conclusions(text: str, root: Path) -> tuple[ConclusionEntry, ...] | None:
    """认证两个栏目和每个链接的位置，不要求快照与当前成员相同。"""
    from draft.yaml_page_io import read_yaml_page

    try:
        page = read_yaml_page(CONCLUSIONS_PAGE, text)
    except DraftError:
        return None
    if (
        page.title != CONCLUSIONS_TITLE
        or page.body is None
        or page.metadata is None
        or page.metadata.status.code is not StatusCode.PROPOSED
        or page.metadata.note is not None
        or page.metadata.parent != ROOT_PAGE
        or page.metadata.relations
    ):
        return None
    header = text[: len(text) - len(page.body)]
    lines = _LINE_BREAK.split(header)
    if len(lines) != 5 or not lines[1].startswith("status:") or not lines[2].startswith("parent:"):
        return None
    nodes = SyntaxTreeNode(COMMONMARK.parse(page.body, {})).children
    breaks = tuple(_LINE_BREAK.finditer(page.body))
    starts = (0, *(match.end() for match in breaks))
    ends = (*(match.start() for match in breaks), len(page.body))
    body_start = len(text) - len(page.body)
    first_line = len(_LINE_BREAK.findall(text[:body_start])) + 1
    links_by_line: dict[int, list[MarkdownLink]] = {}
    for link in page.links:
        links_by_line.setdefault(link.line, []).append(link)

    def heading(node: SyntaxTreeNode, tag: str, spelling: str) -> bool:
        return (
            node.type == "heading"
            and node.tag == tag
            and node.map is not None
            and node.map[1] == node.map[0] + 1
            and page.body is not None
            and page.body[starts[node.map[0]] : ends[node.map[0]]] == spelling
        )

    def read_item(node: SyntaxTreeNode, indent: str) -> ConclusionEntry | None:
        if node.type != "list_item" or not node.children:
            return None
        paragraph = node.children[0]
        if paragraph.map is None or paragraph.map[1] != paragraph.map[0] + 1:
            return None
        line = paragraph.map[0]
        links = links_by_line.get(first_line + line, ())
        return _read_conclusion_entry(
            paragraph,
            links[0] if len(links) == 1 else None,
            text,
            root,
            indent=indent,
            line_start=body_start + starts[line],
            line_end=body_start + ends[line],
        )

    if len(nodes) < 3 or not heading(nodes[0], "h1", f"# {CONCLUSIONS_TITLE}"):
        return None
    position = 1
    entries: list[ConclusionEntry] = []
    for section in (CONCLUSIONS_HEADING, DISPUTED_HEADING):
        if position >= len(nodes) or not heading(nodes[position], "h2", section):
            return None
        position += 1
        if position >= len(nodes) or nodes[position].type != "bullet_list":
            continue
        for item in nodes[position].children:
            entry = read_item(item, "")
            if entry is None:
                return None
            entries.append(entry)
            if section == CONCLUSIONS_HEADING:
                if len(item.children) != 1:
                    return None
                continue
            if len(item.children) != 2 or item.children[1].type != "bullet_list":
                return None
            for nested in item.children[1].children:
                source = read_item(nested, "  ")
                if source is None or len(nested.children) != 1:
                    return None
                entries.append(source)
        position += 1
    if position != len(nodes):
        return None
    return tuple(entries)


def remap_yaml_conclusions(graph: DraftGraph, mapping: Mapping[Path, Path]) -> str:
    """只调整经过认证的链接目标，保留已有快照的成员、标签和顺序。"""
    from draft.paths import relative_markdown_destination

    document = graph.pages.get(CONCLUSIONS_PAGE)
    if document is None:
        raise DraftError(CheckCode.CONCLUSIONS_SHAPE_INVALID.value, CONCLUSIONS_PAGE)
    entries = parse_yaml_conclusions(document.text, graph.root)
    if entries is None:
        raise DraftError(CheckCode.CONCLUSIONS_SHAPE_INVALID.value, CONCLUSIONS_PAGE)
    edits = {
        entry.destination_span: relative_markdown_destination(
            CONCLUSIONS_PAGE, mapping[entry.target], None
        )
        for entry in entries
        if entry.target in mapping and mapping[entry.target] != entry.target
    }
    return rewrite_link_destinations(document.text, edits)


def _render_conclusions_entry(page: Path, title: str) -> str:
    """生成单条结论条目：标题经与导航同一转义边界编码，解析标签必须还原为原始标题。"""
    from draft.errors import DraftError
    from draft.markdown import escape_link_label, parse_page

    entry = f"- [{escape_link_label(title)}]({page.as_posix()})"
    parsed = parse_page(Path("__entry__.md"), f"# x\n\n> 状态：`待讨论`\n\n{entry}\n")
    if not parsed.links or parsed.links[0].label != title:
        raise DraftError("conclusions.title_roundtrip", page)
    return entry


def _ensure_conclusions_nav(index_text: str, root: Path) -> str:
    """保证根导航结论链接唯一、规范（标签/字面目标）且位于 ``## 子主题`` 最后。

    缺失、错位、重复或非规范形式都移除后重建规范链接。
    """
    from draft.markdown import append_parent_navigation, remove_parent_navigation_many

    if is_conclusions_nav_canonical(index_text, root):
        return index_text
    links = _conclusions_nav_links(index_text, root)
    if links:
        index_text = remove_parent_navigation_many(index_text, links)
    return append_parent_navigation(index_text, CONCLUSIONS_TITLE, CONCLUSIONS_PAGE.as_posix())


@dataclass(frozen=True)
class GenerationPlan:
    generated: bool
    reason: GenerationReason | None
    operation: OperationPlan | None


@dataclass(frozen=True)
class GenerationResult:
    """结论生成的执行结果：计划与实际 operation 结果保持分离。"""

    generated: bool
    reason: GenerationReason | None
    operation: OperationResult | None
    warnings: tuple[ResultWarning, ...] = ()


def plan_generation(
    graph: ConclusionsView,
    *,
    marker: MarkerSnapshot,
) -> GenerationPlan:
    """构造结论生成计划；不执行写入。marker 为调用方一次读取的 snapshot（round-15 H1）。

    conclusions_state/root_state、marker mutation before、after bytes 与观察清单全部
    来自同一 snapshot，不重新读取 live marker。
    """
    yaml = marker.state.page_protocol is WikiPageProtocol.YAML
    yaml_graph = graph if yaml and isinstance(graph, DraftGraph) else None
    navigation = None
    if yaml:
        if yaml_graph is None or yaml_graph.page_protocol is not WikiPageProtocol.YAML:
            raise DraftError(CheckCode.FORMAT_UNSUPPORTED.value, graph.root / MARKER_PATH)
        for path, header in yaml_graph.yaml_metadata.items():
            if any(
                path == CONCLUSIONS_PAGE or relation.target == CONCLUSIONS_PAGE
                for relation in header.relations
            ):
                raise DraftError("relation.endpoint_invalid", path)
        root_document = graph.pages.get(ROOT_PAGE)
        if root_document is None:
            raise DraftError("runtime.closure_incomplete", graph.root)
        from draft.checker import check_graph

        navigation = read_yaml_conclusions_navigation(root_document.text, graph.root)
        replaceable_lines = {link.line for link, _span in navigation.entries}
        for issue in check_graph(yaml_graph).errors:
            if issue.path == CONCLUSIONS_PAGE:
                continue
            if (
                issue.code == CheckCode.NAVIGATION_INVALID.value
                and issue.path == ROOT_PAGE
                and issue.line in replaceable_lines
                and issue.details
                in (
                    (NavigationReason.CONTENT_INVALID.value,),
                    (NavigationReason.TARGET_INVALID.value,),
                )
            ):
                continue
            raise DraftError(
                issue.code, issue.path or graph.root, details=issue.details, line=issue.line
            )
    state = marker.state.conclusions_state
    root_state = marker.state.root_state
    confirmed = _confirmed_pages(graph)
    if state is ConclusionsState.NOT_GENERATED:
        conclusions_path = graph.root / CONCLUSIONS_PAGE
        if yaml and (conclusions_path.exists() or conclusions_path.is_symlink()):
            raise DraftError("conclusions.conflict", conclusions_path)
        if CONCLUSIONS_PAGE in graph.pages or (
            conclusions_path.is_file() and not conclusions_path.is_symlink()
        ):
            raise DraftError(
                CheckCode.CONCLUSIONS_UNEXPECTED_FILE.value, graph.root / CONCLUSIONS_PAGE
            )
        if navigation is not None and navigation.entries:
            raise DraftError("conclusions.conflict", graph.root / ROOT_PAGE)
        if not confirmed:
            return GenerationPlan(
                generated=False, reason=GenerationReason.NO_CONFIRMED_PAGES, operation=None
            )
    mutations: list[FileMutation] = []
    index = graph.pages.get(ROOT_PAGE)
    index_text = index.text if index is not None else ""
    if index is not None:
        # 已生成时根导航结论链接缺失或错位必须修复；未生成时首次生成创建。
        index_text = (
            _ensure_yaml_conclusions_nav(index_text, navigation)
            if navigation is not None
            else _ensure_conclusions_nav(index_text, graph.root)
        )

    rendered = (
        render_yaml_conclusions(yaml_graph)
        if yaml_graph is not None
        else _render_conclusions(graph, confirmed)
    )
    previous_document = graph.pages.get(CONCLUSIONS_PAGE)
    conclusions_path = graph.root / CONCLUSIONS_PAGE
    # 优先使用已解析的页面文本；解析失败的损坏页回退到磁盘原文，保证可重写。
    if previous_document is not None:
        previous_bytes = previous_document.text.encode("utf-8")
        digest_provider = getattr(graph, "page_digest", None)
        conclusions_before = (
            digest_provider(CONCLUSIONS_PAGE)
            if digest_provider is not None
            else sha256_bytes(previous_bytes)
        )
    elif conclusions_path.is_file() and not conclusions_path.is_symlink():
        previous_bytes = conclusions_path.read_bytes()
        conclusions_before = sha256_bytes(previous_bytes)
    else:
        previous_bytes = None
        conclusions_before = None
    previous = previous_bytes is not None
    rendered_bytes = rendered.encode("utf-8")

    conclusions_changed = not previous or previous_bytes != rendered_bytes
    index_changed = index is not None and index_text != index.text
    # 结论页与根导航都无需变化：幂等，不产生公开效果。
    if not conclusions_changed and not index_changed:
        return GenerationPlan(generated=True, reason=None, operation=None)

    if conclusions_changed:
        mutations.append(
            FileMutation(
                CONCLUSIONS_PAGE,
                MutationKind.WRITE,
                conclusions_before,
                sha256_bytes(rendered_bytes),
                rendered_bytes,
            )
        )
    if index_changed:
        assert index is not None
        digest_provider = getattr(graph, "page_digest", None)
        index_before = (
            digest_provider(ROOT_PAGE)
            if digest_provider is not None
            else sha256_bytes(index.text.encode("utf-8"))
        )
        mutations.append(
            FileMutation(
                ROOT_PAGE,
                MutationKind.WRITE,
                index_before,
                sha256_bytes(index_text.encode("utf-8")),
                index_text.encode("utf-8"),
            )
        )
    next_marker = marker_bytes(
        root_state,
        ConclusionsState.GENERATED,
        protocol=marker.state.page_protocol,
        yaml_cli_enabled=marker.state.yaml_cli_enabled,
    )
    mutations.append(
        FileMutation(
            MARKER_PATH,
            MutationKind.WRITE,
            marker.sha256,
            sha256_bytes(next_marker),
            next_marker,
        )
    )
    from draft.plan_effects import PlanAction, PlanEffect

    effects = [
        PlanEffect(action=PlanAction.MODIFY, path=path)
        for path in (
            *((CONCLUSIONS_PAGE,) if conclusions_changed else ()),
            *((ROOT_PAGE,) if index_changed else ()),
        )
    ]
    from draft.observations import graph_observations

    plan = OperationPlan(
        kind=OperationKind.GENERATE_CONCLUSIONS,
        root=graph.root,
        mutations=tuple(mutations),
        root_state=root_state,
        observations=graph_observations(graph, marker=marker),
        effects=tuple(effects),
        metadata=operation_protocol_metadata(marker.state.page_protocol),
    )
    return GenerationPlan(generated=True, reason=None, operation=plan)


def generate_conclusions(root: Path) -> GenerationResult:
    """按需生成结论页并原子更新根导航与登记标记；返回生成结果。

    门禁是生成器的可判定性而非一般健康：全部受管页面路径/标题/状态/导航可判定才
    允许（不可解析页面阻止，不完整导航由生成器报 conclusions.invalid_navigation）。
    结论页在 generated 所有权下是可替换的机器产物，损坏不阻止生成。
    """
    from draft.graph import read_marker_snapshot
    from draft.operations import execute_plan
    from draft.paths import resolve_draft_root
    from draft.query import load_tolerant_view

    resolved = resolve_draft_root(root)
    marker = read_marker_snapshot(resolved)
    state = marker.state.conclusions_state
    view = load_tolerant_view(resolved, marker_state=marker.state)
    blocking = [
        path
        for path in view.blocking_paths
        if not (state is ConclusionsState.GENERATED and path == CONCLUSIONS_PAGE)
    ]
    if blocking:
        details = tuple(path.as_posix() for path in blocking)
        raise DraftError("conclusions.incomplete", resolved, details=details)
    graph = _load_graph_with_conclusions(resolved, marker.state)
    plan = plan_generation(graph, marker=marker)
    if plan.operation is None:
        return GenerationResult(generated=plan.generated, reason=plan.reason, operation=None)
    operation = execute_plan(plan.operation)
    return GenerationResult(
        generated=plan.generated,
        reason=plan.reason,
        operation=operation,
        warnings=operation.warnings,
    )


def load_generation_graph(root: Path, *, marker_state: MarkerState | None = None) -> DraftGraph:
    """加载生成器可重写结论页的容错快照。

    调用方持有同根 marker 状态时必须传入（与 load_graph_tolerant 同一不变量），
    传入后零读取；缺省时自读一次所有权状态。
    """
    from draft.graph import read_marker
    from draft.paths import resolve_draft_root

    resolved = resolve_draft_root(root)
    if marker_state is None:
        marker_state = read_marker(resolved)
    return _load_graph_with_conclusions(resolved, marker_state)


def _load_graph_with_conclusions(root: Path, marker_state: MarkerState | None) -> DraftGraph:
    """专用容错加载：generated 时容忍缺失/损坏的结论页（可替换目标）。"""
    from draft.graph import load_graph_tolerant

    state = marker_state.conclusions_state if marker_state is not None else None
    if state is ConclusionsState.GENERATED:
        conclusions = root / CONCLUSIONS_PAGE
        if conclusions.is_file() and not conclusions.is_symlink():
            # 保留文件以便生成器重写；不在这里做普通加载期检查。
            pass
    return load_graph_tolerant(root, marker_state=marker_state).graph
