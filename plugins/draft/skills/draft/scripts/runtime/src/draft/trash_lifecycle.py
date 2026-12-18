"""到期推进、节流移交与最终清理：trash_retained -> trash_handoff_pending -> 成功/清理。

批量推进按 operation_id 排序；前项成功而当前项损坏时，公开信封保留前项结果与停止位置，
后续项不读取、不触碰。结构写前置推进出现同类失败时，请求的结构写不得开始。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from draft.diagnostic_codes import CheckCode
from draft.errors import DraftError
from draft.handoff_claim import HANDOFF_CLAIM, HandoffClaim, read_handoff_claim
from draft.models import (
    LifecycleWarning,
    OperationKind,
    OperationPhase,
    OperationResult,
    TrashResult,
)
from draft.operations import (
    DISPOSITION_KEY,
    HANDOFF_ATTEMPTED_AT_KEY,
    HANDOFF_ERROR_MESSAGE_KEY,
    HANDOFF_ERROR_TYPE_KEY,
    HANDOFF_RETRY_INTERVAL,
    Journal,
    RecoveryPreflight,
    TrashDeadlines,
    _try_cleanup_matching_empty_allocation_residue,  # pyright: ignore[reportPrivateUsage]
    _validate_locked_recovery_material,  # pyright: ignore[reportPrivateUsage]
    acquire_lock,
    build_recovery_preflight,
    durable_write,
    format_utc,
    fsync_directory,
    has_handoff_failure,
    normalize_utc,
    operation_journal_path,
    read_journal,
    read_lock,
    read_locked_recovery_snapshot,
    read_restore_trash_relation,
    read_restore_trash_relations,
    recover,
    recover_digest_pending,
    recover_empty_allocation_residues,
    recover_locked_operation,
    recover_quarantine,
    recover_unlocked_operations,
    reject_symlink_components,
    release_lock,
    resolve_journal_pending,
    sha256_bytes,
    validate_operation_id,
    verify_operation_page_format,
    with_metadata,
    with_phase,
    write_journal,
)
from draft.paths import resolve_draft_root
from draft.trash import (
    OPERATIONS_RELATIVE,
    resolve_restore_execution,
)
from draft.trash_package import (
    OUTGOING_RELATIVE,
    VerifiedTrashPackage,
    clean_authoritative_package,
    cleanup_authorization,
    load_verified_package,
)

Handoff = Callable[[str], None]

__all__: list[str] = []

SYSTEM_TRASH_DISPOSITION = "system_trash"
EXPIRED_PURGE_DISPOSITION = "expired_purge"

type LifecycleResult = OperationResult | TrashResult


def _default_handoff(path: str) -> None:
    from send2trash import send2trash

    send2trash(path)


@dataclass(frozen=True)
class RecoverableItem:
    """一个仍处于恢复窗口内的回收项，供 `query recoverable` 返回。"""

    operation_id: str
    page: Path
    restore_expires_at: datetime


@dataclass(frozen=True)
class LifecycleFailure:
    operation_id: str
    code: str
    paths: tuple[Path, ...] = ()
    details: tuple[str, ...] = ()


@dataclass(frozen=True)
class LifecycleAdvanceReport:
    results: tuple[LifecycleResult, ...] = ()
    error: LifecycleFailure | None = None


class LifecycleAdvanceError(DraftError):
    """结构写前置推进失败时携带已完成结果的适配异常；保留 report.error.code 供退出码分类。"""

    report: LifecycleAdvanceReport

    def __init__(self, report: LifecycleAdvanceReport) -> None:
        failure = report.error
        if failure is None:
            raise ValueError("LifecycleAdvanceError requires report.error")
        super().__init__(failure.code, *failure.paths, details=failure.details)
        self.report = report


def _root_from_package(package: VerifiedTrashPackage) -> Path:
    # package.directory = root / OUTGOING_RELATIVE / operation_id
    return package.directory.parents[len(OUTGOING_RELATIVE.parts)]


def _attempt_authorized(package: VerifiedTrashPackage, attempt: Path) -> list[tuple[Path, str]]:
    """attempt 精确树形协议的授权叶节点（绝对路径 + 锚定摘要）。"""
    return [
        (attempt / "package.json", sha256_bytes(package.manifest_bytes)),
        (attempt / package.payload_relative, package.page_sha256),
    ]


def _attempt_authorized_from_journal(journal: Journal, attempt: Path) -> list[tuple[Path, str]]:
    """从同一受约束包授权对象派生 attempt 的精确叶节点（package.json + payload/页面）。

    终态恢复（succeeded/purge_committed）不重新加载权威包（可能已被消费），直接以
    ``parse_package_authorization`` 的授权集合锚定 attempt 内容与摘要；空 mutation、
    第三个包内 WRITE 等非法日志在同一解析边界被拒绝，绝不在 attempt 清理中接受
    任意扫描结果（回归 H6）。
    """
    from draft.trash_package import parse_package_authorization

    auth = parse_package_authorization(journal, attempt)
    return [
        (attempt / "package.json", auth.package_json_digest),
        (attempt / auth.payload_relative, auth.payload_digest),
    ]


def _clean_attempt_tree(
    attempt: Path,
    authorized: list[tuple[Path, str]],
    code_path: Path,
    *,
    preflight: RecoveryPreflight | None = None,
) -> None:
    """attempt 精确树形协议清理：只删授权叶节点与空父目录，未知内容/符号链接拒绝。

    attempt 是可重建副本，但"可重建"只授权覆盖本操作记录的精确快照文件，不授权
    递归删除后来出现的任意条目。预检整个 attempt 树，任何未知成员、符号链接、
    错误类型或摘要不符都以 operation.inconsistent_state 停止并保留（回归 M1）。
    授权叶节点部分缺失（提交点后已移走）幂等容忍。
    """
    import os

    owner_id = preflight.owner_id if preflight is not None else None
    next_preflight = preflight

    def take_preflight() -> RecoveryPreflight | None:
        nonlocal next_preflight
        from draft.operations import build_recovery_preflight

        if next_preflight is not None:
            next_preflight.require_effect("material_cleanup")
            capability = next_preflight
        elif owner_id is not None:
            capability = build_recovery_preflight(
                attempt.parents[3], owner_id, effect="material_cleanup"
            ).consume()
        else:
            capability = None
        next_preflight = None
        return capability

    from draft.observations import EntryKind
    from draft.operations import anchored_leaf, classify_node_or_error

    # lstat 分类：悬空符号链接是 link 不是 missing，不得折叠成幂等缺失（回归 M2）。
    attempt_node = classify_node_or_error(
        attempt,
        code=CheckCode.OPERATION_INCONSISTENT_STATE.value,
        code_path=code_path,
    )
    if attempt_node is EntryKind.MISSING:
        return
    if attempt_node is not EntryKind.DIRECTORY:
        raise DraftError(CheckCode.OPERATION_INCONSISTENT_STATE.value, code_path)
    allowed_dirs = {attempt}
    for leaf, _ in authorized:
        cursor = leaf.parent
        while cursor not in allowed_dirs:
            allowed_dirs.add(cursor)
            cursor = cursor.parent
    allowed_leaves = {leaf for leaf, _ in authorized}
    digest_by_path = dict(authorized)
    # 先收敛崩溃遗留的 attempt 叶 pending/quarantine（回归 H2/H3）：发布/消费后才做
    # 未知成员检查，否则 .pending/.quarantine 会被当作未知内容拒绝且无法重建投递副本。
    for leaf, digest in authorized:
        relative = leaf.relative_to(attempt)
        pending_preflight = take_preflight()
        recover_digest_pending(
            attempt,
            relative,
            digest,
            code=CheckCode.OPERATION_INCONSISTENT_STATE.value,
            code_path=code_path,
            preflight=pending_preflight,
        )
        quarantine_preflight = take_preflight()
        recover_quarantine(
            attempt,
            relative,
            digest,
            code=CheckCode.OPERATION_INCONSISTENT_STATE.value,
            code_path=code_path,
            preflight=quarantine_preflight,
        )
    for dirpath, dirnames, filenames in os.walk(attempt, followlinks=False):
        directory = Path(dirpath)
        if directory.is_symlink() or directory not in allowed_dirs:
            raise DraftError(CheckCode.OPERATION_INCONSISTENT_STATE.value, directory)
        for name in dirnames:
            child = directory / name
            if child.is_symlink() or child not in allowed_dirs:
                raise DraftError(CheckCode.OPERATION_INCONSISTENT_STATE.value, child)
        for name in filenames:
            leaf = directory / name
            if leaf.is_symlink() or leaf not in allowed_leaves or not leaf.is_file():
                raise DraftError(CheckCode.OPERATION_INCONSISTENT_STATE.value, leaf)
            if sha256_bytes(leaf.read_bytes()) != digest_by_path[leaf]:
                raise DraftError(CheckCode.OPERATION_INCONSISTENT_STATE.value, leaf)
    # 删除阶段锚定到 attempt 根句柄：复核与删除同一句柄，不按绝对路径重新解析（回归 H1）。
    for leaf, digest in sorted(authorized):
        relative = leaf.relative_to(attempt)
        with anchored_leaf(
            attempt,
            relative,
            code=CheckCode.OPERATION_INCONSISTENT_STATE.value,
            code_path=code_path,
        ) as anchor:
            node = anchor.classify()
            if node is EntryKind.MISSING:
                continue  # 提交点后已移走：幂等容忍。
            if node is not EntryKind.FILE:
                raise DraftError(CheckCode.OPERATION_INCONSISTENT_STATE.value, code_path)
            if sha256_bytes(anchor.read()) != digest:
                raise DraftError(CheckCode.OPERATION_INCONSISTENT_STATE.value, code_path)
            # 隔离→验证→删除：验证与删除同一锚定句柄（回归 H3）。
            take_preflight()
            anchor.quarantine_delete(digest)
    for directory in sorted(
        allowed_dirs - {attempt}, key=lambda path: len(path.parts), reverse=True
    ):
        relative = directory.relative_to(attempt)
        with anchored_leaf(
            attempt,
            relative,
            code=CheckCode.OPERATION_INCONSISTENT_STATE.value,
            code_path=code_path,
        ) as anchor:
            node = anchor.classify()
            if node is EntryKind.MISSING:
                continue
            if node is not EntryKind.DIRECTORY:
                raise DraftError(CheckCode.OPERATION_INCONSISTENT_STATE.value, code_path)
            take_preflight()
            anchor.rmdir()
    # 最后清理 attempt 根：已分类为 DIRECTORY，预检通过后应已空。
    take_preflight()
    try:
        attempt.rmdir()
    except OSError as exc:
        raise DraftError(CheckCode.OPERATION_INCONSISTENT_STATE.value, code_path) from exc


def make_attempt_copy(
    package: VerifiedTrashPackage,
    *,
    preflight: RecoveryPreflight | None = None,
) -> Path:
    """从已验证快照制作操作内一次性副本。

    只使用 load_verified_package 验证时刻的不可变字节（manifest_bytes、page_bytes）
    与已验证的 payload_relative：绝不再读取 live 权威包文件，也不重新用 page_path
    猜测 payload 路径；逐文件耐久写入并同步目录，再交给外部适配器。重建前先按
    精确树形协议预检并清理旧 attempt：未知内容使重试停止保留，不递归删除（回归 M1）。
    """
    from draft.observations import EntryKind
    from draft.operations import classify_node_or_error

    root = _root_from_package(package)
    owner_id = preflight.owner_id if preflight is not None else None
    next_preflight = preflight

    def take_preflight() -> RecoveryPreflight | None:
        nonlocal next_preflight
        from draft.operations import build_recovery_preflight

        if next_preflight is not None:
            next_preflight.require_effect("material_cleanup")
            capability = next_preflight
        elif owner_id is not None:
            capability = build_recovery_preflight(
                root, owner_id, effect="material_cleanup"
            ).consume()
        else:
            capability = None
        next_preflight = None
        return capability

    reject_symlink_components(root, OUTGOING_RELATIVE)
    attempt_relative = OPERATIONS_RELATIVE / package.operation_id / "attempt"
    reject_symlink_components(root, attempt_relative.parent)
    attempt = root / attempt_relative
    # lstat 分类：悬空符号链接是 link 不是 missing，不能绕过清理后由 mkdir 泄漏
    # 原始 FileExistsError（回归 M2）。
    attempt_node = classify_node_or_error(
        attempt,
        code=CheckCode.OPERATION_INCONSISTENT_STATE.value,
        code_path=attempt,
    )
    if attempt_node is EntryKind.DIRECTORY:
        _clean_attempt_tree(
            attempt,
            _attempt_authorized(package, attempt),
            attempt,
            preflight=take_preflight(),
        )
    elif attempt_node is not EntryKind.MISSING:
        raise DraftError(CheckCode.OPERATION_INCONSISTENT_STATE.value, attempt)
    # The attempt tree cleanup, when present, consumed its capability.  Creating the directory
    # and each durable leaf are separate named actions and receive fresh authorization.
    take_preflight()
    attempt.mkdir(parents=True, exist_ok=False)
    # 目录链从 attempt 逐层 no-follow 创建/同步（回归 M2）：嵌套 payload 的父目录
    # 逐层 mkdirat + fsync，绝不按绝对路径重新解析祖先。
    take_preflight()
    durable_write(attempt, Path("package.json"), package.manifest_bytes)
    take_preflight()
    durable_write(attempt, package.payload_relative, package.page_bytes)
    fsync_directory(attempt)
    return attempt


def remove_attempt_copy(
    package: VerifiedTrashPackage,
    path: Path,
    *,
    preflight: RecoveryPreflight | None = None,
) -> None:
    """幂等清理一次性副本：按精确树形协议清理，不递归删除未知内容。"""
    _clean_attempt_tree(path, _attempt_authorized(package, path), path, preflight=preflight)


def with_disposition(journal: Journal, disposition: str, phase: OperationPhase) -> Journal:
    """保留全部证据元数据并追加终态处置。"""
    return with_metadata(with_phase(journal, phase), {DISPOSITION_KEY: disposition})


def with_handoff_failure(
    journal: Journal,
    error: OSError,
    *,
    attempted_at: datetime,
    next_attempt_at: datetime,
    phase: OperationPhase,
) -> Journal:
    """记录结构化投递失败元数据与下一次尝试时间，转入指定阶段。"""
    return with_metadata(
        with_phase(journal, phase),
        {
            HANDOFF_ERROR_TYPE_KEY: type(error).__name__,
            HANDOFF_ERROR_MESSAGE_KEY: str(error),
            HANDOFF_ATTEMPTED_AT_KEY: format_utc(attempted_at),
            "next_handoff_attempt_at": format_utc(next_attempt_at),
        },
    )


def require_no_restore_claim_for_expiry(root: Path, journal: Journal) -> None:
    """到期推进转 pending 前：T 不得已有恢复认领。

    合法旧认领为 recovery_required；缺失或错配为 inconsistent。
    """
    existing = journal.metadata.get("restore_operation_id")
    if existing is None:
        return
    r1_id = validate_operation_id(existing)
    r1_path = operation_journal_path(root, r1_id)
    if not r1_path.is_file():
        raise DraftError(CheckCode.OPERATION_INCONSISTENT_STATE.value, journal.directory)
    r1 = read_journal(r1_path)
    if r1.kind is not OperationKind.RESTORE or (
        r1.metadata.get("restores_trash_operation") != journal.operation_id
    ):
        raise DraftError(CheckCode.OPERATION_INCONSISTENT_STATE.value, journal.directory)
    raise DraftError(CheckCode.OPERATION_RECOVERY_REQUIRED.value, journal.directory)


def reread_matching_trash_journal(root: Path, operation_id: str) -> Journal:
    """读取 matching lock 下的当前 T journal；pending 必须由调用方单独授权发布。"""
    journal = read_journal(operation_journal_path(root, operation_id))
    if journal.operation_id != operation_id or journal.kind is not OperationKind.TRASH:
        raise DraftError(CheckCode.OPERATION_INCONSISTENT_STATE.value, journal.directory)
    return journal


def _attempt_handoff_locked(
    root: Path,
    journal: Journal,
    verified_package: VerifiedTrashPackage,
    *,
    now: datetime,
    handoff: Handoff,
) -> TrashResult:
    """持锁投递：成功沿 succeeded->completed；明确 OSError 在清理期限前后分别节流或最终清理。"""
    operation_id = journal.operation_id
    deadlines = TrashDeadlines.parse(journal.metadata)
    attempt_preflight = build_recovery_preflight(
        root,
        operation_id,
        effect="material_cleanup",
        validate_retained_package=True,
    ).consume()
    # Re-read the package after the capability is obtained.  The argument is a convenience
    # value from the caller, never the authorization source for the external handoff.
    verified_package = load_verified_package(root, journal)
    attempt = make_attempt_copy(verified_package, preflight=attempt_preflight)
    # 调用外部 handoff 前用已验证快照复核权威包：验证后发生的摘要/成员变化必须阻止
    # 适配器读取未验证内容，保留权威包与可诊断状态（回归 H4）。
    from draft.observations import FilesystemObservationProbe, verify_observations

    changed = verify_observations(FilesystemObservationProbe(root), verified_package.observations)
    if changed:
        raise DraftError(CheckCode.TRASH_PACKAGE_CORRUPT.value, verified_package.directory)
    # The callback is an external side effect.  Re-read the complete closure immediately before
    # handing the attempt to it; package/attempt changes after the first preflight must stop the
    # operation instead of being consumed by the adapter.
    handoff_preflight = build_recovery_preflight(
        root,
        operation_id,
        effect="handoff",
        validate_retained_package=True,
    ).consume()
    handoff_preflight.require_effect("handoff")
    try:
        handoff(str(attempt))
    except OSError as error:
        current = read_journal(operation_journal_path(root, operation_id))
        if current != journal:
            raise DraftError(
                CheckCode.OPERATION_INCONSISTENT_STATE.value, current.directory
            ) from error
        if now >= deadlines.purge_eligible_at:
            failed = with_handoff_failure(
                current,
                error,
                attempted_at=now,
                next_attempt_at=now + HANDOFF_RETRY_INTERVAL,
                phase=OperationPhase.TRASH_PURGE_COMMITTED,
            )
            write_preflight = build_recovery_preflight(
                root, operation_id, effect="journal_write"
            ).consume()
            write_journal(failed, preflight=write_preflight)
            current = read_journal(operation_journal_path(root, operation_id))
            # M1：清理授权从锁内重读的已提交 journal 派生（purge_committed 已耐久写入）。
            cleanup_preflight = build_recovery_preflight(
                root, operation_id, effect="material_cleanup"
            ).consume()
            clean_authoritative_package(
                root,
                cleanup_authorization(
                    root, journal.operation_id, lock_operation_id=journal.operation_id
                ),
                preflight=cleanup_preflight,
            )
            current = read_journal(operation_journal_path(root, operation_id))
            attempt_cleanup_preflight = build_recovery_preflight(
                root, operation_id, effect="material_cleanup"
            ).consume()
            _clean_attempt_tree(
                attempt,
                _attempt_authorized_from_journal(current, attempt),
                attempt,
                preflight=attempt_cleanup_preflight,
            )
            current = read_journal(operation_journal_path(root, operation_id))
            terminal_preflight = build_recovery_preflight(
                root, operation_id, effect="journal_write"
            ).consume()
            write_journal(
                with_disposition(current, EXPIRED_PURGE_DISPOSITION, OperationPhase.COMPLETED),
                preflight=terminal_preflight,
            )
            release_preflight = build_recovery_preflight(
                root, operation_id, effect="release"
            ).consume()
            release_lock(root, operation_id, preflight=release_preflight)
            return TrashResult(
                operation_id=operation_id,
                phase=OperationPhase.COMPLETED,
                package=verified_package.directory,
            )
        next_attempt_at = now + HANDOFF_RETRY_INTERVAL
        failed = with_handoff_failure(
            current,
            error,
            attempted_at=now,
            next_attempt_at=next_attempt_at,
            phase=OperationPhase.TRASH_HANDOFF_PENDING,
        )
        write_preflight = build_recovery_preflight(
            root, operation_id, effect="journal_write"
        ).consume()
        write_journal(failed, preflight=write_preflight)
        current = read_journal(operation_journal_path(root, operation_id))
        attempt_cleanup_preflight = build_recovery_preflight(
            root, operation_id, effect="material_cleanup"
        ).consume()
        _clean_attempt_tree(
            attempt,
            _attempt_authorized_from_journal(current, attempt),
            attempt,
            preflight=attempt_cleanup_preflight,
        )
        release_preflight = build_recovery_preflight(root, operation_id, effect="release").consume()
        release_lock(root, operation_id, preflight=release_preflight)
        return TrashResult(
            operation_id=operation_id,
            phase=OperationPhase.TRASH_HANDOFF_PENDING,
            package=verified_package.directory,
            warnings=(
                LifecycleWarning(
                    code="trash.handoff_failed",
                    operation_id=operation_id,
                    details=(type(error).__name__, str(error)),
                ),
            ),
        )
    # 成功：先耐久 succeeded，再清权威包与副本，最后 completed+disposition。
    current = read_journal(operation_journal_path(root, operation_id))
    if current != journal:
        raise DraftError(CheckCode.OPERATION_INCONSISTENT_STATE.value, current.directory)
    succeeded = with_phase(current, OperationPhase.TRASH_HANDOFF_SUCCEEDED)
    write_preflight = build_recovery_preflight(root, operation_id, effect="journal_write").consume()
    write_journal(succeeded, preflight=write_preflight)
    current = read_journal(operation_journal_path(root, operation_id))
    # M1：清理授权从锁内重读的已提交 journal 派生（handoff_succeeded 已耐久写入）。
    cleanup_preflight = build_recovery_preflight(
        root, operation_id, effect="material_cleanup"
    ).consume()
    clean_authoritative_package(
        root,
        cleanup_authorization(root, current.operation_id, lock_operation_id=current.operation_id),
        preflight=cleanup_preflight,
    )
    current = read_journal(operation_journal_path(root, operation_id))
    attempt_cleanup_preflight = build_recovery_preflight(
        root, operation_id, effect="material_cleanup"
    ).consume()
    _clean_attempt_tree(
        attempt,
        _attempt_authorized_from_journal(current, attempt),
        attempt,
        preflight=attempt_cleanup_preflight,
    )
    current = read_journal(operation_journal_path(root, operation_id))
    terminal_preflight = build_recovery_preflight(
        root, operation_id, effect="journal_write"
    ).consume()
    write_journal(
        with_disposition(current, SYSTEM_TRASH_DISPOSITION, OperationPhase.COMPLETED),
        preflight=terminal_preflight,
    )
    release_preflight = build_recovery_preflight(root, operation_id, effect="release").consume()
    release_lock(root, operation_id, preflight=release_preflight)
    return TrashResult(
        operation_id=operation_id,
        phase=OperationPhase.COMPLETED,
        package=verified_package.directory,
    )


def _advance_one(
    root: Path,
    journal: Journal,
    *,
    now: datetime,
    handoff: Handoff,
) -> TrashResult | None:
    """无锁扫描入口：未到期直接返回；到期则取得锁后委托持锁推进。"""
    if read_handoff_claim(journal.metadata) is not None:
        # A delegated attempt may already have reached the system. Legacy maintenance
        # cannot acquire a second right to dispatch it, even after the worker exits.
        return None
    scan_deadlines = TrashDeadlines.parse(journal.metadata)
    if journal.phase is OperationPhase.TRASH_HANDOFF_PENDING and not has_handoff_failure(
        journal.metadata
    ):
        raise DraftError(CheckCode.OPERATION_INCONSISTENT_STATE.value, journal.directory)
    if journal.phase is OperationPhase.TRASH_RETAINED and now < scan_deadlines.restore_expires_at:
        return None

    relation = read_restore_trash_relation(
        root,
        journal.operation_id,
    )
    if relation.owner_id is not None and relation.owner_id != journal.operation_id:
        raise DraftError(CheckCode.OPERATION_RECOVERY_REQUIRED.value, journal.directory)

    acquire_lock(root, journal.operation_id)
    return _advance_one_locked(root, journal.operation_id, now=now, handoff=handoff)


def _advance_one_locked(
    root: Path,
    operation_id: str,
    *,
    now: datetime,
    handoff: Handoff,
) -> TrashResult | None:
    """持锁推进单项：调用方必须已经持有 operation_id 的写锁。"""
    relation = read_restore_trash_relation(
        root,
        operation_id,
    )
    if relation.owner_id is not None and relation.owner_id != operation_id:
        raise DraftError(
            CheckCode.OPERATION_RECOVERY_REQUIRED.value,
            relation.trash.directory if relation.trash else root,
        )
    current_snapshot, pending_snapshot = read_locked_recovery_snapshot(root, operation_id)
    _validate_locked_recovery_material(
        root,
        operation_id,
        current_snapshot,
        pending_snapshot,
    )
    # Publishing a pending journal is itself a durable side effect.  Obtain the capability
    # immediately before the helper that may publish it; the post-publish snapshot below is
    # intentionally a new authorization round.
    pending_preflight = build_recovery_preflight(
        root, operation_id, effect="pending_publish"
    ).consume()
    resolve_journal_pending(
        operation_journal_path(root, operation_id),
        preflight=pending_preflight,
    )
    current = reread_matching_trash_journal(root, operation_id)
    refreshed_current, refreshed_pending = read_locked_recovery_snapshot(root, operation_id)
    _validate_locked_recovery_material(root, operation_id, refreshed_current, refreshed_pending)
    if read_handoff_claim(current.metadata) is not None:
        release_preflight = build_recovery_preflight(
            root, current.operation_id, effect="release"
        ).consume()
        release_lock(root, current.operation_id, preflight=release_preflight)
        return None
    if current.phase is OperationPhase.TRASH_HANDOFF_PENDING and not has_handoff_failure(
        current.metadata
    ):
        raise DraftError(CheckCode.OPERATION_INCONSISTENT_STATE.value, current.directory)
    deadlines = TrashDeadlines.parse(current.metadata)
    if current.phase is OperationPhase.TRASH_RETAINED:
        if now < deadlines.restore_expires_at:
            release_preflight = build_recovery_preflight(
                root, operation_id, effect="release"
            ).consume()
            release_lock(root, current.operation_id, preflight=release_preflight)
            return None
        require_no_restore_claim_for_expiry(root, current)
        # The outgoing package is part of the retained T action's material closure.  Prove
        # its journal authorization and complete tree before publishing the first lifecycle
        # phase; the package is deliberately reloaded after that transition rather than
        # carrying a pre-transition snapshot into handoff.
        phase_preflight = build_recovery_preflight(
            root,
            operation_id,
            effect="journal_write",
            validate_retained_package=True,
        ).consume()
        current = with_phase(current, OperationPhase.TRASH_HANDOFF_PENDING)
        write_journal(current, preflight=phase_preflight)
        refreshed_current, refreshed_pending = read_locked_recovery_snapshot(root, operation_id)
        _validate_locked_recovery_material(root, operation_id, refreshed_current, refreshed_pending)
        current = reread_matching_trash_journal(root, operation_id)
    elif current.phase is not OperationPhase.TRASH_HANDOFF_PENDING:
        release_preflight = build_recovery_preflight(root, operation_id, effect="release").consume()
        release_lock(root, current.operation_id, preflight=release_preflight)
        return None

    if now < deadlines.next_handoff_attempt_at and now < deadlines.purge_eligible_at:
        release_preflight = build_recovery_preflight(root, operation_id, effect="release").consume()
        release_lock(root, current.operation_id, preflight=release_preflight)
        return None
    verified_package = load_verified_package(root, current)
    return _attempt_handoff_locked(
        root,
        current,
        verified_package,
        now=now,
        handoff=handoff,
    )


def prepare_delegated_handoff(
    root: Path, operation_id: str, claim: HandoffClaim, *, now: datetime | None = None
) -> Path:
    """核验现有回收包、保存唯一认领并准备一次性副本；不调用适配器。"""
    from dataclasses import replace

    if read_lock(root) is not None:
        raise DraftError("trash.handoff_claim_busy")
    path = operation_journal_path(root, operation_id)
    before = read_journal(path)
    if before.kind is not OperationKind.TRASH or before.phase is not OperationPhase.TRASH_RETAINED:
        raise DraftError("trash.handoff_already_claimed")
    acquire_lock(root, operation_id)
    claimed = False
    try:
        journal = read_journal(path)
        if (
            journal.phase is not OperationPhase.TRASH_RETAINED
            or read_handoff_claim(journal.metadata) is not None
        ):
            raise DraftError("trash.handoff_already_claimed")
        deadline = TrashDeadlines.parse(journal.metadata).restore_expires_at
        if normalize_utc(now) < deadline:
            raise DraftError("trash.handoff_not_due")
        require_no_restore_claim_for_expiry(root, journal)
        package = load_verified_package(root, journal)
        if (
            sha256_bytes(package.manifest_bytes) != claim.package_sha256
            or sha256_bytes(package.page_bytes) != claim.payload_sha256
        ):
            raise DraftError("trash.handoff_claim_changed")
        preflight = build_recovery_preflight(
            root, operation_id, effect="journal_write", validate_retained_package=True
        ).consume()
        pending = replace(
            with_phase(journal, OperationPhase.TRASH_HANDOFF_PENDING),
            metadata={**journal.metadata, HANDOFF_CLAIM: claim.encode()},
        )
        # 从这个写入动作起，不冒称没有留下认领；失败现场交给原有恢复入口收束。
        claimed = True
        write_journal(pending, preflight=preflight)
        durable = reread_matching_trash_journal(root, operation_id)
        package = load_verified_package(root, durable)
        material = build_recovery_preflight(
            root, operation_id, effect="material_cleanup", validate_retained_package=True
        ).consume()
        attempt = make_attempt_copy(package, preflight=material)
        release = build_recovery_preflight(root, operation_id, effect="release").consume()
        release_lock(root, operation_id, preflight=release)
        return attempt
    except DraftError:
        if not claimed:
            release = build_recovery_preflight(root, operation_id, effect="release").consume()
            release_lock(root, operation_id, preflight=release)
        raise


def finalize_delegated_handoff(root: Path, operation_id: str, claim: HandoffClaim) -> None:
    """只收尾已有同一尝试成功证据的交接；调用方须先验证适配器接收回执。"""
    path = operation_journal_path(root, operation_id)
    current = read_journal(path)
    if read_handoff_claim(current.metadata) != claim:
        raise DraftError("trash.handoff_claim_changed")
    if current.phase is OperationPhase.COMPLETED:
        return
    if read_lock(root) is not None:
        raise DraftError("trash.handoff_claim_busy")
    acquire_lock(root, operation_id)
    current = reread_matching_trash_journal(root, operation_id)
    if read_handoff_claim(current.metadata) != claim:
        raise DraftError("trash.handoff_claim_changed")
    if current.phase is OperationPhase.COMPLETED:
        preflight = build_recovery_preflight(root, operation_id, effect="release").consume()
        release_lock(root, operation_id, preflight=preflight)
        return
    if current.phase is OperationPhase.TRASH_HANDOFF_PENDING:
        preflight = build_recovery_preflight(root, operation_id, effect="journal_write").consume()
        write_journal(
            with_phase(current, OperationPhase.TRASH_HANDOFF_SUCCEEDED), preflight=preflight
        )
    _recover_locked_trash(
        root,
        reread_matching_trash_journal(root, operation_id),
        now=normalize_utc(None),
        handoff=_never_dispatch_claimed,
    )


def _never_dispatch_claimed(_path: str) -> None:
    raise DraftError("trash.handoff_already_claimed")


def _to_failure(operation_id: str, error: DraftError) -> LifecycleFailure:
    return LifecycleFailure(
        operation_id=operation_id,
        code=error.code,
        paths=tuple(error.paths),
        details=error.details,
    )


def _iter_trash_journals(root: Path) -> list[Path]:
    """按 operation_id 排序返回候选 trash 日志路径；调用方惰性读取以支持首错即停。"""
    reject_symlink_components(root, OPERATIONS_RELATIVE)
    operations = root / OPERATIONS_RELATIVE
    if not operations.is_dir():
        return []
    paths: list[Path] = []
    for entry in sorted(operations.iterdir()):
        if entry.is_symlink():
            raise DraftError(CheckCode.PATH_SYMLINK_ESCAPE.value, entry)
        if not entry.is_dir() or not (entry / "journal.json").is_file():
            continue
        paths.append(operation_journal_path(root, entry.name))
    return paths


def advance_trash_lifecycle(
    root: Path,
    *,
    now: datetime | None = None,
    handoff: Handoff | None = None,
) -> LifecycleAdvanceReport:
    """推进全部到期删除包：按 operation_id 排序，首个损坏项停止并保留前项结果。"""
    resolved = resolve_draft_root(root)
    normalized_now = normalize_utc(now)
    active_handoff = handoff if handoff is not None else _default_handoff
    results: list[LifecycleResult] = []
    # Enumerate candidate names before the graph read so a graph-wide failure still has a
    # stable report attribution.  This is a path-only discovery; no journal is consumed.
    try:
        trash_paths = _iter_trash_journals(resolved)
    except DraftError as error:
        operation_id = error.paths[0].parent.name if error.paths else ""
        try:
            validate_operation_id(operation_id, code=CheckCode.OPERATION_INCONSISTENT_STATE.value)
        except DraftError:
            operation_id = ""
        if not operation_id:
            raise
        return LifecycleAdvanceReport(results=(), error=_to_failure(operation_id, error))
    operation_id = trash_paths[0].parent.name if trash_paths else ""
    try:
        # Handoff is externally visible. Reject an invalid complete graph before advancing the
        # first sorted Trash candidate so a later relation cannot leave prior handoff side effects.
        read_restore_trash_relations(resolved)
        # Lifecycle advancement owns only its trash work; nevertheless it shares the
        # lock-bound empty allocation residue closure with the recovery entry points.
        locked = read_lock(resolved)
        if locked is not None and _try_cleanup_matching_empty_allocation_residue(resolved, locked):
            locked = None
        recover_empty_allocation_residues(resolved)
    except DraftError as error:
        return LifecycleAdvanceReport(results=(), error=_to_failure(operation_id, error))
    for journal_path in trash_paths:
        operation_id = journal_path.parent.name
        try:
            journal = read_journal(journal_path)
            if journal.kind is not OperationKind.TRASH:
                continue
            if journal.phase not in (
                OperationPhase.TRASH_RETAINED,
                OperationPhase.TRASH_HANDOFF_PENDING,
            ):
                continue
            result = _advance_one(resolved, journal, now=normalized_now, handoff=active_handoff)
        except DraftError as error:
            return LifecycleAdvanceReport(
                results=tuple(results), error=_to_failure(operation_id, error)
            )
        if result is not None:
            results.append(result)
    return LifecycleAdvanceReport(results=tuple(results), error=None)


def _recover_locked_trash(
    root: Path, journal: Journal, *, now: datetime, handoff: Handoff
) -> TrashResult | None:
    """按 journal phase 收敛持锁 trash 现场。"""
    current_snapshot, pending_snapshot = read_locked_recovery_snapshot(root, journal.operation_id)
    relation = read_restore_trash_relation(root, journal.operation_id)
    if relation.owner_id is not None and relation.owner_id != journal.operation_id:
        raise DraftError(
            CheckCode.OPERATION_RECOVERY_REQUIRED.value,
            relation.trash.directory if relation.trash else journal.directory,
        )
    _validate_locked_recovery_material(
        root,
        journal.operation_id,
        current_snapshot,
        pending_snapshot,
    )
    if current_snapshot is None or pending_snapshot is not None:
        # The relation was validated against the effective pending snapshot first.  Only then
        # publish it and continue from a current journal, including bootstrap pending-only scenes.
        pending_preflight = build_recovery_preflight(
            root, journal.operation_id, effect="pending_publish"
        ).consume()
        resolve_journal_pending(
            operation_journal_path(root, journal.operation_id),
            preflight=pending_preflight,
        )
        journal = reread_matching_trash_journal(root, journal.operation_id)
    else:
        journal = current_snapshot
    refreshed_current, refreshed_pending = read_locked_recovery_snapshot(root, journal.operation_id)
    _validate_locked_recovery_material(
        root, journal.operation_id, refreshed_current, refreshed_pending
    )
    pending_preflight = build_recovery_preflight(
        root, journal.operation_id, effect="pending_publish"
    ).consume()
    resolve_journal_pending(
        operation_journal_path(root, journal.operation_id),
        preflight=pending_preflight,
    )
    journal = reread_matching_trash_journal(root, journal.operation_id)
    operation_id = journal.operation_id
    if (
        journal.phase is OperationPhase.TRASH_HANDOFF_PENDING
        and read_handoff_claim(journal.metadata) is not None
    ):
        release_preflight = build_recovery_preflight(root, operation_id, effect="release").consume()
        release_lock(root, operation_id, preflight=release_preflight)
        return None
    if journal.phase is OperationPhase.TRASH_HANDOFF_PENDING and not has_handoff_failure(
        journal.metadata
    ):
        raise DraftError(CheckCode.OPERATION_INCONSISTENT_STATE.value, journal.directory)
    if journal.phase in (
        OperationPhase.TRASH_HANDOFF_SUCCEEDED,
        OperationPhase.TRASH_PURGE_COMMITTED,
    ):
        # 提交点已耐久：只完成清理，绝不再调用适配器。清理走统一权威包原语，
        # 从 T 日志派生授权条目逐个复核删除，未知内容使清理拒绝并保留现场。
        cleanup_preflight = build_recovery_preflight(
            root,
            journal.operation_id,
            effect="material_cleanup",
        ).consume()
        clean_authoritative_package(
            root,
            cleanup_authorization(
                root, journal.operation_id, lock_operation_id=journal.operation_id
            ),
            preflight=cleanup_preflight,
        )
        journal = read_journal(operation_journal_path(root, operation_id))
        attempt = root / OPERATIONS_RELATIVE / operation_id / "attempt"
        attempt_preflight = build_recovery_preflight(
            root, operation_id, effect="material_cleanup"
        ).consume()
        _clean_attempt_tree(
            attempt,
            _attempt_authorized_from_journal(journal, attempt),
            attempt,
            preflight=attempt_preflight,
        )
        journal = read_journal(operation_journal_path(root, operation_id))
        terminal = with_disposition(
            journal,
            EXPIRED_PURGE_DISPOSITION
            if journal.phase is OperationPhase.TRASH_PURGE_COMMITTED
            else SYSTEM_TRASH_DISPOSITION,
            OperationPhase.COMPLETED,
        )
        terminal_preflight = build_recovery_preflight(
            root, operation_id, effect="journal_write"
        ).consume()
        write_journal(terminal, preflight=terminal_preflight)
        release_preflight = build_recovery_preflight(root, operation_id, effect="release").consume()
        release_lock(root, operation_id, preflight=release_preflight)
        package_dir = root / OUTGOING_RELATIVE / operation_id
        return TrashResult(
            operation_id=operation_id, phase=OperationPhase.COMPLETED, package=package_dir
        )
    if journal.phase is OperationPhase.TRASH_RETAINED:
        # retained 只代表崩溃残留锁；恢复不得读取 handoff 副本、写 phase 或删除权威包。
        release_preflight = build_recovery_preflight(root, operation_id, effect="release").consume()
        release_lock(root, operation_id, preflight=release_preflight)
        return None
    if journal.phase is OperationPhase.TRASH_HANDOFF_PENDING:
        # pending 已耐久记录移交意图，恢复可以继续同一次生命周期尝试。
        return _advance_one_locked(root, operation_id, now=now, handoff=handoff)
    # read_journal 已按 OperationKind.TRASH 的权威 phase 表验证输入；其余 mutation、
    # 链接索引和终态 phase 都委托原 operation recovery，不在这里复制 phase 清单。
    # Generic operation phases still use the common locked resolver, but must not re-enter the
    # top-level recovery dispatcher while this Trash owner holds the lock.
    result = recover_locked_operation(root, operation_id)
    return TrashResult(
        operation_id=result.operation_id,
        phase=result.phase,
        package=root / OUTGOING_RELATIVE / operation_id,
        changed_paths=result.changed_paths,
    )


def _recover_locked_restore(root: Path, restore_journal: Journal) -> LifecycleResult:
    """按 R/T 提交状态恢复锁内 restore（第十轮 H2，第十一轮 H1/M1 闭合）。

    先调用唯一权威纯决策 ``restore_recovery_decision``。RESUME_FORWARD/ROLLBACK 时保留
    R 锁、复用通用 mutation 恢复（``recover_locked_operation`` retain_terminal_lock=True），
    终态 R 耐久后重读 R/T 并重新决策；只有提交前分支（T 仍为 trash_retained，需要复核
    restore 后置状态）加载并验证完整包，提交后分支凭 cleanup evidence 继续清理，绝不
    重新要求已经获准删除的完整包。中段恢复后仍不可收敛或决策不一致时保留 R/T、锁、
    包与恢复材料报 inconsistent，不猜测、不静默成功。
    """
    from draft.trash import (
        RestoreRecoveryAction,
        load_restore_recovery_facts,
        restore_recovery_decision_from_facts,
    )

    # 恢复专用关联读取：接受 R→T 正确而 T claim 缺失的 ABANDON 耐久中间状态，不把
    # 程序自己写出的 TRASH_UNCLAIMED 拒绝为 plan_invalid（第十二轮 H1）。
    facts = load_restore_recovery_facts(root, restore_journal.operation_id)
    for participant_id in facts.participant_ids:
        current_snapshot, pending_snapshot = read_locked_recovery_snapshot(root, participant_id)
        _validate_locked_recovery_material(
            root,
            participant_id,
            current_snapshot,
            pending_snapshot,
        )
    action = restore_recovery_decision_from_facts(root, facts)
    if action in (
        RestoreRecoveryAction.RESUME_FORWARD,
        RestoreRecoveryAction.RESUME_ROLLBACK,
    ):
        recover_locked_operation(
            root,
            facts.restore.operation_id,
            retain_terminal_lock=True,
        )
        facts = load_restore_recovery_facts(root, facts.restore.operation_id)
        for participant_id in facts.participant_ids:
            current_snapshot, pending_snapshot = read_locked_recovery_snapshot(root, participant_id)
            _validate_locked_recovery_material(
                root,
                participant_id,
                current_snapshot,
                pending_snapshot,
            )
        action = restore_recovery_decision_from_facts(root, facts)
    if action in (
        RestoreRecoveryAction.RESUME_FORWARD,
        RestoreRecoveryAction.RESUME_ROLLBACK,
        RestoreRecoveryAction.INCONSISTENT,
    ):
        # 中段恢复后只允许收敛到 verify/committed/abandon；仍不可收敛或决策不一致
        # 时保留现场报 inconsistent，不把失败解释为放弃或成功。
        raise DraftError(CheckCode.OPERATION_INCONSISTENT_STATE.value, facts.restore.directory)
    if action is RestoreRecoveryAction.VERIFY_AND_COMMIT_CLEANUP:
        package: VerifiedTrashPackage | None = load_verified_package(root, facts.trash)
    else:
        package = None
    return resolve_restore_execution(
        root,
        trash_id=facts.trash.operation_id,
        restore_id=facts.restore.operation_id,
        action=action,
        package=package,
        execution_error=None,
    )


def prepare_managed_command(
    root: Path,
    *,
    now: datetime | None = None,
    handoff: Handoff | None = None,
) -> None:
    """受管根命令的业务逻辑前置推进：成功时丢弃推进细节，损坏时以稳定错误阻止命令。

    candidate 与 registered 共享回收期限和权威删除包协议（规格 §8.1）。调用方必须
    先确认受管根 marker 有效；本边界不重新判定根状态。
    """
    report = advance_trash_lifecycle(root, now=now, handoff=handoff)
    if report.error is not None:
        raise LifecycleAdvanceError(report)


def list_recoverable(
    root: Path,
    *,
    as_of: datetime | None = None,
) -> tuple[RecoverableItem, ...]:
    """只读返回仍可恢复的回收项，严格按 ``as_of < restore_expires_at`` 过滤。

    任一候选日志或权威删除包损坏时整体失败，不返回部分项目。
    """
    resolved = resolve_draft_root(root)
    normalized = normalize_utc(as_of)
    items: list[RecoverableItem] = []
    for journal_path in _iter_trash_journals(resolved):
        journal = read_journal(journal_path)
        if journal.kind is not OperationKind.TRASH:
            continue
        if journal.phase is not OperationPhase.TRASH_RETAINED:
            continue
        deadlines = TrashDeadlines.parse(journal.metadata)
        if normalized >= deadlines.restore_expires_at:
            continue
        package = load_verified_package(resolved, journal)
        items.append(
            RecoverableItem(
                operation_id=journal.operation_id,
                page=package.page_path,
                restore_expires_at=deadlines.restore_expires_at,
            )
        )
    return tuple(sorted(items, key=lambda item: (item.restore_expires_at, item.operation_id)))


def recover_interrupted_operations(
    root: Path,
    *,
    now: datetime | None = None,
    handoff: Handoff | None = None,
) -> tuple[LifecycleResult, ...]:
    """只修复崩溃或中断留下的未完成写操作；不枚举仍保留或等待移交的回收项。

    锁内恢复与无锁操作目录分类属于这里；批量到期推进由
    ``prepare_managed_command`` 在命令前置统一完成。
    """
    resolved = resolve_draft_root(root)
    normalized_now = normalize_utc(now)
    active_handoff = handoff if handoff is not None else _default_handoff
    results: list[LifecycleResult] = []

    locked = read_lock(resolved)
    if locked is not None and _try_cleanup_matching_empty_allocation_residue(resolved, locked):
        locked = None
    if locked is not None:
        current_snapshot, pending_snapshot = read_locked_recovery_snapshot(resolved, locked)
        journal = current_snapshot if current_snapshot is not None else pending_snapshot
        if journal is None:
            raise DraftError(
                CheckCode.OPERATION_JOURNAL_CORRUPT.value,
                operation_journal_path(resolved, locked),
            )
        # Snapshot parsing only establishes the locked operation's raw existence; graph
        # classification still precedes every relation/material decision below.
        verify_operation_page_format(resolved, journal.metadata)
        read_restore_trash_relation(resolved, locked)
        if journal.kind is OperationKind.RESTORE:
            results.append(_recover_locked_restore(resolved, journal))
        elif journal.kind is OperationKind.TRASH:
            result = _recover_locked_trash(
                resolved, journal, now=normalized_now, handoff=active_handoff
            )
            if result is not None:
                results.append(result)
        else:
            results.append(recover(resolved))

    results.extend(
        recover_unlocked_operations(
            resolved,
            skip_operation_id=locked,
            now=normalized_now,
            handoff=active_handoff,
        )
    )

    return tuple(results)
