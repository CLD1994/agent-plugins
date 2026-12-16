from __future__ import annotations

import json
from pathlib import Path

import pytest

from draft.cli import main


def test_backlinks_report_each_usage_to_exact_target_in_source_order(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    files = {
        "a/Page Note.md": "# target\n[self](Page%20Note.md#target)\n",
        "b/Page Note.md": "# other\n",
        "b/start.md": "[match](../a/Page%20Note.md?view=1#target)\n"
        "[not](Page%20Note.md)\n"
        "`[ignored](../a/Page%20Note.md)`\n"
        "[broken](missing.md)\n",
        "z.md": "[first][target]\n[second][target]\n\n"
        "[target]: a/Page%20Note.md 'original title'\n",
        ".hidden/note.md": "[ignore](../a/Page%20Note.md)\n",
    }
    for relative, body in files.items():
        file = tmp_path / relative
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(body.encode())
    assert main(["wiki", "backlinks", str(tmp_path), "a/Page Note.md", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {
        "result_type": "wiki.backlinks",
        "ok": True,
        "note": "a/Page Note.md",
        "backlinks": [
            {"path": "b/start.md", "line": 1, "destination": "../a/Page%20Note.md?view=1#target"},
            {"path": "z.md", "line": 1, "destination": "a/Page%20Note.md"},
            {"path": "z.md", "line": 2, "destination": "a/Page%20Note.md"},
        ],
    }
    assert {
        path.relative_to(tmp_path).as_posix(): path.read_bytes().decode()
        for path in tmp_path.rglob("*")
        if path.is_file()
    } == files


@pytest.mark.parametrize(
    ("body", "error_code"),
    [(b"\xff", "wiki.source_unreadable"), (b"[unknown](./%2fnote.md)", "wiki.backlink_unverified")],
)
def test_backlinks_fail_instead_of_claiming_complete_results(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], body: bytes, error_code: str
) -> None:
    (tmp_path / "note.md").write_bytes(b"# target")
    (tmp_path / "a.md").write_bytes(b"[known](note.md)")
    (tmp_path / "b.md").write_bytes(body)
    assert main(["wiki", "backlinks", str(tmp_path), "note.md", "--json"]) == 2
    response = json.loads(capsys.readouterr().out)
    assert "backlinks" not in response
    assert response["error"]["code"] == error_code
    assert response["error"]["paths"] == ["b.md"]


def test_backlinks_stop_at_unverifiable_link_alias(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "note.md").write_bytes(b"# target")
    try:
        (tmp_path / "alias.md").symlink_to("note.md")
    except (OSError, NotImplementedError):
        pytest.skip("当前环境不能创建符号链接")
    (tmp_path / "source.md").write_bytes(b"[alias](alias.md)")
    assert main(["wiki", "backlinks", str(tmp_path), "note.md", "--json"]) == 2
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "wiki.backlink_unverified"


def test_backlinks_without_incoming_references_are_success(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "note.md").write_bytes(b"[heading](#heading)")
    assert main(["wiki", "backlinks", str(tmp_path), "note.md", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["backlinks"] == []
