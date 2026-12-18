"""同一核心操作内暂存经授权的域事件。"""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from draft.errors import DraftError
from draft.plugin_host.capability_declarations import parse_interface_argument
from draft.plugin_host.contracts import MAX_PAGES, Capability, InstalledPlugin
from draft.plugin_host.paths import permits_read, validate_relative

if TYPE_CHECKING:
    from draft.plugin_host.host import HostSession


@dataclass(frozen=True, order=True)
class DomainNotice:
    kind: str
    path: str
    operation_id: str


_sink: ContextVar[set[DomainNotice] | None] = ContextVar("domain_notices", default=None)


@contextmanager
def collect_domain_notices() -> Generator[set[DomainNotice], None, None]:
    emitted: set[DomainNotice] = set()
    token = _sink.set(emitted)
    try:
        yield emitted
    finally:
        _sink.reset(token)


def allowed_names(plugin: InstalledPlugin) -> frozenset[str]:
    return frozenset(
        f"{interface.name}@{interface.major}"
        for interface in plugin.runtime.publishes_notices
        if interface in plugin.provides
    )


def emit_notice(host: HostSession, kind: str, path: str) -> int:
    parse_interface_argument(kind)
    authority = host.authorize(Capability.READ)
    source = validate_relative(path)
    matching = {item["operation_id"] for item in host.request.notices if item["path"] == path}
    sink = _sink.get()
    if (
        sink is None
        or len(matching) != 1
        or kind not in allowed_names(authority)
        or not permits_read(authority.reads, source)
        or not (
            source in host.metadata_reads
            or (source in host.observations and host.observations[source].sha256 is not None)
        )
    ):
        raise DraftError("plugin.notice_permission_denied", Path(path))
    if len(sink) >= MAX_PAGES:
        raise DraftError("plugin.resource_limit")
    sink.add(DomainNotice(kind, path, matching.pop()))
    return 0
