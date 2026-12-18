"""显式命令和已确认通知共用的授权调度。"""

from __future__ import annotations

import re
import sqlite3
import time
import uuid
from dataclasses import asdict, replace
from pathlib import Path

from draft.errors import DraftError
from draft.plugin_host import batch_config, registry
from draft.plugin_host.contracts import (
    TIMEOUT_SECONDS,
    Capability,
    InstalledPlugin,
    InvocationOutcome,
    InvocationRequest,
    RunStatus,
)
from draft.plugin_host.domain_notices import allowed_names, collect_domain_notices
from draft.plugin_host.host import HostSession
from draft.plugin_host.package import validate_arguments
from draft.plugin_host.paths import permits_read
from draft.plugin_host.running import claim_plugin


def invoke(wiki: Path, request: InvocationRequest) -> InvocationOutcome:
    outcome = _invoke(wiki, request)
    assert outcome is not None
    return outcome


def _invoke(
    wiki: Path, request: InvocationRequest, *, maintenance_generation: str | None = None
) -> InvocationOutcome | None:
    if re.fullmatch("[0-9a-f]{32}", request.invocation_id) is None:
        raise DraftError("plugin.invocation_invalid")
    plugin = registry.select_plugin(wiki, request.plugin_id)
    registry.require_authorized(plugin)
    validate_arguments(plugin.manifest, request.command, request.arguments)
    request = replace(request, plugin_id=plugin.plugin_id)
    identity = registry.wiki_identity(wiki)
    available = registry.installed_plugins(wiki) if plugin.runtime.uses else ()
    page_limit = (
        batch_config.read_limit(registry.state_directory(), identity)
        if Capability.WRITE_METADATA in plugin.runtime.capabilities
        else batch_config.DEFAULT_PAGES
    )
    with claim_plugin(identity, plugin.plugin_id) as claimed:
        if not claimed:
            return InvocationOutcome(
                plugin.plugin_id,
                request.invocation_id,
                RunStatus.BUSY,
                error="plugin.busy",
                notices=request.notices,
            )
        if maintenance_generation is not None:
            if registry.pending_maintenance(wiki).get(plugin.plugin_id) != maintenance_generation:
                return None
            registry.require_confirmed_effects(wiki, plugin.plugin_id)
        if not registry.begin_call(
            wiki, request, plugin.digest, maintenance_generation=maintenance_generation
        ):
            return registry.read_receipt(wiki, request.invocation_id)
        host = HostSession(
            wiki,
            plugin,
            request,
            time.monotonic() + TIMEOUT_SECONDS,
            metadata_page_limit=page_limit,
            available_plugins=available,
        )
        error_code: str | None = None
        details: tuple[str, ...] = ()
        try:
            from draft.plugin_host.runner import run_module

            run_module(host)
            status = RunStatus.COMPLETED
        except DraftError as error:
            status, error_code = RunStatus.FAILED, error.code
            details = error.details
        except (OSError, sqlite3.Error):
            status, error_code = RunStatus.UNCONFIRMED, "plugin.host_io_failed"
        outcome = InvocationOutcome(
            plugin.plugin_id,
            request.invocation_id,
            status,
            tuple(host.effects),
            error_code,
            request.notices,
            details,
        )
        try:
            registry.finish_call(wiki, outcome, maintenance_generation=maintenance_generation)
        except (DraftError, OSError, sqlite3.Error):
            return replace(
                outcome, status=RunStatus.UNCONFIRMED, error="plugin.receipt_write_failed"
            )
        return outcome


def _matching(
    plugin: InstalledPlugin, notices: tuple[dict[str, str], ...]
) -> tuple[dict[str, str], ...]:
    return tuple(
        notice
        for notice in notices
        if notice["kind"] in plugin.runtime.subscriptions
        and permits_read(plugin.reads, Path(notice["path"]))
    )


def _routes(
    wiki: Path, notices: tuple[dict[str, str], ...], *, origin_plugin: str | None
) -> tuple[dict[str, InstalledPlugin], dict[str, set[str]]]:
    """找出本次可能收到通知的插件，并记录谁必须先给出域事件结果。"""
    plugins = {
        plugin.plugin_id: plugin
        for plugin in registry.installed_plugins(wiki)
        if plugin.plugin_id != origin_plugin
        and plugin.enabled
        and plugin.runtime.notification_command is not None
    }
    # 每种潜在事件只传播真实核心通知中的路径，不借路由暴露别的页面。
    known = {
        identifier: {n["path"] for n in _matching(plugin, notices)}
        for identifier, plugin in plugins.items()
    }
    depends: dict[str, set[str]] = {identifier: set() for identifier in plugins}
    while True:
        changed = False
        for producer, known_paths in known.items():
            if not known_paths:
                continue
            names = allowed_names(plugins[producer])
            for identifier, plugin in plugins.items():
                if identifier == producer or names.isdisjoint(plugin.runtime.subscriptions):
                    continue
                paths = {path for path in known_paths if permits_read(plugin.reads, Path(path))}
                if not paths:
                    continue
                depends[identifier].add(producer)
                prior = known[identifier]
                if not paths.issubset(prior):
                    known[identifier] = prior | paths
                    changed = True
        if not changed:
            break
    selected = {identifier: plugin for identifier, plugin in plugins.items() if known[identifier]}
    return selected, {identifier: depends[identifier] for identifier in selected}


