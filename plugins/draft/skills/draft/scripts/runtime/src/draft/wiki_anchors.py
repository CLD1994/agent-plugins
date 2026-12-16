"""Exact decoded heading-text checks for opt-in plain Wiki diagnostics."""

from __future__ import annotations

import posixpath
import stat
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from urllib.parse import unquote

from draft.markdown import COMMONMARK
from draft.wiki import BAD_PERCENT_ESCAPE, URI_SCHEME, WikiIssueCode


@dataclass(frozen=True)
class _Headings:
    titles: tuple[str, ...]
    complete: bool


def _headings(body: str) -> _Headings:
    tokens = COMMONMARK.parse(body, {})
    titles: list[str] = []
    complete = True
    for index, token in enumerate(tokens):
        if token.type == "html_block" or any(
            child.type == "html_inline" for child in token.children or ()
        ):
            complete = False
        if token.type != "heading_open":
            continue
        children = tokens[index + 1].children or []
        if not children or any(child.type != "text" for child in children):
            complete = False
            continue
        title = "".join(child.content for child in children)
        if not title.strip():
            complete = False
            continue
        titles.append(title)
    return _Headings(tuple(titles), complete)


def _target(root: Path, source: Path, destination: str) -> Path | WikiIssueCode | None:
    raw = destination.partition("?")[0]
    if not raw:
        return source if not destination else WikiIssueCode.ANCHOR_UNVERIFIED
    if raw.startswith("/") or URI_SCHEME.match(raw):
        return None
    if BAD_PERCENT_ESCAPE.search(raw):
        return WikiIssueCode.ANCHOR_UNVERIFIED
    try:
        decoded = unquote(raw, errors="strict")
    except UnicodeDecodeError:
        return WikiIssueCode.ANCHOR_UNVERIFIED
    if decoded.startswith("/") or URI_SCHEME.match(decoded):
        return None
    parent = PurePosixPath(source.parent.as_posix())
    target = PurePosixPath(posixpath.normpath((parent / decoded).as_posix()))
    if target.parts and target.parts[0] == "..":
        return None
    if (
        "\\" in decoded
        or "\0" in decoded
        or target.suffix != ".md"
        or any(part.startswith(".") for part in target.parts)
    ):
        return WikiIssueCode.ANCHOR_UNVERIFIED
    current = root / source.parent
    mode = 0
    components = decoded.split("/")
    for index, part in enumerate(components):
        if part == "..":
            if current == root:
                return WikiIssueCode.ANCHOR_UNVERIFIED
            current = current.parent
        elif part not in {"", "."}:
            if part.startswith("."):
                return WikiIssueCode.ANCHOR_UNVERIFIED
            current /= part
        try:
            mode = current.lstat().st_mode
            if stat.S_ISLNK(mode) or current.is_junction():
                return WikiIssueCode.ANCHOR_UNVERIFIED
            if index < len(components) - 1 and not stat.S_ISDIR(mode):
                return WikiIssueCode.ANCHOR_UNVERIFIED
        except OSError:
            return WikiIssueCode.ANCHOR_UNVERIFIED
    if not stat.S_ISREG(mode):
        return WikiIssueCode.ANCHOR_UNVERIFIED
    return Path(*target.parts)


class WikiAnchorCheck:
    """Cache heading parses per target for one read-only scan."""

    def __init__(self, root: Path) -> None:
        self._root = root
        self._cache: dict[Path, _Headings] = {}

    def remember(self, source: Path, body: str) -> None:
        self._cache[source] = _headings(body)

    def check(self, source: Path, destination: str) -> WikiIssueCode | None:
        path, separator, raw = destination.partition("#")
        if not separator or not raw:
            return None
        target = _target(self._root, source, path)
        if not isinstance(target, Path):
            return target
        if BAD_PERCENT_ESCAPE.search(raw):
            return WikiIssueCode.ANCHOR_UNVERIFIED
        try:
            fragment = unquote(raw, errors="strict")
        except UnicodeDecodeError:
            return WikiIssueCode.ANCHOR_UNVERIFIED
        if (
            not fragment.strip()
            or "#" in fragment
            or fragment.startswith(("^", ":~:"))
            or any(ord(char) < 32 or ord(char) == 127 for char in fragment)
        ):
            return WikiIssueCode.ANCHOR_UNVERIFIED
        headings = self._cache.get(target)
        if headings is None:
            return WikiIssueCode.ANCHOR_UNVERIFIED
        matches = headings.titles.count(fragment)
        if matches > 1 or not headings.complete:
            return WikiIssueCode.ANCHOR_UNVERIFIED
        if matches == 0:
            return WikiIssueCode.ANCHOR_MISSING
        return None
