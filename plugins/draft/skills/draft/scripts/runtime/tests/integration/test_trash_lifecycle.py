import os
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import pytest

from draft.diagnostic_codes import OPERATION_PLAN_INVALID, CheckCode
from draft.errors import DraftError
from draft.models import OperationKind, OperationPhase
from draft.operations import JOURNAL_VERSION, Journal, RecoveryPreflight, TrashDeadlines
from draft.trash import trash_page
from draft.trash_lifecycle import (
    advance_trash_lifecycle,
    recover_interrupted_operations,
)
from tests.integration.support import DraftFactory

TRASH_INDEX = """# Topic

> 状态：`已关闭：纯导航页，不表达独立结论`

## 子主题

- [旧页](pages/obsolete.md)
- [结论汇总](conclusions.md)
"""

TRASH_CONCLUSIONS = """# 结论汇总

> 状态：`已确认`
>
> 父主题：[根索引](index.md)

## 已确认结论
"""

OBSOLETE = """# 旧页

> 状态：`待讨论`
>
> 父主题：[根索引](../index.md)

旧页的正文。
"""


def build_trashable_draft(draft_factory: DraftFactory) -> Path:
    return draft_factory(
        {
            "index.md": TRASH_INDEX,
            "conclusions.md": TRASH_CONCLUSIONS,
            "pages/obsolete.md": OBSOLETE,
        }
    )


CREATED = datetime(2026, 7, 21, 12, 0, tzinfo=UTC)
EXPIRY = CREATED + timedelta(days=7)
PURGE = CREATED + timedelta(days=37)


def _journal_path(root: Path, operation_id: str) -> Path:
    return root / ".draft/operations" / operation_id / "journal.json"


def _phase(root: Path, operation_id: str) -> str:
    import json

    return json.loads(_journal_path(root, operation_id).read_text(encoding="utf-8"))["phase"]


def _deadlines(root: Path, operation_id: str) -> TrashDeadlines:
    import json

    metadata = json.loads(_journal_path(root, operation_id).read_text(encoding="utf-8"))["metadata"]
    return TrashDeadlines.parse(metadata)


def _package_exists(root: Path, operation_id: str) -> bool:
    return (root / ".draft/trash/outgoing" / operation_id).is_dir()


def _force_phase(root: Path, operation_id: str, phase: OperationPhase) -> None:
    """直接改写 journal phase 以模拟崩溃遗留的已提交状态（回归 H1/Q1）。

    崩溃只能留下状态机某个耐久写产生的终态组合；trash_handoff_succeeded /
    trash_purge_committed 由 handoff 流程从 pending 产生，测试直接构造该状态必须
    绕过 write_journal 的合法后继验证，否则会把手工快捷路径误当成协议允许的转换。
    """
    import json

    path = _journal_path(root, operation_id)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["phase"] = phase.value
    path.write_bytes((json.dumps(data, ensure_ascii=False) + "\n").encode("utf-8"))


def _accept_into(bin_dir: Path, accepted: list[str]) -> Callable[[str], None]:
    def accept(path: str) -> None:
        import shutil

        target = bin_dir / f"accepted-{len(accepted)}"
        shutil.move(path, target)
        accepted.append(path)

    return accept


def test_handoff_blocked_when_manifest_changed_after_verification(
    draft_factory: DraftFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """验证后改写 live manifest：handoff 不得被调用，attempt 不得包含未验证字节。

    回归 H4：make_attempt_copy 曾重新读取 live package.json；若验证后清单被改写，
    副本会携带未验证字节交给外部适配器，且正常生命周期要等清理时才发现摘要变化。
    """
    import draft.trash_lifecycle as lifecycle_module
    from draft.operations import Journal
    from draft.trash_package import VerifiedTrashPackage

    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=CREATED)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    accepted: list[str] = []
    package_json = root / ".draft/trash/outgoing" / pending.operation_id / "package.json"
    original_bytes = package_json.read_bytes()

    original_load = lifecycle_module.load_verified_package

    def load_then_tamper(root_path: Path, journal: Journal) -> VerifiedTrashPackage:
        verified = original_load(root_path, journal)
        package_json.write_bytes(original_bytes + b"\n# tampered\n")
        return verified

    monkeypatch.setattr(lifecycle_module, "load_verified_package", load_then_tamper)

    report = advance_trash_lifecycle(root, now=EXPIRY, handoff=_accept_into(bin_dir, accepted))
    monkeypatch.undo()

    assert report.error is not None
    assert report.error.code == CheckCode.TRASH_PACKAGE_CORRUPT.value
    assert accepted == []  # 适配器不得被调用
    assert package_json.read_bytes() == original_bytes + b"\n# tampered\n"
    assert _package_exists(root, pending.operation_id)


def test_attempt_retry_rejects_unknown_existing_content(
    draft_factory: DraftFactory,
) -> None:
    """已有 attempt 含未知内容：重试不得递归删除未知文件（回归 M1）。"""
    from draft.operations import read_journal
    from draft.trash_lifecycle import make_attempt_copy
    from draft.trash_package import load_verified_package

    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=CREATED)
    journal = read_journal(_journal_path(root, pending.operation_id))
    verified = load_verified_package(root, journal)
    attempt = make_attempt_copy(verified)
    unknown = attempt / "unknown.txt"
    unknown.write_text("unknown\n", encoding="utf-8")

    with pytest.raises(DraftError, match=CheckCode.OPERATION_INCONSISTENT_STATE.value):
        make_attempt_copy(verified)

    assert unknown.is_file()
    assert (attempt / "package.json").is_file()


def test_attempt_dangling_symlink_is_stable_error(
    draft_factory: DraftFactory, tmp_path: Path
) -> None:
    """attempt 是悬空符号链接：make_attempt_copy 报稳定错误，不泄漏 FileExistsError（回归 M2）。"""
    import shutil

    from draft.operations import read_journal
    from draft.trash_lifecycle import make_attempt_copy
    from draft.trash_package import load_verified_package

    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=CREATED)
    journal = read_journal(_journal_path(root, pending.operation_id))
    verified = load_verified_package(root, journal)
    attempt = make_attempt_copy(verified)
    shutil.rmtree(attempt)
    attempt.symlink_to(tmp_path / "nowhere", target_is_directory=True)

    with pytest.raises(DraftError, match=CheckCode.OPERATION_INCONSISTENT_STATE.value):
        make_attempt_copy(verified)

    assert attempt.is_symlink()


def test_remove_attempt_copy_rejects_unknown_content(
    draft_factory: DraftFactory,
) -> None:
    """清理 attempt 时遇到未知内容必须保留，不得递归删除（回归 M1）。"""
    from draft.operations import read_journal
    from draft.trash_lifecycle import make_attempt_copy, remove_attempt_copy
    from draft.trash_package import load_verified_package

    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=CREATED)
    journal = read_journal(_journal_path(root, pending.operation_id))
    verified = load_verified_package(root, journal)
    attempt = make_attempt_copy(verified)
    unknown = attempt / "unknown.txt"
    unknown.write_text("unknown\n", encoding="utf-8")

    with pytest.raises(DraftError, match=CheckCode.OPERATION_INCONSISTENT_STATE.value):
        remove_attempt_copy(verified, attempt)

    assert unknown.is_file()


def test_attempt_copy_uses_verified_payload_relative(
    draft_factory: DraftFactory,
) -> None:
    """attempt 副本只使用已验证的 manifest_bytes 与 payload_relative，不重新读取 live 包。"""
    from draft.operations import read_journal
    from draft.trash_lifecycle import make_attempt_copy
    from draft.trash_package import load_verified_package

    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=CREATED)
    package = root / ".draft/trash/outgoing" / pending.operation_id
    journal = read_journal(_journal_path(root, pending.operation_id))
    verified = load_verified_package(root, journal)

    attempt = make_attempt_copy(verified)

    assert (attempt / "package.json").read_bytes() == (package / "package.json").read_bytes()
    assert (attempt / verified.payload_relative).read_bytes() == verified.page_bytes
    # 副本不含包内任何额外项（只统计文件，中间目录不算）。
    assert {
        path.relative_to(attempt).as_posix() for path in attempt.rglob("*") if path.is_file()
    } == {"package.json", verified.payload_relative.as_posix()}


def test_retained_before_expiry_does_not_handoff(
    draft_factory: DraftFactory,
) -> None:
    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=CREATED)
    calls: list[str] = []

    report = advance_trash_lifecycle(
        root, now=EXPIRY - timedelta(microseconds=1), handoff=calls.append
    )

    assert calls == []
    assert report.results == ()
    assert _phase(root, pending.operation_id) == "trash_retained"
    assert _package_exists(root, pending.operation_id)


