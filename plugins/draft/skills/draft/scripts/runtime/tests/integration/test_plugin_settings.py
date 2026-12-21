"""普通内容设置经真实 CLI 授权，只通过 Wasm 的自身设置接口读取。"""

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

from tests.integration.plugin_support import FIXTURE, cli, manage, result

pytestmark = pytest.mark.usefixtures("formal_plugin_packages")


def write_settings(root: Path, plugin_id: str, *, target: str = "pages/count.md") -> Path:
    path = root / "settings/counter.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(
        json.dumps(
            {"version": 1, "plugin_id": plugin_id, "values": {"topic": "pages", "target": target}}
        )
    )
    return path


@pytest.fixture
def configured(tmp_path: Path) -> tuple[Path, Path, str]:
    root = tmp_path / "wiki"
    result(tmp_path, "init", str(root), "--experimental-yaml")
    result(
        tmp_path, "create", "pages/a.md", "--title", "A", "--status", "pending", "--root", str(root)
    )
    package = tmp_path / "package"
    subprocess.run(
        [
            sys.executable,
            str(FIXTURE / "build.py"),
            str(package),
            "--wat",
            str(FIXTURE / "settings-counter.wat"),
            "--manifest",
            str(FIXTURE / "settings-manifest.json"),
        ],
        check=True,
        capture_output=True,
        timeout=30,
    )
    plugin_id = manage(
        tmp_path, root, "install", str(package), "--publisher-key", str(package / "publisher.pub")
    )["plugin_id"]
    write_settings(root, plugin_id)
    return root, package, plugin_id


def run_configured(
    machine: Path, root: Path, plugin_id: str, *, no_wasm: bool = False
) -> tuple[int, dict[str, Any]]:
    completed = cli(
        machine,
        "plugin",
        "invoke",
        plugin_id,
        "refresh",
        "--arguments",
        "{}",
        "--invocation-id",
        uuid.uuid4().hex,
        "--root",
        str(root),
        "--experimental",
        no_wasm=no_wasm,
    )
    assert not completed.stderr, completed.stderr
    return completed.returncode, json.loads(completed.stdout)


def grant_settings(machine: Path, root: Path, plugin_id: str) -> None:
    manage(
        machine,
        root,
        "grant",
        plugin_id,
        "--read",
        "pages",
        "--publish",
        "pages/count.md",
        "--settings",
        "settings/counter.json",
    )


def test_copied_settings_need_fresh_install_enable_and_authorization(
    tmp_path: Path, configured: tuple[Path, Path, str]
) -> None:
    root, package, plugin_id = configured
    grant_settings(tmp_path, root, plugin_id)
    manage(tmp_path, root, "enable", plugin_id)
    another_machine = tmp_path / "another-machine"
    another_machine.mkdir()
    copied = another_machine / "wiki"
    shutil.copytree(root, copied)
    original_settings = (root / "settings/counter.json").read_bytes()
    assert (copied / "settings/counter.json").read_bytes() == original_settings
    assert str(tmp_path).encode() not in original_settings
    assert (package / "publisher.pub").read_bytes() not in original_settings
    assert not (copied / "registry.sqlite3").exists()
    assert (
        result(
            another_machine,
            "plugin",
            "commands",
            "--root",
            str(copied),
            "--experimental",
            no_wasm=True,
        )["commands"]
        == []
    )
    code, denied = run_configured(another_machine, copied, plugin_id, no_wasm=True)
    assert code != 0 and denied["error"]["code"] == "plugin.not_installed"
    manage(
        another_machine,
        copied,
        "install",
        str(package),
        "--publisher-key",
        str(package / "publisher.pub"),
    )
    code, denied = run_configured(another_machine, copied, plugin_id, no_wasm=True)
    assert code != 0 and denied["error"]["code"] == "plugin.disabled"
    manage(another_machine, copied, "enable", plugin_id)
    manage(
        another_machine,
        copied,
        "grant",
        plugin_id,
        "--read",
        "pages",
        "--publish",
        "pages/count.md",
    )
    code, denied = run_configured(another_machine, copied, plugin_id, no_wasm=True)
    assert code != 0 and denied["error"]["code"] == "plugin.permission_denied"
    grant_settings(another_machine, copied, plugin_id)
    for machine, wiki in ((tmp_path, root), (another_machine, copied)):
        code, outcome = run_configured(machine, wiki, plugin_id)
        assert code == 0, outcome
        assert outcome["effects"][0]["status"] == "published"
        assert (wiki / "pages/count.md").read_text().endswith("1\n")
    saved = result(
        another_machine,
        "create",
        "pages/b.md",
        "--title",
        "B",
        "--status",
        "pending",
        "--root",
        str(copied),
    )
    assert saved["plugin_runs"][0]["status"] == "completed"
    assert (copied / "pages/count.md").read_text().endswith("2\n")
    assert (root / "pages/count.md").read_text().endswith("1\n")


