"""用页内发布标记把本机登记绑定到当前页面。"""

from __future__ import annotations

import re
from pathlib import Path

from draft.errors import DraftError
from draft.markdown import COMMONMARK
from draft.observations import EntryKind
from draft.operations import anchored_leaf, sha256_bytes

_PREFIX = b"<!-- draft:publication:"
_MARKER = re.compile(rb"^<!-- draft:publication:([0-9a-f]{32}) -->\r?$", re.MULTILINE)


def publication_bytes(content: bytes, operation_id: str) -> bytes:
    """宿主在管理块后写入操作标识；插件不能自行提供该标记。"""
    if _PREFIX in content:
        raise DraftError("plugin.publication_marker_reserved")
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError as error:
        raise DraftError("plugin.page_invalid_utf8") from error
    tokens = COMMONMARK.parse(text, {})
    if (
        len(tokens) < 4
        or tokens[0].type != "heading_open"
        or tokens[0].tag != "h1"
        or tokens[3].type != "blockquote_open"
        or tokens[3].map is None
    ):
        raise DraftError("plugin.page_format_invalid")
    after = tokens[3].map[1]
    lines = content.split(b"\n")
    head = b"\n".join(lines[:after])
    tail = b"\n".join(lines[after:])
    return head + b"\n\n" + _PREFIX + operation_id.encode("ascii") + b" -->\n\n" + tail


def require_publication_page(root: Path, path: Path, digest: str, operation_id: str) -> None:
    """只接受与读集摘要、已登记发布同时匹配的页面。"""
    with anchored_leaf(root, path, code="plugin.target_unowned", code_path=root / path) as leaf:
        if leaf.classify() is not EntryKind.FILE:
            raise DraftError("plugin.target_unowned")
        body = leaf.read()
    if sha256_bytes(body) != digest:
        raise DraftError("operation.external_change", root / path)
    if _MARKER.findall(body) != [operation_id.encode("ascii")]:
        raise DraftError("plugin.target_unowned")
