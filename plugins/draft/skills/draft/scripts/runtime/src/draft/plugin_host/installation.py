"""安装来源固定、信任交接与独立查证。"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict
from pathlib import Path
from typing import cast

from draft.errors import DraftError
from draft.plugin_host import registry
from draft.plugin_host.call_record_files import CALL_ID, create_record, read_record, record_path
from draft.plugin_host.contracts import PluginABI
from draft.plugin_host.install_sources import RemoteSource, fetch_budget
from draft.plugin_host.package import read_package, read_package_file


def _resolution(record: dict[str, object], fingerprint: str | None = None) -> dict[str, str]:
    value = record.get("source")
    if set(record) != {"fingerprint", "source"} or not isinstance(value, dict):
        raise DraftError("plugin.state_invalid")
    if fingerprint is not None and record["fingerprint"] != fingerprint:
        raise DraftError("plugin.install_request_changed")
    if not all(
        isinstance(k, str) and isinstance(v, str)
        for k, v in cast(dict[object, object], value).items()
    ):
        raise DraftError("plugin.state_invalid")
    return cast(dict[str, str], value)


def _pin(
    directory: Path,
    path: Path,
    fingerprint: str,
    source: dict[str, str],
) -> dict[str, object]:
    record: dict[str, object] = {"fingerprint": fingerprint, "source": source}
    if create_record(directory, path, record):
        return record
    previous = read_record(path, max_bytes=32768)
    if previous is None:
        raise DraftError("plugin.state_invalid")
    return previous


def inspect_install(wiki: Path, request_id: str) -> dict[str, object]:
    identity = registry.wiki_identity(wiki)
    path = record_path(registry.state_directory(), identity, "install-sources", request_id)
    receipt = registry.read_install_receipt(identity, request_id)
    if receipt is not None:
        return receipt[1]
    pinned = read_record(path, max_bytes=32768)
    return {
        "result_type": "plugin_install_receipt",
        "install_id": request_id,
        "status": "unconfirmed" if pinned is not None else "not_recorded",
        **({"source": _resolution(pinned)} if pinned is not None else {}),
    }


def install(
    wiki: Path,
    package: Path | RemoteSource,
    key_path: Path,
    *,
    upgrade: bool,
    request_id: str | None,
    expected: str | None,
    abi: PluginABI = PluginABI.EXPERIMENTAL,
) -> dict[str, object]:
    identity = registry.wiki_identity(wiki)
    if request_id is not None and not CALL_ID.fullmatch(request_id):
        raise DraftError("plugin.invocation_invalid")
    if upgrade != (expected is not None) or (
        expected is not None and not re.fullmatch("[0-9a-f]{64}", expected)
    ):
        raise DraftError("plugin.source_invalid")
    scope = abi.encode() + b"\0" if abi is PluginABI.FORMAL else b""
    if isinstance(package, Path):
        content = read_package(package, key_path)
        registry.require_wiki_identity(wiki, identity)
        fingerprint = hashlib.sha256(
            scope
            + json.dumps([str(package.resolve()), upgrade, expected]).encode()
            + b"".join(hashlib.sha256(part).digest() for part in content)
        ).hexdigest()
        if request_id is not None:
            directory = registry.state_directory()
            path = record_path(directory, identity, "install-sources", request_id)
            _resolution(_pin(directory, path, fingerprint, {"kind": "local"}), fingerprint)
        return registry.install_package(
            wiki,
            content,
            identity=identity,
            allow_upgrade=upgrade,
            expected=expected,
            request_id=request_id,
            fingerprint=fingerprint,
            abi=abi,
        )
    if request_id is None:
        raise DraftError("plugin.source_invalid")
    key = read_package_file(key_path, 32)
    if len(key) != 32:
        raise DraftError("plugin.package_invalid")
    fingerprint = hashlib.sha256(
        scope + json.dumps([asdict(package), upgrade, expected], sort_keys=True).encode() + key
    ).hexdigest()
    directory = registry.state_directory()
    path = record_path(directory, identity, "install-sources", request_id)
    receipt = registry.read_install_receipt(identity, request_id)
    if receipt is not None:
        if receipt[0] != fingerprint:
            raise DraftError("plugin.install_request_changed")
        registry.require_wiki_identity(wiki, identity)
        return receipt[1]
    with fetch_budget():
        record = read_record(path, max_bytes=32768)
        if record is None:
            resolved = {**asdict(package), **package.resolve()}
            record = _pin(directory, path, fingerprint, resolved)
        source = _resolution(record, fingerprint)
        payload = package.read({k: v for k, v in source.items() if k not in asdict(package)})
    registry.require_wiki_identity(wiki, identity)
    return registry.install_package(
        wiki,
        (*payload, key),
        identity=identity,
        allow_upgrade=upgrade,
        expected=expected,
        request_id=request_id,
        fingerprint=fingerprint,
        source=source,
        abi=abi,
    )