def test_exact_restore_expiry_transitions_to_pending_and_attempts(
    draft_factory: DraftFactory, tmp_path: Path
) -> None:
    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=CREATED)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    accepted: list[str] = []

    report = advance_trash_lifecycle(root, now=EXPIRY, handoff=_accept_into(bin_dir, accepted))

    assert len(accepted) == 1
    assert len(report.results) == 1
    # 只把一次性副本交给适配器；权威包在 succeeded 耐久后才清理。
    assert _phase(root, pending.operation_id) in (
        "trash_handoff_pending",
        "trash_handoff_succeeded",
        "completed",
    )
    assert _phase(root, pending.operation_id) == "completed"
    assert not _package_exists(root, pending.operation_id)


def test_failed_handoff_sets_next_attempt_to_plus_24_hours(
    draft_factory: DraftFactory,
) -> None:
    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=CREATED)

    def fail(path: str) -> None:
        raise OSError("recycle bin unavailable")

    report = advance_trash_lifecycle(root, now=EXPIRY, handoff=fail)

    assert _phase(root, pending.operation_id) == "trash_handoff_pending"
    assert _package_exists(root, pending.operation_id)
    deadlines = _deadlines(root, pending.operation_id)
    assert deadlines.next_handoff_attempt_at == EXPIRY + timedelta(hours=24)
    assert report.results and report.results[0].warnings


def test_retry_before_next_attempt_is_skipped_and_at_next_attempt_runs(
    draft_factory: DraftFactory, tmp_path: Path
) -> None:
    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=CREATED)

    def fail(path: str) -> None:
        raise OSError("recycle bin unavailable")

    advance_trash_lifecycle(root, now=EXPIRY, handoff=fail)
    next_attempt = _deadlines(root, pending.operation_id).next_handoff_attempt_at
    assert next_attempt == EXPIRY + timedelta(hours=24)

    calls: list[str] = []
    advance_trash_lifecycle(
        root, now=next_attempt - timedelta(microseconds=1), handoff=calls.append
    )
    assert calls == []  # 严格 < 节流：未到点不重试。

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    accepted: list[str] = []
    advance_trash_lifecycle(root, now=next_attempt, handoff=_accept_into(bin_dir, accepted))
    assert len(accepted) == 1
    assert _phase(root, pending.operation_id) == "completed"


def test_purge_deadline_forces_final_attempt_despite_throttle(
    draft_factory: DraftFactory,
) -> None:
    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=CREATED)

    calls: list[str] = []

    def fail(path: str) -> None:
        calls.append(path)
        raise OSError("recycle bin unavailable")

    # A genuine failed handoff shortly before purge puts the next retry past the deadline.
    failed_at = PURGE - timedelta(hours=1)
    first = advance_trash_lifecycle(root, now=failed_at, handoff=fail)
    assert first.error is None
    assert [result.operation_id for result in first.results] == [pending.operation_id]
    assert len(calls) == 1
    assert _phase(root, pending.operation_id) == OperationPhase.TRASH_HANDOFF_PENDING.value
    assert _package_exists(root, pending.operation_id)
    retry_at = _deadlines(root, pending.operation_id).next_handoff_attempt_at
    assert retry_at == failed_at + timedelta(hours=24)
    assert retry_at > PURGE

    before_purge = advance_trash_lifecycle(
        root, now=PURGE - timedelta(microseconds=1), handoff=fail
    )
    assert before_purge.error is None
    assert before_purge.results == ()
    assert len(calls) == 1
    assert _phase(root, pending.operation_id) == OperationPhase.TRASH_HANDOFF_PENDING.value
    assert _package_exists(root, pending.operation_id)
    assert _deadlines(root, pending.operation_id).next_handoff_attempt_at == retry_at

    at_purge = advance_trash_lifecycle(root, now=PURGE, handoff=fail)

    assert at_purge.error is None
    assert [result.operation_id for result in at_purge.results] == [pending.operation_id]
    assert len(calls) == 2
    assert _phase(root, pending.operation_id) == OperationPhase.COMPLETED.value
    assert not _package_exists(root, pending.operation_id)
    assert not (root / ".draft/operation.lock").exists()


def test_crash_during_final_attempt_never_commits_purge(
    draft_factory: DraftFactory, tmp_path: Path
) -> None:
    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=CREATED)

    def fail(path: str) -> None:
        raise OSError("first failure")

    advance_trash_lifecycle(root, now=EXPIRY, handoff=fail)

    def crash(path: str) -> None:
        raise RuntimeError("injected process interruption")

    with pytest.raises(RuntimeError, match="injected process interruption"):
        advance_trash_lifecycle(root, now=PURGE, handoff=crash)

    # 非 OSError 中断不转为明确失败：阶段与权威包保持可重试。
    assert _phase(root, pending.operation_id) == "trash_handoff_pending"
    assert _package_exists(root, pending.operation_id)
    assert (root / ".draft/operation.lock").is_file()

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    accepted: list[str] = []
    results = recover_interrupted_operations(
        root, now=PURGE, handoff=_accept_into(bin_dir, accepted)
    )

    assert len(results) == 1
    assert len(accepted) == 1
    assert _phase(root, pending.operation_id) == "completed"
    assert not _package_exists(root, pending.operation_id)
    assert not (root / ".draft/operation.lock").exists()

    assert recover_interrupted_operations(root, now=PURGE, handoff=accepted.append) == ()
    assert len(accepted) == 1


def test_no_lock_trash_allocating_orphan_rolls_back_under_lock(
    draft_factory: DraftFactory,
) -> None:
    """无锁 Trash allocating 取得 matching lock 后耐久收敛为 rolled_back。"""
    from draft.models import RootState
    from draft.observations import EMPTY_OBSERVATIONS
    from draft.operations import preallocate_journal

    root = build_trashable_draft(draft_factory)
    journal = preallocate_journal(
        root,
        kind=OperationKind.TRASH,
        operation_id="a" * 32,
        root_state=RootState.REGISTERED,
        observations=EMPTY_OBSERVATIONS,
        metadata={},
    )
    (journal.directory / "originals").mkdir()
    (journal.directory / "staged").mkdir()

    recover_interrupted_operations(root, now=CREATED)

    assert journal.directory.is_dir()
    assert _phase(root, journal.operation_id) == OperationPhase.ROLLED_BACK.value
    assert not (root / ".draft/operation.lock").exists()


def test_advance_lifecycle_discards_scan_when_writer_wins_lock(
    draft_factory: DraftFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """到期扫描后 writer 抢到 matching lock 时，不得移交或消费回收包。"""
    import draft.trash_lifecycle as lifecycle_module
    from draft.operations import acquire_lock as acquire_operation_lock
    from draft.operations import read_lock

    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=CREATED)
    package = root / ".draft/trash/outgoing" / pending.operation_id
    package_before = _lifecycle_tree_bytes(package)
    accepted: list[str] = []
    original_acquire_lock = lifecycle_module.acquire_lock

    def writer_wins(root_arg: Path, operation_id: str) -> None:
        assert root_arg == root
        assert operation_id == pending.operation_id
        acquire_operation_lock(root, operation_id)
        original_acquire_lock(root_arg, operation_id)

    monkeypatch.setattr(lifecycle_module, "acquire_lock", writer_wins)

    report = advance_trash_lifecycle(root, now=EXPIRY, handoff=accepted.append)

    assert report.results == ()
    assert report.error is not None
    assert report.error.code == CheckCode.OPERATION_RECOVERY_REQUIRED.value
    assert accepted == []
    assert read_lock(root) == pending.operation_id
    assert _lifecycle_tree_bytes(package) == package_before


def _write_unlinked_restore_allocating(root: Path, operation_id: str) -> Path:
    import json

    (root / ".draft/operations").mkdir(parents=True, exist_ok=True)
    directory = root / ".draft/operations" / operation_id
    directory.mkdir()
    journal: dict[str, object] = {
        "journal_version": JOURNAL_VERSION,
        "operation_id": operation_id,
        "kind": OperationKind.RESTORE.value,
        "phase": OperationPhase.ALLOCATING.value,
        "root_state": "registered",
        "observations": [],
        "mutations": [],
        "remove_empty_directories": [],
        "metadata": {},
    }
    path = directory / "journal.json"
    path.write_text(json.dumps(journal) + "\n", encoding="utf-8")
    return path


def _lifecycle_tree_bytes(directory: Path) -> dict[Path, bytes]:
    return {
        path.relative_to(directory): path.read_bytes()
        for path in directory.rglob("*")
        if path.is_file()
    }


