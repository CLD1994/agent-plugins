"""Plan a single Markdown move against the original file layout."""

from __future__ import annotations

import posixpath
import re
import stat
from collections.abc import Iterator
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from urllib.parse import quote, unquote

from markdown_it.common.utils import unescapeAll

from draft.errors import DraftError
from draft.markdown import extract_body_links
from draft.models import SourceSpan
from draft.wiki import BAD_PERCENT_ESCAPE, URI_SCHEME, WikiIssue, WikiIssueCode, iter_markdown_pages
from draft.wiki_notes import read_note

_SUFFIX = re.compile(r"[?#]")
_ENCODED_SEPARATOR = re.compile(r"%2f", re.IGNORECASE)


@dataclass(frozen=True)
class WikiMoveEdit:
    path: str
    path_after_move: str
    line: int
    start: int
    end: int
    before: str
    after: str


@dataclass(frozen=True)
class WikiMove:
    source: str
    destination: str
    edits: tuple[WikiMoveEdit, ...]


@dataclass(frozen=True)
class WikiBacklink:
    path: str
    line: int
    destination: str


@dataclass(frozen=True)
class WikiBacklinks:
    note: str
    backlinks: tuple[WikiBacklink, ...]


def _page_path(value: str) -> Path:
    parts = value.split("/")
    if (
        any(not part or part.startswith(".") or ":" in part for part in parts)
        or "\\" in value
        or "\0" in value
        or PurePosixPath(value).suffix != ".md"
    ):
        raise DraftError("wiki.move_page_path_invalid", details=(value,))
    return Path(*parts)


def _path_mode(path: Path) -> int:
    mode = path.lstat().st_mode
    if stat.S_ISLNK(mode) or path.is_junction():
        raise ValueError("symlink or junction")
    return mode


def _check_move_paths(root: Path, source: Path, destination: Path) -> None:
    for path in (source, destination):
        current = root
        for part in path.parts[:-1]:
            current /= part
            try:
                if not stat.S_ISDIR(_path_mode(current)):
                    raise ValueError("not a directory")
            except FileNotFoundError:
                break
            except ValueError as error:
                raise DraftError(
                    "wiki.move_path_unverified", path, details=(str(error),)
                ) from error
    try:
        if not stat.S_ISREG(_path_mode(root / source)):
            raise ValueError("not a regular file")
    except (FileNotFoundError, ValueError) as error:
        raise DraftError("wiki.move_path_unverified", source, details=(str(error),)) from error
    try:
        (root / destination).lstat()
    except FileNotFoundError:
        return
    raise DraftError("wiki.move_destination_exists", destination)


def _verify_link_target(root: Path, parent: Path, decoded: str) -> None:
    current = root / parent
    parts = decoded.split("/")
    for index, part in enumerate(parts):
        if part == "..":
            if current == root:
                raise ValueError("path traverses outside root")
            current = current.parent
        elif part not in {"", "."}:
            current /= part
        mode = _path_mode(current)
        if index < len(parts) - 1 and not stat.S_ISDIR(mode):
            raise ValueError("intermediate path is not a directory")


def _target(parent: Path, decoded: str) -> Path:
    return Path(posixpath.normpath(posixpath.join(parent.as_posix(), decoded)))


def _decode_relative_link(raw: str) -> tuple[str, str, str] | None:
    semantic = unescapeAll(raw)
    suffix = _SUFFIX.search(semantic)
    raw_path = semantic[: suffix.start()] if suffix else semantic
    if not raw_path or raw_path.startswith("/") or URI_SCHEME.match(raw_path):
        return None
    if BAD_PERCENT_ESCAPE.search(raw_path) or _ENCODED_SEPARATOR.search(raw_path):
        raise ValueError("unsupported URI escape")
    decoded = unquote(raw_path, errors="strict")
    if "\\\\" in decoded or "\0" in decoded or ":" in decoded:
        raise ValueError("unsupported relative path")
    return decoded, semantic, raw_path


def _rebase(
    root: Path, page: Path, new_page: Path, source: Path, destination: Path, raw: str
) -> str | None:
    relative = _decode_relative_link(raw)
    if relative is None:
        return None
    decoded, semantic, raw_path = relative

    target = _target(page.parent, decoded)
    if target.parts and target.parts[0] == "..":
        if page == source and target != _target(new_page.parent, decoded):
            raise ValueError("moving the page changes an out-of-root relative link")
        return None

    if page != source and target != source:
        # An alias could hide a link to the moved page. Do not follow it.
        with suppress(FileNotFoundError, NotADirectoryError):
            _verify_link_target(root, page.parent, decoded)
        return None

    _verify_link_target(root, page.parent, decoded)
    new_target = destination if target == source else target
    if new_page.parent == page.parent and target == new_target:
        return None
    raw_suffix = _SUFFIX.search(raw)
    exact_suffix = raw[raw_suffix.start() :] if raw_suffix else ""
    if unescapeAll(exact_suffix) != semantic[len(raw_path) :]:
        raise ValueError("cannot preserve the original query or fragment")
    relative = posixpath.relpath(new_target.as_posix(), new_page.parent.as_posix())
    if decoded.endswith("/") and not relative.endswith("/"):
        relative += "/"
    replacement = quote(relative, safe="/-._~") + exact_suffix
    return replacement if replacement != raw else None


def _wiki_root(root: Path) -> Path:
    if not root.is_dir() or root.is_symlink() or root.is_junction():
        raise DraftError("wiki.root_unavailable", root)
    return root.resolve()


