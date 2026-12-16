"""Apply or recover a plain-Wiki move with evidence under a cooperative lock."""

from __future__ import annotations

import hashlib
import os
import stat
import uuid
from collections.abc import Generator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from draft.errors import DraftError
from draft.wiki_move import WikiMoveEdit, preview_move, scan_move_inbound_pages
from draft.wiki_move_fs import (
    FileEvidence,
    inspect_wiki_file,
    open_wiki_directory,
    publish_wiki_file,
    wiki_write_lock,
)
from draft.wiki_move_intent import (
    ACCEPTED_INTENT,
    AcceptedMove,
    BacklinkRecord,
    LoadedIntent,
    StageRecord,
    load_accepted_move,
    publish_accepted_move,
)
from draft.wiki_move_state import (
    BacklinkState,
    DestinationState,
    IntentState,
    MoveObservation,
    RecoveryAction,
    RecoveryPlan,
    SourceState,
    classify_recovery,
)

WORKSPACE = ".draft-wiki"
COMPLETED_INTENT = "completed.json"


@dataclass(frozen=True)
class WikiMoveOutcome:
    status: Literal["completed", "no_pending"]
    source: str | None = None
    destination: str | None = None


def _blocked(*paths: Path) -> DraftError:
    return DraftError("wiki.move_recovery_blocked", *paths)


@contextmanager
def _workspace(root: Path, *, create: bool) -> Generator[Path | None]:
    workspace = root / WORKSPACE
    with open_wiki_directory(root) as directory:
        if create:
            with suppress(FileExistsError):
                os.mkdir(WORKSPACE, mode=0o700, dir_fd=directory)
        try:
            mode = os.stat(WORKSPACE, dir_fd=directory, follow_symlinks=False).st_mode
        except FileNotFoundError:
            yield None
            return
        if not stat.S_ISDIR(mode):
            raise _blocked(workspace)
    with wiki_write_lock(workspace / "lock"):
        yield workspace


def _observe(path: Path) -> FileEvidence | None:
    # A missing ancestor is not evidence that the final entry is absent.
    with open_wiki_directory(path.parent) as directory:
        try:
            os.stat(path.name, dir_fd=directory, follow_symlinks=False)
        except FileNotFoundError:
            return None
        return inspect_wiki_file(path)


def _read(path: Path) -> tuple[str, FileEvidence, int]:
    expected = inspect_wiki_file(path)
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
    with open_wiki_directory(path.parent) as directory:
        fd = os.open(path.name, flags, dir_fd=directory)
        with os.fdopen(fd, "rb") as stream:
            status = os.fstat(stream.fileno())
            if not stat.S_ISREG(status.st_mode):
                raise _blocked(path)
            data = stream.read()
    if (
        FileEvidence(status.st_dev, status.st_ino, hashlib.sha256(data).hexdigest()) != expected
        or inspect_wiki_file(path) != expected
    ):
        raise _blocked(path)
    return data.decode("utf-8"), expected, stat.S_IMODE(status.st_mode) & 0o777


def _stage(workspace: Path, text: str, mode: int) -> StageRecord:
    name = f"stage-{uuid.uuid4().hex}.md"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
    with open_wiki_directory(workspace) as directory:
        fd = os.open(name, flags, 0o600, dir_fd=directory)
        with os.fdopen(fd, "wb") as stream:
            stream.write(text.encode("utf-8"))
            stream.flush()
            os.fchmod(stream.fileno(), mode)
    return StageRecord(name, inspect_wiki_file(workspace / name))


def _rewrite(text: str, edits: list[WikiMoveEdit], page: Path) -> str:
    for edit in reversed(sorted(edits, key=lambda item: item.start)):
        if text[edit.start : edit.end] != edit.before:
            raise _blocked(page)
        text = text[: edit.start] + edit.after + text[edit.end :]
    return text