def _lifecycle_tree_nodes(directory: Path) -> dict[Path, tuple[str, bytes | str | None]]:
    """Capture node kind and bytes without following injected links."""
    nodes: dict[Path, tuple[str, bytes | str | None]] = {}
    for path in sorted(directory.rglob("*")):
        relative = path.relative_to(directory)
        if path.is_symlink():
            nodes[relative] = ("symlink", path.readlink().as_posix())
        elif path.is_dir():
            nodes[relative] = ("directory", None)
        elif path.is_file():
            nodes[relative] = ("file", path.read_bytes())
        else:
            nodes[relative] = ("other", None)
    return nodes


def _tamper_attempt(attempt: Path, kind: str, root: Path) -> None:
    if kind == "unknown":
        (attempt / "unknown.bin").write_bytes(b"unauthorized")
    elif kind == "symlink":
        target = attempt / "package.json"
        target.unlink()
        external = root / "attempt-external.txt"
        external.write_bytes(b"outside")
        target.symlink_to(external)
    elif kind == "nested":
        (attempt / "unlisted").mkdir()
    elif kind == "digest":
        (attempt / "package.json").write_bytes(b"wrong digest")
    else:  # pragma: no cover
        raise AssertionError(kind)


@pytest.mark.parametrize("tamper", ["unknown", "symlink", "nested", "digest"])
def test_lifecycle_rejects_unsafe_attempt_before_phase_publish(
    draft_factory: DraftFactory,
    tamper: str,
) -> None:
    """到期生命周期在写 handoff pending 前证明 attempt 的完整树形协议。"""
    from draft.operations import read_journal
    from draft.trash_lifecycle import make_attempt_copy
    from draft.trash_package import load_verified_package

    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=CREATED)
    journal_path = _journal_path(root, pending.operation_id)
    journal = read_journal(journal_path)
    attempt = make_attempt_copy(load_verified_package(root, journal))
    _tamper_attempt(attempt, tamper, root)
    before_journal = journal_path.read_bytes()
    before_attempt = _lifecycle_tree_nodes(attempt)
    package = root / ".draft/trash/outgoing" / pending.operation_id
    before_package = _lifecycle_tree_nodes(package)
    calls: list[str] = []

    report = advance_trash_lifecycle(root, now=EXPIRY, handoff=calls.append)

    assert report.error is not None
    expected_code = (
        CheckCode.PATH_SYMLINK_ESCAPE.value
        if tamper == "symlink"
        else CheckCode.OPERATION_INCONSISTENT_STATE.value
    )
    assert report.error.code == expected_code
    assert journal_path.read_bytes() == before_journal
    assert _phase(root, pending.operation_id) == OperationPhase.TRASH_RETAINED.value
    assert _lifecycle_tree_nodes(attempt) == before_attempt
    assert _lifecycle_tree_nodes(package) == before_package
    assert calls == []
    assert (root / ".draft/operation.lock").read_text(encoding="utf-8").find(
        pending.operation_id
    ) >= 0


@pytest.mark.parametrize(
    "name",
    ["cleanup-evidence.json", "cleanup-evidence.json.pending", "cleanup-evidence.json.quarantine"],
)
def test_lifecycle_rejects_invalid_cleanup_evidence_before_phase_publish(
    draft_factory: DraftFactory,
    name: str,
) -> None:
    """cleanup evidence 的三种协议名均须在 handoff pending 前完整解析。"""
    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=CREATED)
    journal_path = _journal_path(root, pending.operation_id)
    evidence = journal_path.parent / name
    evidence.write_bytes(b"{invalid evidence")
    before_journal = journal_path.read_bytes()
    before_operation = _lifecycle_tree_nodes(journal_path.parent)
    calls: list[str] = []

    report = advance_trash_lifecycle(root, now=EXPIRY, handoff=calls.append)

    assert report.error is not None
    assert report.error.code == CheckCode.TRASH_PACKAGE_CORRUPT.value
    assert journal_path.read_bytes() == before_journal
    assert _phase(root, pending.operation_id) == OperationPhase.TRASH_RETAINED.value
    assert _lifecycle_tree_nodes(journal_path.parent) == before_operation
    assert calls == []


@pytest.mark.parametrize(
    "phase",
    [OperationPhase.TRASH_HANDOFF_SUCCEEDED, OperationPhase.TRASH_PURGE_COMMITTED],
)
@pytest.mark.parametrize("tamper", ["unknown", "symlink", "nested", "digest"])
@pytest.mark.parametrize("entry", ["recover_interrupted", "recover"])
def test_terminal_trash_recovery_rejects_unsafe_attempt_before_package_cleanup(
    draft_factory: DraftFactory,
    phase: OperationPhase,
    tamper: str,
    entry: str,
) -> None:
    """已提交 Trash 清理先证明 attempt，不能先删除 outgoing package。"""
    from draft.operations import acquire_lock, read_journal, recover
    from draft.trash_lifecycle import make_attempt_copy
    from draft.trash_package import load_verified_package

    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=CREATED)
    _force_phase(root, pending.operation_id, phase)
    acquire_lock(root, pending.operation_id)
    journal_path = _journal_path(root, pending.operation_id)
    journal = read_journal(journal_path)
    attempt = make_attempt_copy(load_verified_package(root, journal))
    _tamper_attempt(attempt, tamper, root)
    before_journal = journal_path.read_bytes()
    before_lock = (root / ".draft/operation.lock").read_bytes()
    before_attempt = _lifecycle_tree_nodes(attempt)
    package = root / ".draft/trash/outgoing" / pending.operation_id
    before_package = _lifecycle_tree_nodes(package)
    calls: list[str] = []

    with pytest.raises(DraftError) as caught:
        if entry == "recover":
            recover(root)
        else:
            recover_interrupted_operations(root, now=PURGE, handoff=calls.append)

    expected_code = (
        CheckCode.PATH_SYMLINK_ESCAPE.value
        if tamper == "symlink"
        else CheckCode.OPERATION_INCONSISTENT_STATE.value
    )
    assert caught.value.code == expected_code
    assert journal_path.read_bytes() == before_journal
    assert (root / ".draft/operation.lock").read_bytes() == before_lock
    assert _lifecycle_tree_nodes(attempt) == before_attempt
    assert _lifecycle_tree_nodes(package) == before_package
    assert calls == []


@pytest.mark.parametrize(
    "phase",
    [OperationPhase.TRASH_HANDOFF_SUCCEEDED, OperationPhase.TRASH_PURGE_COMMITTED],
)
@pytest.mark.parametrize(
    "name",
    ["cleanup-evidence.json", "cleanup-evidence.json.pending", "cleanup-evidence.json.quarantine"],
)
def test_terminal_trash_recovery_rejects_invalid_cleanup_evidence_before_package_cleanup(
    draft_factory: DraftFactory,
    phase: OperationPhase,
    name: str,
) -> None:
    """已提交 Trash 清理先完整解析 cleanup evidence 三种协议名。"""
    from draft.operations import acquire_lock, recover

    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=CREATED)
    _force_phase(root, pending.operation_id, phase)
    acquire_lock(root, pending.operation_id)
    journal_path = _journal_path(root, pending.operation_id)
    evidence = journal_path.parent / name
    evidence.write_bytes(b"{invalid evidence")
    before_journal = journal_path.read_bytes()
    before_lock = (root / ".draft/operation.lock").read_bytes()
    package = root / ".draft/trash/outgoing" / pending.operation_id
    before_package = _lifecycle_tree_nodes(package)

    with pytest.raises(DraftError) as caught:
        recover(root)

    assert caught.value.code == CheckCode.TRASH_PACKAGE_CORRUPT.value
    assert journal_path.read_bytes() == before_journal
    assert (root / ".draft/operation.lock").read_bytes() == before_lock
    assert _lifecycle_tree_nodes(journal_path.parent)[Path(name)] == (
        "file",
        b"{invalid evidence",
    )
    assert _lifecycle_tree_nodes(package) == before_package


def test_unlinked_restore_with_unknown_copy_is_plan_invalid_and_preserved(
    draft_factory: DraftFactory,
) -> None:
    root = build_trashable_draft(draft_factory)
    journal_path = _write_unlinked_restore_allocating(root, "0" * 32)
    originals = journal_path.parent / "originals"
    originals.mkdir()
    (originals / "unexpected.bin").write_bytes(b"unexpected")
    before = _lifecycle_tree_bytes(journal_path.parent)

    for _ in range(2):
        with pytest.raises(DraftError) as caught:
            recover_interrupted_operations(root)
        assert caught.value.code == OPERATION_PLAN_INVALID
        assert _phase(root, "0" * 32) == OperationPhase.ALLOCATING.value
        assert _lifecycle_tree_bytes(journal_path.parent) == before


