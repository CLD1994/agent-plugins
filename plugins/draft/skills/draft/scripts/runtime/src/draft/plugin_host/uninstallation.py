"""登记移除和卸载收据同一事务，清理单独向前恢复。"""

from __future__ import annotations

import re
import sqlite3
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from draft.errors import DraftError
from draft.plugin_host import registry
from draft.plugin_host.contracts import CacheCleanup, GrantCleanup, PluginABI
from draft.plugin_host.grant_files import remove_grants
from draft.plugin_host.running import claim_plugin


@dataclass(frozen=True)
class UninstallReceipt:
    uninstall_id: str
    plugin_id: str
    registration_removed: bool
    grant_cleanup: str
    cache_cleanup: str


def _check_request(value: str) -> str:
    if re.fullmatch("[0-9a-f]{32}", value) is None:
        raise DraftError("plugin.uninstall_request_invalid")
    return value


def _row(db: sqlite3.Connection, identity: str, request: str) -> sqlite3.Row | None:
    return db.execute(
        "SELECT * FROM uninstall_receipts WHERE wiki=? AND request=?", (identity, request)
    ).fetchone()


def _required_row(db: sqlite3.Connection, identity: str, request: str) -> sqlite3.Row:
    row = _row(db, identity, request)
    if row is None:
        raise DraftError("plugin.uninstall_receipt_missing")
    return row


def _receipt(row: sqlite3.Row) -> UninstallReceipt:
    return UninstallReceipt(
        cast(str, row["request"]),
        cast(str, row["plugin"]),
        True,
        cast(str, row["grants"]),
        cast(str, row["cache"]),
    )


def _read_receipt(identity: str, request: str) -> UninstallReceipt:
    with registry.database() as db:
        if db is None or not registry.has_table(db, "uninstall_receipts"):
            raise DraftError("plugin.uninstall_receipt_missing")
        return _receipt(_required_row(db, identity, request))


def read_uninstall_receipt(wiki: Path, request_id: str) -> UninstallReceipt:
    request = _check_request(request_id)
    return _read_receipt(registry.wiki_identity(wiki), request)


def commit_uninstall(
    wiki: Path,
    selector: str,
    request_id: str | None,
    identity: str | None = None,
    *,
    abi: PluginABI | None = None,
) -> UninstallReceipt:
    request = _check_request(request_id) if request_id is not None else uuid.uuid4().hex
    recorded_selector = selector if abi is None else f"{abi}/{selector}"
    identity = registry.wiki_identity(wiki) if identity is None else identity
    with registry.database(write=True) as db:
        assert db is not None
        registry.require_wiki_identity(wiki, identity)
        existing = _row(db, identity, request)
        if existing is not None:
            if existing["selector"] != recorded_selector:
                raise DraftError("plugin.uninstall_request_conflict")
            return _receipt(existing)
        plugin = registry.select_plugin(wiki, selector, db=db, abi=abi).plugin_id
        registry.require_wiki_identity(wiki, identity)
        key = (identity, plugin)
        db.execute(
            "INSERT INTO uninstall_receipts (wiki, request, selector, plugin, grants, cache) "
            "VALUES (?,?,?,?,?,?)",
            (
                identity,
                request,
                recorded_selector,
                plugin,
                GrantCleanup.PENDING,
                CacheCleanup.DEFERRED,
            ),
        )
        db.execute("DELETE FROM capability_selections WHERE wiki=? AND caller=?", key)
        db.execute("DELETE FROM installations WHERE wiki=? AND plugin=?", key)
        db.execute("DELETE FROM maintenance WHERE wiki=? AND plugin=?", key)
        return _receipt(_required_row(db, identity, request))


def _is_current_removal(db: sqlite3.Connection, identity: str, row: sqlite3.Row) -> bool:
    key = (identity, cast(str, row["plugin"]))
    return (
        db.execute("SELECT 1 FROM installations WHERE wiki=? AND plugin=?", key).fetchone() is None
        and db.execute(
            "SELECT 1 FROM uninstall_receipts WHERE wiki=? AND plugin=? AND sequence>? LIMIT 1",
            (*key, cast(int, row["sequence"])),
        ).fetchone()
        is None
    )


def _settle_grants(wiki: Path, identity: str, request: str) -> UninstallReceipt:
    with registry.database(write=True) as db:
        assert db is not None
        registry.require_wiki_identity(wiki, identity)
        row = _required_row(db, identity, request)
        if row["cache"] != CacheCleanup.DEFERRED or row["grants"] == GrantCleanup.SUPERSEDED:
            return _receipt(row)
        if not _is_current_removal(db, identity, row):
            db.execute(
                "UPDATE uninstall_receipts SET grants=CASE WHEN grants=? THEN ? ELSE grants END, "
                "cache=? WHERE wiki=? AND request=?",
                (
                    GrantCleanup.PENDING,
                    GrantCleanup.SUPERSEDED,
                    CacheCleanup.SUPERSEDED,
                    identity,
                    request,
                ),
            )
        elif row["grants"] == GrantCleanup.PENDING:
            try:
                remove_grants(registry.state_directory(), identity, cast(str, row["plugin"]))
            except DraftError:
                return _receipt(row)
            db.execute(
                "UPDATE uninstall_receipts SET grants=? WHERE wiki=? AND request=?",
                (GrantCleanup.COMPLETE, identity, request),
            )
        return _receipt(_required_row(db, identity, request))


def recover_uninstall(wiki: Path, request_id: str, identity: str | None = None) -> UninstallReceipt:
    request = _check_request(request_id)
    identity = registry.wiki_identity(wiki) if identity is None else identity
    registry.require_wiki_identity(wiki, identity)
    original = _read_receipt(identity, request)
    if original.cache_cleanup != CacheCleanup.DEFERRED:
        return original
    after_grants = _settle_grants(wiki, identity, request)
    if (
        after_grants.grant_cleanup != GrantCleanup.COMPLETE
        or after_grants.cache_cleanup != CacheCleanup.DEFERRED
    ):
        return after_grants
    try:
        return _cleanup_cache(identity, after_grants)
    except DraftError:
        # Registration is already removed even if the platform cannot run cache cleanup.
        return after_grants


def _cleanup_cache(identity: str, receipt: UninstallReceipt) -> UninstallReceipt:
    request = receipt.uninstall_id
    with claim_plugin(identity, receipt.plugin_id) as claimed:
        if not claimed:
            return receipt
        # The claim prevents a later installation from producing new cache files here.
        # Grant cleanup is already settled; cache scanning does not hold the registry writer.
        with registry.database() as db:
            assert db is not None
            current = _is_current_removal(db, identity, _required_row(db, identity, request))
        if current:
            from draft.plugin_host.compile_cache import cleanup_claimed

            status = cleanup_claimed(identity, receipt.plugin_id)
        else:
            status = CacheCleanup.SUPERSEDED
        if status == CacheCleanup.DEFERRED:
            return receipt
        with registry.database(write=True) as db:
            assert db is not None
            db.execute(
                "UPDATE uninstall_receipts SET cache=? WHERE wiki=? AND request=? AND cache=?",
                (status, identity, request, CacheCleanup.DEFERRED),
            )
            return _receipt(_required_row(db, identity, request))
