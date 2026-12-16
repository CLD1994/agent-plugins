from __future__ import annotations

import json
from hashlib import sha256
from pathlib import Path

import pytest

from draft.cli import main


def test_reads_exact_plain_wiki_content_and_hash(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    topic = tmp_path / "stories"
    topic.mkdir()
    raw = "# 故事\r\n[外站](https://example.com)\r\n无末尾换行".encode()
    (topic / "Start Here.md").write_bytes(raw)
    assert main(["wiki", "read", str(tmp_path), "stories/Start Here.md", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == {
        "result_type": "wiki.read",
        "ok": True,
        "path": "stories/Start Here.md",
        "content": raw.decode(),
        "sha256": sha256(raw).hexdigest(),
    }
    assert list(topic.iterdir()) == [topic / "Start Here.md"]
    assert (topic / "Start Here.md").read_bytes() == raw


def test_search_lists_matches_in_path_then_line_order(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    paths = {
        "z.md": b"term TERM\nTERM",
        ".hidden/no.md": b"term",
        "a/topic.md": b"other\r\nterm term\r\nterm again",
    }
    for name, body in paths.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)
    args = ["wiki", "search", str(tmp_path), "term", "--json"]
    assert main(args) == 0
    assert json.loads(capsys.readouterr().out) == {
        "result_type": "wiki.search",
        "ok": True,
        "note": None,
        "matches": [
            {"path": "a/topic.md", "line": 2, "text": "term term"},
            {"path": "a/topic.md", "line": 3, "text": "term again"},
            {"path": "z.md", "line": 1, "text": "term TERM"},
        ],
    }
    assert main([*args, "--note", "z.md"]) == 0
    assert json.loads(capsys.readouterr().out)["matches"] == [
        {"path": "z.md", "line": 1, "text": "term TERM"}
    ]
    assert main(["wiki", "search", str(tmp_path), "TeRM", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["matches"] == []
    assert {
        path.relative_to(tmp_path).as_posix(): path.read_bytes()
        for path in tmp_path.rglob("*")
        if path.is_file()
    } == paths


@pytest.mark.parametrize("note", ["../secret.md", "/abs.md", "C:/secret.md", ".h/x.md", "a//b.md"])
def test_read_rejects_paths_outside_plain_markdown_scope(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], note: str
) -> None:
    assert main(["wiki", "read", str(tmp_path), note, "--json"]) == 2
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "wiki.note_path_invalid"


def test_read_never_follows_a_note_symlink(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "wiki"
    root.mkdir()
    outside = tmp_path / "private.md"
    outside.write_text("private", encoding="utf-8")
    try:
        (root / "alias.md").symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("当前环境不能创建符号链接")
    assert main(["wiki", "read", str(root), "alias.md", "--json"]) == 2
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "wiki.note_path_unverified"
    assert main(["wiki", "search", str(root), "private", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["matches"] == []


def test_search_fails_instead_of_returning_incomplete_results(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "a.md").write_bytes(b"term")
    (tmp_path / "bad.md").write_bytes(b"\xff")
    assert main(["wiki", "search", str(tmp_path), "term", "--json"]) == 2
    assert json.loads(capsys.readouterr().out)["error"]["paths"] == ["bad.md"]
    assert main(["wiki", "search", str(tmp_path), "term", "--note", "a.md", "--json"]) == 0
    assert len(json.loads(capsys.readouterr().out)["matches"]) == 1
    assert main(["wiki", "search", str(tmp_path), "", "--json"]) == 2
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "wiki.note_query_invalid"
