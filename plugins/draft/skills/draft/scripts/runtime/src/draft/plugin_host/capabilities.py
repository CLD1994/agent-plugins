"""按当前本机登记发现和选择能力；发现不是执行许可或查询结果。"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from draft.errors import DraftError
from draft.plugin_host import registry
from draft.plugin_host.capability_declarations import parse_interface
from draft.plugin_host.contracts import (
    Capability,
    CapabilityInterface,
    CapabilityProvider,
    CapabilityResolution,
    InstalledPlugin,
    PluginABI,
    ResolutionStatus,
)
from draft.plugin_host.paths import intersect_read_scopes, validate_relative


def _read_scopes(plugin: InstalledPlugin, scopes: tuple[str, ...]) -> tuple[str, ...]:
    try:
        registry.require_authorized(plugin)
    except DraftError as error:
        if error.code not in ("plugin.disabled", "plugin.permission_denied"):
            raise
        return ()
    if Capability.READ not in plugin.runtime.capabilities:
        return ()
    return intersect_read_scopes(scopes, plugin.reads)


def _resolve(
    wiki: Path,
    caller: InstalledPlugin,
    interface: CapabilityInterface,
    scope: str,
    db: sqlite3.Connection,
    installed: tuple[InstalledPlugin, ...] | None = None,
) -> CapabilityResolution:
    relative = validate_relative(scope)
    registry.require_authorized(caller)
    caller_scope = _read_scopes(caller, (relative.as_posix(),))
    if interface not in caller.runtime.uses or interface not in caller.uses or not caller_scope:
        raise DraftError("plugin.permission_denied")
    choice: str | None = None
    if registry.has_table(db, "capability_selections"):
        row = db.execute(
            "SELECT provider FROM capability_selections "
            "WHERE wiki=? AND caller=? AND name=? AND major=?",
            (registry.wiki_identity(wiki), caller.plugin_id, interface.name, interface.major),
        ).fetchone()
        if row is not None:
            choice = str(row["provider"])
    declared = False
    providers: list[CapabilityProvider] = []
    for plugin in registry.installed_plugins(wiki, db=db) if installed is None else installed:
        if plugin.runtime.abi is not caller.runtime.abi:
            continue
        offer = next(
            (item for item in plugin.runtime.provides if item.interface == interface), None
        )
        if offer is None:
            continue
        declared = True
        effective_scope = _read_scopes(plugin, caller_scope) if interface in plugin.provides else ()
        if effective_scope:
            providers.append(
                CapabilityProvider(
                    plugin.plugin_id,
                    plugin.digest,
                    plugin.manifest.version,
                    offer.command,
                    effective_scope,
                )
            )
    selected: CapabilityProvider | None = None
    if choice is not None:
        selected = next((item for item in providers if item.plugin_id == choice), None)
        status = ResolutionStatus.AVAILABLE if selected else ResolutionStatus.UNAVAILABLE
    elif len(providers) == 1:
        selected = providers[0]
        status = ResolutionStatus.AVAILABLE
    elif len(providers) > 1:
        status = ResolutionStatus.AMBIGUOUS
    else:
        status = ResolutionStatus.UNAVAILABLE if declared else ResolutionStatus.ABSENT
    return CapabilityResolution(interface, scope, status, tuple(providers), selected)


def discover_capability(
    wiki: Path,
    caller: str,
    interface: CapabilityInterface,
    scope: str,
    *,
    abi: PluginABI | None = None,
) -> CapabilityResolution:
    """同一只读快照内核对声明、选择和双方授权；不装载引擎或读取 Wiki 页面。"""
    parse_interface(interface.name, interface.major)
    validate_relative(scope)
    with registry.database() as db:
        if db is None:
            raise DraftError("plugin.not_installed")
        db.execute("BEGIN")
        plugin = registry.select_plugin(wiki, caller, db=db, abi=abi)
        return _resolve(wiki, plugin, interface, scope, db)


def resolve_query(
    wiki: Path,
    caller: InstalledPlugin,
    interface: CapabilityInterface,
    scope: str,
    *,
    installed: tuple[InstalledPlugin, ...] | None = None,
) -> CapabilityResolution:
    parse_interface(interface.name, interface.major)
    with registry.database() as db:
        if db is None:
            raise DraftError("plugin.not_installed")
        db.execute("BEGIN")
        return _resolve(wiki, caller, interface, scope, db, installed)


def select_capability(
    wiki: Path,
    caller: str,
    interface: CapabilityInterface,
    scope: str,
    provider: str | None,
    *,
    abi: PluginABI | None = None,
) -> None:
    """显式选择完整身份；None 清除选择。不修改安装、启用或授权。"""
    parse_interface(interface.name, interface.major)
    validate_relative(scope)
    with registry.database(write=True) as db:
        assert db is not None
        plugin = registry.select_plugin(wiki, caller, db=db, abi=abi)
        key = (registry.wiki_identity(wiki), plugin.plugin_id, interface.name, interface.major)
        if provider is None:
            db.execute(
                "DELETE FROM capability_selections "
                "WHERE wiki=? AND caller=? AND name=? AND major=?",
                key,
            )
            return
        resolution = _resolve(wiki, plugin, interface, scope, db)
        if not any(item.plugin_id == provider for item in resolution.providers):
            raise DraftError("plugin.capability_unavailable")
        db.execute(
            "INSERT INTO capability_selections VALUES (?,?,?,?,?) "
            "ON CONFLICT(wiki,caller,name,major) DO UPDATE SET provider=excluded.provider",
            (*key, provider),
        )
