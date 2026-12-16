"""Exercise ordinary Wiki maintenance through the public command."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.skipif(sys.platform != "linux", reason="Wiki writes require Linux")
def test_create_read_update_search_move_and_check(tmp_path: Path) -> None:
    root = tmp_path / "wiki"
    (root / "notes").mkdir(parents=True)
    (root / "archive").mkdir()
    body = tmp_path / "body.md"
    initial = "# 记录\r\n".encode()
    edited = "# 记录\r\n\r\n标记：验收\r\n".encode()

    def run(command: str, *args: str, code: int = 0) -> str:
        result = subprocess.run(
            [sys.executable, "-m", "draft", "wiki", command, str(root), *args, "--json"],
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert result.returncode == code, (result.stdout, result.stderr)
        return result.stdout

    body.write_bytes(initial)
    created = json.loads(run("create", "notes/entry.md", "--from-file", str(body)))
    read = json.loads(run("read", "notes/entry.md"))
    digest = read["sha256"]
    assert digest == created["sha256"] == hashlib.sha256(initial).hexdigest()
    assert read["content"].encode() == initial
    body.write_bytes(edited)
    run("create", "notes/entry.md", "--from-file", str(body), code=2)
    assert (root / "notes/entry.md").read_bytes() == initial
    run("update", "notes/entry.md", "--from-file", str(body), "--expect-sha256", digest)
    body.write_bytes(initial)
    run("update", "notes/entry.md", "--from-file", str(body), "--expect-sha256", digest, code=2)
    matches = json.loads(run("search", "验收"))["matches"]
    assert [(m["path"], m["line"]) for m in matches] == [("notes/entry.md", 3)]
    body.write_bytes(b"[Entry](notes/entry.md)\n")
    run("create", "index.md", "--from-file", str(body))
    run("move-plan", "notes/entry.md", "archive/entry.md")
    run("move", "notes/entry.md", "archive/entry.md")
    assert (root / "archive/entry.md").read_bytes() == edited
    assert not (root / "notes/entry.md").exists()
    assert (root / "index.md").read_bytes() == b"[Entry](archive/entry.md)\n"
    assert not json.loads(run("check"))["issues"]
    assert json.loads(run("move-recover"))["status"] == "no_pending"
