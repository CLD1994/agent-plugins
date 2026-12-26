"""能力接口的实验编码；只解析声明，不解释业务或授予权限。"""

from __future__ import annotations

import re
from typing import cast

from draft.errors import DraftError
from draft.plugin_host.contracts import CapabilityInterface, ProvidedCapability
from draft.plugin_host.manifest import PluginManifest


def parse_interface(name: object, major: object) -> CapabilityInterface:
    if (
        not isinstance(name, str)
        or len(name) > 128
        or re.fullmatch(r"[a-z][a-z0-9]*(?:[.-][a-z0-9]+)*", name) is None
        or type(major) is not int
        or not 1 <= major <= 2**31 - 1
    ):
        raise DraftError("plugin.capability_invalid")
    return CapabilityInterface(name, major)


def parse_interface_argument(value: str) -> CapabilityInterface:
    name, separator, version = value.rpartition("@")
    if not separator or re.fullmatch(r"[1-9][0-9]{0,9}", version) is None:
        raise DraftError("plugin.capability_invalid")
    return parse_interface(name, int(version))


def parse_capability_declarations(
    uses: object, provides: object, manifest: PluginManifest
) -> tuple[tuple[CapabilityInterface, ...], tuple[ProvidedCapability, ...]]:
    def records(value: object, fields: set[str]) -> list[dict[str, object]]:
        if not isinstance(value, list):
            raise DraftError("plugin.capability_invalid")
        result: list[dict[str, object]] = []
        for item in cast(list[object], value):
            if not isinstance(item, dict) or set(cast(dict[str, object], item)) != fields:
                raise DraftError("plugin.capability_invalid")
            result.append(cast(dict[str, object], item))
        return result

    required = tuple(
        parse_interface(item["name"], item["major"]) for item in records(uses, {"name", "major"})
    )
    offered: list[ProvidedCapability] = []
    for item in records(provides, {"name", "major", "command"}):
        interface = parse_interface(item["name"], item["major"])
        command = item["command"]
        if not isinstance(command, str) or not any(
            entry.name == command for entry in manifest.commands
        ):
            raise DraftError("plugin.capability_invalid")
        offered.append(ProvidedCapability(interface, command))
    if len(set(required)) != len(required) or len({item.interface for item in offered}) != len(
        offered
    ):
        raise DraftError("plugin.capability_invalid")
    return required, tuple(offered)
