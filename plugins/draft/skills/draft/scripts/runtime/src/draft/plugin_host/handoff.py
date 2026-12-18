"""单条受授权回收记录的外部交接与查证。"""

from __future__ import annotations

import os
import subprocess
import sys
import time
import uuid
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from draft.errors import DraftError
from draft.handoff_claim import HANDOFF_CLAIM, HandoffClaim, read_handoff_claim
from draft.models import OperationKind, OperationPhase
from draft.operations import (
    TrashDeadlines,
    normalize_utc,
    operation_journal_path,
    read_journal,
    read_lock,
    read_optional_journal,
    read_unnoticed_journals,
    reject_symlink_components,
    sha256_bytes,
    validate_operation_id,
)
from draft.plugin_host import registry
from draft.plugin_host.call_record_files import create_record, read_record, record_path
from draft.plugin_host.contracts import Capability, HandoffEffectOutcome
from draft.plugin_host.handoff_receipts import HandoffStatus
from draft.plugin_host.paths import permits_read, validate_relative
from draft.trash_lifecycle import finalize_delegated_handoff, prepare_delegated_handoff
from draft.trash_package import (
    VerifiedTrashPackage,
    load_verified_package,
    parse_package_authorization,
)

if TYPE_CHECKING:
    from draft.plugin_host.host import HostSession


@dataclass(frozen=True)
class DelegatedReceipt:
    trash_id: str
    attempt: str
    invocation: str
    status: str


def handoff_record(wiki: Path, trash_id: str, claim: HandoffClaim) -> dict[str, object]:
    return {
        "version": 1,
        "wiki": registry.wiki_identity(wiki),
        "trash_id": trash_id,
        "claim": claim.encode(),
    }


def _read_claim(wiki: Path, trash_id: str) -> tuple[HandoffClaim, OperationPhase]:
    validate_operation_id(trash_id, code="plugin.handoff_lookup_invalid")
    path = operation_journal_path(wiki, trash_id)
    reject_symlink_components(wiki, path.relative_to(wiki))
    journal = read_optional_journal(path)
    if journal is None:
        raise DraftError("plugin.handoff_receipt_missing")
    claim = read_handoff_claim(journal.metadata)
    if journal.kind is not OperationKind.TRASH or claim is None:
        raise DraftError("plugin.handoff_receipt_missing")
    return claim, journal.phase


def inspect_handoff(wiki: Path, trash_id: str, attempt: str | None = None) -> DelegatedReceipt:
    claim, phase = _read_claim(wiki, trash_id)
    if attempt is not None and claim.attempt != attempt:
        raise DraftError("plugin.handoff_lookup_mismatch")
    attempt = claim.attempt
    path = record_path(
        registry.state_directory(), registry.wiki_identity(wiki), "handoff-accepted", attempt
    )
    accepted = read_record(path, max_bytes=8192)
    if accepted is not None and accepted != handoff_record(wiki, trash_id, claim):
        raise DraftError("plugin.handoff_evidence_changed")
    status = (
        HandoffStatus.CONFIRMED.value
        if phase is OperationPhase.COMPLETED
        and accepted is not None
        and read_lock(wiki) != trash_id
        else "accepted"
        if accepted is not None
        else HandoffStatus.UNCONFIRMED.value
    )
    return DelegatedReceipt(trash_id, attempt, claim.invocation, status)


def recover_handoff(wiki: Path, trash_id: str, attempt: str | None = None) -> DelegatedReceipt:
    receipt = inspect_handoff(wiki, trash_id, attempt)
    if receipt.status == "accepted":
        claim, _ = _read_claim(wiki, trash_id)
        finalize_delegated_handoff(wiki, trash_id, claim)
        return inspect_handoff(wiki, trash_id, attempt)
    return receipt


def _verified_item(host: HostSession, trash_id: str) -> VerifiedTrashPackage:
    plugin = host.authorize(Capability.HANDOFF)
    validate_operation_id(trash_id, code="plugin.handoff_lookup_invalid")
    journal = read_journal(operation_journal_path(host.wiki, trash_id))
    if (
        journal.kind is not OperationKind.TRASH
        or journal.phase is not OperationPhase.TRASH_RETAINED
    ):
        raise DraftError("trash.handoff_already_claimed")
    authorization = parse_package_authorization(
        journal, operation_journal_path(host.wiki, trash_id).parent
    )
    page = validate_relative(authorization.payload_relative.relative_to("payload").as_posix())
    if not (permits_read(plugin.reads, page) and permits_read(plugin.handoffs, page)):
        raise DraftError("plugin.permission_denied")
    package = load_verified_package(host.wiki, journal)
    if package.page_path != page:
        raise DraftError("plugin.handoff_evidence_changed")
    return package


def allowed_item(host: HostSession, trash_id: str) -> Path:
    return _verified_item(host, trash_id).page_path


