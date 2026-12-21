"""只读查证旧内置交接；不认领回收项、不增加外部执行路径。"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import cast

from draft.errors import DraftError
from draft.models import OperationKind, OperationPhase
from draft.observations import FilesystemObservationProbe, verify_observations
from draft.operations import (
    DISPOSITION_KEY,
    HANDOFF_ATTEMPTED_AT_KEY,
    HANDOFF_ERROR_MESSAGE_KEY,
    HANDOFF_ERROR_TYPE_KEY,
    Journal,
    TrashDeadlines,
    has_handoff_failure,
    operation_journal_path,
    read_lock,
    read_optional_journal,
    reject_symlink_components,
    validate_journal_transition,
    validate_operation_id,
)
from draft.trash_lifecycle import EXPIRED_PURGE_DISPOSITION, SYSTEM_TRASH_DISPOSITION
from draft.trash_package import load_verified_package, parse_package_authorization
from draft.wiki_identity import read_registered_wiki_identity


class HandoffStatus(StrEnum):
    NOT_STARTED = "not_started"
    UNCONFIRMED = "unconfirmed"
    CONFIRMED = "confirmed"


class HandoffBasis(StrEnum):
    RETAINED = "retained"
    INTENT_RECORDED = "intent_recorded"
    ADAPTER_ERROR_RECORDED = "adapter_error_recorded"
    COMPLETION_PENDING = "completion_pending"
    CORE_COMPLETED = "core_completed"
    EXPIRED_CLEANUP = "expired_cleanup"
    PENDING_CHANGE = "pending_change"


class ReceiptCode(StrEnum):
    INVALID = "plugin.handoff_receipt_invalid"
    MISSING = "plugin.handoff_receipt_missing"
    UNAVAILABLE = "plugin.handoff_receipt_unavailable"
    CHANGED = "plugin.handoff_evidence_changed"
    LOOKUP_INVALID = "plugin.handoff_lookup_invalid"
    LOOKUP_MISMATCH = "plugin.handoff_lookup_mismatch"


@dataclass(frozen=True)
class HandoffLookup:
    wiki_id: str
    trash_id: str
    package_sha256: str
    payload_sha256: str


@dataclass(frozen=True)
class HandoffReceipt:
    lookup: HandoffLookup
    status: HandoffStatus
    basis: HandoffBasis
    scope: str = "builtin_item"


def parse_handoff_lookup(value: str) -> HandoffLookup:
    def unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
        result: dict[str, object] = {}
        for key, item in pairs:
            if key in result:
                raise ValueError("duplicate field")
            result[key] = item
        return result

    try:
        decoded: object = json.loads(value, object_pairs_hook=unique)
    except (ValueError, RecursionError) as error:
        raise DraftError(ReceiptCode.LOOKUP_INVALID) from error
    if not isinstance(decoded, dict) or set(cast(dict[str, object], decoded)) != {
        "wiki_id",
        "trash_id",
        "package_sha256",
        "payload_sha256",
    }:
        raise DraftError(ReceiptCode.LOOKUP_INVALID)
    data = cast(dict[str, object], decoded)
    for key, item in data.items():
        size = 32 if key == "trash_id" else 64
        if not isinstance(item, str) or re.fullmatch(f"[0-9a-f]{{{size}}}", item) is None:
            raise DraftError(ReceiptCode.LOOKUP_INVALID)
    return HandoffLookup(**cast(dict[str, str], data))


def _snapshot(wiki: Path, trash_id: str) -> tuple[Journal | None, Journal | None, str | None]:
    path = operation_journal_path(wiki, trash_id)
    pending = path.with_name("journal.json.pending")
    for item in (path, pending):
        reject_symlink_components(wiki, item.relative_to(wiki))
    return read_optional_journal(path), read_optional_journal(pending), read_lock(wiki)


def _classify(journal: Journal, lock: str | None) -> tuple[HandoffStatus, HandoffBasis]:
    if journal.phase not in (
        OperationPhase.TRASH_RETAINED,
        OperationPhase.TRASH_HANDOFF_PENDING,
        OperationPhase.TRASH_HANDOFF_SUCCEEDED,
        OperationPhase.TRASH_PURGE_COMMITTED,
        OperationPhase.COMPLETED,
    ):
        # 合法的创建中、回滚或已恢复记录不是损坏，也不是已交接的证明。
        raise DraftError(ReceiptCode.UNAVAILABLE)
    error_recorded = any(
        key in journal.metadata
        for key in (HANDOFF_ERROR_TYPE_KEY, HANDOFF_ERROR_MESSAGE_KEY, HANDOFF_ATTEMPTED_AT_KEY)
    )
    if error_recorded and not has_handoff_failure(journal.metadata):
        raise DraftError(ReceiptCode.INVALID)
    disposition = journal.metadata.get(DISPOSITION_KEY)
    if journal.phase is not OperationPhase.COMPLETED and disposition is not None:
        raise DraftError(ReceiptCode.INVALID)
    if journal.phase is OperationPhase.TRASH_RETAINED:
        if disposition is not None or error_recorded:
            raise DraftError(ReceiptCode.INVALID)
        return HandoffStatus.NOT_STARTED, HandoffBasis.RETAINED
    if journal.phase is OperationPhase.TRASH_HANDOFF_PENDING:
        return HandoffStatus.UNCONFIRMED, (
            HandoffBasis.ADAPTER_ERROR_RECORDED if error_recorded else HandoffBasis.INTENT_RECORDED
        )
    if journal.phase is OperationPhase.TRASH_HANDOFF_SUCCEEDED:
        return HandoffStatus.UNCONFIRMED, HandoffBasis.COMPLETION_PENDING
    if journal.phase is OperationPhase.TRASH_PURGE_COMMITTED or (
        journal.phase is OperationPhase.COMPLETED and disposition == EXPIRED_PURGE_DISPOSITION
    ):
        if not error_recorded:
            raise DraftError(ReceiptCode.INVALID)
        return HandoffStatus.UNCONFIRMED, HandoffBasis.EXPIRED_CLEANUP
    if journal.phase is OperationPhase.COMPLETED and disposition == SYSTEM_TRASH_DISPOSITION:
        if lock == journal.operation_id:
            return HandoffStatus.UNCONFIRMED, HandoffBasis.COMPLETION_PENDING
        return HandoffStatus.CONFIRMED, HandoffBasis.CORE_COMPLETED
    raise DraftError(ReceiptCode.INVALID)


def inspect_builtin_handoff(
    wiki: Path, trash_id: str, expected: HandoffLookup | None = None
) -> HandoffReceipt:
    """按已知条目查证当前证据；旧协议没有逐次 attempt 回执，不推测尝试次数。"""
    validate_operation_id(trash_id, code=ReceiptCode.LOOKUP_INVALID)
    identity = read_registered_wiki_identity(wiki)
    before = _snapshot(wiki, trash_id)
    journal, pending, lock = before
    if journal is None:
        raise DraftError(ReceiptCode.MISSING if pending is None else ReceiptCode.UNAVAILABLE)
    if journal.kind is not OperationKind.TRASH or journal.operation_id != trash_id:
        raise DraftError(ReceiptCode.INVALID)
    status, basis = _classify(journal, lock)
    TrashDeadlines.parse(journal.metadata)
    authorization = parse_package_authorization(journal, journal.directory)
    if pending is not None:
        TrashDeadlines.parse(pending.metadata)
        validate_journal_transition(journal, pending, path=operation_journal_path(wiki, trash_id))
    lookup = HandoffLookup(
        identity, trash_id, authorization.package_json_digest, authorization.payload_digest
    )
    if expected is not None and expected != lookup:
        raise DraftError(ReceiptCode.LOOKUP_MISMATCH)
    if pending is not None:
        # 合法后继不能掩盖 current 的语义错误；两份证据分别检查，均不发布。
        _classify(pending, lock)
        status, basis = HandoffStatus.UNCONFIRMED, HandoffBasis.PENDING_CHANGE
    if status is HandoffStatus.NOT_STARTED:
        package = load_verified_package(wiki, journal)
        if verify_observations(FilesystemObservationProbe(wiki), package.observations):
            raise DraftError(ReceiptCode.CHANGED)
    if before != _snapshot(wiki, trash_id) or identity != read_registered_wiki_identity(wiki):
        raise DraftError(ReceiptCode.CHANGED)
    return HandoffReceipt(lookup, status, basis)
