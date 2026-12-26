"""从 wheel 和冷 uv 缓存通过安装入口运行参考插件。"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Any

import pytest

from tests.integration.capability_support import build_capability_package
from tests.support.paths import RUNTIME_ROOT


@pytest.mark.network
def test_installed_wheel_runs_counter_without_source_tree(tmp_path: Path) -> None:
    wheelhouse = tmp_path / "dist"
    built = subprocess.run(
        ["uv", "build", "--wheel", "--out-dir", str(wheelhouse), str(RUNTIME_ROOT)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert built.returncode == 0, built.stdout + built.stderr
    (wheel,) = wheelhouse.glob("draft_runtime-*.whl")
    fixture = RUNTIME_ROOT / "tests" / "fixtures" / "plugin_host" / "counter"
    package = tmp_path / "counter"
    subprocess.run(
        [sys.executable, str(fixture / "build.py"), str(package)],
        check=True,
        capture_output=True,
        timeout=30,
    )
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in ("VIRTUAL_ENV", "PYTHONPATH", "DRAFT_ROOT", "UV_PROJECT_ENVIRONMENT")
    }
    env["XDG_STATE_HOME"] = str(tmp_path / "machine-state")
    prefix = [
        "uvx",
        "--isolated",
        "--cache-dir",
        str(tmp_path / "cold-cache"),
        "--from",
        str(wheel),
    ]

    def command(*arguments: str, success: bool = True) -> dict[str, Any]:
        completed = subprocess.run(
            [*prefix, "draft", *arguments, "--json"],
            cwd=tmp_path,
            env=env,
            text=True,
            capture_output=True,
            timeout=120,
        )
        assert (completed.returncode == 0) is success, completed.stdout + completed.stderr
        return json.loads(completed.stdout)

    wiki = tmp_path / "wiki"
    command("init", str(wiki))
    for name in ("a", "b"):
        command(
            "create",
            f"pages/{name}.md",
            "--title",
            name,
            "--status",
            "pending",
            "--root",
            str(wiki),
        )
    plugin_id = command(
        "plugin",
        "install",
        str(package),
        "--publisher-key",
        str(package / "publisher.pub"),
        "--root",
        str(wiki),
        "--experimental",
    )["plugin_id"]
    discovered = command("plugin", "commands", "--root", str(wiki), "--experimental")
    assert discovered["commands"][0]["plugin_id"] == plugin_id
    command("plugin", "enable", plugin_id, "--root", str(wiki), "--experimental")
    rejected = command(
        "plugin",
        "invoke",
        plugin_id,
        "refresh",
        "--arguments",
        '{"topic":"pages","target":"pages/count.md"}',
        "--invocation-id",
        uuid.uuid4().hex,
        "--root",
        str(wiki),
        "--experimental",
        success=False,
    )
    assert rejected["error"]["code"] == "plugin.permission_denied"
    command(
        "plugin",
        "grant",
        plugin_id,
        "--read",
        "pages",
        "--publish",
        "pages/count.md",
        "--root",
        str(wiki),
        "--experimental",
    )
    outcome = command(
        "plugin",
        "invoke",
        plugin_id,
        "refresh",
        "--arguments",
        '{"topic":"pages","target":"pages/count.md"}',
        "--invocation-id",
        uuid.uuid4().hex,
        "--root",
        str(wiki),
        "--experimental",
    )
    assert outcome["effects"][0]["status"] == "published"
    assert (wiki / "pages/count.md").read_text().endswith("2\n")
    command("create", "pages/c.md", "--title", "C", "--status", "pending", "--root", str(wiki))
    assert (wiki / "pages/count.md").read_text().endswith("3\n")
    moved = command("move", "pages/c.md", "pages/d.md", "--root", str(wiki))
    assert len(moved["plugin_runs"]) == 1
    removed = command("trash", "pages/d.md", "--root", str(wiki))
    assert (wiki / "pages/count.md").read_text().endswith("2\n")
    retained = command(
        "plugin",
        "handoff-receipt",
        removed["operation_id"],
        "--root",
        str(wiki),
        "--experimental",
    )
    assert retained["status"] == "not_started" and retained["scope"] == "builtin_item"
    assert (
        command(
            "plugin",
            "handoff-receipt",
            removed["operation_id"],
            "--expect",
            json.dumps(retained["lookup"]),
            "--root",
            str(wiki),
            "--experimental",
        )
        == retained
    )
    restored = command("restore", removed["operation_id"], "--root", str(wiki))
    assert len(restored["plugin_runs"]) == 1
    assert (wiki / "pages/count.md").read_text().endswith("3\n")
    # 先缺少发布授权，再补齐授权；已安装的 CLI 从查询入口按现状补办。
    command("plugin", "revoke", plugin_id, "--root", str(wiki), "--experimental")
    command("plugin", "grant", plugin_id, "--read", "pages", "--root", str(wiki), "--experimental")
    deferred = command(
        "create", "pages/e.md", "--title", "E", "--status", "pending", "--root", str(wiki)
    )
    assert deferred["plugin_runs"][0]["error"] == "plugin.permission_denied"
    command("plugin", "commands", "--root", str(wiki), "--experimental")
    assert (wiki / "pages/count.md").read_text().endswith("3\n")
    command(
        "plugin",
        "grant",
        plugin_id,
        "--publish",
        "pages/count.md",
        "--root",
        str(wiki),
        "--experimental",
    )
    maintained = command("query", "page", "pages/a.md", "--root", str(wiki))
    assert maintained["plugin_runs"][0]["status"] == "completed"
    assert maintained["plugin_runs"][0]["notices"] == []
    assert (wiki / "pages/count.md").read_text().endswith("4\n")
    assert "plugin_runs" not in command("query", "page", "pages/a.md", "--root", str(wiki))
    # An existing independently owned destination remains byte-for-byte unchanged.
    command("plugin", "disable", plugin_id, "--root", str(wiki), "--experimental")
    command(
        "create", "pages/user.md", "--title", "用户页面", "--status", "pending", "--root", str(wiki)
    )
    original = (wiki / "pages/user.md").read_bytes()
    command(
        "plugin",
        "grant",
        plugin_id,
        "--publish",
        "pages/user.md",
        "--root",
        str(wiki),
        "--experimental",
    )
    command("plugin", "enable", plugin_id, "--root", str(wiki), "--experimental")
    failure = command(
        "plugin",
        "invoke",
        plugin_id,
        "refresh",
        "--arguments",
        '{"topic":"pages","target":"pages/user.md"}',
        "--invocation-id",
        uuid.uuid4().hex,
        "--root",
        str(wiki),
        "--experimental",
        success=False,
    )
    assert failure["error"] == "plugin.target_unowned"
    assert (wiki / "pages/user.md").read_bytes() == original
    # 普通内容设置从 Wiki 文件读取；复制文件不复制本机安装或读取权限。
    configured_package = tmp_path / "configured-counter"
    subprocess.run(
        [
            sys.executable,
            str(fixture / "build.py"),
            str(configured_package),
            "--wat",
            str(fixture / "settings-counter.wat"),
            "--manifest",
            str(fixture / "settings-manifest.json"),
        ],
        check=True,
        capture_output=True,
        timeout=30,
    )
    configured_root = tmp_path / "configured-wiki"
    command("init", str(configured_root))
    command(
        "create",
        "pages/a.md",
        "--title",
        "A",
        "--status",
        "pending",
        "--root",
        str(configured_root),
    )

    def plugin(root: Path, action: str, *args: str, success: bool = True) -> dict[str, Any]:
        return command(
            "plugin", action, *args, "--root", str(root), "--experimental", success=success
        )

    configured_id = plugin(
        configured_root,
        "install",
        str(configured_package),
        "--publisher-key",
        str(configured_package / "publisher.pub"),
    )["plugin_id"]
    settings = configured_root / "settings/counter.json"
    settings.parent.mkdir()
    settings.write_text(
        json.dumps(
            {
                "version": 1,
                "plugin_id": configured_id,
                "values": {"topic": "pages", "target": "pages/count.md"},
            }
        )
    )
    copied_root = tmp_path / "copied-configured-wiki"
    shutil.copytree(configured_root, copied_root)
    assert plugin(copied_root, "commands")["commands"] == []
    plugin(
        copied_root,
        "install",
        str(configured_package),
        "--publisher-key",
        str(configured_package / "publisher.pub"),
    )
    for candidate in (configured_root, copied_root):
        plugin(candidate, "enable", configured_id)
        plugin(candidate, "grant", configured_id, "--read", "pages", "--publish", "pages/count.md")
        denied = plugin(
            candidate,
            "invoke",
            configured_id,
            "refresh",
            "--arguments",
            "{}",
            "--invocation-id",
            uuid.uuid4().hex,
            success=False,
        )
        assert denied["error"]["code"] == "plugin.permission_denied"
        plugin(candidate, "grant", configured_id, "--settings", "settings/counter.json")
        configured_result = plugin(
            candidate,
            "invoke",
            configured_id,
            "refresh",
            "--arguments",
            "{}",
            "--invocation-id",
            uuid.uuid4().hex,
        )
        assert configured_result["effects"][0]["status"] == "published"
        assert (candidate / "pages/count.md").read_text().endswith("1\n")
        before = settings.read_bytes()
        plugin(candidate, "uninstall", configured_id)
        assert (candidate / "settings/counter.json").read_bytes() == before
        assert plugin(candidate, "receipt", configured_result["invocation_id"]) == configured_result
    # 同一安装包验收独立能力发现；这些样本的 run 会 trap，不能用来声称查询成功。
    capability_root = tmp_path / "capability-wiki"
    command("init", str(capability_root))
    client_package = build_capability_package(tmp_path / "capabilities", "client", uses=(1,))
    client_id = plugin(
        capability_root,
        "install",
        str(client_package),
        "--publisher-key",
        str(client_package / "publisher.pub"),
    )["plugin_id"]
    plugin(capability_root, "enable", client_id)
    plugin(capability_root, "grant", client_id, "--read", "pages", "--use", "example.lookup@1")
    provider_ids: list[str] = []
    for name in ("first", "second"):
        provider_package = build_capability_package(tmp_path / "capabilities", name, provides=(1,))
        provider_id = plugin(
            capability_root,
            "install",
            str(provider_package),
            "--publisher-key",
            str(provider_package / "publisher.pub"),
        )["plugin_id"]
        provider_ids.append(provider_id)
        plugin(capability_root, "enable", provider_id)
        plugin(
            capability_root,
            "grant",
            provider_id,
            "--read",
            "pages",
            "--provide",
            "example.lookup@1",
        )
    ambiguous = plugin(
        capability_root, "capabilities", client_id, "example.lookup@1", "--scope", "pages"
    )
    assert ambiguous["status"] == "ambiguous" and ambiguous["selected"] is None
    assert [item["plugin_id"] for item in ambiguous["providers"]] == sorted(provider_ids)
    plugin(
        capability_root,
        "select-capability",
        client_id,
        "example.lookup@1",
        "--scope",
        "pages",
        "--provider",
        provider_ids[1],
    )
    selected = plugin(
        capability_root, "capabilities", client_id, "example.lookup@1", "--scope", "pages"
    )
    assert selected["status"] == "available"
    assert selected["selected"]["plugin_id"] == provider_ids[1]
    plugin(capability_root, "disable", provider_ids[1])
    unavailable = plugin(
        capability_root, "capabilities", client_id, "example.lookup@1", "--scope", "pages"
    )
    assert unavailable["status"] == "unavailable" and unavailable["selected"] is None
    # The loaded library is the installed wheel, not the checkout's editable package.
    imported = subprocess.run(
        [
            *prefix,
            "python",
            "-c",
            "import draft,wasmtime; print(draft.__file__); print(wasmtime.__file__)",
        ],
        cwd=tmp_path,
        env=env,
        text=True,
        capture_output=True,
        timeout=120,
    )
    assert imported.returncode == 0, imported.stderr
    assert str(RUNTIME_ROOT) not in imported.stdout
    assert "site-packages/draft/" in imported.stdout
    assert "site-packages/wasmtime/" in imported.stdout