def list_handoff_candidates(host: HostSession, limit: int) -> list[dict[str, str]]:
    """只列恢复期限已过、仍待认领且在两种授权范围中的条目。"""
    plugin = host.authorize(Capability.HANDOFF)
    if not 1 <= limit <= 128:
        raise DraftError("plugin.arguments_invalid")
    now = normalize_utc(None)
    if read_lock(host.wiki) is not None:
        raise DraftError("plugin.busy")
    choices: list[tuple[str, str, str]] = []
    for journal in read_unnoticed_journals(host.wiki, frozenset()):
        host.check_budget()
        if (
            journal.kind is not OperationKind.TRASH
            or journal.phase is not OperationPhase.TRASH_RETAINED
        ):
            continue
        authorization = parse_package_authorization(journal, journal.directory)
        page = validate_relative(authorization.payload_relative.relative_to("payload").as_posix())
        if not (permits_read(plugin.reads, page) and permits_read(plugin.handoffs, page)):
            continue
        deadlines = TrashDeadlines.parse(journal.metadata)
        if deadlines.restore_expires_at <= now and deadlines.next_handoff_attempt_at <= now:
            choices.append(
                (
                    deadlines.next_handoff_attempt_at.isoformat(),
                    journal.operation_id,
                    page.as_posix(),
                )
            )
    if read_lock(host.wiki) is not None:
        raise DraftError("plugin.busy")
    return [{"trash_id": item, "path": path} for _, item, path in sorted(choices)[:limit]]


def _register_handoff_intent(wiki: Path, trash_id: str, claim: HandoffClaim) -> None:
    directory = registry.state_directory()
    path = record_path(directory, registry.wiki_identity(wiki), "handoff-intents", claim.invocation)
    if not create_record(directory, path, handoff_record(wiki, trash_id, claim)):
        raise DraftError("plugin.handoff_already_requested")


def read_invocation_handoff(
    wiki: Path, plugin: str, invocation: str, *, terminal: bool
) -> HandoffEffectOutcome | None:
    path = record_path(
        registry.state_directory(), registry.wiki_identity(wiki), "handoff-intents", invocation
    )
    value = read_record(path, max_bytes=8192)
    if value is None:
        return None
    item, encoded = value.get("trash_id"), value.get("claim")
    if not isinstance(item, str) or not isinstance(encoded, str):
        raise DraftError("plugin.handoff_evidence_changed")
    try:
        expected = read_handoff_claim({HANDOFF_CLAIM: encoded})
    except (ValueError, RecursionError) as error:
        raise DraftError("plugin.handoff_evidence_changed") from error
    if (
        expected is None
        or expected.caller != plugin
        or expected.invocation != invocation
        or value != handoff_record(wiki, item, expected)
    ):
        raise DraftError("plugin.handoff_evidence_changed")
    validate_operation_id(item, code="plugin.handoff_lookup_invalid")
    journal_path = operation_journal_path(wiki, item)
    pending_path = journal_path.with_name("journal.json.pending")
    reject_symlink_components(wiki, journal_path.relative_to(wiki))
    current = read_optional_journal(journal_path)
    claim = None if current is None else read_handoff_claim(current.metadata)
    if claim == expected:
        receipt = inspect_handoff(wiki, item, expected.attempt)
        return HandoffEffectOutcome(item, expected.attempt, receipt.status)
    reject_symlink_components(wiki, pending_path.relative_to(wiki))
    status = (
        HandoffStatus.NOT_STARTED
        if terminal and read_lock(wiki) != item and read_optional_journal(pending_path) is None
        else HandoffStatus.UNCONFIRMED
    )
    return HandoffEffectOutcome(item, expected.attempt, status.value)


def check_native_adapter(wiki: Path) -> None:
    if os.name != "posix" or sys.platform != "linux":
        raise DraftError("plugin.platform_unverified")
    from send2trash import send2trash

    home = Path.home()
    data = Path(os.environ.get("XDG_DATA_HOME") or home / ".local/share")
    ancestor = next((path for path in (data, *data.parents) if path.exists()), home)
    if (
        not data.is_absolute()
        or send2trash.__module__ != "send2trash.plat_other"
        or wiki.stat().st_dev != home.stat().st_dev
        or wiki.stat().st_dev != ancestor.stat().st_dev
    ):
        raise DraftError("plugin.platform_unverified")


def request_handoff(host: HostSession, trash_id: str) -> DelegatedReceipt:
    check_native_adapter(host.wiki)
    package = _verified_item(host, trash_id)
    if host.handoff_requested:
        raise DraftError("plugin.handoff_already_requested")
    claim = HandoffClaim(
        uuid.uuid4().hex,
        host.plugin.plugin_id,
        host.request.invocation_id,
        sha256_bytes(package.manifest_bytes),
        package.page_sha256,
    )
    host.check_budget()
    host.handoff_requested = True
    _register_handoff_intent(host.wiki, trash_id, claim)
    position = len(host.effects)
    host.effects.append(
        HandoffEffectOutcome(trash_id, claim.attempt, HandoffStatus.UNCONFIRMED.value)
    )
    try:
        prepare_delegated_handoff(host.wiki, trash_id, claim)
    except DraftError:
        observed = read_invocation_handoff(host.wiki, claim.caller, claim.invocation, terminal=True)
        if observed is not None:
            host.effects[position] = observed
        raise
    remaining = host.deadline - time.monotonic()
    if remaining > 0:
        # The process may already have delivered the item. Timeout is not a retry permit.
        with suppress(OSError, subprocess.TimeoutExpired):
            subprocess.run(
                [
                    sys.executable,
                    "-I",
                    "-m",
                    "draft.plugin_host.handoff_worker",
                    str(host.wiki),
                    trash_id,
                    claim.attempt,
                ],
                check=False,
                timeout=remaining,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
    try:
        receipt = recover_handoff(host.wiki, trash_id, claim.attempt)
    except DraftError as error:
        if error.code != "trash.handoff_claim_busy":
            raise
        receipt = inspect_handoff(host.wiki, trash_id, claim.attempt)
    host.effects[position] = HandoffEffectOutcome(trash_id, claim.attempt, receipt.status)
    return receipt
