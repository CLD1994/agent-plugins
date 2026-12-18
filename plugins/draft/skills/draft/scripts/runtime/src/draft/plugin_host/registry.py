"""机器本地登记；Wiki 同步不能复制启用和授权。"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import uuid
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
from typing import cast

from draft.errors import DraftError
from draft.graph import WikiPageProtocol, read_marker
from draft.models import RootState
from draft.plugin_host.contracts import (
    Capability,
    CapabilityAccess,
    CapabilityInterface,
    CommandInfo,
    EffectOutcome,
    EffectStatus,
    InstalledPlugin,
    InvocationOutcome,
    InvocationRequest,
    MetadataEffectOutcome,
    RunStatus,
    RuntimeDeclaration,
)
from draft.plugin_host.manifest import parse_manifest
from draft.plugin_host.package import read_package, read_runtime, verify_package

_SCHEMA = """
CREATE TABLE IF NOT EXISTS installations (
 wiki TEXT NOT NULL, plugin TEXT NOT NULL, digest TEXT NOT NULL,
 manifest BLOB NOT NULL, module BLOB NOT NULL, signature BLOB NOT NULL, key BLOB NOT NULL,
 enabled INTEGER NOT NULL, reads TEXT NOT NULL, publishes TEXT NOT NULL,
 PRIMARY KEY (wiki, plugin));
CREATE TABLE IF NOT EXISTS calls (
 wiki TEXT NOT NULL, invocation TEXT NOT NULL, plugin TEXT NOT NULL,
 request TEXT NOT NULL, result TEXT, PRIMARY KEY (wiki, invocation));
CREATE TABLE IF NOT EXISTS effects (
 wiki TEXT NOT NULL, invocation TEXT NOT NULL, position INTEGER NOT NULL,
 target TEXT NOT NULL, operation TEXT NOT NULL, status TEXT NOT NULL, error TEXT,
 PRIMARY KEY (wiki, invocation, position));