def test_settings_discovery_disable_revoke_and_uninstall(
    tmp_path: Path, configured: tuple[Path, Path, str]
) -> None:
    root, package, plugin_id = configured
    discovered = result(
        tmp_path, "plugin", "commands", "--root", str(root), "--experimental", no_wasm=True
    )
    assert discovered["commands"][0]["wiki_settings"] == {
        "topic": "wiki-path",
        "target": "page-path",
    }
    grant_settings(tmp_path, root, plugin_id)
    manage(tmp_path, root, "enable", plugin_id)
    code, outcome = run_configured(tmp_path, root, plugin_id)
    assert code == 0, outcome
    manage(tmp_path, root, "disable", plugin_id)
    code, denied = run_configured(tmp_path, root, plugin_id, no_wasm=True)
    assert code != 0 and denied["error"]["code"] == "plugin.disabled"
    manage(tmp_path, root, "enable", plugin_id)
    assert run_configured(tmp_path, root, plugin_id)[0] == 0
    manage(tmp_path, root, "revoke", plugin_id)
    manage(tmp_path, root, "disable", plugin_id)
    manage(tmp_path, root, "enable", plugin_id)
    code, denied = run_configured(tmp_path, root, plugin_id, no_wasm=True)
    assert code != 0 and denied["error"]["code"] == "plugin.permission_denied"
    grant_settings(tmp_path, root, plugin_id)
    # 用真实回收记录和未知缓存名称检查卸载的保留边界。
    removed = result(tmp_path, "trash", "pages/a.md", "--root", str(root))
    unknown = root / "settings/cache-configured-counter"
    unknown.write_bytes(b"not registered as rebuildable")
    before = {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}
    manage(tmp_path, root, "uninstall", plugin_id)
    assert {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()} == before
    assert (
        result(
            tmp_path,
            "plugin",
            "receipt",
            outcome["invocation_id"],
            "--root",
            str(root),
            "--experimental",
            no_wasm=True,
        )
        == outcome
    )
    recoverable = result(tmp_path, "query", "recoverable", "--root", str(root), no_wasm=True)
    assert removed["operation_id"] in json.dumps(recoverable)
    manage(
        tmp_path, root, "install", str(package), "--publisher-key", str(package / "publisher.pub")
    )
    manage(tmp_path, root, "enable", plugin_id)
    manage(tmp_path, root, "grant", plugin_id, "--read", "pages", "--publish", "pages/count.md")
    code, denied = run_configured(tmp_path, root, plugin_id, no_wasm=True)
    assert code != 0 and denied["error"]["code"] == "plugin.permission_denied"
    grant_settings(tmp_path, root, plugin_id)
    code, reinstalled = run_configured(tmp_path, root, plugin_id)
    assert code == 0, reinstalled


@pytest.mark.parametrize(
    "change",
    [
        {"version": 2},
        {"plugin_id": "another-publisher/another-plugin"},
        {"enabled": True},
        {"authorization": {"read": ["pages"]}},
        {"secret": "private-key"},
        {"values": {"topic": "/home/user/wiki", "target": "pages/count.md"}},
        {"values": {"topic": "C:/Users/user/wiki", "target": "pages/count.md"}},
        {"values": {"topic": "C:wiki", "target": "pages/count.md"}},
        {"values": {"topic": "../elsewhere", "target": "pages/count.md"}},
        {"values": {"topic": ".draft", "target": "pages/count.md"}},
        {"values": {"topic": "pages", "target": "settings/counter.json"}},
        {"values": {"topic": "pages", "target": "pages/count.md", "token": "private-key"}},
        {"values": {"topic": "pages"}},
    ],
)
def test_invalid_settings_never_become_authority_or_leak_values(
    tmp_path: Path, configured: tuple[Path, Path, str], change: dict[str, object]
) -> None:
    root, _, plugin_id = configured
    path = root / "settings/counter.json"
    document = json.loads(path.read_text())
    document.update(change)
    path.write_text(json.dumps(document))
    failed = cli(
        tmp_path,
        "plugin",
        "grant",
        plugin_id,
        "--settings",
        "settings/counter.json",
        "--root",
        str(root),
        "--experimental",
        no_wasm=True,
    )
    assert failed.returncode != 0
    assert json.loads(failed.stdout)["error"]["code"] == "plugin.settings_invalid"
    assert "private-key" not in failed.stdout
    assert path.read_text() == json.dumps(document)


