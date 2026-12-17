"""Exercise Windows single-note writes through Draft's public CLI."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows filesystem contract")


def _run(root: Path, command: str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-X", "utf8", "-m", "draft", "wiki", command, str(root), *args, "--json"],
        check=False,
        capture_output=True,
        encoding="utf-8",
        timeout=30,
    )


def _sha(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


def _write(
    root: Path,
    command: str,
    note: str,
    source: Path,
    *,
    expected: bytes | None = None,
) -> subprocess.CompletedProcess[str]:
    args = ("--expect-sha256", _sha(expected)) if expected is not None else ()
    return _run(root, command, note, "--from-file", str(source), *args)


def _rejected(result: subprocess.CompletedProcess[str]) -> str:
    assert result.returncode == 2, (result.stdout, result.stderr)
    body = json.loads(result.stdout)
    assert body["ok"] is False
    return str(body["error"]["code"])


def _written(
    result: subprocess.CompletedProcess[str], command: str, note: str, body: bytes
) -> None:
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert json.loads(result.stdout) == {
        "result_type": f"wiki.{command}",
        "ok": True,
        "path": note,
        "sha256": _sha(body),
    }


def test_windows_exact_write_and_stale_replay(tmp_path: Path) -> None:
    root = tmp_path / "知识库"
    (root / "notes").mkdir(parents=True)
    page = root / "notes" / "记录.md"
    source = tmp_path / "input.txt"
    first = "# 初稿\r\n".encode()
    next_body = "# 修订\r\n".encode()
    suffix = "第二段\r\n".encode()

    source.write_bytes(first)
    _written(_write(root, "create", "notes/记录.md", source), "create", "notes/记录.md", first)
    assert page.read_bytes() == first

    source.write_bytes(next_body)
    _written(
        _write(root, "update", "notes/记录.md", source, expected=first),
        "update",
        "notes/记录.md",
        next_body,
    )
    assert page.read_bytes() == next_body
    assert (
        _rejected(_write(root, "update", "notes/记录.md", source, expected=first))
        == "wiki.write_digest_mismatch"
    )
    assert page.read_bytes() == next_body

    source.write_bytes(suffix)
    _written(
        _write(root, "append", "notes/记录.md", source, expected=next_body),
        "append",
        "notes/记录.md",
        next_body + suffix,
    )
    assert (
        _rejected(_write(root, "append", "notes/记录.md", source, expected=next_body))
        == "wiki.write_digest_mismatch"
    )
    result = _run(root, "read", "notes/记录.md")
    assert result.returncode == 0, (result.stdout, result.stderr)
    read = json.loads(result.stdout)
    assert read["sha256"] == _sha(next_body + suffix)
    assert read["content"].encode() == page.read_bytes() == next_body + suffix


def test_windows_create_will_not_replace_occupied_name(tmp_path: Path) -> None:
    root = tmp_path / "wiki"
    root.mkdir()
    page = root / "Note.md"
    page.write_bytes(b"original")
    source = tmp_path / "input.txt"
    source.write_bytes(b"replacement")
    names = ("Note.md", "note.md") if (root / "note.md").exists() else ("Note.md",)

    for name in names:
        assert _rejected(_write(root, "create", name, source)) == "wiki.write_page_exists"
        assert page.read_bytes() == b"original"
        assert [item.name for item in root.glob("*.md")] == ["Note.md"]
    if "note.md" in names:
        for command in ("update", "append"):
            assert (
                _rejected(_write(root, command, "note.md", source, expected=b"original"))
                == "wiki.write_path_unverified"
            )
        assert page.read_bytes() == b"original"
        assert [item.name for item in root.glob("*.md")] == ["Note.md"]
    assert not tuple(root.rglob(".draft-write-*.pending"))


@pytest.mark.parametrize("marker", ["accepted.json", "completed.json"])
def test_windows_unresolved_move_state_blocks_single_note_writes(
    tmp_path: Path, marker: str
) -> None:
    root = tmp_path / "wiki"
    state = root / ".draft-wiki"
    state.mkdir(parents=True)
    intent = state / marker
    intent.write_bytes(b"not a valid intent")
    page = root / "existing.md"
    page.write_bytes(b"existing")
    source = tmp_path / "input.txt"
    source.write_bytes(b"replacement")

    for command in ("create", "update", "append"):
        name = "new.md" if command == "create" else "existing.md"
        expected = None if command == "create" else b"existing"
        code = _rejected(_write(root, command, name, source, expected=expected))
        assert code in {"wiki.move_intent_invalid", "wiki.move_recovery_required"}
        assert not (root / "new.md").exists()
        assert page.read_bytes() == b"existing"
        assert intent.read_bytes() == b"not a valid intent"


def test_windows_failed_replacement_keeps_original_and_stage_is_cleaned(
    tmp_path: Path,
) -> None:
    root = tmp_path / "wiki"
    root.mkdir()
    page = root / "Note.md"
    page.write_bytes(b"original")
    source = tmp_path / "input.txt"
    source.write_bytes(b"replacement")

    # A regular Python reader on Windows does not grant delete sharing.
    with page.open("rb") as opened:
        result = _write(root, "update", "Note.md", source, expected=b"original")
        assert _rejected(result) == "wiki.write_filesystem_error"
        assert opened.read() == b"original"
        assert page.read_bytes() == b"original"
        assert not tuple(root.rglob(".draft-write-*.pending"))

    _written(
        _write(root, "update", "Note.md", source, expected=b"original"),
        "update",
        "Note.md",
        b"replacement",
    )


def test_windows_two_stale_base_writers_cannot_both_commit(tmp_path: Path) -> None:
    root = tmp_path / "wiki"
    root.mkdir()
    page = root / "Note.md"
    page.write_bytes(b"original")
    sources = (tmp_path / "first.txt", tmp_path / "second.txt")
    for item, data in zip(sources, (b"first", b"second"), strict=True):
        item.write_bytes(data)
    ready = Barrier(2, timeout=30)

    def contend(source: Path) -> subprocess.CompletedProcess[str]:
        ready.wait()
        return _write(root, "update", "Note.md", source, expected=b"original")

    with ThreadPoolExecutor(max_workers=2) as workers:
        results = list(workers.map(contend, sources))

    outcomes = sorted(result.returncode for result in results)
    assert outcomes == [0, 2], [(result.stdout, result.stderr) for result in results]
    winner = results.index(next(result for result in results if result.returncode == 0))
    loser = results[1 - winner]
    assert _rejected(loser) in {"wiki.write_digest_mismatch", "wiki.move_lock_busy"}
    assert page.read_bytes() == sources[winner].read_bytes()
    assert not tuple(root.rglob(".draft-write-*.pending"))


def test_windows_writes_reject_paths_outside_existing_wiki_directories(tmp_path: Path) -> None:
    root = tmp_path / "wiki"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "Note.md").write_bytes(b"outside")
    source = tmp_path / "input.txt"
    source.write_bytes(b"replacement")

    result = _write(root, "create", "../outside/Other.md", source)
    assert _rejected(result) == "wiki.move_page_path_invalid"
    result = _write(root, "create", "missing/Other.md", source)
    assert _rejected(result) == "wiki.write_filesystem_error"
    assert not (root / "missing").exists()
    assert not (outside / "Other.md").exists()
    assert (outside / "Note.md").read_bytes() == b"outside"


@pytest.mark.parametrize("junction", ["notes", ".draft-wiki"])
def test_windows_rejects_junctions_without_writing_outside_wiki(
    tmp_path: Path, junction: str
) -> None:
    root = tmp_path / "wiki"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "Note.md").write_bytes(b"outside")
    path = root / junction
    created = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            "New-Item -ItemType Junction -Path $env:DRAFT_TEST_JUNCTION "
            "-Target $env:DRAFT_TEST_JUNCTION_TARGET -ErrorAction Stop | Out-Null",
        ],
        check=False,
        capture_output=True,
        env={
            **os.environ,
            "DRAFT_TEST_JUNCTION": str(path),
            "DRAFT_TEST_JUNCTION_TARGET": str(outside),
        },
        timeout=30,
    )
    assert created.returncode == 0 and path.is_junction(), created.stderr
    source = tmp_path / "input.txt"
    source.write_bytes(b"replacement")
    note = "notes/Other.md" if junction == "notes" else "Other.md"

    result = _write(root, "create", note, source)
    assert _rejected(result) in {
        "wiki.move_recovery_blocked",
        "wiki.write_filesystem_error",
        "wiki.write_path_unverified",
    }
    assert not (root / note).exists()
    assert sorted(item.name for item in outside.iterdir()) == ["Note.md"]
    assert (outside / "Note.md").read_bytes() == b"outside"


def test_windows_replacement_refuses_named_stream_and_preserves_both_streams(
    tmp_path: Path,
) -> None:
    root = tmp_path / "wiki"
    root.mkdir()
    page = root / "Note.md"
    page.write_bytes(b"original")
    alternate = page.with_name(f"{page.name}:DraftMetadata")
    alternate.write_bytes(b"alternate")
    source = tmp_path / "input.txt"
    source.write_bytes(b"replacement")

    for command in ("update", "append"):
        result = _write(root, command, "Note.md", source, expected=b"original")
        assert _rejected(result) == "wiki.write_path_unverified"
        assert page.read_bytes() == b"original"
        assert alternate.read_bytes() == b"alternate"
        assert not tuple(root.rglob(".draft-write-*.pending"))


def test_windows_refuses_replacement_that_would_lose_a_protected_acl(tmp_path: Path) -> None:
    root = tmp_path / "wiki"
    root.mkdir()
    page = root / "Note.md"
    page.write_bytes(b"original")
    source = tmp_path / "input.txt"
    source.write_bytes(b"replacement")

    def access_descriptor(name: str) -> str:
        record = tmp_path / name
        result = subprocess.run(
            ["icacls.exe", str(page), "/save", str(record)],
            check=False,
            capture_output=True,
            timeout=30,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        # icacls /save writes the actual DACL as SDDL in a UTF-16LE file.
        return record.read_text(encoding="utf-16-le").lstrip("\ufeff")

    protection = subprocess.run(
        ["icacls.exe", str(page), "/inheritance:d"],
        capture_output=True,
        check=False,
        timeout=30,
    )
    assert protection.returncode == 0, protection.stdout + protection.stderr
    before = access_descriptor("before.acl")
    assert "D:P" in before, "fixture must have a protected DACL"
    assert (
        _rejected(_write(root, "update", "Note.md", source, expected=b"original"))
        == "wiki.write_path_unverified"
    )
    assert access_descriptor("after.acl") == before
    assert page.read_bytes() == b"original"
    assert not tuple(root.rglob(".draft-write-*.pending"))
