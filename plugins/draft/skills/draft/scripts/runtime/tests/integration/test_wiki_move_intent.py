from __future__ import annotations

import json
import sys
from dataclasses import asdict
from pathlib import Path
from typing import cast

import pytest

from draft.errors import DraftError
from draft.wiki_move_fs import inspect_wiki_file
from draft.wiki_move_intent import (
    ACCEPTED_INTENT,
    AcceptedMove,
    BacklinkRecord,
    StageRecord,
    load_accepted_move,
    publish_accepted_move,
)

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Linux filesystem primitives")


def _make_move(root: Path) -> AcceptedMove:
    stage = root / f"stage-{'a' * 32}.md"
    backlink = root / f"stage-{'b' * 32}.md"
    stage.write_bytes(b"new page")
    backlink.write_bytes(b"[page](destination.md)")
    return AcceptedMove(
        "source.md",
        "new/destination.md",
        "0" * 64,
        StageRecord(stage.name, inspect_wiki_file(stage)),
        (
            BacklinkRecord(
                "index.md",
                "1" * 64,
                StageRecord(backlink.name, inspect_wiki_file(backlink)),
            ),
        ),
    )


def test_accept_once_and_read_back_provenance(tmp_path: Path) -> None:
    move = _make_move(tmp_path)
    assert load_accepted_move(tmp_path) is None
    saved = publish_accepted_move(tmp_path, move)
    intent = tmp_path / ACCEPTED_INTENT
    assert saved.evidence == inspect_wiki_file(intent)
    assert load_accepted_move(tmp_path) == saved
    assert not list(tmp_path.glob("*.pending"))
    with pytest.raises(DraftError, match="wiki.move_intent_exists"):
        publish_accepted_move(tmp_path, move)
    assert load_accepted_move(tmp_path) == saved


def test_differently_existing_or_symlink_intent_not_overwritten(tmp_path: Path) -> None:
    move = _make_move(tmp_path)
    external = tmp_path / "foreign.json"
    external.write_bytes(b"unrelated")
    path = tmp_path / ACCEPTED_INTENT
    path.symlink_to(external)
    with pytest.raises(DraftError, match="wiki.move_intent_invalid"):
        load_accepted_move(tmp_path)
    with pytest.raises(DraftError, match="wiki.move_intent_exists"):
        publish_accepted_move(tmp_path, move)
    assert path.is_symlink()
    assert external.read_bytes() == b"unrelated"


@pytest.mark.parametrize(
    "case",
    [
        "same",
        "backlink-source",
        "backlink-dest",
        "name",
        "inode",
        "bool",
        "traversal",
        "staging-traversal",
        "duplicate-key",
        "schema",
        "not-json",
    ],
)
def test_malformed_record_is_not_absent(tmp_path: Path, case: str) -> None:
    move = _make_move(tmp_path)
    data: dict[str, object] = {"schema": 1, **asdict(move)}
    row = cast(list[dict[str, object]], data["backlinks"])[0]
    row_stage = cast(dict[str, object], row["stage"])
    dest_stage = cast(dict[str, object], data["destination_stage"])
    if case == "same":
        data["destination"] = data["source"]
    if case in {"backlink-source", "backlink-dest"}:
        row["path"] = data["source" if case == "backlink-source" else "destination"]
    if case == "name":
        row_stage["name"] = dest_stage["name"]
    if case == "inode":
        row_stage["evidence"] = dest_stage["evidence"]
    if case == "bool":
        cast(dict[str, object], row_stage["evidence"])["inode"] = True
    if case == "traversal":
        data["source"] = "notes/../other.md"
    if case == "staging-traversal":
        dest_stage["name"] = "../payload.md"
    if case == "schema":
        data["schema"] = True
    wire = json.dumps(data)
    if case == "duplicate-key":
        wire = wire.replace('"schema": 1', '"schema": 2, "schema": 1')
    if case == "not-json":
        wire = "{"
    intent = tmp_path / ACCEPTED_INTENT
    intent.write_text(wire, encoding="utf-8")
    with pytest.raises(DraftError, match="wiki.move_intent_invalid"):
        load_accepted_move(tmp_path)
    assert intent.read_text(encoding="utf-8") == wire


def test_changed_stage_fails_before_acceptance(tmp_path: Path) -> None:
    move = _make_move(tmp_path)
    (tmp_path / move.destination_stage.name).write_bytes(b"changed")
    with pytest.raises(DraftError, match="wiki.move_stage_mismatch"):
        publish_accepted_move(tmp_path, move)
    assert load_accepted_move(tmp_path) is None


def test_uncertain_post_publish_error_keeps_intent_and_pending(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from draft import wiki_move_intent
    from draft.wiki_move_fs import FileEvidence, publish_wiki_file

    move = _make_move(tmp_path)

    def publish_then_fail(stage: Path, destination: Path, expected: FileEvidence) -> None:
        publish_wiki_file(stage, destination, expected)
        raise OSError("simulated missing publication acknowledgement")

    monkeypatch.setattr(wiki_move_intent, "publish_wiki_file", publish_then_fail)
    with pytest.raises(OSError, match="missing publication acknowledgement"):
        publish_accepted_move(tmp_path, move)

    saved = load_accepted_move(tmp_path)
    assert saved is not None and saved.move == move
    (pending,) = tmp_path.glob("*.pending")
    assert inspect_wiki_file(pending) == saved.evidence
