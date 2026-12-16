"""Read-only relative-link checks for a plain Markdown directory."""

from __future__ import annotations

import os
import posixpath
import re
import stat
from collections.abc import Iterator
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path, PurePosixPath
from urllib.parse import unquote

from draft.errors import DraftError
from draft.markdown import extract_body_links

URI_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
BAD_PERCENT_ESCAPE = re.compile(r"%(?![0-9a-fA-F]{2})")


class WikiIssueCode(StrEnum):
    MISSING = "wiki.link_missing"
    INVALID = "wiki.link_invalid"
    ANCHOR_MISSING = "wiki.anchor_missing"
    ANCHOR_UNVERIFIED = "wiki.anchor_unverified"
    UNCHECKED_SYMLINK = "wiki.link_unchecked_symlink"


@dataclass(frozen=True)
class WikiIssue:
    code: WikiIssueCode
    path: str
    line: int
    destination: str


@dataclass(frozen=True)
class WikiCheck:
    pages_checked: int
    issues: tuple[WikiIssue, ...]


def _raise_walk_error(error: OSError) -> None:
    raise error


def iter_markdown_pages(root: Path) -> Iterator[Path]:
    for dirpath, dirnames, filenames in os.walk(root, onerror=_raise_walk_error):
        directory = Path(dirpath)
        dirnames[:] = sorted(
            name
            for name in dirnames
            if not name.startswith(".")
            and not (directory / name).is_symlink()
            and not (directory / name).is_junction()
        )
        for name in sorted(filenames):
            path = directory / name
            if name.startswith(".") or path.suffix != ".md":
                continue
            if stat.S_ISREG(path.lstat().st_mode):
                yield path


def _check_link(root: Path, source: Path, destination: str) -> WikiIssueCode | None:
    raw = destination.partition("#")[0].partition("?")[0]
    if not raw or raw.startswith("/") or URI_SCHEME.match(raw):
        return None
    if BAD_PERCENT_ESCAPE.search(raw):
        return WikiIssueCode.INVALID
    try:
        decoded = unquote(raw, errors="strict")
    except UnicodeDecodeError:
        return WikiIssueCode.INVALID
    if decoded.startswith("/") or URI_SCHEME.match(decoded):
        return None
    if "\\" in decoded or "\0" in decoded:
        return WikiIssueCode.INVALID

    relative = PurePosixPath(
        posixpath.normpath((PurePosixPath(source.parent.as_posix()) / decoded).as_posix())
    )
    if relative.parts and relative.parts[0] == "..":
        return None

    current = root
    for part in relative.parts:
        current /= part
        try:
            if stat.S_ISLNK(current.lstat().st_mode):
                return WikiIssueCode.UNCHECKED_SYMLINK
        except (FileNotFoundError, NotADirectoryError):
            return WikiIssueCode.MISSING
    return None


def check_wiki(root: Path, *, anchors: bool = False) -> WikiCheck:
    if not root.is_dir():
        raise DraftError("wiki.root_unavailable", root)
    root = root.resolve()
    if anchors:
        from draft.wiki_anchors import WikiAnchorCheck

        anchor_check = WikiAnchorCheck(root)
    else:
        anchor_check = None
    issues: list[WikiIssue] = []
    pending: list[tuple[Path, int, str, WikiIssueCode | None]] = []
    pages_checked = 0
    for page in iter_markdown_pages(root):
        source = page.relative_to(root)
        try:
            body = page.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as error:
            raise DraftError("wiki.source_unreadable", source) from error
        try:
            links = extract_body_links(body)
        except DraftError as error:
            raise DraftError("wiki.source_unparseable", source, details=(error.code,)) from error
        if anchor_check is not None:
            anchor_check.remember(source, body)
        pages_checked += 1
        for link in links:
            code = _check_link(root, source, link.destination)
            if anchor_check is not None:
                pending.append((source, link.line, link.destination, code))
            elif code is not None:
                issues.append(WikiIssue(code, source.as_posix(), link.line, link.destination))
    if anchor_check is not None:
        for source, line, destination, code in pending:
            if code is None:
                code = anchor_check.check(source, destination)
            if code is not None:
                issues.append(WikiIssue(code, source.as_posix(), line, destination))
    return WikiCheck(pages_checked, tuple(issues))
