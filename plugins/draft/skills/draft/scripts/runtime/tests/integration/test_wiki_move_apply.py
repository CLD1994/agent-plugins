from __future__ import annotations

import sys
from pathlib import Path

import pytest

from draft import wiki_move_apply
from draft.errors import DraftError
from draft.wiki_move_apply import WORKSPACE, apply_move, recover_move
from draft.wiki_move_intent import AcceptedMove

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Linux local filesystem")


def _wiki(root: Path) -> None:
    (root / "new").mkdir()
    (root / "source.md").write_text("[basis](basis.md)\n", encoding="utf-8")
    (root / "basis.md").write_text("original", encoding="utf-8")
    (root / "new" / "basis.md").write_text("different", encoding="utf-8")
    (root / "index.md").write_text("[source](source.md)\n", encoding="utf-8")


def _assert_finished(root: Path) -> None:
    assert not (root / "source.md").exists()
    assert (root / "new" / "note.md").read_text() == "[basis](../basis.md)\n"
    assert (root / "index.md").read_text() == "[source](new/note.md)\n"
    assert sorted(p.name for p in (root / WORKSPACE).iterdir()) == ["lock"]
    assert recover_move(root).status == "no_pending"


def test_move_and_repeat_recovery(tmp_path: Path) -> None:
    _wiki(tmp_path)
    assert apply_move(tmp_path, "source.md", "new/note.md").status == "completed"
    _assert_finished(tmp_path)


def test_recover_after_destination_publication(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _wiki(tmp_path)
    original = wiki_move_apply._publish_destination  # pyright: ignore[reportPrivateUsage]

    def stop(root: Path, workspace: Path, move: AcceptedMove) -> None:
        original(root, workspace, move)
        raise OSError("stop after publishing")

    with monkeypatch.context() as patch:
        patch.setattr(wiki_move_apply, "_publish_destination", stop)
        with pytest.raises(OSError, match="stop after publishing"):
            apply_move(tmp_path, "source.md", "new/note.md")
    assert (tmp_path / "source.md").exists()
    (tmp_path / "late.md").write_text("[new backlink](source.md)\n", encoding="utf-8")
    with pytest.raises(DraftError, match="wiki.move_recovery_blocked") as caught:
        recover_move(tmp_path)
    assert caught.value.paths == (tmp_path / "late.md",)
    assert (tmp_path / "index.md").read_text() == "[source](source.md)\n"
    (tmp_path / "late.md").write_text("unrelated", encoding="utf-8")
    assert recover_move(tmp_path).status == "completed"
    _assert_finished(tmp_path)