def test_unlinked_restore_without_copies_is_plan_invalid_idempotently(
    draft_factory: DraftFactory,
) -> None:
    root = build_trashable_draft(draft_factory)
    journal_path = _write_unlinked_restore_allocating(root, "1" * 32)

    before = _lifecycle_tree_bytes(journal_path.parent)

    for _ in range(2):
        with pytest.raises(DraftError) as caught:
            recover_interrupted_operations(root)
        assert caught.value.code == OPERATION_PLAN_INVALID
        assert _lifecycle_tree_bytes(journal_path.parent) == before


def test_lifecycle_converges_bidirectionally_linked_unlocked_restore(
    draft_factory: DraftFactory,
) -> None:
    import json

    root = build_trashable_draft(draft_factory)
    operations = root / ".draft/operations"
    operations.mkdir(parents=True, exist_ok=True)
    restore_id = "8" * 32
    trash_id = "9" * 32

    def write(operation_id: str, kind: str, phase: str, metadata: dict[str, str]) -> Path:
        directory = operations / operation_id
        directory.mkdir()
        path = directory / "journal.json"
        path.write_text(
            json.dumps(
                {
                    "journal_version": JOURNAL_VERSION,
                    "operation_id": operation_id,
                    "kind": kind,
                    "phase": phase,
                    "root_state": "registered",
                    "observations": [],
                    "mutations": [],
                    "remove_empty_directories": [],
                    "metadata": metadata,
                }
            )
            + "\n",
            encoding="utf-8",
        )
        return path

    restore_path = write(
        restore_id,
        OperationKind.RESTORE.value,
        OperationPhase.ALLOCATING.value,
        {"restores_trash_operation": trash_id},
    )
    trash_path = write(
        trash_id,
        OperationKind.TRASH.value,
        OperationPhase.TRASH_RETAINED.value,
        {"restore_operation_id": restore_id},
    )
    first = recover_interrupted_operations(root)
    assert len(first) == 1
    assert first[0].phase is OperationPhase.ROLLED_BACK
    restore_after = json.loads(restore_path.read_text(encoding="utf-8"))
    trash_after = json.loads(trash_path.read_text(encoding="utf-8"))
    assert restore_after["phase"] == OperationPhase.ROLLED_BACK.value
    assert trash_after["phase"] == OperationPhase.TRASH_RETAINED.value
    assert "restore_operation_id" not in trash_after["metadata"]

    restore_bytes = restore_path.read_bytes()
    trash_bytes = trash_path.read_bytes()
    assert recover_interrupted_operations(root) == ()
    assert restore_path.read_bytes() == restore_bytes
    assert trash_path.read_bytes() == trash_bytes


def test_unlinked_restore_never_attempts_terminal_write(
    draft_factory: DraftFactory,
) -> None:
    root = build_trashable_draft(draft_factory)
    journal_path = _write_unlinked_restore_allocating(root, "2" * 32)
    before = _lifecycle_tree_bytes(journal_path.parent)

    for _ in range(2):
        with pytest.raises(DraftError) as caught:
            recover_interrupted_operations(root)
        assert caught.value.code == OPERATION_PLAN_INVALID
        assert _lifecycle_tree_bytes(journal_path.parent) == before


@pytest.mark.parametrize(
    ("case", "expected_code"),
    [
        ("symlink", CheckCode.PATH_SYMLINK_ESCAPE.value),
        ("regular-file", CheckCode.OPERATION_INCONSISTENT_STATE.value),
        ("invalid-id-directory", CheckCode.OPERATION_INCONSISTENT_STATE.value),
        ("nonempty-without-journal", CheckCode.OPERATION_INCONSISTENT_STATE.value),
    ],
)
def test_lifecycle_recovery_directory_identity_is_no_follow(
    draft_factory: DraftFactory,
    tmp_path: Path,
    case: str,
    expected_code: str,
) -> None:
    root = build_trashable_draft(draft_factory)
    (root / ".draft/operations").mkdir(parents=True, exist_ok=True)
    operations = root / ".draft/operations"
    entry = operations / ("3" * 32 if case != "invalid-id-directory" else "not-an-id")
    external = tmp_path / "external"
    external.mkdir()
    sentinel = external / "sentinel"
    sentinel.write_bytes(b"outside")
    if case == "symlink":
        entry.symlink_to(sentinel)
    elif case == "regular-file":
        entry.write_bytes(b"not a directory")
    else:
        entry.mkdir()
        (entry / "inside").write_bytes(b"inside")
    before = _lifecycle_tree_bytes(operations)
    sentinel_before = sentinel.read_bytes()

    for _ in range(2):
        with pytest.raises(DraftError) as caught:
            recover_interrupted_operations(root)
        assert caught.value.code == expected_code
        assert caught.value.paths == (entry,)
        assert _lifecycle_tree_bytes(operations) == before
        assert sentinel.read_bytes() == sentinel_before


@pytest.mark.parametrize("replacement", ["symlink", "missing", "regular-file", "new-directory"])
def test_lifecycle_operation_directory_replacement_after_open_is_closed(
    draft_factory: DraftFactory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    replacement: str,
) -> None:
    """生命周期入口在 operation 身份改绑后停止，并保留原节点和替换节点。"""
    import os

    import draft.operations as operations_module

    root = build_trashable_draft(draft_factory)
    operations = root / ".draft/operations"
    operations.mkdir(parents=True, exist_ok=True)
    operation_id = "6" * 32
    entry = operations / operation_id
    entry.mkdir()
    journal = entry / "journal.json"
    journal.write_bytes(
        (
            '{"journal_version": 4, "operation_id": "'
            + operation_id
            + '", "kind": "create", "phase": "completed", '
            '"root_state": "registered", "observations": [], "mutations": [], '
            '"remove_empty_directories": [], "metadata": {}}\n'
        ).encode()
    )
    original_bytes = journal.read_bytes()
    external = tmp_path / "external"
    external.mkdir()
    sentinel = external / "sentinel"
    sentinel.write_bytes(b"outside")
    real_open = operations_module.os.open
    replaced = False

    def replace_after_open(path: Any, flags: int, *args: Any, **kwargs: Any) -> int:
        nonlocal replaced
        descriptor = real_open(path, flags, *args, **kwargs)
        if (
            not replaced
            and path == operation_id
            and kwargs.get("dir_fd") is not None
            and flags & os.O_DIRECTORY
        ):
            replaced = True
            old = entry.with_name(operation_id + ".old")
            os.rename(entry, old)
            if replacement == "symlink":
                entry.symlink_to(external, target_is_directory=True)
            elif replacement == "regular-file":
                entry.write_bytes(b"replacement")
            elif replacement == "new-directory":
                entry.mkdir()
                (entry / "journal.json").write_bytes(b"replacement")
        return descriptor

    monkeypatch.setattr(operations_module.os, "open", replace_after_open)
    expected = (
        CheckCode.PATH_SYMLINK_ESCAPE.value
        if replacement == "symlink"
        else CheckCode.OPERATION_INCONSISTENT_STATE.value
    )
    with pytest.raises(DraftError) as caught:
        recover_interrupted_operations(root)
    assert caught.value.code == expected
    assert (entry.with_name(operation_id + ".old") / "journal.json").read_bytes() == original_bytes
    assert sentinel.read_bytes() == b"outside"


