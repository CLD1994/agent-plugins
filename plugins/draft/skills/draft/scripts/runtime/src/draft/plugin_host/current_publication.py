"""确定当前派生页对应的已确认发布，以及它依赖的来源是否仍然有效。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, cast

from draft.errors import DraftError
from draft.frontmatter import parse_frontmatter
from draft.graph import WikiPageProtocol, read_marker
from draft.models import MutationKind, OperationKind, OperationPhase
from draft.observations import (
    FilesystemObservationProbe,
    Observation,
    ObservationManifest,
    markdown_tree_observation,
    verify_observations,
)
from draft.operations import read_lock, read_settled_journal, sha256_bytes
from draft.plugin_host import registry
from draft.plugin_host.capabilities import resolve_query
from draft.plugin_host.capability_declarations import parse_interface_argument
from draft.plugin_host.command_scope import CommandSnapshot
from draft.plugin_host.contracts import InvocationRequest
from draft.plugin_host.ownership import require_publication_page

if TYPE_CHECKING:
    from draft.plugin_host.host import HostSession

_CONTRACT = "publication_freshness"


def _encode(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _request_key(snapshot: CommandSnapshot, request: InvocationRequest) -> str:
    plugin = next(item for item in snapshot.plugins if item.plugin_id == request.plugin_id)
    return sha256_bytes(
        _encode(
            {
                "plugin": plugin.plugin_id,
                "package": plugin.digest,
                "command": request.command,
                "arguments": request.arguments,
                "reads": plugin.reads,
                "publishes": plugin.publishes,
                "settings": plugin.settings_file,
                "uses": [(item.name, item.major) for item in plugin.uses],
            }
        ).encode()
    )


def publication_context(host: HostSession, sources: ObservationManifest) -> dict[str, str]:
    snapshot = CommandSnapshot((host.plugin,), host.metadata_page_limit)
    observations = {entry.path.as_posix(): entry.markdown_tree for entry in sources.entries}
    return {
        _CONTRACT: _encode(
            {
                "request": _request_key(snapshot, host.request),
                "observations": observations,
                "queries_verified": not host.unverified_capability_query,
                "queries": [
                    [
                        f"{interface.name}@{interface.major}",
                        scope,
                        status,
                        provider.plugin_id if provider else None,
                        provider.package_digest if provider else None,
                        provider.reads if provider else (),
                    ]
                    for interface, scope, status, provider, _, _ in host.capability_evidence
                ],
            }
        )
    }


def _confirmed_owner(wiki: Path, target: Path) -> tuple[str, str] | None:
    with registry.database() as db:
        if db is None or not registry.has_table(db, "ownership"):
            return None
        row = db.execute(
            "SELECT plugin, operation FROM ownership WHERE wiki=? AND target=?",
            (registry.wiki_identity(wiki), target.as_posix()),
        ).fetchone()
        if row is None:
            return None
        return str(row["plugin"]), str(row["operation"])


def _current_queries(
    wiki: Path, snapshot: CommandSnapshot, request: InvocationRequest, value: object
) -> bool:
    if not isinstance(value, list):
        return False
    plugin = next(item for item in snapshot.plugins if item.plugin_id == request.plugin_id)
    for record in cast(list[object], value):
        if not isinstance(record, list) or len(cast(list[object], record)) != 6:
            return False
        interface, scope, status, provider, digest, reads = cast(list[object], record)
        if not isinstance(interface, str) or not isinstance(scope, str):
            return False
        resolution = resolve_query(
            wiki, plugin, parse_interface_argument(interface), scope, installed=snapshot.plugins
        )
        chosen = resolution.selected
        if resolution.status != status:
            return False
        if (
            chosen.plugin_id if chosen else None,
            chosen.package_digest if chosen else None,
            list(chosen.reads) if chosen else [],
        ) != (provider, digest, reads):
            return False
    return True


def read_current_publication(
    wiki: Path, target: Path, snapshot: CommandSnapshot, request: InvocationRequest
) -> tuple[str, str] | None:
    if read_lock(wiki) is not None:
        raise DraftError("plugin.derived_unconfirmed", target)
    owner = _confirmed_owner(wiki, target)
    if owner is None or owner[0] != request.plugin_id:
        return None
    journal = read_settled_journal(wiki, owner[1])
    if (
        journal is None
        or journal.kind is not OperationKind.PLUGIN_PUBLISH
        or journal.phase is not OperationPhase.COMPLETED
        or journal.metadata.get("plugin_id") != request.plugin_id
    ):
        return None
    target_write = next(
        (m for m in journal.mutations if m.path == target and m.kind is MutationKind.WRITE), None
    )
    if target_write is None or target_write.after_sha256 is None:
        return None
    try:
        evidence: object = json.loads(journal.metadata.get(_CONTRACT, "null"))
    except (ValueError, RecursionError):
        return None
    if not isinstance(evidence, dict):
        return None
    fields = cast(dict[str, object], evidence)
    if fields.get("queries_verified") is not True or fields.get("request") != _request_key(
        snapshot, request
    ):
        return None
    expected = fields.get("observations")
    if not isinstance(expected, dict) or not _current_queries(
        wiki, snapshot, request, fields.get("queries")
    ):
        return None
    proof = cast(dict[str, object], expected)
    sources: list[Observation] = []
    for relative, projection in proof.items():
        entry = journal.observations.for_path(Path(relative))
        if entry is None or type(projection) is not bool:
            return None
        if projection:
            members = entry.member_types
            if target_write.before_sha256 is None and entry.path == target.parent:
                members = (*members, (target.name, "file"))
            entry = markdown_tree_observation(entry.path, members)
        sources.append(entry)
    manifest = ObservationManifest(tuple(sources))
    probe = FilesystemObservationProbe(wiki)
    if verify_observations(probe, manifest):
        return None
    if probe.observe(target).sha256 != target_write.after_sha256:
        return None
    body = require_publication_page(wiki, target, target_write.after_sha256, owner[1]).decode(
        "utf-8"
    )
    if (
        verify_observations(probe, manifest)
        or read_lock(wiki) is not None
        or _confirmed_owner(wiki, target) != owner
    ):
        return None
    if read_marker(wiki).page_protocol is WikiPageProtocol.YAML:
        parsed = parse_frontmatter(body, target)
        if parsed.body_start is None:
            return None
        body = body[parsed.body_start :]
    marker = f"<!-- draft:publication:{owner[1]} -->"
    return owner[1], "".join(
        line for line in body.splitlines(keepends=True) if line.strip() != marker
    )