def _prepare(root: Path, workspace: Path, source: str, destination: str) -> AcceptedMove:
    plan = preview_move(root, source, destination)
    edits: dict[str, list[WikiMoveEdit]] = {}
    for edit in plan.edits:
        edits.setdefault(edit.path, []).append(edit)
    with open_wiki_directory(root / Path(plan.destination).parent) as directory:
        device = os.fstat(directory).st_dev
    with open_wiki_directory(workspace) as directory:
        if os.fstat(directory).st_dev != device:
            raise DraftError("wiki.move_filesystem_unsupported", root / plan.destination)
    original, before, mode = _read(root / plan.source)
    if before.device != device:
        raise DraftError("wiki.move_filesystem_unsupported", root / plan.source)
    stage = _stage(
        workspace, _rewrite(original, edits.pop(plan.source, []), root / plan.source), mode
    )
    backlinks: list[BacklinkRecord] = []
    for path, replacements in sorted(edits.items()):
        text, evidence, mode = _read(root / path)
        if evidence.device != device:
            raise DraftError("wiki.move_filesystem_unsupported", root / path)
        rewritten = _rewrite(text, replacements, root / path)
        backlinks.append(BacklinkRecord(path, evidence.sha256, _stage(workspace, rewritten, mode)))
    return AcceptedMove(plan.source, plan.destination, before.sha256, stage, tuple(backlinks))


def _observe_plan(
    root: Path, workspace: Path, move: AcceptedMove, *, completed: bool
) -> RecoveryPlan:
    old = _observe(root / move.source)
    source_state = (
        SourceState.MISSING
        if old is None
        else SourceState.BEFORE
        if old.sha256 == move.source_sha256
        else SourceState.UNKNOWN
    )
    dest = _observe(root / move.destination)
    destination_state = (
        DestinationState.ABSENT
        if dest is None
        else (DestinationState.COMPLETED if completed else DestinationState.PUBLISHED)
        if dest == move.destination_stage.evidence
        else DestinationState.OTHER
    )
    states: list[tuple[str, BacklinkState]] = []
    for link in move.backlinks:
        observed = _observe(root / link.path)
        digest = observed.sha256 if observed is not None else None
        state = (
            BacklinkState.AFTER
            if digest == link.stage.evidence.sha256
            else BacklinkState.BEFORE
            if digest == link.before_sha256
            else BacklinkState.UNKNOWN
        )
        states.append((link.path, state))
    unverified: list[str] = []
    for stage in (move.destination_stage, *(link.stage for link in move.backlinks)):
        observed = _observe(workspace / stage.name)
        if observed != stage.evidence and not (completed and observed is None):
            unverified.append((workspace / stage.name).relative_to(root).as_posix())
    for link in move.backlinks:
        pending = _observe(_replacement_path(workspace, link))
        if pending is not None and pending != link.stage.evidence:
            unverified.append(_replacement_path(workspace, link).relative_to(root).as_posix())

    new_paths: set[str] = set()
    if source_state is SourceState.BEFORE:
        pending_links = {path for path, state in states if state is BacklinkState.BEFORE}
        new_paths = set(scan_move_inbound_pages(root, move.source)) - pending_links
    plan = classify_recovery(
        MoveObservation(
            IntentState.ACCEPTED,
            ACCEPTED_INTENT,
            move.source,
            source_state,
            move.destination,
            destination_state,
            tuple(states),
            tuple(sorted(new_paths)),
            tuple(unverified),
        )
    )
    if plan.action is RecoveryAction.BLOCKED:
        raise _blocked(*(root / path for path in plan.conflicts))
    return plan


def _publish_destination(root: Path, workspace: Path, move: AcceptedMove) -> None:
    stage = move.destination_stage
    publish_wiki_file(workspace / stage.name, root / move.destination, stage.evidence)


def _replacement_path(workspace: Path, backlink: BacklinkRecord) -> Path:
    return workspace / f"replace-{backlink.stage.name}"


def _replace_backlink(root: Path, workspace: Path, backlink: BacklinkRecord) -> None:
    path = root / backlink.path
    pending = _replacement_path(workspace, backlink)
    evidence = backlink.stage.evidence
    observed = _observe(pending)
    if observed is None:
        publish_wiki_file(workspace / backlink.stage.name, pending, evidence)
    elif observed != evidence:
        raise _blocked(pending)
    before = _observe(path)
    if before is None or before.sha256 != backlink.before_sha256:
        raise _blocked(path)
    with (
        open_wiki_directory(workspace) as origin,
        open_wiki_directory(path.parent) as parent,
    ):
        os.replace(pending.name, path.name, src_dir_fd=origin, dst_dir_fd=parent)


