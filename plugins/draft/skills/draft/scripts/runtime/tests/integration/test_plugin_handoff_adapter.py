"""隔离验证现有 Linux 适配器；尚未接通 Wasm 单项交接。"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

from draft.diagnostic_codes import CheckCode
from draft.models import OperationPhase
from draft.operations import DISPOSITION_KEY, operation_journal_path, read_journal, read_lock
from draft.trash_lifecycle import SYSTEM_TRASH_DISPOSITION
from tests.integration.handoff_support import adapter_cli, read_received
from tests.integration.handoff_support import pending as pending
from tests.integration.support import snapshot_tree

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="仅验证 Linux Freedesktop 后端")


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


def test_builtin_adapter_currently_holds_wiki_write_lock(
    tmp_path: Path, pending: tuple[Path, str, str, dict[str, bytes]]
) -> None:
    from concurrent.futures import ThreadPoolExecutor
    from time import monotonic, sleep

    from tests.integration.plugin_support import cli

    root, expired_id, _, accepted = pending
    with ThreadPoolExecutor(max_workers=1) as worker:
        first = worker.submit(
            adapter_cli,
            tmp_path,
            root,
            "status",
            "set",
            "index.md",
            "proposed",
            fault="pause-before-adapter",
        )
        try:
            until = monotonic() + 8
            while not (tmp_path / "adapter-waiting").exists():
                if first.done():
                    exited = first.result()
                    if exited.returncode == 77:
                        pytest.skip(exited.stderr)
                    raise AssertionError(exited.stdout + exited.stderr)
                assert monotonic() < until
                sleep(0.01)
            assert read_lock(root) == expired_id
            status = cli(
                tmp_path,
                "status",
                "set",
                "index.md",
                "confirmed",
                "--root",
                str(root),
                no_wasm=True,
            )
            assert status.returncode != 0
            assert json.loads(status.stdout)["error"]["code"] in {
                CheckCode.OPERATION_RECOVERY_REQUIRED.value,
                CheckCode.OPERATION_INCONSISTENT_STATE.value,
                "draft.not_clean",
            }
            assert not first.done()
        finally:
            (tmp_path / "allow-adapter").touch()
    finished = first.result(timeout=10)
    assert finished.returncode == 0, finished.stdout + finished.stderr
    read_received(tmp_path, root, expired_id, accepted)
