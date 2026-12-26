"""隔离验证现有 Linux 适配器；尚未接通 Wasm 单项交接和插件回执。"""

from __future__ import annotations

import configparser
import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import pytest

from draft.diagnostic_codes import CheckCode
from draft.models import OperationPhase
from draft.operations import DISPOSITION_KEY, operation_journal_path, read_journal, read_lock
from draft.trash import trash_page
from draft.trash_lifecycle import SYSTEM_TRASH_DISPOSITION
from tests.integration.plugin_support import result
from tests.integration.support import snapshot_tree

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="仅验证 Linux Freedesktop 后端")


def adapter_cli(
    tmp_path: Path, root: Path, *args: str, lose_reply: bool = False
) -> subprocess.CompletedProcess[str]:
    script = """
import os
import sys
from pathlib import Path
import send2trash
from send2trash import plat_other
root = Path(sys.argv[1])
if (send2trash.send2trash is not plat_other.send2trash
        or root.stat().st_dev != Path.home().stat().st_dev):
    print('未满足隔离 Freedesktop 回收条件', file=sys.stderr)
    raise SystemExit(77)
assert Path(plat_other.HOMETRASH) == Path(os.environ['XDG_DATA_HOME']) / 'Trash'
if sys.argv[2] == 'lost':
    class LostReply:
        def write(self, text):
            if text:
                os._exit(86)
            return 0
        def flush(self):
            pass
    sys.stdout = LostReply()
from draft.cli import main
raise SystemExit(main(sys.argv[3:]))
"""
    completed = subprocess.run(
        [
            sys.executable,
            "-c",
            script,
            str(root),
            "lost" if lose_reply else "normal",
            *args,
            "--root",
            str(root),
            "--json",
        ],
        env={
            **os.environ,
            "XDG_DATA_HOME": str(tmp_path / "data"),
            "XDG_STATE_HOME": str(tmp_path / "state"),
        },
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=30,
    )
    if completed.returncode == 77:
        pytest.skip(completed.stderr.strip())
    return completed


@pytest.fixture
def pending(tmp_path: Path) -> tuple[Path, str, str, dict[str, bytes]]:
    root = tmp_path / "wiki 空格%"
    result(tmp_path, "init", str(root))
    for name in ("expired.md", "young.md"):
        result(
            tmp_path,
            "create",
            f"pages/{name}",
            "--title",
            name,
            "--status",
            "pending",
            "--root",
            str(root),
        )
    now = datetime.now(UTC)
    expired = trash_page(root, Path("pages/expired.md"), now=now - timedelta(days=8))
    young = trash_page(root, Path("pages/young.md"), now=now)
    expected = snapshot_tree(expired.package)
    assert len(expected) == 2
    trash = tmp_path / "data/Trash"
    (trash / "files/attempt").mkdir(parents=True)
    (trash / "files/attempt/keep.txt").write_bytes(b"existing isolated trash")
    (trash / "info").mkdir()
    (trash / "info/attempt.trashinfo").write_text(
        "[Trash Info]\nPath=/isolated-existing-item\nDeletionDate=2026-01-01T00:00:00\n"
    )
    return root, expired.operation_id, young.operation_id, expected


def read_received(
    tmp_path: Path, root: Path, operation_id: str, expected: dict[str, bytes]
) -> None:
    # 不调用 Send2Trash 或 Draft 的结果解释器，直接读系统回收格式与接收字节。
    trash = tmp_path / "data/Trash"
    entries = sorted((trash / "info").glob("*.trashinfo"))
    added = [entry for entry in entries if entry.name != "attempt.trashinfo"]
    assert len(entries) == 2 and len(added) == 1
    info = configparser.ConfigParser(interpolation=None)
    info.read_string(added[0].read_text())
    assert info.sections() == ["Trash Info"]
    assert Path(unquote(info["Trash Info"]["Path"])) == (
        root / ".draft/operations" / operation_id / "attempt"
    )
    datetime.strptime(info["Trash Info"]["DeletionDate"], "%Y-%m-%dT%H:%M:%S")
    received = trash / "files" / added[0].name.removesuffix(".trashinfo")
    assert snapshot_tree(received) == expected
    assert (trash / "files/attempt/keep.txt").read_bytes() == b"existing isolated trash"
    assert {path.name for path in (trash / "files").iterdir()} == {"attempt", received.name}


