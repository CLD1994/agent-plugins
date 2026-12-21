"""维护者的明确批准、派生页归属和同身份升级。"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

from tests.integration.plugin_support import FIXTURE, cli, result


def _pack(tmp: Path, version: str) -> Path:
    package = tmp / f"version-{version}"
    manifest = tmp / f"manifest-{version}.json"
    contents = json.loads((FIXTURE / "manifest.json").read_text())
    contents["version"] = version
    manifest.write_text(json.dumps(contents))
    subprocess.run(
        [sys.executable, str(FIXTURE / "build.py"), str(package), "--manifest", str(manifest)],
        check=True,
        capture_output=True,
        timeout=30,
    )
    return package


@pytest.fixture(params=("formal", "experimental"))
def management_channel(request: pytest.FixtureRequest) -> tuple[str, ...]:
    if request.param == "formal":
        request.getfixturevalue("formal_plugin_packages")
        return ()
    return ("--experimental",)


def _enable(tmp: Path, plugin: str, target: tuple[str, ...]) -> None:
    result(tmp, "plugin", "enable", plugin, *target)
    result(
        tmp, "plugin", "grant", plugin, "--read", "pages", "--publish", "pages/count.md", *target
    )


def _invoke(tmp: Path, target: tuple[str, ...], plugin: str, identifier: str, *extra: str):
    return cli(
        tmp,
        "plugin",
        "invoke",
        plugin,
        "refresh",
        "--arguments",
        '{"topic":"pages","target":"pages/count.md"}',
        "--invocation-id",
        identifier * 32,
        *target,
        *extra,
    )


def test_takeover_is_bound_to_the_approved_bytes(
    tmp_path: Path, management_channel: tuple[str, ...]
) -> None:
    root = tmp_path / "wiki"
    scope = ("--root", str(root), *management_channel)
    result(tmp_path, "init", str(root), "--experimental-yaml")
    result(
        tmp_path,
        "create",
        "pages/count.md",
        "--title",
        "User note",
        "--status",
        "proposed",
        "--root",
        str(root),
    )
    result(tmp_path, "status", "set", "pages/count.md", "confirmed", "--root", str(root))
    target = root / "pages/count.md"
    original = target.read_bytes()
    package = _pack(tmp_path, "0.1.0")
    plugin = result(
        tmp_path,
        "plugin",
        "install",
        str(package),
        "--publisher-key",
        str(package / "publisher.pub"),
        *scope,
    )["plugin_id"]
    _enable(tmp_path, plugin, scope)
    refused = _invoke(tmp_path, scope, plugin, "1")
    assert json.loads(refused.stdout)["error"] == "plugin.target_unowned"
    changed = _invoke(
        tmp_path, scope, plugin, "2", "--take-over", "pages/count.md", "--expect-sha256", "0" * 64
    )
    assert json.loads(changed.stdout)["error"] == "plugin.takeover_changed"
    assert target.read_bytes() == original
    approved = _invoke(
        tmp_path,
        scope,
        plugin,
        "3",
        "--take-over",
        "pages/count.md",
        "--expect-sha256",
        hashlib.sha256(original).hexdigest(),
    )
    assert approved.returncode == 0, approved.stdout + approved.stderr
    old_header = original.split(b"---", 2)[1]
    updated = target.read_bytes()
    assert updated.split(b"---", 2)[1] == old_header
    assert b"# User note" in updated and updated != original
    different = _invoke(
        tmp_path, scope, plugin, "3", "--take-over", "pages/count.md", "--expect-sha256", "0" * 64
    )
    assert json.loads(different.stdout)["error"]["code"] == "plugin.invocation_conflict"
    assert target.read_bytes() == updated


def test_approved_upgrade_keeps_scope_and_rollback_keeps_revocation(
    tmp_path: Path, management_channel: tuple[str, ...]
) -> None:
    root = tmp_path / "wiki"
    scope = ("--root", str(root), *management_channel)
    result(tmp_path, "init", str(root), "--experimental-yaml")
    old = _pack(tmp_path, "0.1.0")
    new = _pack(tmp_path, "0.1.1")
    old_args = (str(old), "--publisher-key", str(old / "publisher.pub"))
    new_args = (str(new), "--publisher-key", str(new / "publisher.pub"))
    old_install = result(tmp_path, "plugin", "install", *old_args, *scope)
    plugin = old_install["plugin_id"]
    _enable(tmp_path, plugin, scope)
    explicit = cli(tmp_path, "plugin", "install", *new_args, *scope)
    assert json.loads(explicit.stdout)["error"]["code"] == "plugin.upgrade_unverified"
    omitted = cli(tmp_path, "plugin", "install", *new_args, "--upgrade", *scope)
    assert json.loads(omitted.stdout)["error"]["code"] == "plugin.source_invalid"
    updated = result(
        tmp_path,
        "plugin",
        "install",
        *new_args,
        "--upgrade",
        "--expect-installed",
        old_install["digest"],
        *scope,
    )
    assert updated["plugin_id"] == plugin
    third = _pack(tmp_path, "0.1.2")
    stale = cli(
        tmp_path,
        "plugin",
        "install",
        str(third),
        "--publisher-key",
        str(third / "publisher.pub"),
        "--upgrade",
        "--expect-installed",
        old_install["digest"],
        *scope,
    )
    assert json.loads(stale.stdout)["error"]["code"] == "plugin.upgrade_unverified"
    allowed = _invoke(tmp_path, scope, plugin, "5")
    assert allowed.returncode == 0, allowed.stdout + allowed.stderr
    result(tmp_path, "plugin", "revoke", plugin, *scope)
    restored = result(
        tmp_path,
        "plugin",
        "install",
        *old_args,
        "--upgrade",
        "--expect-installed",
        updated["digest"],
        *scope,
    )
    assert restored["plugin_id"] == plugin
    denied = _invoke(tmp_path, scope, plugin, "6")
    assert json.loads(denied.stdout)["error"]["code"] == "plugin.permission_denied"
