"""机器本地登记；Wiki 同步不能复制启用和授权。"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import uuid
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import cast

from draft.errors import DraftError
from draft.graph import read_marker
from draft.plugin_admission import plugin_root_rejection
from draft.plugin_host import call_admissions, call_results, metadata_records
from draft.plugin_host.contracts import (
    Capability,
    CapabilityInterface,
    CommandInfo,
    EffectOutcome,
    EffectStatus,
    InstalledPlugin,
    InvocationOutcome,
    InvocationRequest,
    MetadataEffectOutcome,
    PluginABI,
    RunStatus,
    RuntimeDeclaration,
)
from draft.plugin_host.grant_files import Grants, read_grants, save_grants
from draft.plugin_host.manifest import parse_manifest
from draft.plugin_host.package import read_runtime, verify_package
from draft.wiki_identity import registered_wiki_identity

_SCHEMA = """
CREATE TABLE IF NOT EXISTS installations (
 wiki TEXT NOT NULL, plugin TEXT NOT NULL, digest TEXT NOT NULL,
 manifest BLOB NOT NULL, module BLOB NOT NULL, signature BLOB NOT NULL, key BLOB NOT NULL,
 enabled INTEGER NOT NULL, reads TEXT NOT NULL, publishes TEXT NOT NULL,
 PRIMARY KEY (wiki, plugin));
CREATE TABLE IF NOT EXISTS install_receipts (
 wiki TEXT NOT NULL, request TEXT NOT NULL, fingerprint TEXT NOT NULL,
 result TEXT NOT NULL, PRIMARY KEY (wiki, request));
CREATE TABLE IF NOT EXISTS uninstall_receipts (
 sequence INTEGER PRIMARY KEY, wiki TEXT NOT NULL, request TEXT NOT NULL,
 selector TEXT NOT NULL, plugin TEXT NOT NULL, grants TEXT NOT NULL, cache TEXT NOT NULL,
 UNIQUE (wiki, request));
CREATE INDEX IF NOT EXISTS uninstall_receipts_plugin ON uninstall_receipts (wiki, plugin, sequence);
CREATE TABLE IF NOT EXISTS effects (
 wiki TEXT NOT NULL, invocation TEXT NOT NULL, position INTEGER NOT NULL,
 target TEXT NOT NULL, operation TEXT NOT NULL, status TEXT NOT NULL, error TEXT,
 PRIMARY KEY (wiki, invocation, position));
CREATE TABLE IF NOT EXISTS ownership (
 wiki TEXT NOT NULL, target TEXT NOT NULL, plugin TEXT NOT NULL, operation TEXT NOT NULL,
 PRIMARY KEY (wiki, target));
CREATE TABLE IF NOT EXISTS maintenance (
 wiki TEXT NOT NULL, plugin TEXT NOT NULL, generation TEXT NOT NULL,
 PRIMARY KEY (wiki, plugin));
CREATE TABLE IF NOT EXISTS noticed_writes (
 wiki TEXT NOT NULL, operation TEXT NOT NULL,
 PRIMARY KEY (wiki, operation));
CREATE TABLE IF NOT EXISTS capability_selections (
 wiki TEXT NOT NULL, caller TEXT NOT NULL, name TEXT NOT NULL,
 major INTEGER NOT NULL, provider TEXT NOT NULL,
 PRIMARY KEY (wiki, caller, name, major));
