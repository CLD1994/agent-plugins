"""Accepted-intent storage. Callers hold the Wiki's cooperative writer lock."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import cast

from draft.errors import DraftError
from draft.wiki_move_fs import (
    FileEvidence,
    inspect_wiki_file,
    open_wiki_directory,
    publish_wiki_file,
)

ACCEPTED_INTENT = "accepted.json"
_SCHEMA = 1
_LIMIT = 8 * 1024 * 1024
_SHA256 = re.compile(r"[0-9a-f]{64}")
_STAGE = re.compile(r"stage-[0-9a-f]{32}\.md")


@dataclass(frozen=True)
class StageRecord:
    name: str
    evidence: FileEvidence


@dataclass(frozen=True)
class BacklinkRecord:
    path: str
    before_sha256: str
    stage: StageRecord


@dataclass(frozen=True)
class AcceptedMove:
    source: str
    destination: str
    source_sha256: str
    destination_stage: StageRecord
    backlinks: tuple[BacklinkRecord, ...]


@dataclass(frozen=True)
class LoadedIntent:
    move: AcceptedMove
    evidence: FileEvidence


def _fields(data: object, *keys: str) -> dict[str, object]:
    if not isinstance(data, dict):
        raise ValueError("expected an object")
    fields = cast(dict[str, object], data)
    if fields.keys() != set(keys):
        raise ValueError("unexpected fields")
    return fields


def _unique_fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate JSON key")
    return result


def _page(data: object) -> str:
    if not isinstance(data, str) or not data.endswith(".md"):
        raise ValueError("expected an .md path")
    if any(not part or part.startswith(".") for part in data.split("/")) or any(
        c in data for c in ("\\", ":", "\0", "\r", "\n")
    ):
        raise ValueError("expected a visible root-relative path")
    return data


def _digest(data: object) -> str:
    if not isinstance(data, str) or _SHA256.fullmatch(data) is None:
        raise ValueError("expected lowercase SHA-256")
    return data


def _number(data: object, minimum: int) -> int:
    if type(data) is not int or data < minimum:
        raise ValueError("invalid inode or device")
    return data


def _stage(data: object) -> StageRecord:
    obj = _fields(data, "name", "evidence")
    name = obj["name"]
    if not isinstance(name, str) or _STAGE.fullmatch(name) is None:
        raise ValueError("invalid staging basename")
    ev = _fields(obj["evidence"], "device", "inode", "sha256")
    return StageRecord(
        name,
        FileEvidence(_number(ev["device"], 0), _number(ev["inode"], 1), _digest(ev["sha256"])),
    )


def _decode(data: bytes, path: Path) -> AcceptedMove:
    try:
        if len(data) > _LIMIT:
            raise ValueError("intent exceeds size limit")
        fields = _fields(
            json.loads(data.decode("utf-8"), object_pairs_hook=_unique_fields),
            "schema",
            "source",
            "destination",
            "source_sha256",
            "destination_stage",
            "backlinks",
        )
        if type(fields["schema"]) is not int or fields["schema"] != _SCHEMA:
            raise ValueError("unsupported intent schema")
        source, destination = _page(fields["source"]), _page(fields["destination"])
        if source == destination:
            raise ValueError("source aliases destination")
        dest_stage = _stage(fields["destination_stage"])
        raw = fields["backlinks"]
        if not isinstance(raw, list):
            raise ValueError("expected a backlink list")
        paths, names = {source, destination}, {dest_stage.name}
        identities = {(dest_stage.evidence.device, dest_stage.evidence.inode)}
        backlinks: list[BacklinkRecord] = []
        for row in cast(list[object], raw):
            obj = _fields(row, "path", "before_sha256", "stage")
            page, stage = _page(obj["path"]), _stage(obj["stage"])
            identity = stage.evidence.device, stage.evidence.inode
            if page in paths or stage.name in names or identity in identities:
                raise ValueError("duplicate page or staged artifact")
            paths.add(page)
            names.add(stage.name)
            identities.add(identity)
            backlinks.append(BacklinkRecord(page, _digest(obj["before_sha256"]), stage))
        return AcceptedMove(
            source,
            destination,
            _digest(fields["source_sha256"]),
            dest_stage,
            tuple(backlinks),
        )
    except (ValueError, RecursionError) as error:
        raise DraftError("wiki.move_intent_invalid", path, details=(str(error),)) from error


def load_accepted_move(workspace: Path, *, completed: bool = False) -> LoadedIntent | None:
    """Return None only if the workspace exists and its intent entry is absent."""
    path = workspace / ("completed.json" if completed else ACCEPTED_INTENT)
    with open_wiki_directory(workspace) as directory:
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
        try:
            fd = os.open(path.name, flags, dir_fd=directory)
        except FileNotFoundError:
            return None
        except OSError as error:
            raise DraftError("wiki.move_intent_invalid", path, details=(str(error),)) from error
        with os.fdopen(fd, "rb") as stream:
            before = os.fstat(stream.fileno())
            if not stat.S_ISREG(before.st_mode):
                raise DraftError("wiki.move_intent_invalid", path)
            data = stream.read(_LIMIT + 1)
            after = os.fstat(stream.fileno())
            named = os.stat(path.name, dir_fd=directory, follow_symlinks=False)
            if (
                not os.path.samestat(after, named)
                or before.st_size != after.st_size
                or before.st_mtime_ns != after.st_mtime_ns
                or before.st_ctime_ns != after.st_ctime_ns
            ):
                raise DraftError("wiki.move_intent_invalid", path)
    return LoadedIntent(
        _decode(data, path),
        FileEvidence(before.st_dev, before.st_ino, hashlib.sha256(data).hexdigest()),
    )


def publish_accepted_move(workspace: Path, move: AcceptedMove) -> LoadedIntent:
    """Publish once; do not replace an existing intent, even if its bytes match.

    If publishing raises after linking, retain both accepted and pending entries.
    Never treat this error as permission to start business writes or discard intent.
    """
    path = workspace / ACCEPTED_INTENT
    data = (json.dumps({"schema": _SCHEMA, **asdict(move)}, ensure_ascii=False) + "\n").encode()
    parsed = _decode(data, path)
    for stage in (parsed.destination_stage, *(r.stage for r in parsed.backlinks)):
        if inspect_wiki_file(workspace / stage.name) != stage.evidence:
            raise DraftError("wiki.move_stage_mismatch", workspace / stage.name)
    pending = workspace / f"intent-{uuid.uuid4().hex}.pending"
    with open_wiki_directory(workspace) as directory:
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
        fd = os.open(pending.name, flags, 0o600, dir_fd=directory)
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            st = os.fstat(stream.fileno())
        evidence = FileEvidence(st.st_dev, st.st_ino, hashlib.sha256(data).hexdigest())
        try:
            publish_wiki_file(pending, path, evidence)
        except DraftError as error:
            if error.code == "wiki.move_destination_exists":
                os.unlink(pending.name, dir_fd=directory)
                raise DraftError("wiki.move_intent_exists", path) from error
            raise
        os.unlink(pending.name, dir_fd=directory)
    return LoadedIntent(parsed, evidence)
