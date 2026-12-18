"""Draft 启动的短命系统回收辅助进程；无任意路径输入。"""

from __future__ import annotations

import stat
import sys
from pathlib import Path

from draft.errors import DraftError
from draft.handoff_claim import read_handoff_claim
from draft.models import OperationKind, OperationPhase
from draft.operations import (
    operation_journal_path,
    read_journal,
    reject_symlink_components,
    sha256_bytes,
)
from draft.plugin_host import registry
from draft.plugin_host.call_record_files import create_record, record_path
from draft.plugin_host.handoff import check_native_adapter, handoff_record
from draft.trash_package import parse_package_authorization


def accept_item(wiki: Path, trash_id: str, attempt_id: str) -> None:
    check_native_adapter(wiki)
    path = operation_journal_path(wiki, trash_id)
    journal = read_journal(path)
    claim = read_handoff_claim(journal.metadata)
    if (
        journal.kind is not OperationKind.TRASH
        or journal.phase is not OperationPhase.TRASH_HANDOFF_PENDING
        or claim is None
        or claim.attempt != attempt_id
    ):
        raise DraftError("plugin.handoff_lookup_mismatch")
    authorization = parse_package_authorization(journal, path.parent)
    expected = {
        Path("package.json"): claim.package_sha256,
        authorization.payload_relative: claim.payload_sha256,
    }
    copy = path.parent / "attempt"
    reject_symlink_components(wiki, copy.relative_to(wiki))
    if not stat.S_ISDIR(copy.lstat().st_mode):
        raise DraftError("plugin.handoff_evidence_changed")
    directories = {parent for item in expected for parent in item.parents if parent != Path(".")}
    if {item.relative_to(copy) for item in copy.rglob("*")} != set(expected) | directories:
        raise DraftError("plugin.handoff_evidence_changed")
    for relative, digest in expected.items():
        leaf = copy / relative
        reject_symlink_components(wiki, leaf.relative_to(wiki))
        if not stat.S_ISREG(leaf.lstat().st_mode) or sha256_bytes(leaf.read_bytes()) != digest:
            raise DraftError("plugin.handoff_evidence_changed")
    directory = registry.state_directory()
    identity = registry.wiki_identity(wiki)
    launch = record_path(directory, identity, "handoff-launched", attempt_id)
    value = handoff_record(wiki, trash_id, claim)
    if not create_record(directory, launch, value):
        raise DraftError("trash.handoff_already_claimed")
    if read_journal(path) != journal:
        raise DraftError("plugin.handoff_evidence_changed")
    from send2trash import send2trash

    send2trash(str(copy))
    accepted = record_path(directory, identity, "handoff-accepted", attempt_id)
    if not create_record(directory, accepted, value):
        raise DraftError("plugin.handoff_evidence_changed")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit(2)
    try:
        accept_item(Path(sys.argv[1]), sys.argv[2], sys.argv[3])
    except (DraftError, OSError):
        raise SystemExit(1) from None
