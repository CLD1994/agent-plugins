from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="移页写入目前仅在 Linux 支持")


def _wiki(root: Path) -> dict[str, bytes]:
    files = {
        "old/topic.md": b"[first][basis]\r\n[again][basis]\r\n\r\n[basis]: basis.md?a=1#origin\r\n",
        "old/basis.md": b"# Origin\n",
        "new/basis.md": b"# Different file\n",
        "README.md": b"[home](old/topic.md#section)\n",
        "other/index.md": b'[topic](../old/topic.md?x=2#h "Title")\n',
        "other/untouched.md": b"# No relation\n",
    }
    for name, body in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)
    return files


def _run(root: Path, command: str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "draft", "wiki", command, str(root), *args, "--json"],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


def _markdown(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in root.rglob("*.md")
        if not any(part.startswith(".") for part in path.relative_to(root).parts)
    }


def _assert_final(root: Path, initial: dict[str, bytes]) -> None:
    expected = dict(initial)
    body = expected.pop("old/topic.md")
    expected["new/topic.md"] = body.replace(b"basis.md?", b"../old/basis.md?")
    expected["README.md"] = b"[home](new/topic.md#section)\n"
    expected["other/index.md"] = b'[topic](../new/topic.md?x=2#h "Title")\n'
    assert _markdown(root) == expected
    assert not (root / "old/topic.md").exists()
    assert (root / "new/../old/basis.md").read_bytes() == b"# Origin\n"
    assert (root / "new/basis.md").read_bytes() == b"# Different file\n"


def test_apply_preserves_target_identity_and_repeat_recovery_is_noop(
    tmp_path: Path,
) -> None:
    initial = _wiki(tmp_path)

    result = _run(tmp_path, "move", "old/topic.md", "new/topic.md")
    assert result.returncode == 0, (result.stdout, result.stderr)
    _assert_final(tmp_path, initial)

    for _ in range(2):
        result = _run(tmp_path, "move-recover")
        assert result.returncode == 0, (result.stdout, result.stderr)
        _assert_final(tmp_path, initial)


@pytest.mark.parametrize("same_bytes", [True, False])
def test_apply_refuses_existing_destination_without_changing_pages(
    tmp_path: Path, same_bytes: bool
) -> None:
    initial = _wiki(tmp_path)
    existing = initial["old/topic.md"] if same_bytes else b"# Belongs to someone else\n"
    (tmp_path / "new/topic.md").write_bytes(existing)
    initial["new/topic.md"] = existing

    result = _run(tmp_path, "move", "old/topic.md", "new/topic.md")
    assert result.returncode != 0
    assert "wiki.move_destination_exists" in result.stdout, (
        result.stdout,
        result.stderr,
    )
    assert _markdown(tmp_path) == initial


def _interrupt(root: Path, command: str, seam: str, *, before: bool = False) -> None:
    # Only this subprocess is patched. os._exit prevents finally blocks from running.
    script = """
import os
import sys
from draft.cli import main
from draft import wiki_move_apply as implementation
seam, before, *args = sys.argv[1:]
real = getattr(implementation, seam)
def interrupt(*args, **kwargs):
    if before == "yes":
        os._exit(81)
    real(*args, **kwargs)
    os._exit(81)
setattr(implementation, seam, interrupt)
raise SystemExit(main(args))
"""
    args = ["wiki", command, str(root)]
    if command == "move":
        args.extend(("old/topic.md", "new/topic.md"))
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            script,
            seam,
            "yes" if before else "no",
            *args,
            "--json",
        ],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 81, (result.stdout, result.stderr)


@pytest.mark.parametrize(
    ("seam", "before", "source_remains", "completed_backlinks"),
    [
        ("_publish_destination", False, True, 0),
        ("_replace_backlink", False, True, 1),
        ("_remove_source", True, True, 2),
        ("_remove_source", False, False, 2),
    ],
)
def test_new_process_recovers_after_interruption(
    tmp_path: Path,
    seam: str,
    before: bool,
    source_remains: bool,
    completed_backlinks: int,
) -> None:
    initial = _wiki(tmp_path)
    _interrupt(tmp_path, "move", seam, before=before)
    assert (tmp_path / "old/topic.md").exists() is source_remains
    assert (tmp_path / "new/topic.md").is_file()
    assert (
        sum(
            (tmp_path / name).read_bytes() != initial[name]
            for name in ("README.md", "other/index.md")
        )
        == completed_backlinks
    )

    for _ in range(2):
        result = _run(tmp_path, "move-recover")
        assert result.returncode == 0, (result.stdout, result.stderr)
        _assert_final(tmp_path, initial)


def test_recovery_resumes_after_itself_is_interrupted(tmp_path: Path) -> None:
    initial = _wiki(tmp_path)
    _interrupt(tmp_path, "move", "_publish_destination")
    _interrupt(tmp_path, "move-recover", "_replace_backlink")
    assert (tmp_path / "old/topic.md").read_bytes() == initial["old/topic.md"]

    result = _run(tmp_path, "move-recover")
    assert result.returncode == 0, (result.stdout, result.stderr)
    _assert_final(tmp_path, initial)


@pytest.mark.parametrize("create_new_inbound", [False, True])
def test_recovery_reports_conflict_without_further_document_changes(
    tmp_path: Path, create_new_inbound: bool
) -> None:
    _wiki(tmp_path)
    _interrupt(tmp_path, "move", "_publish_destination")
    if create_new_inbound:
        path = "added.md"
        body = b"[new backlink](old/topic.md)\n"
    else:
        path = "README.md"
        body = b"[manually edited](old/topic.md#human)\n"
    (tmp_path / path).write_bytes(body)
    before = _markdown(tmp_path)

    result = _run(tmp_path, "move-recover")
    assert result.returncode != 0
    assert path in result.stdout, (result.stdout, result.stderr)
    assert _markdown(tmp_path) == before
