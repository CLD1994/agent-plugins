"""Linux 系统回收的隔离样本、实际 CLI 和独立读回。"""

from __future__ import annotations

import configparser
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import unquote

import pytest

from draft.trash import trash_page
from tests.integration.plugin_support import result
from tests.integration.support import snapshot_tree


def adapter_cli(
    tmp_path: Path, root: Path, *args: str, lose_reply: bool = False, fault: str = "none"
) -> subprocess.CompletedProcess[str]:
    script = """
import os
import sys
import time
from pathlib import Path
import send2trash
from send2trash import plat_other
root = Path(sys.argv[1])
if (send2trash.send2trash is not plat_other.send2trash
        or root.stat().st_dev != Path.home().stat().st_dev):
    print('未满足隔离 Freedesktop 回收条件', file=sys.stderr)
    raise SystemExit(77)
assert Path(plat_other.HOMETRASH) == Path(os.environ['XDG_DATA_HOME']) / 'Trash'
from draft import trash_lifecycle as lifecycle
from draft.models import OperationPhase
from draft.operations import DurabilityStep, durability_observer_scope
fault = sys.argv[3]
original_handoff = lifecycle._default_handoff
def interrupted_handoff(path):
    if fault == 'pause-before-adapter':
        Path("adapter-waiting").touch()
        until = time.monotonic() + 10
        while not Path("allow-adapter").exists():
            if time.monotonic() >= until:
                raise TimeoutError("system adapter barrier")
            time.sleep(0.01)
    if fault == 'before-adapter':
        os._exit(86)
    if fault == 'error-before':
        raise OSError('isolated adapter error')
    original_handoff(path)
    if fault == 'after-adapter':
        os._exit(86)
    if fault == 'error-after':
        raise OSError('isolated adapter error after delivery')
lifecycle._default_handoff = interrupted_handoff
original_write = lifecycle.write_journal
def interrupted_write(journal, **kwargs):
    if journal.phase is OperationPhase.TRASH_HANDOFF_PENDING:
        if fault == 'before-intent':
            os._exit(86)
        if fault == 'pending-intent':
            class Interrupt:
                def checkpoint(self, step):
                    if step is DurabilityStep.JOURNAL_DIRECTORY_FSYNC:
                        os._exit(86)
            with durability_observer_scope(Interrupt()):
                return original_write(journal, **kwargs)
    if journal.phase is OperationPhase.COMPLETED and fault == 'completed-visible':
        class Interrupt:
            count = 0
            def checkpoint(self, step):
                if step is DurabilityStep.JOURNAL_DIRECTORY_FSYNC:
                    self.count += 1
                    if self.count == 2:
                        os._exit(86)
        with durability_observer_scope(Interrupt()):
            return original_write(journal, **kwargs)
    original_write(journal, **kwargs)
    if journal.phase is OperationPhase.TRASH_HANDOFF_SUCCEEDED and fault == 'success-recorded':
        os._exit(86)
lifecycle.write_journal = interrupted_write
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
raise SystemExit(main(sys.argv[4:]))
"""
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    completed = subprocess.run(
        [
            sys.executable,
            "-c",
            script,
            str(root),
            "lost" if lose_reply else "normal",
            fault,
            *args,
            "--root",
            str(root),
            "--json",
        ],
        env={
            **os.environ,
            "HOME": str(home),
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
def pending(
    tmp_path: Path, request: pytest.FixtureRequest
) -> tuple[Path, str, str, dict[str, bytes]]:
    root = tmp_path / "wiki 空格%"
    profile = getattr(request, "param", 8)
    result(tmp_path, "init", str(root), *(("--experimental-yaml",) if profile == "yaml" else ()))
    names = (
        ("expired.md", "young.md", "a.md", "private.md")
        if profile == "yaml"
        else ("expired.md", "young.md")
    )
    for name in names:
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
    age = 8 if profile == "yaml" else profile
    expired = trash_page(root, Path("pages/expired.md"), now=now - timedelta(days=age))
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
