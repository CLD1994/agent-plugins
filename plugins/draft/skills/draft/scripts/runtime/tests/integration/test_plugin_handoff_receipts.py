"""用旧内置路径的真实断点验收条目级只读查证，不开放插件交接。"""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
import uuid
from pathlib import Path
from typing import Any

import pytest

from draft.cli import main
from draft.diagnostic_codes import CheckCode
from draft.models import OperationKind, OperationPhase
from draft.operations import operation_journal_path, read_journal, read_lock
from draft.plugin_host import handoff_receipts
from draft.plugin_host.handoff_receipts import HandoffBasis, HandoffStatus, ReceiptCode
from tests.integration.handoff_support import adapter_cli, read_received
from tests.integration.handoff_support import pending as pending
from tests.integration.plugin_support import cli, result
from tests.integration.support import snapshot_tree

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="真实断点使用隔离 Freedesktop 后端")

READ_ONLY_GUARD = """
import subprocess
from draft import operations, trash_lifecycle
def forbidden(*args, **kwargs):
    raise AssertionError('receipt attempted an effect')
subprocess.Popen = forbidden
operations.acquire_lock = forbidden
operations.write_journal = forbidden
operations.resolve_journal_pending = forbidden
operations.recover = forbidden
trash_lifecycle.advance_trash_lifecycle = forbidden
trash_lifecycle.prepare_managed_command = forbidden
trash_lifecycle.recover_interrupted_operations = forbidden
trash_lifecycle._default_handoff = forbidden
"""


def receipt(
    tmp_path: Path,
    root: Path,
    trash_id: str,
    *,
    lookup: dict[str, Any] | None = None,
    code: str | None = None,
    error_exit: int = 2,
) -> dict[str, Any]:
    before = (
        snapshot_tree(root),
        snapshot_tree(tmp_path / "data"),
        snapshot_tree(tmp_path / "state"),
    )
    completed = cli(
        tmp_path,
        "plugin",
        "handoff-receipt",
        trash_id,
        *(("--expect", json.dumps(lookup)) if lookup is not None else ()),
        "--root",
        str(root),
        "--experimental",
        no_wasm=True,
        guard=READ_ONLY_GUARD,
    )
    assert completed.returncode == (0 if code is None else error_exit), (
        completed.stdout + completed.stderr
    )
    body = json.loads(completed.stdout)
    if code is not None:
        assert body["error"]["code"] == code
    else:
        assert body["result_type"] == "plugin_handoff_receipt"
        assert body["scope"] == "builtin_item"
    assert before == (
        snapshot_tree(root),
        snapshot_tree(tmp_path / "data"),
        snapshot_tree(tmp_path / "state"),
    )
    return body


@pytest.mark.parametrize(
    ("fault", "status", "basis", "delivered"),
    [
        ("before-intent", HandoffStatus.NOT_STARTED, HandoffBasis.RETAINED, False),
        ("pending-intent", HandoffStatus.UNCONFIRMED, HandoffBasis.PENDING_CHANGE, False),
        ("before-adapter", HandoffStatus.UNCONFIRMED, HandoffBasis.INTENT_RECORDED, False),
        ("after-adapter", HandoffStatus.UNCONFIRMED, HandoffBasis.INTENT_RECORDED, True),
        ("success-recorded", HandoffStatus.UNCONFIRMED, HandoffBasis.COMPLETION_PENDING, True),
        ("completed-visible", HandoffStatus.UNCONFIRMED, HandoffBasis.COMPLETION_PENDING, True),
        ("none", HandoffStatus.CONFIRMED, HandoffBasis.CORE_COMPLETED, True),
    ],
)
def test_saved_lookup_survives_process_exit_at_each_delivery_boundary(
    tmp_path: Path,
    pending: tuple[Path, str, str, dict[str, bytes]],
    fault: str,
    status: HandoffStatus,
    basis: HandoffBasis,
    delivered: bool,
) -> None:
    root, trash_id, young_id, expected = pending
    before = receipt(tmp_path, root, trash_id)
    assert before["status"] == HandoffStatus.NOT_STARTED
    assert before["basis"] == HandoffBasis.RETAINED
    lookup = before["lookup"]
    assert lookup["trash_id"] == trash_id
    assert lookup["package_sha256"] == hashlib.sha256(expected["package.json"]).hexdigest()
    (payload,) = [value for key, value in expected.items() if key != "package.json"]
    assert lookup["payload_sha256"] == hashlib.sha256(payload).hexdigest()
    # 请求方在触发旧维护之前就保存查找依据；后面的命令没有回复。
    saved = tmp_path / "lookup.json"
    saved.write_text(json.dumps(lookup))
    trash_before = snapshot_tree(tmp_path / "data/Trash")
    stopped = adapter_cli(
        tmp_path,
        root,
        "status",
        "set",
        "index.md",
        "proposed",
        fault=fault,
        lose_reply=fault == "none",
    )
    assert stopped.returncode == 86, stopped.stdout + stopped.stderr
    assert stopped.stdout == ""
    if delivered:
        read_received(tmp_path, root, trash_id, expected)
    else:
        assert snapshot_tree(tmp_path / "data/Trash") == trash_before
    if fault == "completed-visible":
        assert (
            read_journal(operation_journal_path(root, trash_id)).phase is OperationPhase.COMPLETED
        )
        assert read_lock(root) == trash_id
    if fault == "pending-intent":
        current = operation_journal_path(root, trash_id)
        assert read_journal(current).phase is OperationPhase.TRASH_RETAINED
        assert current.with_name("journal.json.pending").is_file()
    found = receipt(tmp_path, root, trash_id, lookup=json.loads(saved.read_text()))
    assert found["status"] == status and found["basis"] == basis
    assert found["lookup"] == lookup
    assert receipt(tmp_path, root, trash_id, lookup=lookup) == found
    assert receipt(tmp_path, root, young_id)["status"] == HandoffStatus.NOT_STARTED