def _remove_source(root: Path, move: AcceptedMove) -> None:
    path = root / move.source
    before = _observe(path)
    if before is None or before.sha256 != move.source_sha256:
        raise _blocked(path)
    with open_wiki_directory(path.parent) as parent:
        os.unlink(path.name, dir_fd=parent)


def _mark_completed(workspace: Path, loaded: LoadedIntent) -> None:
    publish_wiki_file(workspace / ACCEPTED_INTENT, workspace / COMPLETED_INTENT, loaded.evidence)


def _clean_completed(workspace: Path, loaded: LoadedIntent, *, accepted: bool) -> None:
    move = loaded.move
    removable = [(workspace / move.destination_stage.name, move.destination_stage.evidence)]
    for link in move.backlinks:
        removable.extend(
            (
                (workspace / link.stage.name, link.stage.evidence),
                (_replacement_path(workspace, link), link.stage.evidence),
            )
        )
    # A publisher interrupted after no-clobber linking may leave a pending receipt alias.
    removable.extend(
        (path, loaded.evidence)
        for path in workspace.glob("intent-*.pending")
        if _observe(path) == loaded.evidence
    )
    if accepted:
        removable.append((workspace / ACCEPTED_INTENT, loaded.evidence))
    removable.append((workspace / COMPLETED_INTENT, loaded.evidence))
    pending: list[Path] = []
    for path, evidence in removable:
        observed = _observe(path)
        if observed is not None:
            if observed != evidence:
                raise _blocked(path)
            pending.append(path)
    with open_wiki_directory(workspace) as directory:
        for path in pending:
            os.unlink(path.name, dir_fd=directory)


def _continue(
    root: Path, workspace: Path, accepted: LoadedIntent | None, completed: LoadedIntent | None
) -> WikiMoveOutcome:
    loaded = completed or accepted
    if loaded is None:
        return WikiMoveOutcome("no_pending")
    if completed is not None and accepted is not None and completed != accepted:
        raise _blocked(workspace / ACCEPTED_INTENT, workspace / COMPLETED_INTENT)
    move = loaded.move
    plan = _observe_plan(root, workspace, move, completed=completed is not None)
    if completed is None:
        if plan.action is RecoveryAction.PUBLISH:
            _publish_destination(root, workspace, move)
        if plan.action in {RecoveryAction.PUBLISH, RecoveryAction.RESUME}:
            pending = set(plan.pending_backlinks)
            for link in move.backlinks:
                if link.path in pending:
                    _replace_backlink(root, workspace, link)
            final = _observe_plan(root, workspace, move, completed=False)
            if final.action is not RecoveryAction.RESUME or final.pending_backlinks:
                raise _blocked(root / move.source)
            _remove_source(root, move)
        _mark_completed(workspace, loaded)
        _observe_plan(root, workspace, move, completed=True)
    _clean_completed(workspace, loaded, accepted=accepted is not None)
    return WikiMoveOutcome("completed", move.source, move.destination)


def apply_move(root: Path, source: str, destination: str) -> WikiMoveOutcome:
    root = root.absolute()
    with _workspace(root, create=True) as workspace:
        if workspace is None:
            raise DraftError("wiki.move_path_unverified", root / WORKSPACE)
        if load_accepted_move(workspace) is not None or load_accepted_move(
            workspace, completed=True
        ):
            raise DraftError("wiki.move_recovery_required", workspace)
        intent = _prepare(root, workspace, source, destination)
        accepted = publish_accepted_move(workspace, intent)
        return _continue(root, workspace, accepted, None)


def recover_move(root: Path) -> WikiMoveOutcome:
    root = root.absolute()
    with _workspace(root, create=False) as workspace:
        if workspace is None:
            return WikiMoveOutcome("no_pending")
        return _continue(
            root,
            workspace,
            load_accepted_move(workspace),
            load_accepted_move(workspace, completed=True),
        )
