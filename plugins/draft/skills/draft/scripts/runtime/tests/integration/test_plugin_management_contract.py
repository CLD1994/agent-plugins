"""维护者的明确批准、派生页归属和同身份升级。"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

from tests.integration.plugin_support import FIXTURE, cli, enable, manage, result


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


def _invoke(tmp: Path, root: Path, plugin: str, identifier: str, *extra: str):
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
        "--root",
        str(root),
        "--experimental",
        *extra,
    )


def test_takeover_is_bound_to_the_approved_bytes(tmp_path: Path) -> None:
    root = tmp_path / "wiki"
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
    plugin = manage(
        tmp_path, root, "install", str(package), "--publisher-key", str(package / "publisher.pub")
    )["plugin_id"]
    enable(tmp_path, root, plugin)
    refused = _invoke(tmp_path, root, plugin, "1")
    assert json.loads(refused.stdout)["error"] == "plugin.target_unowned"
    changed = _invoke(
        tmp_path, root, plugin, "2", "--take-over", "pages/count.md", "--expect-sha256", "0" * 64
    )
    assert json.loads(changed.stdout)["error"] == "plugin.takeover_changed"
    assert target.read_bytes() == original
    approved = _invoke(
        tmp_path,
        root,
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
        tmp_path, root, plugin, "3", "--take-over", "pages/count.md", "--expect-sha256", "0" * 64
    )
    assert json.loads(different.stdout)["error"]["code"] == "plugin.invocation_conflict"
    assert target.read_bytes() == updated


def test_approved_upgrade_keeps_scope_and_rollback_keeps_revocation(tmp_path: Path) -> None:
    root = tmp_path / "wiki"
    result(tmp_path, "init", str(root), "--experimental-yaml")
    target = ("--root", str(root), "--experimental")
    old = _pack(tmp_path, "0.1.0")
    new = _pack(tmp_path, "0.1.1")
    old_args = (str(old), "--publisher-key", str(old / "publisher.pub"))
    new_args = (str(new), "--publisher-key", str(new / "publisher.pub"))
    old_install = manage(tmp_path, root, "install", *old_args)
    plugin = old_install["plugin_id"]
    enable(tmp_path, root, plugin)
    explicit = cli(tmp_path, "plugin", "install", *new_args, *target)
    assert json.loads(explicit.stdout)["error"]["code"] == "plugin.upgrade_unverified"
    omitted = cli(tmp_path, "plugin", "install", *new_args, "--upgrade", *target)
    assert json.loads(omitted.stdout)["error"]["code"] == "plugin.source_invalid"
    updated = manage(
        tmp_path,
        root,
        "install",
        *new_args,
        "--upgrade",
        "--expect-installed",
        old_install["digest"],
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
        *target,
    )
    assert json.loads(stale.stdout)["error"]["code"] == "plugin.upgrade_unverified"
    allowed = _invoke(tmp_path, root, plugin, "5")
    assert allowed.returncode == 0, allowed.stdout + allowed.stderr
    manage(tmp_path, root, "revoke", plugin)
    restored = manage(
        tmp_path, root, "install", *old_args, "--upgrade", "--expect-installed", updated["digest"]
    )
    assert restored["plugin_id"] == plugin
    denied = _invoke(tmp_path, root, plugin, "6")
    assert json.loads(denied.stdout)["error"]["code"] == "plugin.permission_denied"