def test_lifecycle_maps_journal_eacces_to_stable_error(
    draft_factory: DraftFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    import draft.operations as operations_module

    root = build_trashable_draft(draft_factory)
    operation_id = "7" * 32
    journal_path = _write_unlinked_restore_allocating(root, operation_id)
    real_stat = operations_module.os.stat

    def deny_journal_stat(path: Any, *args: Any, **kwargs: Any) -> Any:
        if path == "journal.json" and kwargs.get("dir_fd") is not None:
            raise PermissionError(13, "permission denied")
        return real_stat(path, *args, **kwargs)

    monkeypatch.setattr(operations_module.os, "stat", deny_journal_stat)
    with pytest.raises(DraftError) as caught:
        recover_interrupted_operations(root)
    assert caught.value.code == CheckCode.OPERATION_JOURNAL_CORRUPT.value
    assert journal_path.is_file()


def test_lifecycle_recovery_closes_empty_operation_residue(
    draft_factory: DraftFactory,
) -> None:
    root = build_trashable_draft(draft_factory)
    (root / ".draft/operations").mkdir(parents=True, exist_ok=True)
    entry = root / ".draft/operations" / ("4" * 32)
    entry.mkdir()

    recover_interrupted_operations(root)
    recover_interrupted_operations(root)

    assert not entry.exists()
    assert not (root / ".draft/operation.lock").exists()


def test_advance_lifecycle_closes_empty_operation_residue(
    draft_factory: DraftFactory,
) -> None:
    root = build_trashable_draft(draft_factory)
    entry = root / ".draft/operations" / ("6" * 32)
    entry.mkdir(parents=True)

    report = advance_trash_lifecycle(root, now=CREATED)

    assert report.error is None
    assert not entry.exists()
    assert not (root / ".draft/operation.lock").exists()


def test_advance_lifecycle_closes_matching_locked_empty_residue(
    draft_factory: DraftFactory,
) -> None:
    root = build_trashable_draft(draft_factory)
    operation_id = "7" * 32
    entry = root / ".draft/operations" / operation_id
    entry.mkdir(parents=True)
    from draft.operations import acquire_lock, read_lock

    acquire_lock(root, operation_id)

    report = advance_trash_lifecycle(root, now=CREATED)

    assert report.error is None
    assert not entry.exists()
    assert read_lock(root) is None


@pytest.mark.parametrize(
    ("change", "expected_code"),
    [
        ("member", CheckCode.OPERATION_INCONSISTENT_STATE.value),
        ("journal", CheckCode.OPERATION_INCONSISTENT_STATE.value),
        ("pending", CheckCode.OPERATION_INCONSISTENT_STATE.value),
        ("symlink", CheckCode.PATH_SYMLINK_ESCAPE.value),
        ("identity", CheckCode.OPERATION_INCONSISTENT_STATE.value),
    ],
)
def test_advance_lifecycle_matching_empty_residue_rejects_change_during_reread(
    draft_factory: DraftFactory,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
    expected_code: str,
) -> None:
    import draft.operations as operations_module
    from draft.operations import acquire_lock, read_lock

    root = build_trashable_draft(draft_factory)
    operation_id = "8" * 32
    entry = root / ".draft/operations" / operation_id
    entry.mkdir(parents=True)
    acquire_lock(root, operation_id)
    real_scandir = operations_module.os.scandir
    state = {"calls": 0}

    class ScandirFake:
        """FD scandir 替身必须保留真实 ScandirIterator 的上下文管理接口。"""

        def __init__(self, members: tuple[os.DirEntry[str], ...]) -> None:
            self._members = members

        def __enter__(self) -> "ScandirFake":
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def __iter__(self) -> Any:
            return iter(self._members)

    def add_member_after_first_scan(path: Any, *args: Any, **kwargs: Any) -> Any:
        iterator = real_scandir(path, *args, **kwargs)
        if isinstance(path, int):
            members = tuple(iterator)
            iterator.close()
            state["calls"] += 1
            # The first two FD scans belong to lifecycle's full-graph discovery.  Inject at
            # the matching-lock residue reread so the fake continues to test the freshness
            # gate rather than the unrelated discovery pass.
            if state["calls"] == 4:
                if change == "identity":
                    entry.rmdir()
                    entry.mkdir()
                elif change == "symlink":
                    outside = tmp_path / "outside"
                    outside.write_bytes(b"must remain untouched")
                    entry.rmdir()
                    entry.symlink_to(outside)
                else:
                    member_name = {
                        "member": "unknown",
                        "journal": "journal.json",
                        "pending": "journal.json.pending",
                    }[change]
                    (entry / member_name).write_bytes(b"changed during lock reread")
            return ScandirFake(members)
        return iterator

    monkeypatch.setattr(operations_module.os, "scandir", add_member_after_first_scan)

    report = advance_trash_lifecycle(root, now=CREATED)

    assert report.results == ()
    assert report.error is not None
    assert report.error.code == expected_code
    if change == "symlink":
        assert entry.is_symlink()
    else:
        assert entry.is_dir()
        member_name = {
            "member": "unknown",
            "journal": "journal.json",
            "pending": "journal.json.pending",
        }.get(change)
        if member_name is not None:
            assert (entry / member_name).read_bytes() == b"changed during lock reread"
    assert read_lock(root) == operation_id


def test_lifecycle_recovery_preserves_nonempty_operation_directory_without_journal(
    draft_factory: DraftFactory,
) -> None:
    root = build_trashable_draft(draft_factory)
    (root / ".draft/operations").mkdir(parents=True, exist_ok=True)
    entry = root / ".draft/operations" / ("5" * 32)
    entry.mkdir()
    (entry / "unexpected").write_bytes(b"inside")
    before = _lifecycle_tree_bytes(entry)

    with pytest.raises(DraftError) as caught:
        recover_interrupted_operations(root)

    assert caught.value.code == CheckCode.OPERATION_INCONSISTENT_STATE.value
    assert caught.value.paths == (entry,)
    assert _lifecycle_tree_bytes(entry) == before


@pytest.mark.parametrize(
    "phase",
    [
        OperationPhase.PREPARED,
        OperationPhase.APPLYING,
        OperationPhase.VALIDATING,
        OperationPhase.ROLLING_BACK,
    ],
)
def test_no_lock_trash_mid_write_phase_is_inconsistent(
    draft_factory: DraftFactory,
    monkeypatch: pytest.MonkeyPatch,
    phase: OperationPhase,
) -> None:
    """无锁 trash 中间阶段保留所有现场并报告 operation.inconsistent_state。"""

    class ProcessExit(BaseException):
        pass

    import draft.operations as operations_module
    from draft.operations import Journal, read_journal, read_lock

    root = build_trashable_draft(draft_factory)
    real_write = operations_module.write_journal
    fired = False

    def write_then_crash(
        journal: Journal, *, preflight: RecoveryPreflight | None = None
    ) -> None:
        nonlocal fired
        real_write(journal, preflight=preflight)
        if not fired and journal.kind is OperationKind.TRASH and journal.phase is phase:
            fired = True
            raise ProcessExit

    monkeypatch.setattr(operations_module, "write_journal", write_then_crash)
    if phase is OperationPhase.ROLLING_BACK:

        def fail_check(_root: Path) -> None:
            raise DraftError("operation.validation_failed", root)

        monkeypatch.setattr(
            operations_module,
            "_check",
            fail_check,
        )

    with pytest.raises(ProcessExit):
        trash_page(root, Path("pages/obsolete.md"), now=CREATED)

    operation_id = read_lock(root)
    assert operation_id is not None
    journal_path = _journal_path(root, operation_id)
    assert read_journal(journal_path).phase is phase
    before_recovery = {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file() and path != root / ".draft/operation.lock"
    }
    (root / ".draft/operation.lock").unlink()
    monkeypatch.undo()

    with pytest.raises(DraftError) as caught:
        recover_interrupted_operations(root, now=CREATED)

    assert caught.value.code == CheckCode.OPERATION_INCONSISTENT_STATE.value
    after_recovery = {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file() and path != root / ".draft/operation.lock"
    }
    assert after_recovery == before_recovery


def test_handoff_success_marker_prevents_resubmission_after_crash(
    draft_factory: DraftFactory,
) -> None:
    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=CREATED)

    from draft.operations import acquire_lock

    # 手工构造“成功标记已耐久、清理前崩溃”现场：T=trash_handoff_succeeded、持锁、包仍在。
    _force_phase(root, pending.operation_id, OperationPhase.TRASH_HANDOFF_SUCCEEDED)
    acquire_lock(root, pending.operation_id)

    calls: list[str] = []
    recover_interrupted_operations(root, now=PURGE, handoff=calls.append)

    assert calls == []  # succeeded 已耐久：恢复只清理，不再调用适配器。
    assert _phase(root, pending.operation_id) == "completed"
    assert not _package_exists(root, pending.operation_id)


def test_purge_committed_recovery_only_finishes_cleanup(
    draft_factory: DraftFactory,
) -> None:
    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=CREATED)

    from draft.operations import acquire_lock

    # 手工写入 purge_committed 模拟“最终清理提交点已耐久、清理前崩溃”。
    _force_phase(root, pending.operation_id, OperationPhase.TRASH_PURGE_COMMITTED)
    acquire_lock(root, pending.operation_id)
    assert _package_exists(root, pending.operation_id)

    calls: list[str] = []
    recover_interrupted_operations(root, now=PURGE, handoff=calls.append)

    assert calls == []
    assert _phase(root, pending.operation_id) == "completed"
    assert not _package_exists(root, pending.operation_id)


def _inject_unknown_package_entry(package: Path, entry_type: str) -> Path:
    if entry_type == "file":
        path = package / "intruder.txt"
        path.write_text("入侵\n", encoding="utf-8")
    elif entry_type == "empty_dir":
        path = package / "extra"
        path.mkdir()
    elif entry_type == "symlink":
        path = package / "evil-link"
        external = package.parent / "external.txt"
        external.write_text("x", encoding="utf-8")
        path.symlink_to(external)
    else:  # pragma: no cover
        raise AssertionError(entry_type)
    return path


