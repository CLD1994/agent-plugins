"""发布日志记录实际读集与能力查询依据。"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from draft.observations import ObservationManifest
from draft.operations import sha256_bytes
from draft.plugin_host.command_scope import CommandSnapshot
from draft.plugin_host.contracts import InvocationRequest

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