"""


def wiki_identity(wiki: Path) -> str:
    root = wiki.resolve(strict=True)
    state = read_marker(root)
    rejection = plugin_root_rejection(state)
    if rejection is not None:
        raise DraftError(rejection, root)
    return registered_wiki_identity(root, state)


def require_wiki_identity(wiki: Path, identity: str) -> None:
    try:
        actual = wiki_identity(wiki)
    except (OSError, DraftError) as error:
        raise DraftError("plugin.root_scope_unverified") from error
    if actual != identity:
        raise DraftError("plugin.root_scope_unverified")


def state_directory() -> Path:
    base = Path(os.environ.get("XDG_STATE_HOME", str(Path.home() / ".local" / "state")))
    if not base.is_absolute():
        raise DraftError("plugin.state_invalid")
    return base / "draft" / "plugin-host"


@contextmanager
def database(*, write: bool = False) -> Generator[sqlite3.Connection | None, None, None]:
    directory = state_directory()
    path = directory / "registry.sqlite3"
    if not write and not path.exists():
        yield None
        return
    for parent in (path, *path.parents):
        if parent.is_symlink():
            raise DraftError("plugin.state_invalid")
    if write:
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    connection = sqlite3.connect(
        path.as_uri() + ("?mode=rwc" if write else "?mode=ro"), uri=True, timeout=0
    )
    connection.row_factory = sqlite3.Row
    try:
        if write:
            connection.executescript(_SCHEMA)
            connection.execute("PRAGMA synchronous=FULL")
            connection.execute("BEGIN IMMEDIATE")
        yield connection
        if write:
            connection.commit()
    except BaseException:
        connection.rollback()
        raise
    finally:
        connection.close()


def _validate_grants(runtime: RuntimeDeclaration, grants: Grants) -> None:
    allowed = runtime.capabilities
    if (
        (grants.reads and Capability.READ not in allowed)
        or (grants.publishes and Capability.PUBLISH not in allowed)
        or (grants.metadata_writes and Capability.WRITE_METADATA not in allowed)
        or (grants.handoffs and Capability.HANDOFF not in allowed)
        or (grants.settings_file is not None and Capability.SETTINGS not in allowed)
        or any(item not in runtime.uses for item in grants.uses)
        or any(
            item not in tuple(offer.interface for offer in runtime.provides)
            for item in grants.provides
        )
    ):
        raise DraftError("plugin.permission_denied")


def _decode(row: sqlite3.Row) -> InstalledPlugin:
    raw = cast(bytes, row["manifest"])
    module = cast(bytes, row["module"])
    digest = verify_package(raw, module, cast(bytes, row["signature"]), cast(bytes, row["key"]))
    if digest != row["digest"]:
        raise DraftError("plugin.package_invalid")
    manifest = parse_manifest(raw)
    runtime = read_runtime(raw, manifest)
    plugin = cast(str, row["plugin"])
    grants = read_grants(state_directory(), cast(str, row["wiki"]), plugin)
    _validate_grants(runtime, grants)
    return InstalledPlugin(
        plugin,
        digest,
        manifest,
        runtime,
        module,
        bool(row["enabled"]),
        grants.reads,
        grants.publishes,
        grants.settings_file,
        grants.uses,
        grants.provides,
        grants.metadata_writes,
        grants.handoffs,
    )


def has_table(db: sqlite3.Connection, name: str) -> bool:
    return (
        db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone()
        is not None
    )


def installed_plugins(
    wiki: Path, *, db: sqlite3.Connection | None = None
) -> tuple[InstalledPlugin, ...]:
    identity = wiki_identity(wiki)
    if db is None:
        with database() as connection:
            return () if connection is None else installed_plugins(wiki, db=connection)
    return tuple(
        _decode(row)
        for row in db.execute(
            "SELECT * FROM installations WHERE wiki=? ORDER BY plugin", (identity,)
        )
    )


def select_plugin(
    wiki: Path,
    value: str,
    *,
    db: sqlite3.Connection | None = None,
    installed: tuple[InstalledPlugin, ...] | None = None,
    abi: PluginABI | None = None,
) -> InstalledPlugin:
    plugins = installed_plugins(wiki, db=db) if installed is None else installed
    matches = [plugin for plugin in plugins if value in (plugin.plugin_id, plugin.manifest.name)]
    if not matches:
        raise DraftError("plugin.not_installed")
    if abi is not None:
        matches = [plugin for plugin in matches if plugin.runtime.abi is abi]
        if not matches:
            raise DraftError("plugin.interface_incompatible")
    if len(matches) != 1:
        raise DraftError("plugin.ambiguous", details=tuple(plugin.plugin_id for plugin in matches))
    return matches[0]


def package_is_current(wiki: Path, plugin_id: str, digest: str) -> bool:
    """校验仍启用的安装包身份，不替换正在运行的授权快照。"""
    with database() as db:
        return (
            db is not None
            and has_table(db, "installations")
            and db.execute(
                "SELECT 1 FROM installations WHERE wiki=? AND plugin=? AND digest=? AND enabled=1",
                (wiki_identity(wiki), plugin_id, digest),
            ).fetchone()
            is not None
        )


def list_commands(wiki: Path, *, abi: PluginABI | None = None) -> tuple[CommandInfo, ...]:
    return tuple(
        CommandInfo(plugin.plugin_id, plugin.enabled, command, plugin.runtime.wiki_settings)
        for plugin in installed_plugins(wiki)
        if abi is None or plugin.runtime.abi is abi
        for command in plugin.manifest.commands
    )


def read_install_receipt(identity: str, request_id: str) -> tuple[str, dict[str, object]] | None:
    with database() as db:
        if db is None or not has_table(db, "install_receipts"):
            return None
        return _install_receipt(db, identity, request_id)


def _install_receipt(
    db: sqlite3.Connection, wiki: str, request_id: str
) -> tuple[str, dict[str, object]] | None:
    row = db.execute(
        "SELECT fingerprint, result FROM install_receipts WHERE wiki=? AND request=?",
        (wiki, request_id),
    ).fetchone()
    if row is None:
        return None
    return str(row["fingerprint"]), cast(dict[str, object], json.loads(row["result"]))


def install_package(
    wiki: Path,
    package: tuple[bytes, bytes, bytes, bytes],
    *,
    identity: str,
    allow_upgrade: bool = False,
    expected: str | None = None,
    request_id: str | None = None,
    fingerprint: str = "",
    source: dict[str, str] | None = None,
    abi: PluginABI = PluginABI.EXPERIMENTAL,
) -> dict[str, object]:
    raw, module, signature, key = package
    digest = verify_package(raw, module, signature, key)
    manifest = parse_manifest(raw)
    runtime = read_runtime(raw, manifest)
    if runtime.abi is not abi:
        raise DraftError("plugin.interface_incompatible")
    plugin_id = f"ed25519:{hashlib.sha256(key).hexdigest()}/{manifest.name}"
    result: dict[str, object] = {
        "result_type": "plugin_install",
        "status": "installed",
        "plugin_id": plugin_id,
        "digest": digest,
        "source": source if source is not None else {"kind": "local"},
    }
    with database(write=True) as db:
        assert db is not None
        require_wiki_identity(wiki, identity)
        if request_id is not None:
            prior_receipt = _install_receipt(db, identity, request_id)
            if prior_receipt is not None:
                if prior_receipt[0] != fingerprint or prior_receipt[1]["digest"] != digest:
                    raise DraftError("plugin.install_request_changed")
                return prior_receipt[1]
        previous = db.execute(
            "SELECT * FROM installations WHERE wiki=? AND plugin=?", (identity, plugin_id)
        ).fetchone()
        if previous is not None and previous["digest"] != digest:
            if not allow_upgrade or previous["digest"] != expected:
                raise DraftError("plugin.upgrade_unverified")
            former = _decode(previous)
            if former.runtime.abi is not runtime.abi or (
                former.manifest.interface.split(".", 1)[0] != manifest.interface.split(".", 1)[0]
            ):
                raise DraftError("plugin.interface_incompatible")
            grants = read_grants(state_directory(), identity, plugin_id)
            try:
                _validate_grants(runtime, grants)
            except DraftError as error:
                raise DraftError("plugin.upgrade_permissions_changed") from error
            if (
                grants.settings_file is not None
                and former.runtime.wiki_settings != runtime.wiki_settings
            ):
                raise DraftError("plugin.upgrade_permissions_changed")
            require_wiki_identity(wiki, identity)
            db.execute(
                "UPDATE installations SET digest=?, manifest=?, module=?, signature=?, key=? "
                "WHERE wiki=? AND plugin=?",
                (digest, raw, module, signature, key, identity, plugin_id),
            )
        elif previous is None:
            if allow_upgrade:
                raise DraftError("plugin.not_installed")
            require_wiki_identity(wiki, identity)
            save_grants(state_directory(), identity, plugin_id, Grants())
            db.execute(
                "INSERT INTO installations VALUES (?,?,?,?,?,?,?,0,?,?)",
                (identity, plugin_id, digest, raw, module, signature, key, "[]", "[]"),
            )
        if request_id is not None:
            result["install_id"] = request_id
            db.execute(
                "INSERT INTO install_receipts VALUES (?,?,?,?)",
                (identity, request_id, fingerprint, json.dumps(result)),
            )
    return result


def change_registration(
    wiki: Path,
    plugin_id: str,
    action: str,
    reads: tuple[str, ...] = (),
    publishes: tuple[str, ...] = (),
    *,
    metadata_writes: tuple[str, ...] = (),
    settings_file: str | None = None,
    uses: tuple[CapabilityInterface, ...] = (),
    provides: tuple[CapabilityInterface, ...] = (),
    handoffs: tuple[str, ...] = (),
    abi: PluginABI | None = None,
) -> str:
    identity = wiki_identity(wiki)
    with database(write=True) as db:
        assert db is not None
        plugin = select_plugin(wiki, plugin_id, db=db, abi=abi)
        key = (identity, plugin.plugin_id)
        if action in ("enable", "disable"):
            db.execute(
                "UPDATE installations SET enabled=? WHERE wiki=? AND plugin=?",
                (int(action == "enable"), *key),
            )
        elif action == "grant":
            from draft.plugin_host.paths import validate_relative

            for value in (*reads, *publishes, *metadata_writes, *handoffs):
                validate_relative(value)
            if any(not value.endswith(".md") for value in publishes):
                raise DraftError("plugin.path_invalid")
            grants = Grants(
                tuple(sorted(set(plugin.reads + reads))),
                tuple(sorted(set(plugin.publishes + publishes))),
                tuple(sorted(set(plugin.metadata_writes + metadata_writes))),
                settings_file if settings_file is not None else plugin.settings_file,
                tuple(sorted(set(plugin.uses + uses))),
                tuple(sorted(set(plugin.provides + provides))),
                tuple(sorted(set(plugin.handoffs + handoffs))),
            )
            _validate_grants(plugin.runtime, grants)
            if settings_file is not None:
                from draft.plugin_host.settings import read_values

                read_values(wiki, plugin.plugin_id, plugin.runtime.wiki_settings, settings_file)
            save_grants(state_directory(), *key, grants)
        elif action == "revoke":
            save_grants(state_directory(), *key, Grants())
        else:
            raise DraftError("plugin.request_invalid")
        return plugin.plugin_id


def require_authorized(plugin: InstalledPlugin) -> None:
    if not plugin.enabled:
        raise DraftError("plugin.disabled")
    if (
        (Capability.READ in plugin.runtime.capabilities and not plugin.reads)
        or (Capability.PUBLISH in plugin.runtime.capabilities and not plugin.publishes)
        or (Capability.WRITE_METADATA in plugin.runtime.capabilities and not plugin.metadata_writes)
        or (Capability.SETTINGS in plugin.runtime.capabilities and plugin.settings_file is None)
        or (Capability.HANDOFF in plugin.runtime.capabilities and not plugin.handoffs)
    ):
        raise DraftError("plugin.permission_denied")


def begin_call(
    wiki: Path, request: InvocationRequest, digest: str, *, maintenance_generation: str | None
) -> bool:
    identity = wiki_identity(wiki)
    # Do not silently reuse a call number from an older experimental installation.
    with database() as db:
        if (
            db is not None
            and has_table(db, "calls")
            and db.execute(
                "SELECT 1 FROM calls WHERE wiki=? AND invocation=?",
                (identity, request.invocation_id),
            ).fetchone()
            is not None
        ):
            raise DraftError("plugin.state_invalid")
    return call_admissions.record_admission(
        state_directory(), identity, request, digest, maintenance_generation
    )


def finish_call(
    wiki: Path, outcome: InvocationOutcome, *, maintenance_generation: str | None = None
) -> None:
    call_results.save_result(
        state_directory(), wiki_identity(wiki), outcome, maintenance_generation
    )


def has_enabled_installations(wiki: Path) -> bool:
    with database() as db:
        return (
            db is not None
            and has_table(db, "installations")
            and db.execute(
                "SELECT 1 FROM installations WHERE wiki=? AND enabled=1 LIMIT 1",
                (wiki_identity(wiki),),
            ).fetchone()
            is not None
        )


def noticed_writes(wiki: Path) -> frozenset[str]:
    with database() as db:
        if db is None or not has_table(db, "noticed_writes"):
            return frozenset()
        return frozenset(
            str(row["operation"])
            for row in db.execute(
                "SELECT operation FROM noticed_writes WHERE wiki=?", (wiki_identity(wiki),)
            )
        )


def queue_confirmed_write(
    wiki: Path, operation_id: str, plugin_ids: tuple[str, ...]
) -> dict[str, str]:
    """同一事务标记已发现的写入，并为所有匹配订阅登记补办。"""
    identity = wiki_identity(wiki)
    queued: dict[str, str] = {}
    with database(write=True) as db:
        assert db is not None
        marked = db.execute(
            "INSERT OR IGNORE INTO noticed_writes SELECT ?,? WHERE EXISTS "
            "(SELECT 1 FROM installations WHERE wiki=? AND enabled=1)",
            (identity, operation_id, identity),
        )
        if marked.rowcount != 1:
            return queued
        for plugin_id in plugin_ids:
            generation = uuid.uuid4().hex
            added = db.execute(
                "INSERT INTO maintenance SELECT wiki, plugin, ? FROM installations "
                "WHERE wiki=? AND plugin=? AND enabled=1 "
                "ON CONFLICT(wiki,plugin) DO UPDATE SET generation=excluded.generation",
                (generation, identity, plugin_id),
            )
            if added.rowcount == 1:
                queued[plugin_id] = generation
    return queued


def dismiss_maintenance(wiki: Path, plugin: str, generation: str) -> None:
    with database(write=True) as db:
        assert db is not None
        db.execute(
            "DELETE FROM maintenance WHERE wiki=? AND plugin=? AND generation=?",
            (wiki_identity(wiki), plugin, generation),
        )


def pending_maintenance(wiki: Path) -> dict[str, str]:
    identity = wiki_identity(wiki)
    with database() as db:
        if db is None or not has_table(db, "maintenance"):
            return {}
        queued = {
            str(row["plugin"]): str(row["generation"])
            for row in db.execute(
                "SELECT plugin, generation FROM maintenance WHERE wiki=?", (identity,)
            )
        }
    directory = state_directory()
    return {
        plugin: generation
        for plugin, generation in queued.items()
        if call_results.completed_maintenance(directory, identity, plugin, generation) is None
    }


def require_confirmed_effects(wiki: Path, plugin_id: str) -> None:
    """维护不是恢复；单项效果未知时保留证据，不自动重新执行插件。"""
    identity = wiki_identity(wiki)
    directory = state_directory()
    unresolved = metadata_records.unresolved_metadata_effects(directory, identity, plugin_id)
    with database() as db:
        if db is not None and has_table(db, "effects"):
            for row in db.execute(
                "SELECT DISTINCT invocation FROM effects WHERE wiki=? AND status=?",
                (identity, EffectStatus.UNCONFIRMED),
            ):
                invocation = str(row["invocation"])
                admission = call_admissions.read_admission(directory, identity, invocation)
                if admission is None or admission.plugin == plugin_id:
                    unresolved.add(invocation)
    if unresolved:
        raise DraftError("plugin.recovery_required", details=tuple(sorted(unresolved)))


def read_receipt(wiki: Path, invocation_id: str) -> InvocationOutcome:
    identity = wiki_identity(wiki)
    admission = call_admissions.read_admission(state_directory(), identity, invocation_id)
    if admission is None:
        raise DraftError("plugin.receipt_missing")
    outcome = call_results.read_result(state_directory(), identity, invocation_id, admission)
    with database() as db:
        if db is None:
            raise DraftError("plugin.state_invalid")
        key = (identity, invocation_id)
        by_position: dict[int, EffectOutcome | MetadataEffectOutcome] = {
            int(item["position"]): EffectOutcome(
                cast(str, item["target"]),
                cast(str, item["operation"]),
                EffectStatus(item["status"]),
                cast(str | None, item["error"]),
            )
            for item in db.execute("SELECT * FROM effects WHERE wiki=? AND invocation=?", key)
        }
    metadata = metadata_records.read_metadata_effect(
        state_directory(), identity, admission.plugin, invocation_id
    )
    if metadata is not None:
        if by_position:
            raise DraftError("plugin.state_invalid")
        by_position[0] = metadata
    from draft.plugin_host.handoff import read_invocation_handoff

    handoff = read_invocation_handoff(
        wiki, admission.plugin, invocation_id, terminal=outcome is not None
    )
    effects = (
        *tuple(by_position[position] for position in sorted(by_position)),
        *((handoff,) if handoff is not None else ()),
    )
    if outcome is None:
        return InvocationOutcome(admission.plugin, invocation_id, RunStatus.UNCONFIRMED, effects)
    return InvocationOutcome(
        admission.plugin,
        invocation_id,
        outcome.status,
        effects,
        outcome.error,
        outcome.notices,
        outcome.details,
    )
