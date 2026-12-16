from __future__ import annotations

import select
import subprocess
import sys
from pathlib import Path

import pytest

from draft.errors import DraftError
from draft.wiki_move_fs import inspect_wiki_file, publish_wiki_file, wiki_write_lock

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Linux-local primitives")


def test_publish_retains_same_inode_with_exact_bytes(tmp_path: Path) -> None:
    stage, dest = tmp_path / "stage", tmp_path / "note.md"
    stage.write_bytes(b"# note\r\n")
    expected = inspect_wiki_file(stage)

    publish_wiki_file(stage, dest, expected)

    assert inspect_wiki_file(dest) == expected
    assert stage.read_bytes() == dest.read_bytes() == b"# note\r\n"


def test_same_bytes_at_other_inode_do_not_authorize_overwrite(tmp_path: Path) -> None:
    stage, dest = tmp_path / "stage", tmp_path / "note.md"
    stage.write_bytes(b"# note")
    dest.write_bytes(b"# note")
    expected, foreign = inspect_wiki_file(stage), inspect_wiki_file(dest)
    assert foreign != expected

    with pytest.raises(DraftError, match="wiki.move_destination_exists"):
        publish_wiki_file(stage, dest, expected)

    assert inspect_wiki_file(dest) == foreign


def test_changed_staging_bytes_prevent_publication(tmp_path: Path) -> None:
    stage, dest = tmp_path / "stage", tmp_path / "note.md"
    stage.write_bytes(b"# note")
    expected = inspect_wiki_file(stage)
    stage.write_bytes(b"# edit")

    with pytest.raises(DraftError, match="wiki.move_stage_mismatch"):
        publish_wiki_file(stage, dest, expected)

    assert not dest.exists()


def test_no_follow_locks_stage_or_ancestor(tmp_path: Path) -> None:
    actual = tmp_path / "actual"
    actual.mkdir()
    target = actual / "note.md"
    target.write_text("fixture", encoding="utf-8")
    alias = tmp_path / "alias"
    alias.symlink_to(actual)
    lock = tmp_path / "lock"
    lock.symlink_to(target)

    with pytest.raises(OSError), wiki_write_lock(lock):
        pytest.fail("acquired a symlink lock")
    with pytest.raises(OSError):
        inspect_wiki_file(lock)
    with pytest.raises(OSError):
        inspect_wiki_file(alias / "note.md")
    assert target.read_text(encoding="utf-8") == "fixture"


def test_lock_is_busy_and_releases_on_process_death(tmp_path: Path) -> None:
    path = tmp_path / "lock"
    script = (
        "import sys; from pathlib import Path;"
        "from draft.wiki_move_fs import wiki_write_lock\n"
        "with wiki_write_lock(Path(sys.argv[1])):\n"
        " print('locked', flush=True); sys.stdin.read()\n"
    )
    with subprocess.Popen(
        [sys.executable, "-c", script, str(path)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    ) as process:
        try:
            assert process.stdout is not None
            ready, _, _ = select.select([process.stdout], [], [], 5)
            assert ready, "child did not acquire the lock in time"
            assert process.stdout.readline() == "locked\n"
            inode = path.stat().st_ino
            with (
                pytest.raises(DraftError, match="wiki.move_lock_busy"),
                wiki_write_lock(path),
            ):
                pytest.fail("acquired an already held lock")
        finally:
            process.kill()
            process.wait(timeout=5)
    with wiki_write_lock(path):
        assert path.stat().st_ino == inode