def _scan_destinations(
    root: Path,
    *,
    skip: Path | None = None,
    deduplicate: bool = True,
    files: tuple[Path, ...] | None = None,
) -> Iterator[tuple[Path, int, SourceSpan, str]]:
    for file in sorted(
        iter_markdown_pages(root) if files is None else files,
        key=lambda path: path.relative_to(root).as_posix(),
    ):
        page = file.relative_to(root)
        if page == skip:
            continue
        try:
            text = file.read_bytes().decode("utf-8")
        except (OSError, UnicodeError) as error:
            raise DraftError("wiki.source_unreadable", page) from error
        try:
            links = extract_body_links(text)
        except DraftError as error:
            raise DraftError("wiki.source_unparseable", page, details=(error.code,)) from error
        seen: set[tuple[int, int]] = set()
        for link in links:
            span = link.destination_span
            key = span.start, span.end
            if not deduplicate or key not in seen:
                seen.add(key)
                yield page, link.line, span, text[span.start : span.end]


def _scan_inbound(
    root: Path, target_page: Path, *, deduplicate: bool, error_code: str
) -> Iterator[WikiBacklink]:
    for page, line, _, raw in _scan_destinations(root, skip=target_page, deduplicate=deduplicate):
        try:
            relative = _decode_relative_link(raw)
            if relative is None:
                continue
            decoded, _, _ = relative
            target = _target(page.parent, decoded)
            if target.parts and target.parts[0] == "..":
                continue
            if target == target_page:
                _verify_link_target(root, page.parent, decoded)
                yield WikiBacklink(page.as_posix(), line, raw)
            else:
                # Do not follow an alias which might lead to the source.
                with suppress(FileNotFoundError, NotADirectoryError):
                    _verify_link_target(root, page.parent, decoded)
        except (OSError, ValueError) as error:
            raise DraftError(error_code, page, line=line, details=(raw, str(error))) from error


def read_backlinks(root: Path, note: str) -> WikiBacklinks:
    target = read_note(root, note).path
    links = _scan_inbound(
        root, Path(target), deduplicate=False, error_code="wiki.backlink_unverified"
    )
    return WikiBacklinks(target, tuple(links))


def scan_move_inbound_pages(root: Path, source: str) -> tuple[str, ...]:
    """Read the remaining visible Markdown references to a still-present source page."""
    root = _wiki_root(root)
    old = _page_path(source)
    try:
        _verify_link_target(root, Path(), old.as_posix())
        if not stat.S_ISREG(_path_mode(root / old)):
            raise ValueError("not a regular file")
    except (OSError, ValueError) as error:
        raise DraftError("wiki.move_path_unverified", old, details=(str(error),)) from error

    links = _scan_inbound(root, old, deduplicate=True, error_code="wiki.move_link_unverified")
    return tuple(sorted({link.path for link in links}))


def preview_move(root: Path, source: str, destination: str) -> WikiMove:
    root = _wiki_root(root)
    old, new = _page_path(source), _page_path(destination)
    _check_move_paths(root, old, new)
    edits: list[WikiMoveEdit] = []
    for page, line, span, raw in _scan_destinations(root):
        new_page = new if page == old else page
        try:
            after = _rebase(root, page, new_page, old, new, raw)
        except (OSError, ValueError) as error:
            raise DraftError(
                "wiki.move_link_unverified", page, line=line, details=(raw, str(error))
            ) from error
        if after is not None:
            edits.append(
                WikiMoveEdit(
                    page.as_posix(), new_page.as_posix(), line, span.start, span.end, raw, after
                )
            )
    return WikiMove(old.as_posix(), new.as_posix(), tuple(edits))


@dataclass(frozen=True)
class WikiReachability:
    entries: tuple[str, ...]
    reachable: tuple[str, ...]
    unreachable: tuple[str, ...]
    missing_links: tuple[WikiIssue, ...]


def scan_reachability(root: Path, entries: tuple[str, ...]) -> WikiReachability:
    """Read the visible Wiki and traverse links from explicitly selected entry notes."""
    root = _wiki_root(root)
    roots = {_page_path(entry) for entry in entries}
    if not roots:
        raise DraftError("wiki.move_page_path_invalid", details=("需要至少一个入口",))
    files = tuple(iter_markdown_pages(root))
    graph: dict[Path, set[Path]] = {file.relative_to(root): set() for file in files}
    for entry in sorted(roots - graph.keys()):
        raise DraftError("wiki.note_missing", entry)

    missing: list[WikiIssue] = []
    for page, line, _, raw in _scan_destinations(root, deduplicate=False, files=files):
        try:
            relative = _decode_relative_link(raw)
            if relative is None:
                continue
            decoded, _, _ = relative
            target = _target(page.parent, decoded)
            if target.parts and target.parts[0] == "..":
                continue
            try:
                _verify_link_target(root, page.parent, decoded)
            except (FileNotFoundError, NotADirectoryError):
                missing.append(WikiIssue(WikiIssueCode.MISSING, page.as_posix(), line, raw))
                continue
            if target in graph:
                graph[page].add(target)
        except (OSError, ValueError) as error:
            raise DraftError(
                "wiki.reachability_unverified", page, line=line, details=(raw, str(error))
            ) from error

    visited: set[Path] = set()
    pending = list(roots)
    while pending:
        page = pending.pop()
        if page not in visited:
            visited.add(page)
            pending.extend(graph[page] - visited)
    return WikiReachability(
        tuple(sorted(path.as_posix() for path in roots)),
        tuple(sorted(path.as_posix() for path in visited)),
        tuple(sorted(path.as_posix() for path in graph.keys() - visited)),
        tuple(missing),
    )
