"""页面标题、导航标签和结论标签共用的 CommonMark 可见文字规则。"""

from __future__ import annotations

import re
import string
from collections.abc import Sequence
from enum import StrEnum

from markdown_it.token import Token


class VisibleTextError(StrEnum):
    RAW_HTML = "raw_html"
    INLINE_STRUCTURE = "inline_structure"


_TEXT = frozenset({"text", "code_inline"})
_FORMAT = frozenset({"em_open", "em_close", "strong_open", "strong_close"})


def _contains_html(tokens: Sequence[Token]) -> bool:
    return any(
        token.type == "html_inline"
        or (token.children is not None and _contains_html(token.children))
        for token in tokens
    )


def decode_visible_text(tokens: Sequence[Token]) -> str | VisibleTextError:
    """返回已解码的文字或拒绝原因，不渲染 HTML，也不丢弃不允许的内联节点。"""
    if _contains_html(tokens):
        return VisibleTextError.RAW_HTML
    if any(token.type not in _TEXT | _FORMAT for token in tokens):
        return VisibleTextError.INLINE_STRUCTURE
    return "".join(token.content for token in tokens if token.type in _TEXT)


_PUNCTUATION = re.compile(f"[{re.escape(string.punctuation)}]")


def escape_visible_text(value: str) -> str:
    """把纯文本写成 CommonMark 源码，不把标点变成内联结构。"""
    return _PUNCTUATION.sub(lambda match: "\\" + match.group(), value)
