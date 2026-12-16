import hashlib
import json
import os
import sys
from pathlib import Path

import pytest

from draft import wiki_move_apply
from draft.cli_results import ResultType
from draft.errors import DraftError
from draft.wiki_move_apply import apply_move, recover_move
from draft.wiki_move_fs import wiki_write_lock
from draft.wiki_move_intent import AcceptedMove
from draft.wiki_write import create_wiki_page, update_wiki_page

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Linux filesystem contract")


def test_create_no_clobber_and_update_exact_cas(tmp_path: Path) -> None:
    old = "first\r\n第二行\r\n"
    new = "changed\r\n"
    page = tmp_path / "note.md"
    digest = create_wiki_page(tmp_path, "note.md", old)
    assert digest == hashlib.sha256(old.encode("utf-8")).hexdigest()
    assert page.read_bytes() == old.encode("utf-8")
    page.chmod(0o640)
    with pytest.raises(DraftError, match="wiki.write_page_exists"):
        create_wiki_page(tmp_path, "note.md", "other")
    assert page.read_bytes() == old.encode("utf-8")
    assert update_wiki_page(tmp_path, "note.md", new, expected_sha256=digest) == (
        hashlib.sha256(new.encode("utf-8")).hexdigest()
    )
    assert page.read_bytes() == new.encode("utf-8")
    assert page.stat().st_mode & 0o777 == 0o640
    with pytest.raises(DraftError, match="wiki.write_digest_mismatch"):
        update_wiki_page(tmp_path, "note.md", "stale", expected_sha256=digest)
    assert page.read_bytes() == new.encode("utf-8")
    assert not list(tmp_path.glob(".draft-write-*.pending"))


@pytest.mark.parametrize("name", ["../outside.md", "/absolute.md", "text.txt", ".hidden.md"])
def test_create_requires_visible_relative_markdown_path(tmp_path: Path, name: str) -> None:
    with pytest.raises(DraftError, match="wiki.move_page_path_invalid"):
        create_wiki_page(tmp_path, name, "body")
    assert not tuple(tmp_path.iterdir())


def test_create_and_update_reject_aliases_and_missing_parents(tmp_path: Path) -> None:
    target = tmp_path / "real.md"
    target.write_bytes(b"original")
    (tmp_path / "alias.md").symlink_to(target)
    (tmp_path / "alias").symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(DraftError, match="wiki.write_page_exists"):
        create_wiki_page(tmp_path, "alias.md", "new")
    with pytest.raises(DraftError, match="wiki.write_filesystem_error"):
        update_wiki_page(
            tmp_path, "alias.md", "new", expected_sha256=hashlib.sha256(b"original").hexdigest()
        )
    for path in ("alias/no.md", "missing/no.md"):
        with pytest.raises(DraftError, match="wiki.write_filesystem_error"):
            create_wiki_page(tmp_path, path, "new")
    assert target.read_bytes() == b"original"
    assert not (tmp_path / "no.md").exists()
    assert not (tmp_path / "missing").exists()


def test_shared_writer_lock_busy(tmp_path: Path) -> None:
    workspace = tmp_path / ".draft-wiki"
    workspace.mkdir(mode=0o700)
    with (
        wiki_write_lock(workspace / "lock"),
        pytest.raises(DraftError, match="wiki.move_lock_busy"),
    ):
        create_wiki_page(tmp_path, "note.md", "content")
    assert not (tmp_path / "note.md").exists()


def test_pending_move_blocks_writes_until_recovered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "old.md").write_text("old", encoding="utf-8")
    original = wiki_move_apply._publish_destination  # pyright: ignore[reportPrivateUsage]

    def stop(root: Path, workspace: Path, move: AcceptedMove) -> None:
        original(root, workspace, move)
        raise OSError("stop after publishing")

    with monkeypatch.context() as patch:
        patch.setattr(wiki_move_apply, "_publish_destination", stop)
        with pytest.raises(OSError, match="stop after publishing"):
            apply_move(tmp_path, "old.md", "new.md")

    assert os.path.isfile(tmp_path / "old.md")
    with pytest.raises(DraftError, match="wiki.move_recovery_required"):
        create_wiki_page(tmp_path, "note.md", "body")
    with pytest.raises(DraftError, match="wiki.move_recovery_required"):
        update_wiki_page(
            tmp_path, "old.md", "edit", expected_sha256=hashlib.sha256(b"old").hexdigest()
        )
    assert not (tmp_path / "note.md").exists()
    assert (tmp_path / "old.md").read_bytes() == b"old"
    assert recover_move(tmp_path).status == "completed"
    create_wiki_page(tmp_path, "note.md", "body")
    assert (tmp_path / "note.md").read_bytes() == b"body"


def test_cli_append_exact_bytes_and_stale_retry(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from draft.cli import main

    page = tmp_path / "note.md"
    old = "# 初稿\r\n".encode()
    page.write_bytes(old)
    page.chmod(0o640)
    suffix = tmp_path / "suffix.txt"
    added = "第二段\r\n".encode()
    suffix.write_bytes(added)
    args = [
        "wiki",
        "append",
        str(tmp_path),
        "note.md",
        "--from-file",
        str(suffix),
        "--expect-sha256",
        hashlib.sha256(old).hexdigest(),
        "--json",
    ]
    assert main(args) == 0
    first = capsys.readouterr()
    assert not first.err
    assert json.loads(first.out) == {
        "result_type": ResultType.WIKI_APPEND.value,
        "ok": True,
        "path": "note.md",
        "sha256": hashlib.sha256(old + added).hexdigest(),
    }
    assert page.read_bytes() == old + added
    assert page.stat().st_mode & 0o777 == 0o640

    assert main(args) != 0
    retry = capsys.readouterr()
    assert not retry.err
    error = json.loads(retry.out)
    assert error["ok"] is False
    assert error["error"]["code"] == "wiki.write_digest_mismatch"
    assert page.read_bytes() == old + added
