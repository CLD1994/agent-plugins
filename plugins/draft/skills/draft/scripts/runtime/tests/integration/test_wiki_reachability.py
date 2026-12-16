import json
import os
from collections.abc import Callable
from pathlib import Path

import pytest

from draft.cli import main


def _write(root: Path, rel: str, body: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")


def test_entry_reachability_excludes_island_and_resolves_path_identity(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for path, text in {
        "README.md": "[A](topic/A.md#outside-scope) [X](gone.md) [outside](../else.md)",
        "topic/A.md": "[home](../README.md) [leaf](./%42.md?x=1)",
        "topic/B.md": "",
        "A.md": "",
        "island/a.md": "[b](b.md)",
        "island/b.md": "[a](a.md)",
        "other.md": "[same name](A.md)",
        ".hidden.md": "",
    }.items():
        _write(tmp_path, path, text)

    def snapshot() -> dict[Path, bytes | None]:
        return {
            p.relative_to(tmp_path): p.read_bytes() if p.is_file() else None
            for p in tmp_path.rglob("*")
        }

    before = snapshot()
    prefix = ["wiki", "reachability", str(tmp_path)]
    assert main([*prefix, "README.md", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["reachable"] == ["README.md", "topic/A.md", "topic/B.md"]
    assert report["unreachable"] == ["A.md", "island/a.md", "island/b.md", "other.md"]
    assert report["missing_links"] == [
        {"path": "README.md", "line": 1, "destination": "gone.md", "code": "wiki.link_missing"}
    ]
    assert main([*prefix, "README.md", "other.md", "README.md", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["entries"] == ["README.md", "other.md"]
    assert report["unreachable"] == ["island/a.md", "island/b.md"]
    assert snapshot() == before


@pytest.mark.parametrize("failure", ["bad_encoding", "missing_entry", "symlink"])
def test_incomplete_scan_never_reports_orphans(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], failure: str
) -> None:
    _write(tmp_path, "README.md", "")
    entry = "README.md"
    if failure == "bad_encoding":
        (tmp_path / "unreadable.md").write_bytes(b"\xff")
    elif failure == "missing_entry":
        entry = "missing.md"
    else:
        try:
            (tmp_path / "alias.md").symlink_to(tmp_path / "README.md")
        except OSError:
            pytest.skip("symlinks unavailable")
        _write(tmp_path, "README.md", "[alias](alias.md)")
    assert main(["wiki", "reachability", str(tmp_path), entry, "--json"]) != 0
    captured = capsys.readouterr()
    report = json.loads(captured.out or captured.err)
    assert report["ok"] is False
    assert "unreachable" not in report
    assert (
        report["error"]["code"]
        == {
            "bad_encoding": "wiki.source_unreadable",
            "missing_entry": "wiki.note_missing",
            "symlink": "wiki.reachability_unverified",
        }[failure]
    )


@pytest.mark.parametrize("entry", [".hidden/note.md", "dangling.md"])
def test_out_of_scope_and_dangling_entries_do_not_classify_pages(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], entry: str
) -> None:
    _write(tmp_path, "README.md", "")
    _write(tmp_path, ".hidden/note.md", "")
    if entry == "dangling.md":
        try:
            (tmp_path / entry).symlink_to(tmp_path / "not-present.md")
        except OSError:
            pytest.skip("symlinks unavailable")
    assert main(["wiki", "reachability", str(tmp_path), entry, "--json"]) != 0
    captured = capsys.readouterr()
    assert "unreachable" not in json.loads(captured.out or captured.err)


def test_directory_walk_failure_does_not_classify_pages(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _write(tmp_path, "README.md", "")

    def fail_walk(*_args: object, onerror: Callable[[OSError], None], **_kwargs: object) -> None:
        onerror(PermissionError("simulated inaccessible subtree"))

    monkeypatch.setattr(os, "walk", fail_walk)
    assert main(["wiki", "reachability", str(tmp_path), "README.md", "--json"]) != 0
    captured = capsys.readouterr()
    report = json.loads(captured.out or captured.err)
    assert report["error"]["code"] == "runtime.os_error"
    assert "unreachable" not in report