@pytest.mark.parametrize("pending", [8, 31], indirect=True)
@pytest.mark.parametrize("fault", ["error-before", "error-after"])
def test_adapter_error_and_expired_cleanup_do_not_prove_external_outcome(
    tmp_path: Path, pending: tuple[Path, str, str, dict[str, bytes]], fault: str
) -> None:
    root, trash_id, _, expected = pending
    lookup = receipt(tmp_path, root, trash_id)["lookup"]
    trash_before = snapshot_tree(tmp_path / "data/Trash")
    completed = adapter_cli(tmp_path, root, "status", "set", "index.md", "proposed", fault=fault)
    assert completed.returncode == 0, completed.stdout + completed.stderr
    if fault == "error-after":
        read_received(tmp_path, root, trash_id, expected)
    else:
        assert snapshot_tree(tmp_path / "data/Trash") == trash_before
    found = receipt(tmp_path, root, trash_id, lookup=lookup)
    assert found["status"] == HandoffStatus.UNCONFIRMED
    journal = read_journal(operation_journal_path(root, trash_id))
    assert found["basis"] == (
        HandoffBasis.EXPIRED_CLEANUP
        if journal.phase is OperationPhase.COMPLETED
        else HandoffBasis.ADAPTER_ERROR_RECORDED
    )
    assert receipt(tmp_path, root, trash_id, lookup=lookup) == found


def test_lookup_is_bound_to_wiki_item_and_verified_bytes(
    tmp_path: Path, pending: tuple[Path, str, str, dict[str, bytes]]
) -> None:
    root, trash_id, young_id, _ = pending
    lookup = receipt(tmp_path, root, trash_id)["lookup"]
    copied = tmp_path / "copy"
    shutil.copytree(root, copied)
    receipt(tmp_path, copied, trash_id, lookup=lookup, code=ReceiptCode.LOOKUP_MISMATCH)
    receipt(tmp_path, root, young_id, lookup=lookup, code=ReceiptCode.LOOKUP_MISMATCH)
    for key in ("package_sha256", "payload_sha256"):
        receipt(
            tmp_path,
            root,
            trash_id,
            lookup={**lookup, key: "0" * 64},
            code=ReceiptCode.LOOKUP_MISMATCH,
        )


def test_missing_invalid_and_non_trash_records_are_errors(tmp_path: Path) -> None:
    root = tmp_path / "wiki"
    result(tmp_path, "init", str(root))
    result(
        tmp_path, "create", "pages/a.md", "--title", "A", "--status", "pending", "--root", str(root)
    )
    (create_id,) = [
        path.parent.name
        for path in (root / ".draft/operations").glob("*/journal.json")
        if read_journal(path).kind is OperationKind.CREATE
    ]
    receipt(tmp_path, root, create_id, code=ReceiptCode.INVALID)
    receipt(tmp_path, root, uuid.uuid4().hex, code=ReceiptCode.MISSING)
    receipt(tmp_path, root, "../escape", code=ReceiptCode.LOOKUP_INVALID)
    assert not (tmp_path / "state").exists()


def test_unfinished_trash_creation_is_unavailable_without_recovery(tmp_path: Path) -> None:
    root = tmp_path / "wiki"
    result(tmp_path, "init", str(root))
    result(
        tmp_path, "create", "pages/a.md", "--title", "A", "--status", "pending", "--root", str(root)
    )
    stopped = cli(
        tmp_path,
        "trash",
        "pages/a.md",
        "--root",
        str(root),
        guard="""
import os
from draft import operations
from draft.models import OperationKind, OperationPhase
original_write = operations.write_journal
def interrupted_write(journal, **kwargs):
    original_write(journal, **kwargs)
    if journal.kind is OperationKind.TRASH and journal.phase is OperationPhase.ALLOCATING:
        os._exit(86)
operations.write_journal = interrupted_write
""",
    )
    assert stopped.returncode == 86, stopped.stdout + stopped.stderr
    # 此次回收尚未生成完整包；从隔离现场取得 ID，只验证其只读分类。
    (trash_id,) = [
        path.parent.name
        for path in (root / ".draft/operations").glob("*/journal.json")
        if read_journal(path).kind is OperationKind.TRASH
    ]
    receipt(tmp_path, root, trash_id, code=ReceiptCode.UNAVAILABLE)
    assert (root / "pages/a.md").is_file()


