"""显式命令和已确认通知共用的授权调度。"""

from __future__ import annotations

import re
import sqlite3
import time
import uuid
from dataclasses import replace
from pathlib import Path

from draft.errors import DraftError
from draft.plugin_host import batch_config, registry
from draft.plugin_host.contracts import (
    TIMEOUT_SECONDS,
    Capability,
    InvocationOutcome,
    InvocationRequest,
    RunStatus,
)
from draft.plugin_host.host import HostSession
from draft.plugin_host.package import validate_arguments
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


def _notice_subscribers(
    wiki: Path, notices: tuple[dict[str, str], ...], *, origin_plugin: str | None
) -> dict[str, tuple[dict[str, str], ...]]:
    subscribers: dict[str, tuple[dict[str, str], ...]] = {}
    for plugin in registry.installed_plugins(wiki):
        if (
            plugin.plugin_id == origin_plugin
            or not plugin.enabled
            or plugin.runtime.notification_command is None
        ):
            continue
        matches = tuple(
            notice
            for notice in notices
            if notice["kind"] in plugin.runtime.subscriptions
            and any(Path(notice["path"]).is_relative_to(Path(scope)) for scope in plugin.reads)
        )
        if matches:
            subscribers[plugin.plugin_id] = matches
    return subscribers


def dispatch_notices(
    wiki: Path, notices: tuple[dict[str, str], ...], *, origin_plugin: str | None = None
) -> tuple[InvocationOutcome, ...]:
    if not notices or not registry.has_enabled_installations(wiki):
        return ()
    subscribers = _notice_subscribers(wiki, notices, origin_plugin=origin_plugin)
    queued = registry.queue_confirmed_write(wiki, notices[0]["operation_id"], tuple(subscribers))
    outcomes: list[InvocationOutcome] = []
    for plugin in registry.installed_plugins(wiki):
        generation = queued.get(plugin.plugin_id)
        entry = plugin.runtime.notification_command
        if generation is None or entry is None:
            continue
        matches = subscribers[plugin.plugin_id]
        call_id = uuid.uuid4().hex
        try:
            outcome = _invoke(
                wiki,
                InvocationRequest(
                    plugin.plugin_id,
                    entry,
                    plugin.runtime.notification_arguments,
                    call_id,
                    matches,
                ),
                maintenance_generation=generation,
            )
        except (DraftError, OSError, sqlite3.Error) as error:
            outcome = InvocationOutcome(
                plugin.plugin_id,
                call_id,
                RunStatus.FAILED,
                error=error.code if isinstance(error, DraftError) else "plugin.host_io_failed",
                notices=matches,
            )
        if outcome is not None:
            outcomes.append(outcome)
    return tuple(outcomes)


def reconcile_confirmed_writes(wiki: Path) -> None:
    """登记错过的写入，后续只按现状执行，不交付过去的通知。"""
    from dataclasses import asdict

    from draft.confirmed_changes import recoverable_maintenance_changes

    if not registry.has_enabled_installations(wiki):
        return
    for recovered in recoverable_maintenance_changes(wiki, registry.noticed_writes(wiki)):
        subscribers = _notice_subscribers(
            wiki,
            tuple(asdict(change) for change in recovered.changes),
            origin_plugin=recovered.origin_plugin,
        )
        registry.queue_confirmed_write(wiki, recovered.changes[0].operation_id, tuple(subscribers))


def dispatch_maintenance(
    wiki: Path, *, attempted: frozenset[str] = frozenset()
) -> tuple[InvocationOutcome, ...]:
    pending = registry.pending_maintenance(wiki)
    if not pending:
        return ()
    outcomes: list[InvocationOutcome] = []
    for plugin in registry.installed_plugins(wiki):
        generation = pending.get(plugin.plugin_id)
        command = plugin.runtime.notification_command
        if (
            generation is None
            or plugin.plugin_id in attempted
            or not plugin.enabled
            or command is None
        ):
            continue
        request = InvocationRequest(
            plugin.plugin_id, command, plugin.runtime.notification_arguments, uuid.uuid4().hex
        )
        try:
            outcome = _invoke(wiki, request, maintenance_generation=generation)
        except (DraftError, OSError, sqlite3.Error) as error:
            outcome = InvocationOutcome(
                plugin.plugin_id,
                request.invocation_id,
                RunStatus.FAILED,
                error=error.code if isinstance(error, DraftError) else "plugin.host_io_failed",
            )
        if outcome is not None:
            outcomes.append(outcome)
    return tuple(outcomes)
