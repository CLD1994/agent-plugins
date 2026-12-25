"""本地签名包：显式信任公钥，验证清单与模块的同一份字节。"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import cast

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from draft.confirmed_changes import ChangeKind
from draft.errors import DraftError
from draft.plugin_host.capability_declarations import (
    parse_capability_declarations,
    parse_interface_argument,
)
from draft.plugin_host.contracts import MAX_MODULE, Capability, PluginABI, RuntimeDeclaration
from draft.plugin_host.manifest import PluginManifest
from draft.plugin_host.settings import parse_declarations


def read_runtime(body: bytes, manifest: PluginManifest) -> RuntimeDeclaration:
    # parse_manifest already rejected duplicate fields and non-JSON constants.
    document = cast(dict[str, object], json.loads(body))
    raw = document.get("runtime")
    if not isinstance(raw, dict):
        raise DraftError("plugin.package_invalid")
    data = cast(dict[str, object], raw)
    if set(data) - {"wiki_settings", "uses", "provides", "publishes_notices", "maintenance"} != {
        "abi",
        "required_capabilities",
        "subscriptions",
        "notification",
    }:
        raise DraftError("plugin.package_invalid")
    try:
        abi = PluginABI(data["abi"])
    except (ValueError, TypeError) as error:
        raise DraftError("plugin.interface_incompatible") from error
    capabilities = data["required_capabilities"]
    subscriptions = data["subscriptions"]
    if not isinstance(capabilities, list) or not isinstance(subscriptions, list):
        raise DraftError("plugin.package_invalid")
    try:
        required = tuple(Capability(item) for item in cast(list[str], capabilities))
    except (ValueError, TypeError) as error:
        raise DraftError("plugin.capability_unsupported") from error
    if (
        Capability.WRITE_METADATA in required or Capability.HANDOFF in required
    ) and Capability.READ not in required:
        raise DraftError("plugin.package_invalid")
    settings = parse_declarations(data.get("wiki_settings", {}))
    if bool(settings) != (Capability.SETTINGS in required):
        raise DraftError("plugin.settings_declaration_invalid")
    names = _notice_names(cast(list[object], subscriptions))
    if len(names) != len(set(names)):
        raise DraftError("plugin.notice_unsupported")
    notification = data["notification"]
    command: str | None = None
    arguments: dict[str, str] = {}
    if notification is not None:
        if not isinstance(notification, dict) or set(cast(dict[str, object], notification)) != {
            "command",
            "arguments",
        }:
            raise DraftError("plugin.package_invalid")
        notice = cast(dict[str, object], notification)
        if not isinstance(notice["command"], str):
            raise DraftError("plugin.package_invalid")
        command = notice["command"]
        arguments = parse_arguments(notice["arguments"])
        validate_arguments(manifest, command, arguments)
    maintenance = data.get("maintenance", False)
    if type(maintenance) is not bool or (maintenance and command is None):
        raise DraftError("plugin.package_invalid")
    if subscriptions and command is None:
        raise DraftError("plugin.package_invalid")
    for entry in manifest.commands:
        if any(arg.type != "string" for arg in entry.arguments):
            raise DraftError("plugin.argument_type_unsupported")
    uses, provides = parse_capability_declarations(
        data.get("uses", []), data.get("provides", []), manifest
    )
    requested_events = _notice_names(data.get("publishes_notices", []), allow_core=False)
    events = tuple(parse_interface_argument(name) for name in requested_events)
    if (
        len(events) != len(set(events))
        or any(interface not in {item.interface for item in provides} for interface in events)
        or (events and (not names or Capability.READ not in required))
    ):
        raise DraftError("plugin.notice_unsupported")
    return RuntimeDeclaration(
        required,
        names,
        command,
        arguments,
        settings,
        uses,
        provides,
        events,
        maintenance,
        abi,
    )


def _notice_names(value: object, *, allow_core: bool = True) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise DraftError("plugin.notice_unsupported")
    names: list[str] = []
    for item in cast(list[object], value):
        if not isinstance(item, str):
            raise DraftError("plugin.notice_unsupported")
        if not allow_core or item not in tuple(ChangeKind):
            try:
                parse_interface_argument(item)
            except DraftError as error:
                raise DraftError("plugin.notice_unsupported") from error
        names.append(item)
    return tuple(names)


def parse_arguments(value: object) -> dict[str, str]:
    if not isinstance(value, dict):
        raise DraftError("plugin.arguments_invalid")
    pairs = cast(dict[object, object], value)
    if any(not isinstance(k, str) or not isinstance(v, str) for k, v in pairs.items()):
        raise DraftError("plugin.arguments_invalid")
    return cast(dict[str, str], value)


def validate_arguments(manifest: PluginManifest, command: str, arguments: dict[str, str]) -> None:
    entry = next((item for item in manifest.commands if item.name == command), None)
    if entry is None:
        raise DraftError("plugin.command_unknown")
    allowed = {arg.name for arg in entry.arguments}
    required = {arg.name for arg in entry.arguments if arg.required}
    if set(arguments) - allowed or required - set(arguments):
        raise DraftError("plugin.arguments_invalid")


def verify_package(manifest: bytes, module: bytes, signature: bytes, key: bytes) -> str:
    if len(key) != 32 or len(signature) != 64 or not module.startswith(b"\0asm"):
        raise DraftError("plugin.package_invalid")
    if len(module) > MAX_MODULE:
        raise DraftError("plugin.package_invalid")
    payload = b"draft-plugin-v1\0" + manifest + b"\0" + module
    try:
        Ed25519PublicKey.from_public_bytes(key).verify(signature, payload)
    except (InvalidSignature, ValueError) as error:
        raise DraftError("plugin.signature_invalid") from error
    return hashlib.sha256(payload).hexdigest()


def read_package_file(path: Path, maximum: int) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise DraftError("plugin.package_invalid")
    try:
        with path.open("rb") as stream:
            body = stream.read(maximum + 1)
    except OSError as error:
        raise DraftError("plugin.package_invalid") from error
    if len(body) > maximum:
        raise DraftError("plugin.package_invalid")
    return body


def read_package(directory: Path, key_path: Path) -> tuple[bytes, bytes, bytes, bytes]:
    return (
        read_package_file(directory / "manifest.json", 65536),
        read_package_file(directory / "module.wasm", MAX_MODULE),
        read_package_file(directory / "signature.ed25519", 64),
        read_package_file(key_path, 32),
    )