def _deferred(plugin: str) -> InvocationOutcome:
    return InvocationOutcome(
        plugin, uuid.uuid4().hex, RunStatus.BUSY, error="plugin.notice_deferred"
    )


def dispatch_notices(
    wiki: Path, notices: tuple[dict[str, str], ...], *, origin_plugin: str | None = None
) -> tuple[InvocationOutcome, ...]:
    if not notices or not registry.has_enabled_installations(wiki):
        return ()
    plugins, depends = _routes(wiki, notices, origin_plugin=origin_plugin)
    queued = registry.queue_confirmed_write(wiki, notices[0]["operation_id"], tuple(plugins))
    pending = dict.fromkeys(queued)
    finished: dict[str, bool] = {}
    available = list(notices)
    outcomes: list[InvocationOutcome] = []
    while pending:
        identifier = next((key for key in pending if depends[key].issubset(finished)), None)
        if identifier is None:
            # Declarative cycles, or concurrent removal, must not trigger recursive dispatch.
            outcomes.extend(_deferred(key) for key in pending)
            break
        del pending[identifier]
        plugin = plugins[identifier]
        if any(not finished[key] for key in depends[identifier]):
            finished[identifier] = False
            outcomes.append(_deferred(identifier))
            continue
        matches = _matching(plugin, tuple(available))
        if not matches:
            registry.dismiss_maintenance(wiki, identifier, queued[identifier])
            finished[identifier] = True
            continue
        entry = plugin.runtime.notification_command
        assert entry is not None
        call_id = uuid.uuid4().hex
        with collect_domain_notices() as emitted:
            try:
                outcome = _invoke(
                    wiki,
                    InvocationRequest(
                        identifier, entry, plugin.runtime.notification_arguments, call_id, matches
                    ),
                    maintenance_generation=queued[identifier],
                )
            except (DraftError, OSError, sqlite3.Error) as error:
                outcome = InvocationOutcome(
                    identifier,
                    call_id,
                    RunStatus.FAILED,
                    error=error.code if isinstance(error, DraftError) else "plugin.host_io_failed",
                    notices=matches,
                )
        success = outcome is not None and outcome.status is RunStatus.COMPLETED
        finished[identifier] = success
        if outcome is not None:
            outcomes.append(outcome)
        if success:
            for event in sorted(emitted):
                payload = asdict(event)
                if payload not in available:
                    available.append(payload)
    return tuple(outcomes)


def reconcile_confirmed_writes(wiki: Path) -> None:
    """登记错过的写入，后续只按现状执行，不交付过去的通知。"""
    from draft.confirmed_changes import recoverable_maintenance_changes

    if not registry.has_enabled_installations(wiki):
        return
    for recovered in recoverable_maintenance_changes(wiki, registry.noticed_writes(wiki)):
        plugins, _ = _routes(
            wiki,
            tuple(asdict(change) for change in recovered.changes),
            origin_plugin=recovered.origin_plugin,
        )
        registry.queue_confirmed_write(wiki, recovered.changes[0].operation_id, tuple(plugins))


def dispatch_maintenance(
    wiki: Path, *, attempted: frozenset[str] = frozenset()
) -> tuple[InvocationOutcome, ...]:
    pending = registry.pending_maintenance(wiki)
    if not pending:
        return ()
    outcomes: list[InvocationOutcome] = []
    candidates = {
        plugin.plugin_id: plugin
        for plugin in registry.installed_plugins(wiki)
        if plugin.plugin_id in pending
        and plugin.plugin_id not in attempted
        and plugin.enabled
        and plugin.runtime.notification_command is not None
    }
    dependencies = {
        identifier: {
            source
            for source, provider in candidates.items()
            if source != identifier
            and not allowed_names(provider).isdisjoint(plugin.runtime.subscriptions)
        }
        for identifier, plugin in candidates.items()
    }
    completed: dict[str, bool] = {}
    while candidates:
        identifier = next(
            (key for key in candidates if dependencies[key].issubset(completed)), None
        )
        if identifier is None:
            # A cycle cannot safely be treated as up-to-date. Retain its work.
            outcomes.extend(_deferred(key) for key in candidates)
            break
        plugin = candidates.pop(identifier)
        if any(not completed[source] for source in dependencies[identifier]):
            completed[identifier] = False
            outcomes.append(_deferred(identifier))
            continue
        command = plugin.runtime.notification_command
        assert command is not None
        request = InvocationRequest(
            plugin.plugin_id, command, plugin.runtime.notification_arguments, uuid.uuid4().hex
        )
        try:
            outcome = _invoke(wiki, request, maintenance_generation=pending[identifier])
        except (DraftError, OSError, sqlite3.Error) as error:
            outcome = InvocationOutcome(
                plugin.plugin_id,
                request.invocation_id,
                RunStatus.FAILED,
                error=error.code if isinstance(error, DraftError) else "plugin.host_io_failed",
            )
        completed[identifier] = outcome is not None and outcome.status is RunStatus.COMPLETED
        if outcome is not None:
            outcomes.append(outcome)
    return tuple(outcomes)
