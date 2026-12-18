"""用页内发布标记把本机登记绑定到当前页面。"""

from __future__ import annotations

import os
import re
import stat
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

from draft.errors import DraftError
from draft.markdown import COMMONMARK
from draft.observations import EntryKind
from draft.operations import anchored_leaf, sha256_bytes
from draft.plugin_host import registry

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


def require_publication_page(root: Path, path: Path, digest: str, operation_id: str) -> bytes:
    """只接受与读集摘要、已登记发布同时匹配的页面。"""
    with anchored_leaf(root, path, code="plugin.target_unowned", code_path=root / path) as leaf:
        if leaf.classify() is not EntryKind.FILE:
            raise DraftError("plugin.target_unowned")
        body = leaf.read()
    if sha256_bytes(body) != digest:
        raise DraftError("operation.external_change", root / path)
    if _MARKER.findall(body) != [operation_id.encode("ascii")]:
        raise DraftError("plugin.target_unowned")
    return body


def require_takeover_page(root: Path, target: Path, expected: str) -> bytes:
    with anchored_leaf(root, target, code="plugin.target_unowned", code_path=root / target) as leaf:
        if leaf.classify() is not EntryKind.FILE:
            raise DraftError("plugin.target_unowned", target)
        body = leaf.read()
    if sha256_bytes(body) != expected:
        raise DraftError("plugin.takeover_changed", target)
    if _PREFIX in body:
        raise DraftError("plugin.target_unowned", target)
    return body


@contextmanager
def publication_lock(identity: str) -> Generator[None, None, None]:
    """在一个 Wiki 内串行化派生页发布与归属恢复。"""
    if os.name != "posix":
        raise DraftError("plugin.platform_unverified")
    import fcntl

    directory = registry.state_directory() / "publications"
    path = directory / identity
    if any(item.is_symlink() for item in path.parents):
        raise DraftError("plugin.state_invalid")
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise DraftError("plugin.state_invalid")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise DraftError("plugin.busy") from error
        yield
    finally:
        os.close(fd)


def render_yaml_publication(path: Path, body: bytes, base: bytes, operation_id: str) -> bytes:
    """沿用核心生成或已有页面的页头，插件只提供派生正文。"""
    from draft.frontmatter import parse_frontmatter

    previous = base.decode("utf-8")
    parsed = parse_frontmatter(previous, path)
    if not parsed.is_valid or parsed.body_start is None:
        raise DraftError("plugin.page_format_invalid", path)
    _, after_title = yaml_publication_heading(path, body)
    # 标题既是正文首行，也是父页面导航的引用事实。发布不负责重命名页面。
    existing_body = previous[parsed.body_start :]
    tokens = COMMONMARK.parse(existing_body, {})
    if (
        not tokens
        or tokens[0].type != "heading_open"
        or tokens[0].tag != "h1"
        or tokens[0].map is None
    ):
        raise DraftError("plugin.page_format_invalid", path)
    head_start, head_stop = tokens[0].map
    front = (
        "".join(existing_body.splitlines(keepends=True)[head_start:head_stop])
        .encode()
        .rstrip(b"\r\n")
    )
    rest = b"".join(body.splitlines(keepends=True)[after_title:])
    return (
        previous[: parsed.body_start].encode()
        + front
        + b"\n\n"
        + _PREFIX
        + operation_id.encode("ascii")
        + b" -->\n\n"
        + rest.lstrip(b"\r\n")
    )


def yaml_publication_heading(path: Path, body: bytes) -> tuple[str, int]:
    if _PREFIX in body:
        raise DraftError("plugin.publication_marker_reserved", path)
    tokens = COMMONMARK.parse(body.decode("utf-8"), {})
    if len(tokens) < 3 or tokens[0].type != "heading_open" or tokens[0].tag != "h1":
        raise DraftError("plugin.page_format_invalid", path)
    heading = tokens[1].content.strip()
    if not heading or tokens[0].map is None:
        raise DraftError("plugin.page_format_invalid", path)
    return heading, tokens[0].map[1]
