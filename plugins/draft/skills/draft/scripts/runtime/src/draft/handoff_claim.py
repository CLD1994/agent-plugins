"""回收条目的单次外部交接认领，与处理该条目的扩展无关。"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from typing import cast

HANDOFF_CLAIM = "handoff_claim"
_ID = re.compile("[0-9a-f]{32}")
_SHA = re.compile("[0-9a-f]{64}")


@dataclass(frozen=True)
class HandoffClaim:
    attempt: str
    caller: str
    invocation: str
    package_sha256: str
    payload_sha256: str

    def encode(self) -> str:
        return json.dumps(asdict(self), sort_keys=True, separators=(",", ":"))


def read_handoff_claim(metadata: Mapping[str, str]) -> HandoffClaim | None:
    raw = metadata.get(HANDOFF_CLAIM)
    if raw is None:
        return None
    value: object = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError("invalid handoff claim")
    entry = cast(dict[str, object], value)
    if set(entry) != {"attempt", "caller", "invocation", "package_sha256", "payload_sha256"}:
        raise ValueError("invalid handoff claim")
    for key in ("attempt", "invocation", "package_sha256", "payload_sha256"):
        pattern = _ID if key in ("attempt", "invocation") else _SHA
        item = entry[key]
        if not isinstance(item, str) or not pattern.fullmatch(item):
            raise ValueError("invalid handoff claim identity")
    caller = entry["caller"]
    if not isinstance(caller, str) or not caller or len(caller) > 255:
        raise ValueError("invalid handoff claim caller")
    claim = HandoffClaim(**cast(dict[str, str], entry))
    if claim.encode() != raw:
        raise ValueError("noncanonical handoff claim")
    return claim
