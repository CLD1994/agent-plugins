"""签名包内能力声明的纯解析边界。"""

from __future__ import annotations

import json

import pytest

from draft.errors import DraftError
from draft.plugin_host.capability_declarations import parse_interface_argument
from draft.plugin_host.contracts import CapabilityInterface, ProvidedCapability
from draft.plugin_host.manifest import parse_manifest
from draft.plugin_host.package import read_runtime


def declaration(uses: object, provides: object) -> bytes:
    return json.dumps(
        {
            "interface": "1.0",
            "name": "source",
            "version": "0.1.0",
            "commands": [{"name": "query", "summary": "能力查询", "arguments": [], "effects": []}],
            "runtime": {
                "abi": "draft_experimental_1",
                "required_capabilities": ["pages.read"],
                "subscriptions": [],
                "notification": None,
                "uses": uses,
                "provides": provides,
            },
        }
    ).encode()


def test_independent_interface_major_and_command_are_preserved() -> None:
    body = declaration(
        [{"name": "example.lookup", "major": 2}],
        [{"name": "other-capability", "major": major, "command": "query"} for major in (1, 2)],
    )
    parsed = read_runtime(body, parse_manifest(body))
    assert parsed.uses == (CapabilityInterface("example.lookup", 2),)
    assert parsed.provides == tuple(
        ProvidedCapability(CapabilityInterface("other-capability", major), "query")
        for major in (1, 2)
    )


@pytest.mark.parametrize("major", [0, -1, True, False, "1", 1.0, None, 2**31])
@pytest.mark.parametrize("field", ["uses", "provides"])
def test_invalid_major_is_not_coerced(major: object, field: str) -> None:
    item = {"name": "example.lookup", "major": major}
    if field == "provides":
        item["command"] = "query"
    body = declaration([item] if field == "uses" else [], [item] if field == "provides" else [])
    with pytest.raises(DraftError) as raised:
        read_runtime(body, parse_manifest(body))
    assert raised.value.code == "plugin.capability_invalid"


@pytest.mark.parametrize(
    "uses",
    [
        None,
        {},
        [None],
        [{}],
        [{"name": "example.lookup"}],
        [{"name": "Example.lookup", "major": 1}],
        [{"name": "example..lookup", "major": 1}],
        [{"name": "", "major": 1}],
        [{"name": "x" * 129, "major": 1}],
        [{"name": "example.lookup", "major": 1, "unexpected": True}],
        [{"name": "example.lookup", "major": 1}] * 2,
    ],
)
def test_invalid_use_declaration_is_rejected(uses: object) -> None:
    body = declaration(uses, [])
    with pytest.raises(DraftError) as raised:
        read_runtime(body, parse_manifest(body))
    assert raised.value.code == "plugin.capability_invalid"


@pytest.mark.parametrize(
    "provides",
    [
        {},
        [None],
        [{"name": "example.lookup", "major": 1}],
        [{"name": "example.lookup", "major": 1, "command": None}],
        [{"name": "example.lookup", "major": 1, "command": "undeclared"}],
        [{"name": "example.lookup", "major": 1, "command": "query"}] * 2,
    ],
)
def test_invalid_provide_declaration_is_rejected(provides: object) -> None:
    body = declaration([], provides)
    with pytest.raises(DraftError) as raised:
        read_runtime(body, parse_manifest(body))
    assert raised.value.code == "plugin.capability_invalid"


@pytest.mark.parametrize(
    "value",
    [
        "example.lookup",
        "@1",
        "Example@1",
        "example@0",
        "example@01",
        "example@-1",
        "example@1.0",
        "example@2147483648",
        "example@99999999999",
        "example@1\n",
    ],
)
def test_invalid_management_argument_is_rejected(value: str) -> None:
    with pytest.raises(DraftError) as raised:
        parse_interface_argument(value)
    assert raised.value.code == "plugin.capability_invalid"


@pytest.mark.parametrize("major", [1, 2**31 - 1])
def test_management_argument_keeps_exact_major(major: int) -> None:
    assert parse_interface_argument(f"example.lookup@{major}") == CapabilityInterface(
        "example.lookup", major
    )
