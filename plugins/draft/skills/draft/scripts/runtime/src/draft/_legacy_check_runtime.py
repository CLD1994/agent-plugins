"""Root-bound composition of managed Check while its legacy projection remains in use."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from draft.models import CheckReport


@dataclass(frozen=True)
class LegacyCheckRead:
    """Only the Check discriminator; filters remain in the compatibility projection."""

    query: Literal["check"]


@dataclass(frozen=True)
class _LegacyCheckRuntime:
    _absolute_root: Path

    def read(self, request: LegacyCheckRead) -> CheckReport:
        from draft.checker import check_draft

        # This private typed seam accepts only the already-selected Check request.
        if request.query != "check":
            raise ValueError(f"Unsupported legacy read query: {request.query}")
        return check_draft(self._absolute_root, maintain_index=True)


class RuntimeFactory:
    """Bind a root authenticated by the existing selector, without reselecting it."""

    @staticmethod
    def for_root(root: Path) -> _LegacyCheckRuntime:
        return _LegacyCheckRuntime(root)
