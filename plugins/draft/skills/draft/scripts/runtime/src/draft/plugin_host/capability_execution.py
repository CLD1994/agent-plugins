"""在调用方授权的范围内转交一层只读能力查询。"""

from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, cast

from draft.errors import DraftError
from draft.observations import (
    FilesystemObservationProbe,
    Observation,
    ObservationManifest,
    verify_observations,
)
from draft.plugin_host import registry
from draft.plugin_host.capabilities import resolve_query
from draft.plugin_host.capability_declarations import parse_interface
from draft.plugin_host.contracts import InvocationRequest, ResolutionStatus
from draft.plugin_host.metadata import MetadataAuthority, observe_query_dependency
from draft.plugin_host.package import parse_arguments, validate_arguments
from draft.plugin_host.running import claim_plugin

if TYPE_CHECKING:
    from draft.plugin_host.host import HostSession


def _encode(status: str, result: object = None) -> bytes:
    return json.dumps(
        {"status": status, "result": result}, ensure_ascii=False, separators=(",", ":")
    ).encode()


def run_capability_query(caller: HostSession, body: bytes) -> bytes:
    from draft.plugin_host.host import HostSession
    from draft.plugin_host.runner import run_module

    if caller.query_scope is not None:
        raise DraftError("plugin.capability_depth_exceeded")
    if not caller.metadata_mode:
        raise DraftError("plugin.page_protocol_unsupported")
    try:
        value: object = json.loads(body.decode())
        if not isinstance(value, dict):
            raise ValueError
        request = cast(dict[str, object], value)
        if set(request) != {"name", "major", "scope", "arguments"}:
            raise ValueError
        name, major, scope = request["name"], request["major"], request["scope"]
        if not isinstance(name, str) or type(major) is not int or not isinstance(scope, str):
            raise ValueError
        interface = parse_interface(name, major)
        arguments = parse_arguments(request["arguments"])
    except (ValueError, RecursionError) as exc:
        raise DraftError("plugin.capability_query_invalid") from exc
    resolution = resolve_query(
        caller.wiki, caller.plugin, interface, scope, installed=caller.available_plugins
    )
    selected = resolution.selected
    if resolution.status is not ResolutionStatus.AVAILABLE or selected is None:
        if resolution.status is ResolutionStatus.ABSENT:
            caller.capability_evidence.append((interface, scope, resolution.status, None, (), ()))
        else:
            caller.unverified_capability_query = True
        return _encode(resolution.status)
    if selected.plugin_id == caller.plugin.plugin_id:
        caller.unverified_capability_query = True
        return _encode("failed")
    provider = next(
        plugin for plugin in caller.available_plugins if plugin.plugin_id == selected.plugin_id
    )
    invocation = InvocationRequest(
        provider.plugin_id, selected.command, arguments, uuid.uuid4().hex
    )
    try:
        validate_arguments(provider.manifest, selected.command, arguments)
        with claim_plugin(registry.wiki_identity(caller.wiki), provider.plugin_id) as claimed:
            if not claimed:
                caller.unverified_capability_query = True
                return _encode("failed")
            execution = HostSession(
                caller.wiki,
                replace(provider, reads=selected.reads),
                invocation,
                caller.deadline,
                query_scope=scope,
            )
            run_module(execution)
        if execution.query_output is None or not (
            execution.metadata_reads or execution.observations
        ):
            caller.unverified_capability_query = True
            return _encode("failed")
        output: object = json.loads(execution.query_output.decode())
        caller.capability_evidence.append(
            (
                interface,
                scope,
                resolution.status,
                selected,
                tuple(execution.metadata_reads.values()),
                tuple(execution.observations.values()),
            )
        )
        return _encode("ok", output)
    except (DraftError, OSError, sqlite3.Error, ValueError, RecursionError):
        caller.unverified_capability_query = True
        return _encode("failed")


def verify_query_sources(caller: HostSession) -> dict[Path, Observation]:
    observations: dict[Path, Observation] = {}
    for interface, scope, status, provider, witnesses, queries in caller.capability_evidence:
        current = resolve_query(
            caller.wiki, caller.plugin, interface, scope, installed=caller.available_plugins
        )
        if current.status is not status or current.selected != provider:
            raise DraftError("plugin.sources_changed")
        if provider is None:
            continue
        if not registry.package_is_current(
            caller.wiki, provider.plugin_id, provider.package_digest
        ):
            raise DraftError("plugin.sources_changed")
        changed = verify_observations(
            FilesystemObservationProbe(caller.wiki), ObservationManifest(queries)
        )
        if changed:
            raise DraftError("plugin.sources_changed", *changed)
        for query in queries:
            if query.path in observations and observations[query.path] != query:
                raise DraftError("plugin.sources_changed", query.path)
            observations[query.path] = query
        authority = MetadataAuthority(provider.plugin_id, provider.reads, ())
        for witness in witnesses:
            observation = observe_query_dependency(caller.wiki, witness, authority)
            if witness.page in observations and observations[witness.page] != observation:
                raise DraftError("plugin.sources_changed", witness.page)
            observations[witness.page] = observation
    return observations
