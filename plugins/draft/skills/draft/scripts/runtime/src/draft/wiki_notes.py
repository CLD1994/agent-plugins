"""Read and search one explicitly named note in a plain Markdown wiki."""

from __future__ import annotations

import re
import stat
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from draft.errors import DraftError
from draft.wiki import iter_markdown_pages

_BAD_COMPONENT_CHAR = re.compile(r'[<>:"\\|?*\x00-\x1f]')
_DEVICE = re.compile(r"(?:CON|PRN|AUX|NUL|COM[0-9¹²³]|LPT[0-9¹²³])", re.IGNORECASE)


@dataclass(frozen=True)
class WikiNote:
    path: str
    content: str
    sha256: str


@dataclass(frozen=True)
class WikiNoteMatch:
    path: str
    line: int
    text: str


@dataclass(frozen=True)
class WikiNoteSearch:
    note: str | None
    matches: tuple[WikiNoteMatch, ...]


def _note_path(name: str) -> Path:
    parts = name.split("/")
    if not name.endswith(".md") or any(
        not part
        or part.startswith(".")
        or part.endswith((" ", "."))
        or _BAD_COMPONENT_CHAR.search(part)
        or _DEVICE.fullmatch(part.partition(".")[0].rstrip(" "))
        for part in parts
    ):
        raise DraftError("wiki.note_path_invalid", details=(name,))
    return Path(*parts)


def _is_link(path: Path, mode: int) -> bool:
    return stat.S_ISLNK(mode) or path.is_junction()


def _validate_root(root: Path) -> None:
    try:
        mode = root.lstat().st_mode
    except OSError as error:
        raise DraftError("wiki.root_unavailable", root) from error
    if _is_link(root, mode) or not stat.S_ISDIR(mode):
        raise DraftError("wiki.root_unavailable", root)


def _read_valid_note(root: Path, relative: Path) -> WikiNote:
    current = root
    try:
        for index, part in enumerate(relative.parts, start=1):
            current /= part
            mode = current.lstat().st_mode
            check_type = stat.S_ISREG if index == len(relative.parts) else stat.S_ISDIR
            if _is_link(current, mode) or not check_type(mode):
                raise DraftError("wiki.note_path_unverified", current.relative_to(root))
        raw = current.read_bytes()
        content = raw.decode("utf-8")
    except FileNotFoundError as error:
        raise DraftError("wiki.note_missing", relative) from error
    except (OSError, UnicodeError) as error:
        raise DraftError("wiki.source_unreadable", relative) from error
    return WikiNote(relative.as_posix(), content, sha256(raw).hexdigest())


def read_note(root: Path, name: str) -> WikiNote:
    relative = _note_path(name)
    _validate_root(root)
    return _read_valid_note(root, relative)


def search_notes(root: Path, query: str, *, note: str | None = None) -> WikiNoteSearch:
    if not query or "\r" in query or "\n" in query:
        raise DraftError("wiki.note_query_invalid")
    _validate_root(root)
    paths = (
        [_note_path(note)]
        if note is not None
        else sorted(
            (page.relative_to(root) for page in iter_markdown_pages(root)),
            key=lambda path: path.as_posix(),
        )
    )
    matches: list[WikiNoteMatch] = []
    for path in paths:
        page = _read_valid_note(root, path)
        lines = page.content.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        matches.extend(
            WikiNoteMatch(page.path, i, line) for i, line in enumerate(lines, 1) if query in line
        )
    return WikiNoteSearch(note, tuple(matches))