@pytest.mark.parametrize("entry_type", ["file", "empty_dir", "symlink"])
def test_terminal_recovery_preserves_unknown_package_entry(
    draft_factory: DraftFactory,
    entry_type: str,
) -> None:
    """trash_handoff_succeeded 终态恢复的权威包清理不得删除未知条目（回归 H1）。

    清理原语必须拒绝而不是无条件递归删除：未知文件/空目录/符号链接保留，操作不
    报告 completed，锁与阶段保留。
    """
    from draft.operations import acquire_lock

    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=CREATED)
    _force_phase(root, pending.operation_id, OperationPhase.TRASH_HANDOFF_SUCCEEDED)
    acquire_lock(root, pending.operation_id)
    package = root / ".draft/trash/outgoing" / pending.operation_id
    unknown = _inject_unknown_package_entry(package, entry_type)

    calls: list[str] = []
    with pytest.raises(DraftError, match=CheckCode.TRASH_PACKAGE_CORRUPT.value):
        recover_interrupted_operations(root, now=PURGE, handoff=calls.append)

    assert unknown.is_symlink() or unknown.exists()
    assert calls == []
    assert (root / ".draft/operation.lock").exists()
    assert _phase(root, pending.operation_id) == "trash_handoff_succeeded"


def test_terminal_recovery_idempotent_when_payload_missing(
    draft_factory: DraftFactory,
) -> None:
    """已授权条目部分缺失（提交点后幂等清理）：终态恢复必须成功而非误报损坏。"""
    from draft.operations import acquire_lock

    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=CREATED)
    _force_phase(root, pending.operation_id, OperationPhase.TRASH_HANDOFF_SUCCEEDED)
    acquire_lock(root, pending.operation_id)
    payload = root / ".draft/trash/outgoing" / pending.operation_id / "payload/pages/obsolete.md"
    payload.unlink()

    calls: list[str] = []
    recover_interrupted_operations(root, now=PURGE, handoff=calls.append)

    assert calls == []
    assert _phase(root, pending.operation_id) == "completed"
    assert not _package_exists(root, pending.operation_id)


def test_terminal_recovery_rejects_empty_mutation_log(
    draft_factory: DraftFactory,
) -> None:
    """空 mutation 的 succeeded 日志：终态恢复必须先验证日志语义，不得写成 completed（回归 H6）。"""
    import json
    import shutil

    from draft.operations import acquire_lock

    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=CREATED)
    _force_phase(root, pending.operation_id, OperationPhase.TRASH_HANDOFF_SUCCEEDED)
    acquire_lock(root, pending.operation_id)
    # 清空 mutation 并把权威包整个移除：物理包缺失只是文件系统状态，不能跳过日志验证。
    data = json.loads(_journal_path(root, pending.operation_id).read_text(encoding="utf-8"))
    data["mutations"] = []
    _journal_path(root, pending.operation_id).write_text(json.dumps(data), encoding="utf-8")
    shutil.rmtree(root / ".draft/trash/outgoing" / pending.operation_id)

    calls: list[str] = []
    with pytest.raises(DraftError, match=CheckCode.TRASH_PACKAGE_CORRUPT.value):
        recover_interrupted_operations(root, now=PURGE, handoff=calls.append)

    assert calls == []
    assert (root / ".draft/operation.lock").exists()
    assert _phase(root, pending.operation_id) == "trash_handoff_succeeded"


def test_terminal_recovery_converges_after_mid_delete_extra(
    draft_factory: DraftFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """终态恢复删除期间出现晚到 extra：保留证据，移除后 recover 从证据收敛（回归 H2）。"""
    import draft.trash_package as trash_package_module
    from draft.operations import acquire_lock, read_journal

    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=CREATED)
    journal = read_journal(_journal_path(root, pending.operation_id))
    _force_phase(root, pending.operation_id, OperationPhase.TRASH_HANDOFF_SUCCEEDED)
    acquire_lock(root, pending.operation_id)
    package = root / ".draft/trash/outgoing" / pending.operation_id

    original_precheck = trash_package_module._precheck_package_tree  # pyright: ignore[reportPrivateUsage]

    def precheck_then_inject(
        root_path: Path, package_path: Path, authorized: list[tuple[Path, str]], code_path: Path
    ) -> None:
        original_precheck(root_path, package_path, authorized, code_path)
        (package / "late.txt").write_text("late\n", encoding="utf-8")

    monkeypatch.setattr(trash_package_module, "_precheck_package_tree", precheck_then_inject)
    calls: list[str] = []
    with pytest.raises(DraftError, match=CheckCode.TRASH_PACKAGE_CORRUPT.value):
        recover_interrupted_operations(root, now=PURGE, handoff=calls.append)

    assert calls == []
    assert _phase(root, pending.operation_id) == "trash_handoff_succeeded"
    assert (root / ".draft/operation.lock").exists()
    assert (journal.directory / "cleanup-evidence.json").is_file()
    assert (package / "late.txt").read_text(encoding="utf-8") == "late\n"

    monkeypatch.undo()
    (package / "late.txt").unlink()
    recover_interrupted_operations(root, now=PURGE, handoff=calls.append)
    assert _phase(root, pending.operation_id) == "completed"
    assert not _package_exists(root, pending.operation_id)
    assert not (journal.directory / "cleanup-evidence.json").exists()


def test_handoff_not_called_for_third_package_write(
    draft_factory: DraftFactory,
) -> None:
    """第三个包内 WRITE（物理文件缺失）：handoff 前置验证拒绝，spy 调用次数为 0（回归 H6）。"""
    import json

    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=CREATED)
    path = _journal_path(root, pending.operation_id)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["mutations"].append(
        {
            "path": f".draft/trash/outgoing/{pending.operation_id}/payload/extra.md",
            "kind": "write",
            "before_sha256": None,
            "after_sha256": "a" * 64,
            "original": None,
            "staged": f"staged/{len(data['mutations']):04d}.bin",
            "applied": False,
        }
    )
    path.write_text(json.dumps(data), encoding="utf-8")

    calls: list[str] = []
    report = advance_trash_lifecycle(root, now=EXPIRY, handoff=calls.append)
    assert report.error is not None
    assert report.error.code == CheckCode.TRASH_PACKAGE_CORRUPT.value
    assert calls == []


def test_recover_cli_never_exposes_internal_paths(
    draft_factory: DraftFactory, capsys: pytest.CaptureFixture[str]
) -> None:
    """recover 的公开 paths 不得包含 .draft/ 内部路径。"""
    import json

    from draft.cli import main

    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=CREATED)

    from draft.operations import acquire_lock

    _force_phase(root, pending.operation_id, OperationPhase.TRASH_HANDOFF_SUCCEEDED)
    acquire_lock(root, pending.operation_id)
    capsys.readouterr()

    code = main(["recover", "--root", str(root), "--json"])
    payload = cast("dict[str, object]", json.loads(capsys.readouterr().out))

    assert code == 0
    assert payload["result_type"] == "recover"
    assert payload["fixed_count"] == 1
    paths = cast("list[str]", payload["paths"])
    assert all(not p.startswith(".draft/") for p in paths)


def test_batch_failure_preserves_prior_results_and_never_touches_later_operation(
    draft_factory: DraftFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = draft_factory(
        {
            "index.md": TRASH_INDEX.replace(
                "- [旧页](pages/obsolete.md)",
                "- [甲](pages/a.md)\n- [乙](pages/b.md)\n- [丙](pages/c.md)",
            ),
            "conclusions.md": TRASH_CONCLUSIONS,
            "pages/a.md": "# 甲\n\n> 状态：`待讨论`\n>\n> 父主题：[根索引](../index.md)\n\n甲。\n",
            "pages/b.md": "# 乙\n\n> 状态：`待讨论`\n>\n> 父主题：[根索引](../index.md)\n\n乙。\n",
            "pages/c.md": "# 丙\n\n> 状态：`待讨论`\n>\n> 父主题：[根索引](../index.md)\n\n丙。\n",
        }
    )
    a = trash_page(root, Path("pages/a.md"), now=CREATED)
    b = trash_page(root, Path("pages/b.md"), now=CREATED)
    c = trash_page(root, Path("pages/c.md"), now=CREATED)
    operation_ids = sorted([a.operation_id, b.operation_id, c.operation_id])

    # 破坏排序中第二项（B）的权威包证据。
    middle = operation_ids[1]
    (root / ".draft/trash/outgoing" / middle / "package.json").write_text(
        "corrupt\n", encoding="utf-8"
    )
    # 在排序中第三项（C）的 journal.json 上放置读取哨兵。
    last = operation_ids[2]
    c_journal = _journal_path(root, last)
    original_read_text = Path.read_text

    def sentinel_read_text(self: Path, *args: object, **kwargs: object) -> str:
        if self == c_journal:
            raise AssertionError("advance must not read later operation C journal")
        return original_read_text(self, *args, **kwargs)  # type: ignore[call-arg]

    monkeypatch.setattr(Path, "read_text", sentinel_read_text)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    accepted: list[str] = []
    report = advance_trash_lifecycle(root, now=PURGE, handoff=_accept_into(bin_dir, accepted))
    monkeypatch.undo()

    # 第一项成功推进；第二项损坏停止；第三项不被触碰。
    assert report.error is not None
    assert report.error.operation_id == middle
    assert any(result.operation_id == operation_ids[0] for result in report.results)
    assert not any(result.operation_id == last for result in report.results)


# ---------------------------------------------------------------------------
# 评审回归：持锁保留态恢复、attempt 副本只含验证文件、批量损坏保留前项结果。
# ---------------------------------------------------------------------------


def test_locked_retained_recovery_does_not_advance_lifecycle(
    draft_factory: DraftFactory, tmp_path: Path
) -> None:
    """持锁 trash_retained 恢复只释放崩溃残留锁，不推进到期生命周期。"""
    from draft.operations import acquire_lock

    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=CREATED)
    acquire_lock(root, pending.operation_id)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    accepted: list[str] = []

    recover_interrupted_operations(root, now=EXPIRY, handoff=_accept_into(bin_dir, accepted))

    assert accepted == []
    assert not (root / ".draft/operation.lock").exists()
    assert _phase(root, pending.operation_id) == "trash_retained"
    assert _package_exists(root, pending.operation_id)


