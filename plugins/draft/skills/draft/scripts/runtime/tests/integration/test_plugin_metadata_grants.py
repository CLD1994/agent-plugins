"""用签名模块验证本机授权，不以调用准入替代字段写入验收。"""

from __future__ import annotations

import json
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

from tests.integration.plugin_support import FIXTURE, cli, manage, result


def build_package(tmp_path: Path, capabilities: list[str]) -> Path:
    wat = tmp_path / "noop.wat"
    wat.write_text('(module (func (export "run") (result i32) i32.const 0))')
    declaration = json.loads((FIXTURE / "manifest.json").read_text())
    declaration["commands"][0]["arguments"] = []
    declaration["runtime"].update(
        required_capabilities=capabilities, subscriptions=[], notification=None
    )
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps(declaration))
    package = tmp_path / "package"
    subprocess.run(
        [
            sys.executable,
            str(FIXTURE / "build.py"),
            str(package),
            "--wat",
            str(wat),
            "--manifest",
            str(manifest),
        ],
        check=True,
        capture_output=True,
    )
    return package


def denied(tmp_path: Path, root: Path, *args: str, code: str) -> None:
    reply = cli(tmp_path, "plugin", *args, "--root", str(root), "--experimental", no_wasm=True)
    assert reply.returncode != 0
    assert json.loads(reply.stdout)["error"]["code"] == code


def invoke_arguments(plugin: str) -> tuple[str, ...]:
    return ("invoke", plugin, "refresh", "--arguments", "{}", "--invocation-id", uuid.uuid4().hex)


@pytest.mark.parametrize("read_first", [True, False])
def test_each_permission_is_required_and_uninstall_does_not_carry_grants(
    tmp_path: Path, read_first: bool
) -> None:
    root = tmp_path / "wiki"
    result(tmp_path, "init", str(root))
    package = build_package(tmp_path, ["pages.read", "pages.metadata.write"])
    installation = ("install", str(package), "--publisher-key", str(package / "publisher.pub"))
    plugin = manage(tmp_path, root, *installation)["plugin_id"]
    manage(tmp_path, root, "enable", plugin)
    grants = [("--read", "pages"), ("--write-metadata", "pages/a.md")]
    if not read_first:
        grants.reverse()
    denied(tmp_path, root, *invoke_arguments(plugin), code="plugin.permission_denied")
    manage(tmp_path, root, "grant", plugin, *grants[0])
    denied(tmp_path, root, *invoke_arguments(plugin), code="plugin.permission_denied")
    manage(tmp_path, root, "grant", plugin, *grants[1])
    assert manage(tmp_path, root, *invoke_arguments(plugin))["status"] == "completed"
    manage(tmp_path, root, "disable", plugin)
    denied(tmp_path, root, *invoke_arguments(plugin), code="plugin.disabled")
    manage(tmp_path, root, "enable", plugin)
    assert manage(tmp_path, root, *invoke_arguments(plugin))["status"] == "completed"
    manage(tmp_path, root, "revoke", plugin)
    manage(tmp_path, root, "grant", plugin, "--read", "pages")
    denied(tmp_path, root, *invoke_arguments(plugin), code="plugin.permission_denied")
    manage(tmp_path, root, "grant", plugin, "--write-metadata", "pages/a.md")
    manage(tmp_path, root, "uninstall", plugin)
    assert manage(tmp_path, root, *installation)["plugin_id"] == plugin
    manage(tmp_path, root, "enable", plugin)
    manage(tmp_path, root, "grant", plugin, "--read", "pages")
    denied(tmp_path, root, *invoke_arguments(plugin), code="plugin.permission_denied")


def test_grant_cannot_expand_signed_declaration(tmp_path: Path) -> None:
    root = tmp_path / "wiki"
    result(tmp_path, "init", str(root))
    package = build_package(tmp_path, ["pages.read"])
    plugin = manage(
        tmp_path, root, "install", str(package), "--publisher-key", str(package / "publisher.pub")
    )["plugin_id"]
    manage(tmp_path, root, "enable", plugin)
    denied(
        tmp_path,
        root,
        "grant",
        plugin,
        "--read",
        "pages",
        "--write-metadata",
        "pages/a.md",
        code="plugin.permission_denied",
    )
    denied(tmp_path, root, *invoke_arguments(plugin), code="plugin.permission_denied")
