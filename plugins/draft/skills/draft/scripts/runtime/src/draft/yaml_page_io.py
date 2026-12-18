"""将受管理 YAML 页的页头事实与正文链接分开读取。"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from pathlib import Path

from draft.diagnostic_codes import CheckCode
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
class YamlPageContent:
    title: str | None
    metadata: FrontmatterMetadata | None
    diagnostics: tuple[FrontmatterDiagnostic, ...]
    body: str | None
    links: tuple[MarkdownLink, ...]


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
    return YamlPageContent(title, header.metadata, header.diagnostics, body, links)


def make_yaml_page(path: Path, metadata: FrontmatterMetadata, title: str, body: str) -> str:
    """生成新页；标题来自纯文本，正文原样追加在标题之后。"""
    if not title or title != title.strip() or "\r" in title or "\n" in title:
        raise DraftError("create.invalid_title", path)
    text = serialize_frontmatter(metadata, path, f"# {escape_visible_text(title)}\n{body}")
    if read_yaml_page(path, text).title != title:
        raise DraftError("create.title_roundtrip", path)
    return text