CREATE TABLE IF NOT EXISTS metadata_effects (
 wiki TEXT NOT NULL, invocation TEXT NOT NULL, position INTEGER NOT NULL,
 targets TEXT NOT NULL, operation TEXT NOT NULL, status TEXT NOT NULL, error TEXT,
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
CREATE TABLE IF NOT EXISTS settings_grants (
 wiki TEXT NOT NULL, plugin TEXT NOT NULL, path TEXT NOT NULL,
 PRIMARY KEY (wiki, plugin));
CREATE TABLE IF NOT EXISTS metadata_grants (
 wiki TEXT NOT NULL, plugin TEXT NOT NULL, scope TEXT NOT NULL,
 PRIMARY KEY (wiki, plugin, scope));
CREATE TABLE IF NOT EXISTS capability_grants (
 wiki TEXT NOT NULL, plugin TEXT NOT NULL, access TEXT NOT NULL,
 name TEXT NOT NULL, major INTEGER NOT NULL,
 PRIMARY KEY (wiki, plugin, access, name, major));
CREATE TABLE IF NOT EXISTS capability_selections (
 wiki TEXT NOT NULL, caller TEXT NOT NULL, name TEXT NOT NULL,
 major INTEGER NOT NULL, provider TEXT NOT NULL,
 PRIMARY KEY (wiki, caller, name, major));
"""


def wiki_identity(wiki: Path) -> str:
    root = wiki.resolve(strict=True)
    state = read_marker(root)
    if state.page_protocol is WikiPageProtocol.YAML and not state.yaml_cli_enabled:
        raise DraftError("plugin.page_protocol_unsupported", root)
    if state.root_state is not RootState.REGISTERED:
        raise DraftError("plugin.root_scope_unverified")
    info = root.stat()
    scope = f"{root}\0{info.st_dev}\0{info.st_ino}"
    if state.page_protocol is WikiPageProtocol.YAML:
        scope += "\0yaml"
    return hashlib.sha256(scope.encode()).hexdigest()


def require_package_protocol(wiki: Path, runtime: RuntimeDeclaration) -> None:
    if read_marker(wiki).page_protocol is WikiPageProtocol.YAML and (
        set(runtime.capabilities)
        not in ({Capability.READ}, {Capability.READ, Capability.WRITE_METADATA})
        or (
            runtime.notification_command is not None
            and Capability.WRITE_METADATA in runtime.capabilities
        )
        or runtime.uses
        or runtime.provides
    ):
        raise DraftError("plugin.page_protocol_unsupported", wiki)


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


def _decode(row: sqlite3.Row, db: sqlite3.Connection) -> InstalledPlugin:
    raw = cast(bytes, row["manifest"])
    module = cast(bytes, row["module"])
    digest = verify_package(raw, module, cast(bytes, row["signature"]), cast(bytes, row["key"]))
    if digest != row["digest"]:
        raise DraftError("plugin.package_invalid")
    manifest = parse_manifest(raw)
    settings_file: str | None = None
    if (
        db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='settings_grants'"
        ).fetchone()
        is not None
    ):
        settings = db.execute(
            "SELECT path FROM settings_grants WHERE wiki=? AND plugin=?",
            (row["wiki"], row["plugin"]),
        ).fetchone()
        if settings is not None:
            settings_file = cast(str, settings["path"])
    grants: dict[CapabilityAccess, list[CapabilityInterface]] = {
        access: [] for access in CapabilityAccess
    }
    if has_table(db, "capability_grants"):
        for grant in db.execute(
            "SELECT access, name, major FROM capability_grants WHERE wiki=? AND plugin=? "
            "ORDER BY name, major",
            (row["wiki"], row["plugin"]),
        ):
            grants[CapabilityAccess(grant["access"])].append(
                CapabilityInterface(str(grant["name"]), int(grant["major"]))
            )
    metadata_writes = ()
    if has_table(db, "metadata_grants"):
        metadata_writes = tuple(
            cast(str, grant["scope"])
            for grant in db.execute(
                "SELECT scope FROM metadata_grants WHERE wiki=? AND plugin=? ORDER BY scope",
                (row["wiki"], row["plugin"]),
            )
        )
    return InstalledPlugin(
        cast(str, row["plugin"]),
        digest,
        manifest,
        read_runtime(raw, manifest),
        module,
        bool(row["enabled"]),
        tuple(json.loads(row["reads"])),
        tuple(json.loads(row["publishes"])),
        settings_file,
        tuple(grants[CapabilityAccess.USE]),
        tuple(grants[CapabilityAccess.PROVIDE]),
        metadata_writes,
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
        _decode(row, db)
        for row in db.execute(
            "SELECT * FROM installations WHERE wiki=? ORDER BY plugin", (identity,)
        )
    )


def select_plugin(
    wiki: Path, value: str, *, db: sqlite3.Connection | None = None
) -> InstalledPlugin:
    plugins = installed_plugins(wiki, db=db)
    matches = [plugin for plugin in plugins if value in (plugin.plugin_id, plugin.manifest.name)]
    if not matches:
        raise DraftError("plugin.not_installed")
    if len(matches) != 1:
        raise DraftError("plugin.ambiguous", details=tuple(plugin.plugin_id for plugin in matches))
    require_package_protocol(wiki, matches[0].runtime)
    return matches[0]


def list_commands(wiki: Path) -> tuple[CommandInfo, ...]:
    return tuple(
        CommandInfo(plugin.plugin_id, plugin.enabled, command, plugin.runtime.wiki_settings)
        for plugin in installed_plugins(wiki)
        for command in plugin.manifest.commands
    )


def install(wiki: Path, directory: Path, key_path: Path) -> str:
    identity = wiki_identity(wiki)
    raw, module, signature, key = read_package(directory, key_path)
    digest = verify_package(raw, module, signature, key)
    manifest = parse_manifest(raw)
    require_package_protocol(wiki, read_runtime(raw, manifest))
    plugin_id = f"ed25519:{hashlib.sha256(key).hexdigest()}/{manifest.name}"
    with database(write=True) as db:
        assert db is not None
        previous = db.execute(
            "SELECT digest FROM installations WHERE wiki=? AND plugin=?", (identity, plugin_id)
        ).fetchone()
        if previous is not None:
            if previous["digest"] != digest:
                raise DraftError("plugin.upgrade_unverified")
            return plugin_id
        db.execute(
            "INSERT INTO installations VALUES (?,?,?,?,?,?,?,0,?,?)",
            (identity, plugin_id, digest, raw, module, signature, key, "[]", "[]"),
        )
    return plugin_id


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
) -> None:
    identity = wiki_identity(wiki)
    with database(write=True) as db:
        assert db is not None
        plugin = select_plugin(wiki, plugin_id, db=db)
        key = (identity, plugin.plugin_id)
        if action in ("enable", "disable"):
            db.execute(
                "UPDATE installations SET enabled=? WHERE wiki=? AND plugin=?",
                (int(action == "enable"), *key),
            )
        elif action == "grant":
            from draft.plugin_host.paths import validate_relative

            for value in (*reads, *publishes, *metadata_writes):
                validate_relative(value)
            if any(not value.endswith(".md") for value in publishes):
                raise DraftError("plugin.path_invalid")
            allowed = plugin.runtime.capabilities
            if (
                (reads and Capability.READ not in allowed)
                or (publishes and Capability.PUBLISH not in allowed)
                or (metadata_writes and Capability.WRITE_METADATA not in allowed)
            ):
                raise DraftError("plugin.permission_denied")
            db.executemany(
                "INSERT OR IGNORE INTO metadata_grants VALUES (?,?,?)",
                ((*key, scope) for scope in metadata_writes),
            )
            if any(item not in plugin.runtime.uses for item in uses) or any(
                item not in tuple(offer.interface for offer in plugin.runtime.provides)
                for item in provides
            ):
                raise DraftError("plugin.permission_denied")
            for access, interfaces in (
                (CapabilityAccess.USE, uses),
                (CapabilityAccess.PROVIDE, provides),
            ):
                db.executemany(
                    "INSERT OR IGNORE INTO capability_grants VALUES (?,?,?,?,?)",
                    ((*key, access, item.name, item.major) for item in interfaces),
                )
            if settings_file is not None:
                from draft.plugin_host.settings import read_values

                if Capability.SETTINGS not in allowed:
                    raise DraftError("plugin.permission_denied")
                read_values(wiki, plugin.plugin_id, plugin.runtime.wiki_settings, settings_file)
                db.execute(
                    "INSERT INTO settings_grants VALUES (?,?,?) ON CONFLICT(wiki,plugin) "
                    "DO UPDATE SET path=excluded.path",
                    (*key, settings_file),
                )
            db.execute(
                "UPDATE installations SET reads=?, publishes=? WHERE wiki=? AND plugin=?",
                (
                    json.dumps(sorted(set(plugin.reads + reads))),
                    json.dumps(sorted(set(plugin.publishes + publishes))),
                    *key,
                ),
            )
        elif action == "revoke":
            db.execute("DELETE FROM metadata_grants WHERE wiki=? AND plugin=?", key)
            db.execute("DELETE FROM capability_grants WHERE wiki=? AND plugin=?", key)
            db.execute("DELETE FROM settings_grants WHERE wiki=? AND plugin=?", key)
            db.execute(
                "UPDATE installations SET reads=?, publishes=? WHERE wiki=? AND plugin=?",
                ("[]", "[]", *key),
            )
        elif action == "uninstall":
            db.execute("DELETE FROM metadata_grants WHERE wiki=? AND plugin=?", key)
            db.execute("DELETE FROM capability_grants WHERE wiki=? AND plugin=?", key)
            db.execute("DELETE FROM capability_selections WHERE wiki=? AND caller=?", key)
            db.execute("DELETE FROM installations WHERE wiki=? AND plugin=?", key)
            db.execute("DELETE FROM maintenance WHERE wiki=? AND plugin=?", key)
            db.execute("DELETE FROM settings_grants WHERE wiki=? AND plugin=?", key)
        else:
            raise DraftError("plugin.request_invalid")


def require_authorized(plugin: InstalledPlugin) -> None:
    if not plugin.enabled:
        raise DraftError("plugin.disabled")
    if (
        (Capability.READ in plugin.runtime.capabilities and not plugin.reads)
        or (Capability.PUBLISH in plugin.runtime.capabilities and not plugin.publishes)
        or (Capability.WRITE_METADATA in plugin.runtime.capabilities and not plugin.metadata_writes)
        or (Capability.SETTINGS in plugin.runtime.capabilities and plugin.settings_file is None)
    ):
        raise DraftError("plugin.permission_denied")


def begin_call(wiki: Path, request: InvocationRequest, digest: str) -> bool:
    body = json.dumps({"request": asdict(request), "digest": digest}, sort_keys=True)
    with database(write=True) as db:
        assert db is not None
        key = (wiki_identity(wiki), request.invocation_id)
        prior = db.execute(
            "SELECT request FROM calls WHERE wiki=? AND invocation=?", key
        ).fetchone()
        if prior is not None:
            if prior["request"] != body:
                raise DraftError("plugin.invocation_conflict")
            return False
        db.execute("INSERT INTO calls VALUES (?,?,?,?,NULL)", (*key, request.plugin_id, body))
    return True


def finish_call(
    wiki: Path, outcome: InvocationOutcome, *, maintenance_generation: str | None = None
) -> None:
    with database(write=True) as db:
        assert db is not None
        db.execute(
            "UPDATE calls SET result=? WHERE wiki=? AND invocation=?",
            (json.dumps(asdict(outcome)), wiki_identity(wiki), outcome.invocation_id),
        )
        if maintenance_generation is not None and outcome.status is RunStatus.COMPLETED:
            db.execute(
                "DELETE FROM maintenance WHERE wiki=? AND plugin=? AND generation=?",
                (wiki_identity(wiki), outcome.plugin_id, maintenance_generation),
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


def pending_maintenance(wiki: Path) -> dict[str, str]:
    with database() as db:
        if (
            db is None
            or db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='maintenance'"
            ).fetchone()
            is None
        ):
            # 较早的实验登记没有维护表，也没有可重放的通知队列。
            return {}
        return {
            str(row["plugin"]): str(row["generation"])
            for row in db.execute(
                "SELECT plugin, generation FROM maintenance WHERE wiki=?", (wiki_identity(wiki),)
            )
        }


def require_confirmed_effects(wiki: Path, plugin_id: str) -> None:
    """维护不是恢复；单项效果未知时保留证据，不自动重新执行插件。"""
    with database() as db:
        if db is None:
            return
        unresolved = tuple(
            str(row["invocation"])
            for row in db.execute(
                "SELECT DISTINCT c.invocation FROM calls c JOIN effects e "
                "ON c.wiki=e.wiki AND c.invocation=e.invocation "
                "WHERE c.wiki=? AND c.plugin=? AND e.status=?",
                (wiki_identity(wiki), plugin_id, EffectStatus.UNCONFIRMED),
            )
        )
        if has_table(db, "metadata_effects"):
            unresolved += tuple(
                str(row["invocation"])
                for row in db.execute(
                    "SELECT DISTINCT c.invocation FROM calls c JOIN metadata_effects e "
                    "ON c.wiki=e.wiki AND c.invocation=e.invocation "
                    "WHERE c.wiki=? AND c.plugin=? AND e.status=?",
                    (wiki_identity(wiki), plugin_id, EffectStatus.UNCONFIRMED),
                )
            )
        if unresolved:
            raise DraftError("plugin.recovery_required", details=tuple(sorted(set(unresolved))))


def read_receipt(wiki: Path, invocation_id: str) -> InvocationOutcome:
    with database() as db:
        if db is None:
            raise DraftError("plugin.receipt_missing")
        key = (wiki_identity(wiki), invocation_id)
        row = db.execute("SELECT * FROM calls WHERE wiki=? AND invocation=?", key).fetchone()
        if row is None:
            raise DraftError("plugin.receipt_missing")
        by_position: dict[int, EffectOutcome | MetadataEffectOutcome] = {
            int(item["position"]): EffectOutcome(
                cast(str, item["target"]),
                cast(str, item["operation"]),
                EffectStatus(item["status"]),
                cast(str | None, item["error"]),
            )
            for item in db.execute("SELECT * FROM effects WHERE wiki=? AND invocation=?", key)
        }
        if has_table(db, "metadata_effects"):
            for item in db.execute(
                "SELECT * FROM metadata_effects WHERE wiki=? AND invocation=?", key
            ):
                position = int(item["position"])
                if position in by_position:
                    raise DraftError("plugin.state_invalid")
                by_position[position] = MetadataEffectOutcome(
                    tuple(cast(list[str], json.loads(item["targets"]))),
                    cast(str, item["operation"]),
                    EffectStatus(item["status"]),
                    cast(str | None, item["error"]),
                )
        effects = tuple(by_position[position] for position in sorted(by_position))
        if row["result"] is None:
            return InvocationOutcome(
                cast(str, row["plugin"]), invocation_id, RunStatus.UNCONFIRMED, effects
            )
        value = cast(dict[str, object], json.loads(row["result"]))
        return InvocationOutcome(
            cast(str, row["plugin"]),
            invocation_id,
            RunStatus(value["status"]),
            effects,
            cast(str | None, value["error"]),
            tuple(cast(list[dict[str, str]], value["notices"])),
        )