def test_restored_item_is_not_misreported_as_corrupt_or_handed_off(tmp_path: Path) -> None:
    root = tmp_path / "wiki"
    result(tmp_path, "init", str(root))
    result(
        tmp_path, "create", "pages/a.md", "--title", "A", "--status", "pending", "--root", str(root)
    )
    removed = result(tmp_path, "trash", "pages/a.md", "--root", str(root))
    trash_id = removed["operation_id"]
    lookup = receipt(tmp_path, root, trash_id)["lookup"]
    result(tmp_path, "restore", trash_id, "--root", str(root))
    receipt(tmp_path, root, trash_id, lookup=lookup, code=ReceiptCode.UNAVAILABLE)
    assert (root / "pages/a.md").is_file()


@pytest.mark.parametrize(
    "damage", ["payload", "pending", "symlink", "partial-error", "pending-masks-error"]
)
def test_damaged_evidence_is_preserved_without_recovery(
    tmp_path: Path, pending: tuple[Path, str, str, dict[str, bytes]], damage: str
) -> None:
    root, trash_id, _, _ = pending
    path = operation_journal_path(root, trash_id)
    if damage == "payload":
        (payload,) = (root / ".draft/trash/outgoing" / trash_id / "payload").rglob("*.md")
        payload.write_bytes(payload.read_bytes() + b"changed")
        code = CheckCode.TRASH_PACKAGE_CORRUPT.value
    elif damage == "pending":
        path.with_name("journal.json.pending").write_text('{"unfinished":')
        code = CheckCode.OPERATION_JOURNAL_CORRUPT.value
    elif damage == "symlink":
        saved = path.with_name("original.json")
        path.rename(saved)
        path.symlink_to(saved.name)
        code = CheckCode.PATH_SYMLINK_ESCAPE.value
    else:
        document = json.loads(path.read_text())
        document["metadata"]["handoff_error_type"] = "OSError"
        if damage == "pending-masks-error":
            document["metadata"]["handoff_error_message"] = "invalid retained error record"
            document["metadata"]["handoff_attempted_at"] = document["metadata"]["created_at"]
        path.write_text(json.dumps(document))
        if damage == "pending-masks-error":
            document["phase"] = OperationPhase.TRASH_HANDOFF_PENDING
            path.with_name("journal.json.pending").write_text(json.dumps(document))
        code = ReceiptCode.INVALID
    receipt(tmp_path, root, trash_id, code=code, error_exit=3 if damage == "pending" else 2)


def test_evidence_change_during_read_does_not_return_old_not_started(
    tmp_path: Path,
    pending: tuple[Path, str, str, dict[str, bytes]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root, trash_id, _, _ = pending
    original = handoff_receipts.load_verified_package

    def concurrent_advance(*args: Any, **kwargs: Any) -> Any:
        package = original(*args, **kwargs)
        stopped = adapter_cli(
            tmp_path, root, "status", "set", "index.md", "proposed", fault="before-adapter"
        )
        assert stopped.returncode == 86, stopped.stdout + stopped.stderr
        return package

    monkeypatch.setattr(handoff_receipts, "load_verified_package", concurrent_advance)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    exit_code = main(
        ["plugin", "handoff-receipt", trash_id, "--root", str(root), "--experimental", "--json"]
    )
    assert exit_code == 2
    assert json.loads(capsys.readouterr().out)["error"]["code"] == ReceiptCode.CHANGED
    assert receipt(tmp_path, root, trash_id)["status"] == HandoffStatus.UNCONFIRMED


def test_legacy_root_rejection_and_help_do_not_advance_lifecycle(
    tmp_path: Path, pending: tuple[Path, str, str, dict[str, bytes]]
) -> None:
    root, trash_id, _, _ = pending
    before = snapshot_tree(root), snapshot_tree(tmp_path / "data")
    help_result = cli(
        tmp_path, "plugin", "handoff-receipt", "--help", no_wasm=True, guard=READ_ONLY_GUARD
    )
    assert help_result.returncode == 0, help_result.stdout + help_result.stderr
    rejected = cli(
        tmp_path,
        "plugin",
        "handoff-receipt",
        trash_id,
        "--root",
        str(root),
        no_wasm=True,
        guard=READ_ONLY_GUARD,
    )
    assert rejected.returncode == 2
    assert json.loads(rejected.stdout) == {"error": {"code": "plugin.page_protocol_unsupported"}}
    assert (snapshot_tree(root), snapshot_tree(tmp_path / "data")) == before