@pytest.mark.parametrize("lose_reply", [False, True], ids=["normal", "reply-lost"])
def test_real_adapter_handoff_and_repeated_recovery_do_not_duplicate(
    tmp_path: Path,
    pending: tuple[Path, str, str, dict[str, bytes]],
    lose_reply: bool,
) -> None:
    root, expired_id, young_id, expected = pending
    young_package = root / ".draft/trash/outgoing" / young_id
    young_before = snapshot_tree(young_package)
    young_journal = operation_journal_path(root, young_id).read_bytes()
    existing_trash = snapshot_tree(tmp_path / "data/Trash")
    completed = adapter_cli(
        tmp_path, root, "status", "set", "index.md", "proposed", lose_reply=lose_reply
    )
    assert completed.returncode == (86 if lose_reply else 0), completed.stdout + completed.stderr
    assert completed.stderr == ""
    if lose_reply:
        assert completed.stdout == ""
    else:
        response: dict[str, Any] = json.loads(completed.stdout)
        assert response["result_type"] == "status.set"
        assert response["status"] == "proposed"
    journal = read_journal(operation_journal_path(root, expired_id))
    assert journal.phase is OperationPhase.COMPLETED
    assert journal.metadata[DISPOSITION_KEY] == SYSTEM_TRASH_DISPOSITION
    assert not (root / ".draft/trash/outgoing" / expired_id).exists()
    assert read_lock(root) is None
    read_received(tmp_path, root, expired_id, expected)
    assert snapshot_tree(young_package) == young_before
    assert operation_journal_path(root, young_id).read_bytes() == young_journal
    before = snapshot_tree(tmp_path / "data/Trash")
    assert {name: before[name] for name in existing_trash} == existing_trash
    check = adapter_cli(tmp_path, root, "check")
    assert check.returncode == 0, check.stdout + check.stderr
    assert json.loads(check.stdout)["ok"] is True
    for args in (("recover",), ("status", "set", "index.md", "proposed")):
        repeated = adapter_cli(tmp_path, root, *args)
        assert repeated.returncode == 0, repeated.stdout + repeated.stderr
    assert snapshot_tree(tmp_path / "data/Trash") == before
    assert read_journal(operation_journal_path(root, expired_id)) == journal
    assert snapshot_tree(young_package) == young_before
    assert operation_journal_path(root, young_id).read_bytes() == young_journal


def test_corrupt_package_never_reaches_real_adapter(
    tmp_path: Path, pending: tuple[Path, str, str, dict[str, bytes]]
) -> None:
    root, expired_id, _, _ = pending
    package = root / ".draft/trash/outgoing" / expired_id
    (payload,) = (package / "payload").rglob("*.md")
    payload.write_bytes(payload.read_bytes() + "外部改动\n".encode())
    before = snapshot_tree(root)
    trash_before = snapshot_tree(tmp_path / "data/Trash")
    rejected = adapter_cli(tmp_path, root, "status", "set", "index.md", "proposed")
    assert rejected.returncode == 2
    response = json.loads(rejected.stdout)
    assert response["error"]["code"] == CheckCode.TRASH_PACKAGE_CORRUPT.value
    after = snapshot_tree(root)
    assert set(after) == set(before) | {".draft/operation.lock"}
    assert {name: after[name] for name in before} == before
    assert read_lock(root) == expired_id
    assert snapshot_tree(tmp_path / "data/Trash") == trash_before