def test_locked_retained_before_expiry_recovery_releases_lock(
    draft_factory: DraftFactory,
) -> None:
    """持锁 trash_retained（恢复窗口内）恢复必须释放锁，不得把锁留给后续结构写。"""
    from draft.operations import acquire_lock

    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=CREATED)
    acquire_lock(root, pending.operation_id)
    calls: list[str] = []

    recover_interrupted_operations(root, now=EXPIRY - timedelta(days=1), handoff=calls.append)

    assert calls == []
    assert not (root / ".draft/operation.lock").exists()
    assert _phase(root, pending.operation_id) == "trash_retained"
    assert _package_exists(root, pending.operation_id)


def test_attempt_copy_only_contains_verified_files(
    draft_factory: DraftFactory,
) -> None:
    from draft.operations import read_journal
    from draft.trash_lifecycle import make_attempt_copy
    from draft.trash_package import load_verified_package

    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=CREATED)
    journal = read_journal(_journal_path(root, pending.operation_id))
    package = load_verified_package(root, journal)

    attempt = make_attempt_copy(package)

    files = {path.relative_to(attempt).as_posix() for path in attempt.rglob("*") if path.is_file()}
    assert files == {"package.json", "payload/pages/obsolete.md"}
    from draft.trash_lifecycle import remove_attempt_copy

    remove_attempt_copy(package, attempt)


def test_package_with_extra_symlink_entry_is_rejected(
    draft_factory: DraftFactory, tmp_path: Path
) -> None:
    from draft.errors import DraftError
    from draft.operations import read_journal
    from draft.trash_package import load_verified_package

    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=CREATED)
    package_dir = root / ".draft/trash/outgoing" / pending.operation_id
    external = tmp_path / "external"
    external.mkdir()
    (external / "secret.txt").write_text("secret", encoding="utf-8")
    (package_dir / "extra").symlink_to(external, target_is_directory=True)
    journal = read_journal(_journal_path(root, pending.operation_id))

    with pytest.raises(DraftError, match=CheckCode.TRASH_PACKAGE_CORRUPT.value):
        load_verified_package(root, journal)


def test_recovery_scan_rejects_symlinked_operations_dir(
    draft_factory: DraftFactory, tmp_path: Path
) -> None:
    """恢复扫描在任何遍历前逐组件校验：.draft/operations 为符号链接即拒绝。"""
    import shutil

    from draft.errors import DraftError

    root = build_trashable_draft(draft_factory)
    trash_page(root, Path("pages/obsolete.md"), now=CREATED)
    external = tmp_path / "external"
    external.mkdir()
    (external / "journal.json").write_text("{}\n", encoding="utf-8")
    shutil.rmtree(root / ".draft/operations")
    (root / ".draft/operations").symlink_to(external, target_is_directory=True)
    before = (external / "journal.json").read_bytes()

    with pytest.raises(DraftError, match=CheckCode.PATH_SYMLINK_ESCAPE.value):
        recover_interrupted_operations(root)

    # 外部目录内容不得被读取或改动。
    assert (external / "journal.json").read_bytes() == before


def test_recovery_lifecycle_rechecks_operation_directory_after_enumeration(
    draft_factory: DraftFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """生命周期恢复在枚举后遇到链接替换时，不读取 root 外 journal。"""
    import shutil

    import draft.operations as operations

    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=CREATED)
    entry = root / ".draft/operations" / pending.operation_id
    external = tmp_path / "external"
    external.mkdir()
    external_entry = external / pending.operation_id
    shutil.copytree(entry, external_entry)
    sentinel = external_entry / "journal.json"
    real_open = operations.os.open
    replaced = False

    def replace_after_open(path: Any, flags: int, *args: Any, **kwargs: Any) -> int:
        nonlocal replaced
        descriptor = real_open(path, flags, *args, **kwargs)
        if not replaced and path == pending.operation_id and kwargs.get("dir_fd") is not None:
            replaced = True
            shutil.rmtree(entry)
            entry.symlink_to(external_entry, target_is_directory=True)
        return descriptor

    monkeypatch.setattr(operations.os, "open", replace_after_open)
    before = sentinel.read_bytes()

    with pytest.raises(DraftError) as caught:
        recover_interrupted_operations(root)

    assert caught.value.code == CheckCode.PATH_SYMLINK_ESCAPE.value
    assert sentinel.read_bytes() == before


def test_sub_operation_dir_symlink_is_reported_not_skipped(
    draft_factory: DraftFactory, tmp_path: Path
) -> None:
    """operations/<id> 为符号链接时，推进、恢复、反向关联与检查器都必须报错，不得静默跳过。"""
    import shutil

    from draft.checker import check_draft
    from draft.errors import DraftError

    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=CREATED)
    operations = root / ".draft/operations"
    target = tmp_path / "external-op"
    target.mkdir()
    shutil.move(str(operations / pending.operation_id), str(target / pending.operation_id))
    (operations / pending.operation_id).symlink_to(
        target / pending.operation_id, target_is_directory=True
    )
    external_journal = (target / pending.operation_id / "journal.json").read_bytes()

    # 推进扫描（_iter_trash_journals）必须报错，不静默跳过。
    with pytest.raises(DraftError, match=CheckCode.PATH_SYMLINK_ESCAPE.value):
        advance_trash_lifecycle(root, now=EXPIRY, handoff=lambda p: None)
    # 恢复扫描（_handle_no_lock_dir）必须把链接条目报为批量错误，而非静默跳过。
    with pytest.raises(DraftError) as caught:
        recover_interrupted_operations(root)
    assert caught.value.code == CheckCode.PATH_SYMLINK_ESCAPE.value
    assert caught.value.paths == (operations / pending.operation_id,)
    # 检查器必须报告 path.symlink_escape 问题，而非静默跳过。
    report = check_draft(root)
    assert any(issue.code == CheckCode.PATH_SYMLINK_ESCAPE.value for issue in report.errors)
    # 外部内容绝不被读取或改动。
    assert (target / pending.operation_id / "journal.json").read_bytes() == external_journal


def test_terminal_cleanup_rejects_symlinked_outgoing(
    draft_factory: DraftFactory, tmp_path: Path
) -> None:
    """终态清理（succeeded/purge_committed）在删除权威包前先校验 trash/outgoing 固定组件。"""
    import shutil

    from draft.errors import DraftError
    from draft.operations import acquire_lock

    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=CREATED)
    # 构造 succeeded 持锁现场，再把 trash/outgoing 换成符号链接。
    _force_phase(root, pending.operation_id, OperationPhase.TRASH_HANDOFF_SUCCEEDED)
    acquire_lock(root, pending.operation_id)
    outgoing = root / ".draft/trash/outgoing"
    external = tmp_path / "external-bin"
    external.mkdir()
    (external / pending.operation_id).mkdir()
    (external / pending.operation_id / "package.json").write_text("external\n", encoding="utf-8")
    shutil.rmtree(outgoing)
    outgoing.symlink_to(external, target_is_directory=True)
    external_payload = (external / pending.operation_id / "package.json").read_bytes()

    with pytest.raises(DraftError, match=CheckCode.PATH_SYMLINK_ESCAPE.value):
        recover_interrupted_operations(root)

    # 外部目录绝不被清理：外部包内容保持完整。
    assert (external / pending.operation_id / "package.json").read_bytes() == external_payload