@pytest.mark.parametrize("change", ["edit", "rebind", "revoke"])
def test_publish_checks_settings_contents_but_keeps_startup_binding(
    tmp_path: Path,
    configured: tuple[Path, Path, str],
    change: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from draft.cli import main
    from draft.plugin_host.host import HostSession

    root, _, plugin_id = configured
    grant_settings(tmp_path, root, plugin_id)
    manage(tmp_path, root, "enable", plugin_id)
    assert run_configured(tmp_path, root, plugin_id)[0] == 0
    before = (root / "pages/count.md").read_bytes()
    publish = HostSession.publish

    def change_before_publish(self: HostSession, target: str, content: bytes) -> int:
        if change == "edit":
            write_settings(root, plugin_id, target="pages/other.md")
        elif change == "rebind":
            document = json.loads((root / "settings/counter.json").read_text())
            document["values"]["target"] = "pages/other.md"
            (root / "settings/another.json").write_text(json.dumps(document))
            manage(tmp_path, root, "grant", plugin_id, "--settings", "settings/another.json")
        else:
            manage(tmp_path, root, "revoke", plugin_id)
        return publish(self, target, content)

    monkeypatch.setattr(HostSession, "publish", change_before_publish)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    code = main(
        [
            "create",
            "pages/b.md",
            "--title",
            "B",
            "--status",
            "pending",
            "--root",
            str(root),
            "--json",
        ]
    )
    saved = json.loads(capsys.readouterr().out)
    assert code == 0, saved
    outcome = saved["plugin_runs"][0]
    assert (root / "pages/b.md").exists()
    assert not (root / "pages/other.md").exists()
    if change == "edit":
        assert outcome["status"] == "failed"
        assert outcome["error"] == "operation.external_change"
        assert (root / "pages/count.md").read_bytes() == before
    else:
        assert outcome["status"] == "completed"
        assert outcome["effects"][0]["status"] == "published"
        after = (root / "pages/count.md").read_bytes()
        assert after != before
        code, denied = run_configured(tmp_path, root, plugin_id, no_wasm=(change == "revoke"))
        assert code != 0 and denied["error"] == (
            "plugin.permission_denied"
            if change == "rebind"
            else {
                "code": "plugin.permission_denied",
                "severity": "error",
                "paths": [],
                "details": [],
            }
        )
        assert (root / "pages/count.md").read_bytes() == after
        assert not (root / "pages/other.md").exists()


@pytest.mark.parametrize(
    "failure",
    ["missing", "symlink", "parent-symlink", "directory", "fifo", "json", "duplicate", "large"],
)
def test_unreadable_or_invalid_settings_are_not_empty_settings(
    tmp_path: Path, configured: tuple[Path, Path, str], failure: str
) -> None:
    root, _, plugin_id = configured
    grant_settings(tmp_path, root, plugin_id)
    manage(tmp_path, root, "enable", plugin_id)
    path = root / "settings/counter.json"
    if failure in ("missing", "symlink", "directory", "fifo"):
        path.unlink()
    if failure == "symlink":
        path.symlink_to(root / "pages/a.md")
    elif failure == "parent-symlink":
        path.parent.rename(root / "saved-settings")
        (root / "settings").symlink_to(root / "saved-settings", target_is_directory=True)
    elif failure == "directory":
        path.mkdir()
    elif failure == "fifo":
        os.mkfifo(path)
    elif failure == "json":
        path.write_bytes(b"{invalid \xff secret-token}")
    elif failure == "duplicate":
        path.write_text('{"version": 1, "version": 1, "plugin_id": "secret-token"}')
    elif failure == "large":
        body = path.read_bytes()
        path.write_bytes(body + b" " * (64 * 1024 + 1 - len(body)))
    code, outcome = run_configured(tmp_path, root, plugin_id)
    assert code == 3, outcome
    assert outcome["status"] == "failed"
    assert outcome["effects"] == []
    assert outcome["error"] == (
        "plugin.settings_missing" if failure == "missing" else "plugin.settings_invalid"
    )
    assert "secret-token" not in json.dumps(outcome)
    assert not (root / "pages/count.md").exists()
    assert (
        result(tmp_path, "plugin", "commands", "--root", str(root), "--experimental", no_wasm=True)[
            "commands"
        ][0]["plugin_id"]
        == plugin_id
    )

    if failure == "large":
        # 同一份合法内容恰在 64 KiB 时可读取，拒绝来自字节上限而非 JSON 语法。
        path.write_bytes(path.read_bytes()[:-1])
        code, outcome = run_configured(tmp_path, root, plugin_id)
        assert code == 0, outcome
        assert (root / "pages/count.md").read_text().endswith("1\n")


@pytest.mark.parametrize(
    "binding", ["../config.json", "/tmp/config.json", "C:/config.json", ".draft/draft.json"]
)
def test_settings_binding_cannot_select_local_or_private_files(
    tmp_path: Path, configured: tuple[Path, Path, str], binding: str
) -> None:
    root, _, plugin_id = configured
    completed = cli(
        tmp_path,
        "plugin",
        "grant",
        plugin_id,
        "--settings",
        binding,
        "--root",
        str(root),
        "--experimental",
        no_wasm=True,
    )
    assert completed.returncode != 0
    assert json.loads(completed.stdout)["error"]["code"] == "plugin.settings_invalid"


def test_invalid_settings_leave_core_save_confirmed_and_can_be_maintained(
    tmp_path: Path, configured: tuple[Path, Path, str]
) -> None:
    root, _, plugin_id = configured
    grant_settings(tmp_path, root, plugin_id)
    manage(tmp_path, root, "enable", plugin_id)
    assert run_configured(tmp_path, root, plugin_id)[0] == 0
    (root / "settings/counter.json").write_text("not json")
    before = (root / "pages/count.md").read_bytes()
    saved = result(
        tmp_path,
        "create",
        "pages/b.md",
        "--title",
        "B",
        "--status",
        "pending",
        "--root",
        str(root),
    )
    assert saved["plugin_runs"][0]["error"] == "plugin.settings_invalid"
    assert (root / "pages/count.md").read_bytes() == before
    write_settings(root, plugin_id)
    maintained = result(tmp_path, "query", "page", "pages/a.md", "--root", str(root))
    assert maintained["plugin_runs"][0]["status"] == "completed"
    assert maintained["plugin_runs"][0]["notices"] == []
    assert (root / "pages/count.md").read_text().endswith("2\n")


@pytest.mark.parametrize(("name", "value"), [("topic", "ungranted"), ("target", "pages/other.md")])
def test_settings_values_do_not_grant_page_permissions(
    tmp_path: Path, configured: tuple[Path, Path, str], name: str, value: str
) -> None:
    root, _, plugin_id = configured
    grant_settings(tmp_path, root, plugin_id)
    manage(tmp_path, root, "enable", plugin_id)
    assert run_configured(tmp_path, root, plugin_id)[0] == 0
    before = (root / "pages/count.md").read_bytes()
    path = root / "settings/counter.json"
    document = json.loads(path.read_text())
    document["values"][name] = value
    path.write_text(json.dumps(document))
    code, outcome = run_configured(tmp_path, root, plugin_id)
    assert code == 3 and outcome["error"] == "plugin.permission_denied"
    assert (root / "pages/count.md").read_bytes() == before
    assert not (root / "pages/other.md").exists()


def test_settings_read_uses_startup_binding_after_revoke(
    tmp_path: Path,
    configured: tuple[Path, Path, str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from draft.cli import main
    from draft.plugin_host.host import HostSession

    root, _, plugin_id = configured
    grant_settings(tmp_path, root, plugin_id)
    manage(tmp_path, root, "enable", plugin_id)
    read_setting = HostSession.read_setting

    def revoke_before_read(self: HostSession, name: str) -> bytes:
        manage(tmp_path, root, "revoke", plugin_id)
        return read_setting(self, name)

    monkeypatch.setattr(HostSession, "read_setting", revoke_before_read)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    code = main(
        [
            "plugin",
            "invoke",
            plugin_id,
            "refresh",
            "--arguments",
            "{}",
            "--invocation-id",
            uuid.uuid4().hex,
            "--root",
            str(root),
            "--json",
        ]
    )
    outcome = json.loads(capsys.readouterr().out)
    assert code == 0, outcome
    assert outcome["effects"][0]["status"] == "published"
    assert (root / "pages/count.md").exists()
    code, denied = run_configured(tmp_path, root, plugin_id, no_wasm=True)
    assert code != 0 and denied["error"]["code"] == "plugin.permission_denied"


def test_missing_settings_grant_stays_readonly(
    tmp_path: Path, configured: tuple[Path, Path, str]
) -> None:
    root, _, plugin_id = configured
    manage(tmp_path, root, "enable", plugin_id)
    manage(tmp_path, root, "grant", plugin_id, "--read", "pages", "--publish", "pages/count.md")
    database = tmp_path / "state/draft/plugin-host/registry.sqlite3"
    before = database.read_bytes()
    result(tmp_path, "plugin", "commands", "--root", str(root), "--experimental", no_wasm=True)
    code, denied = run_configured(tmp_path, root, plugin_id, no_wasm=True)
    assert code != 0 and denied["error"]["code"] == "plugin.permission_denied"
    assert database.read_bytes() == before


@pytest.mark.parametrize(
    ("change", "error"),
    [
        ({"wiki_settings": {"topic": "string"}}, "plugin.settings_declaration_invalid"),
        ({"wiki_settings": {}}, "plugin.settings_declaration_invalid"),
        ({"wiki_settings": []}, "plugin.settings_declaration_invalid"),
        ({"wiki_settings": {"bad_name": "wiki-path"}}, "plugin.settings_declaration_invalid"),
        (
            {"required_capabilities": ["pages.read", "derived.publish"]},
            "plugin.settings_declaration_invalid",
        ),
        ({"unexpected": True}, "plugin.package_invalid"),
    ],
)
def test_static_settings_declarations_are_checked_without_running_wasm(
    tmp_path: Path, configured: tuple[Path, Path, str], change: dict[str, object], error: str
) -> None:
    root, _, plugin_id = configured
    manifest = tmp_path / "invalid-manifest.json"
    document = json.loads((FIXTURE / "settings-manifest.json").read_text())
    document["runtime"].update(change)
    manifest.write_text(json.dumps(document))
    package = tmp_path / "invalid-package"
    subprocess.run(
        [
            sys.executable,
            str(FIXTURE / "build.py"),
            str(package),
            "--wat",
            str(FIXTURE / "settings-counter.wat"),
            "--manifest",
            str(manifest),
        ],
        check=True,
        capture_output=True,
        timeout=30,
    )
    completed = cli(
        tmp_path,
        "plugin",
        "install",
        str(package),
        "--publisher-key",
        str(package / "publisher.pub"),
        "--root",
        str(root),
        "--experimental",
        no_wasm=True,
    )
    assert completed.returncode != 0
    assert json.loads(completed.stdout)["error"]["code"] == error
    assert (
        result(tmp_path, "plugin", "commands", "--root", str(root), "--experimental", no_wasm=True)[
            "commands"
        ][0]["plugin_id"]
        == plugin_id
    )


def test_guest_cannot_select_a_setting_outside_its_declaration(
    tmp_path: Path, configured: tuple[Path, Path, str]
) -> None:
    root, package, plugin_id = configured
    wat = tmp_path / "unknown-setting.wat"
    wat.write_text("""(module
      (import "draft_experimental_1" "setting" (func $setting (param i32 i32 i32 i32) (result i32)))
      (memory (export "memory") 1)
      (data (i32.const 0) "other")
      (func (export "run") (result i32)
        (drop (call $setting (i32.const 0) (i32.const 5) (i32.const 1024) (i32.const 1024)))
        (i32.const 0)))""")
    manage(tmp_path, root, "uninstall", plugin_id)
    subprocess.run(
        [
            sys.executable,
            str(FIXTURE / "build.py"),
            str(package),
            "--wat",
            str(wat),
            "--manifest",
            str(FIXTURE / "settings-manifest.json"),
        ],
        check=True,
        capture_output=True,
        timeout=30,
    )
    manage(
        tmp_path, root, "install", str(package), "--publisher-key", str(package / "publisher.pub")
    )
    grant_settings(tmp_path, root, plugin_id)
    manage(tmp_path, root, "enable", plugin_id)
    code, outcome = run_configured(tmp_path, root, plugin_id)
    assert code == 3 and outcome["error"] == "plugin.setting_unknown"
    assert outcome["effects"] == []