def test_batch_corrupt_journal_stops_before_any_handoff(
    draft_factory: DraftFactory, tmp_path: Path
) -> None:
    """全图关系不可读时必须失败关闭，不得先对排序靠前的 T 执行 handoff。"""
    root = draft_factory(
        {
            "index.md": TRASH_INDEX.replace(
                "- [旧页](pages/obsolete.md)",
                "- [甲](pages/a.md)\n- [乙](pages/b.md)",
            ),
            "conclusions.md": TRASH_CONCLUSIONS,
            "pages/a.md": "# 甲\n\n> 状态：`待讨论`\n>\n> 父主题：[根索引](../index.md)\n\n甲。\n",
            "pages/b.md": "# 乙\n\n> 状态：`待讨论`\n>\n> 父主题：[根索引](../index.md)\n\n乙。\n",
        }
    )
    a = trash_page(root, Path("pages/a.md"), now=CREATED)
    b = trash_page(root, Path("pages/b.md"), now=CREATED)
    ordered = sorted([a.operation_id, b.operation_id])
    first, second = ordered[0], ordered[1]
    # 破坏排序后者的日志 JSON（不可解析）。
    _journal_path(root, second).write_text("not json\n", encoding="utf-8")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    accepted: list[str] = []

    report = advance_trash_lifecycle(root, now=EXPIRY, handoff=_accept_into(bin_dir, accepted))

    assert report.error is not None
    assert report.error.operation_id == first
    assert report.results == ()
    assert accepted == []


def test_orphan_restore_scan_stops_on_unreadable_sibling_journal(
    draft_factory: DraftFactory,
) -> None:
    """反向关联扫描遇到不可读日志必须停止并保留 R，不得吞错后把 R 误判孤儿写 rolled_back。"""
    import json

    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=CREATED)
    operations = root / ".draft/operations"

    # 孤儿 R 候选：无锁、kind=restore、allocating、无 mutation、无 T 反向关联。
    # 选用字典序最小的 id，保证无锁扫描先处理 R（在 R 的反向关联扫描中撞到损坏日志）。
    r_id = "0" * 32
    r_dir = operations / r_id
    r_dir.mkdir()
    r_journal: dict[str, object] = {
        "journal_version": JOURNAL_VERSION,
        "operation_id": r_id,
        "kind": "restore",
        "phase": "allocating",
        "root_state": "registered",
        "observations": [],
        "mutations": [],
        "remove_empty_directories": [],
        "metadata": {},
    }
    (r_dir / "journal.json").write_text(
        json.dumps(r_journal, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    # 损坏的兄弟日志（可能正是反向关联证据，但已不可读）。
    c_id = "f" * 32
    c_dir = operations / c_id
    c_dir.mkdir()
    (c_dir / "journal.json").write_text("not json\n", encoding="utf-8")
    r_bytes_before = (r_dir / "journal.json").read_bytes()

    with pytest.raises(DraftError) as caught:
        recover_interrupted_operations(root)

    # 停止并报错；R 保持 allocating，绝不写 rolled_back；T 保持 trash_retained。
    assert caught.value.code == CheckCode.OPERATION_JOURNAL_CORRUPT.value
    assert (r_dir / "journal.json").read_bytes() == r_bytes_before
    assert _phase(root, pending.operation_id) == "trash_retained"


# ---------------------------------------------------------------------------
# Task 4：统一静默前置推进与可恢复项清单
# ---------------------------------------------------------------------------


def test_prepare_managed_command_advances_but_hides_results(
    draft_factory: DraftFactory, tmp_path: Path
) -> None:
    """普通命令的前置推进推进到期项，但成功时返回值不暴露推进细节。"""
    from draft.trash_lifecycle import prepare_managed_command

    root = build_trashable_draft(draft_factory)
    trash_page(root, Path("pages/obsolete.md"), now=CREATED)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    accepted: list[str] = []

    result = prepare_managed_command(root, now=EXPIRY, handoff=_accept_into(bin_dir, accepted))

    assert result is None
    assert len(accepted) == 1


def test_prepare_managed_command_corruption_raises_lifecycle_advance_error(
    draft_factory: DraftFactory,
) -> None:
    """损坏日志以可诊断错误阻止命令，不返回部分推进结果。"""
    import json

    from draft.trash_lifecycle import LifecycleAdvanceError, prepare_managed_command

    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=CREATED)
    broken_path = _journal_path(root, pending.operation_id)
    data = json.loads(broken_path.read_text(encoding="utf-8"))
    data["phase"] = "unknown_phase"
    broken_path.write_text(json.dumps(data), encoding="utf-8")

    try:
        prepare_managed_command(root, now=EXPIRY)
    except LifecycleAdvanceError as error:
        assert error.code == CheckCode.OPERATION_JOURNAL_CORRUPT.value
        assert error.report.results == ()
    else:
        raise AssertionError("expected LifecycleAdvanceError")


def test_list_recoverable_filters_by_expiry_and_sorts(
    draft_factory: DraftFactory,
) -> None:
    """list_recoverable 只返回仍未到期项目，按到期时间再按 operation_id 排序。"""
    from draft.trash_lifecycle import list_recoverable

    root = build_trashable_draft(draft_factory)
    first = trash_page(root, Path("pages/obsolete.md"), now=CREATED)
    (root / "pages/obsolete.md").write_text(OBSOLETE, encoding="utf-8")
    idx = root / "index.md"
    idx.write_text(
        idx.read_text(encoding="utf-8").replace(
            "- [结论汇总](conclusions.md)\n",
            "- [旧页](pages/obsolete.md)\n- [结论汇总](conclusions.md)\n",
        ),
        encoding="utf-8",
    )
    second = trash_page(root, Path("pages/obsolete.md"), now=CREATED)

    items = list_recoverable(root, as_of=EXPIRY - timedelta(days=1))

    assert [item.operation_id for item in items] == sorted(
        [first.operation_id, second.operation_id]
    )
    assert all(item.restore_expires_at == EXPIRY for item in items)
    assert all(item.page == Path("pages/obsolete.md") for item in items)


def test_list_recoverable_excludes_at_exact_expiry(
    draft_factory: DraftFactory,
) -> None:
    """as_of == restore_expires_at 时项目已不可恢复，不进入结果。"""
    from draft.trash_lifecycle import list_recoverable

    root = build_trashable_draft(draft_factory)
    trash_page(root, Path("pages/obsolete.md"), now=CREATED)

    items = list_recoverable(root, as_of=EXPIRY)

    assert items == ()


def test_list_recoverable_corruption_fails_whole(
    draft_factory: DraftFactory,
) -> None:
    """任一候选日志损坏时整体失败，不返回此前读到的部分项目。"""
    import json

    from draft.trash_lifecycle import list_recoverable

    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=CREATED)
    broken_path = _journal_path(root, pending.operation_id)
    data = json.loads(broken_path.read_text(encoding="utf-8"))
    data["metadata"]["created_at"] = "not-a-date"
    broken_path.write_text(json.dumps(data), encoding="utf-8")

    import pytest

    with pytest.raises(DraftError):
        list_recoverable(root, as_of=EXPIRY)


def test_no_lock_trash_at_index_phase_is_inconsistent(
    draft_factory: DraftFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """无锁 trash 停在链接索引 phase：锁已丢失属内部异常，recover 保留现场报 inconsistent。

    索引 phase 的 trash 必须持锁（锁在终态 trash_retained 才释放）；无锁出现即
    operation.lock 被外部移除的损坏现场，不得静默跳过或按生命周期推进。
    """

    class ProcessExit(BaseException):
        pass

    import draft.operations as operations_module
    from draft.operations import Journal

    root = build_trashable_draft(draft_factory)
    real_write = operations_module.write_journal
    fired = False

    def write_then_crash(
        journal: Journal, *, preflight: RecoveryPreflight | None = None
    ) -> None:
        nonlocal fired
        real_write(journal, preflight=preflight)
        if (
            not fired
            and journal.kind is OperationKind.TRASH
            and journal.phase is OperationPhase.LINK_INDEX_UPDATING
        ):
            fired = True
            raise ProcessExit

    monkeypatch.setattr(operations_module, "write_journal", write_then_crash)
    with pytest.raises(ProcessExit):
        trash_page(root, Path("pages/obsolete.md"), now=CREATED)
    monkeypatch.undo()

    from draft.operations import read_journal, read_lock

    trash_id = read_lock(root)
    assert trash_id is not None
    assert read_journal(_journal_path(root, trash_id)).phase is OperationPhase.LINK_INDEX_UPDATING
    (root / ".draft/operation.lock").unlink()  # 模拟锁丢失。

    with pytest.raises(DraftError) as caught:
        recover_interrupted_operations(root, now=CREATED)

    assert caught.value.code == CheckCode.OPERATION_INCONSISTENT_STATE.value
    journal = read_journal(_journal_path(root, trash_id))
    assert journal.phase is OperationPhase.LINK_INDEX_UPDATING
