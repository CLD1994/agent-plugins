"""从公开安装与调用命令验收正式、实验包隔离。"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.integration.plugin_support import FIXTURE, cli, enable, manage, result

_FORMAL = "draft_1"
_EXPERIMENTAL = "draft_experimental_1"


def _bundle(
    base: Path, name: str, abi: str, *, imports: str | None = None, target: str = "pages/count.md"
) -> Path:
    declaration = json.loads((FIXTURE / "manifest.json").read_text())
    declaration["name"] = name
    declaration["runtime"]["abi"] = abi
    declaration["runtime"]["notification"]["arguments"]["target"] = target
    manifest = base / f"{name}-{abi}.json"
    manifest.write_text(json.dumps(declaration))
    wat = base / f"{name}-{abi}.wat"
    wat.write_text((FIXTURE / "counter.wat").read_text().replace(_EXPERIMENTAL, imports or abi))
    output = base / f"{name}-{abi}"
    subprocess.run(
        [
            sys.executable,
            str(FIXTURE / "build.py"),
            str(output),
            "--manifest",
            str(manifest),
            "--wat",
            str(wat),
        ],
        check=True,
        capture_output=True,
        timeout=30,
    )
    return output


def _install(root: Path, package: Path, *, experimental: bool = False) -> tuple[str, ...]:
    return (
        "plugin",
        "install",
        str(package),
        "--publisher-key",
        str(package / "publisher.pub"),
        "--root",
        str(root),
        *(("--experimental",) if experimental else ()),
    )


def _invoke(
    root: Path, plugin: str, identifier: str, *, experimental: bool = False
) -> tuple[str, ...]:
    return (
        "plugin",
        "invoke",
        plugin,
        "refresh",
        "--arguments",
        '{"topic":"pages","target":"pages/count.md"}',
        "--invocation-id",
        identifier,
        "--root",
        str(root),
        *(("--experimental",) if experimental else ()),
    )


@pytest.fixture
def wiki(tmp_path: Path) -> Path:
    root = tmp_path / "wiki"
    result(tmp_path, "init", str(root), "--experimental-yaml")
    result(
        tmp_path, "create", "pages/a.md", "--title", "A", "--status", "pending", "--root", str(root)
    )
    return root


@pytest.mark.parametrize("experimental", [False, True], ids=["formal", "experimental"])
def test_install_and_invoke_accept_only_the_selected_abi(
    tmp_path: Path, wiki: Path, experimental: bool
) -> None:
    abi = _EXPERIMENTAL if experimental else _FORMAL
    package = _bundle(tmp_path, "counter", abi)
    wrong_install = cli(
        tmp_path, *_install(wiki, package, experimental=not experimental), no_wasm=True
    )
    assert wrong_install.returncode != 0
    assert json.loads(wrong_install.stdout)["error"]["code"] == "plugin.interface_incompatible"
    assert manage(tmp_path, wiki, "commands")["commands"] == []
    installed = result(tmp_path, *_install(wiki, package, experimental=experimental), no_wasm=True)
    identity = installed["plugin_id"]
    enable(tmp_path, wiki, identity)
    rejected = cli(
        tmp_path,
        *_invoke(wiki, identity, "a" * 32, experimental=not experimental),
        no_wasm=True,
    )
    assert rejected.returncode != 0
    assert json.loads(rejected.stdout)["error"]["code"] == "plugin.interface_incompatible"
    missing = cli(tmp_path, "plugin", "receipt", "a" * 32, "--root", str(wiki), no_wasm=True)
    assert json.loads(missing.stdout) == {"error": {"code": "plugin.receipt_missing"}}
    assert not (wiki / "pages/count.md").exists()
    other_abi = _FORMAL if experimental else _EXPERIMENTAL
    other = _bundle(tmp_path, "other-counter", other_abi)
    other_identity = result(
        tmp_path, *_install(wiki, other, experimental=not experimental), no_wasm=True
    )["plugin_id"]
    enable(tmp_path, wiki, other_identity)
    outcome = result(tmp_path, *_invoke(wiki, identity, "a" * 32, experimental=experimental))
    assert "plugin_runs" not in outcome
    assert outcome["effects"][0]["status"] == "published"
    assert (wiki / "pages/count.md").read_text().endswith("1\n")


def test_formal_linker_does_not_expose_experimental_module(tmp_path: Path, wiki: Path) -> None:
    package = _bundle(tmp_path, "counter", _FORMAL, imports=_EXPERIMENTAL)
    installed = result(tmp_path, *_install(wiki, package), no_wasm=True)
    enable(tmp_path, wiki, installed["plugin_id"])
    failed = cli(tmp_path, *_invoke(wiki, installed["plugin_id"], "c" * 32))
    assert failed.returncode == 3
    assert json.loads(failed.stdout)["error"] == "plugin.abi_invalid"
    assert json.loads(failed.stdout)["effects"] == []
    assert not (wiki / "pages/count.md").exists()


def test_cross_abi_upgrade_does_not_inherit_old_grants(tmp_path: Path, wiki: Path) -> None:
    old = _bundle(tmp_path, "counter", _EXPERIMENTAL)
    new = _bundle(tmp_path, "counter", _FORMAL)
    original = result(tmp_path, *_install(wiki, old, experimental=True), no_wasm=True)
    identity = original["plugin_id"]
    enable(tmp_path, wiki, identity)
    old_reply = result(tmp_path, *_invoke(wiki, identity, "d" * 32, experimental=True))
    assert old_reply["effects"][0]["status"] == "published"
    upgrade = cli(
        tmp_path,
        *_install(wiki, new),
        "--upgrade",
        "--expect-installed",
        original["digest"],
        no_wasm=True,
    )
    assert upgrade.returncode != 0
    assert json.loads(upgrade.stdout)["error"]["code"] == "plugin.interface_incompatible"
    manage(tmp_path, wiki, "uninstall", identity)
    assert result(tmp_path, *_install(wiki, new), no_wasm=True)["plugin_id"] == identity
    manage(tmp_path, wiki, "enable", identity)
    denied = cli(tmp_path, *_invoke(wiki, identity, "e" * 32), no_wasm=True)
    assert json.loads(denied.stdout)["error"]["code"] == "plugin.permission_denied"
    receipt = result(tmp_path, "plugin", "receipt", "d" * 32, "--root", str(wiki), no_wasm=True)
    assert receipt["effects"][0]["status"] == "published"


def test_core_notices_only_dispatch_formal_plugins(tmp_path: Path, wiki: Path) -> None:
    old = _bundle(tmp_path, "previous", _EXPERIMENTAL)
    previous = result(tmp_path, *_install(wiki, old, experimental=True), no_wasm=True)["plugin_id"]
    enable(tmp_path, wiki, previous)
    ignored = result(
        tmp_path,
        "create",
        "pages/b.md",
        "--title",
        "B",
        "--status",
        "pending",
        "--root",
        str(wiki),
        no_wasm=True,
    )
    assert "plugin_runs" not in ignored
    assert not (wiki / "pages/count.md").exists()

    new = _bundle(tmp_path, "active", _FORMAL, target="pages/formal.md")
    formal = result(tmp_path, *_install(wiki, new), no_wasm=True)["plugin_id"]
    manage(tmp_path, wiki, "enable", formal)
    manage(tmp_path, wiki, "grant", formal, "--read", "pages", "--publish", "pages/formal.md")
    delivered = result(
        tmp_path,
        "create",
        "pages/c.md",
        "--title",
        "C",
        "--status",
        "pending",
        "--root",
        str(wiki),
    )
    [run] = delivered["plugin_runs"]
    assert run["plugin_id"] == formal and run["status"] == "completed"
    [notice] = run["notices"]
    assert (notice["kind"], notice["path"]) == ("page.created", "pages/c.md")
    assert len(notice["operation_id"]) == 32
    assert (wiki / "pages/formal.md").read_text().endswith("3\n")
    assert not (wiki / "pages/count.md").exists()


def test_legacy_pending_state_is_not_consumed_by_formal_core(tmp_path: Path, wiki: Path) -> None:
    previous_python = os.environ.get("DRAFT_PRE_DISPATCH_PYTHON")
    if previous_python is None:
        pytest.skip("需要切换前安装包生成历史补办记录")

    def earlier(*args: str, guard: str = "") -> dict[str, object]:
        done = subprocess.run(
            [
                previous_python,
                "-c",
                guard + "\nfrom draft.cli import main; raise SystemExit(main())",
                *args,
                "--json",
            ],
            cwd=tmp_path,
            env={**os.environ, "XDG_STATE_HOME": str(tmp_path / "state")},
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
        )
        payload: dict[str, object] = json.loads(done.stdout)
        return payload

    old = _bundle(tmp_path, "previous", _EXPERIMENTAL)
    previous = earlier(*_install(wiki, old, experimental=True))["plugin_id"]
    assert isinstance(previous, str)
    enable(tmp_path, wiki, previous)
    assert earlier(*_invoke(wiki, previous, "e" * 32, experimental=True))["status"] == "completed"
    old_content = (wiki / "pages/count.md").read_bytes()
    pending = earlier(
        "create",
        "pages/b.md",
        "--title",
        "B",
        "--status",
        "pending",
        "--root",
        str(wiki),
        guard="""
from draft.plugin_host import cli
cli.TIMEOUT_SECONDS = 0
""",
    )
    assert "plugin_runs" in pending
    (registry,) = (tmp_path / "state").glob("**/registry.sqlite3")
    before = registry.read_bytes()
    core = result(tmp_path, "query", "page", "pages/b.md", "--root", str(wiki), no_wasm=True)
    assert "plugin_runs" not in core
    receipt = result(tmp_path, "plugin", "receipt", "e" * 32, "--root", str(wiki), no_wasm=True)
    assert receipt["effects"][0]["status"] == "published"
    assert (wiki / "pages/count.md").read_bytes() == old_content
    assert registry.read_bytes() == before


def test_formal_management_targets_only_formal_registration(tmp_path: Path, wiki: Path) -> None:
    old = _bundle(tmp_path, "previous", _EXPERIMENTAL)
    new = _bundle(tmp_path, "current", _FORMAL)
    legacy = result(tmp_path, *_install(wiki, old, experimental=True), no_wasm=True)["plugin_id"]
    current = result(tmp_path, *_install(wiki, new), no_wasm=True)["plugin_id"]
    scope = ("--root", str(wiki))
    visible = result(tmp_path, "plugin", "commands", *scope, no_wasm=True)["commands"]
    assert {item["plugin_id"] for item in visible} == {current}
    for action, arguments in (
        ("enable", ()),
        ("disable", ()),
        ("grant", ("--read", "pages")),
        ("revoke", ()),
        ("uninstall", ()),
    ):
        failed = cli(tmp_path, "plugin", action, legacy, *arguments, *scope, no_wasm=True)
        assert failed.returncode != 0
        assert json.loads(failed.stdout)["error"]["code"] == "plugin.interface_incompatible"
    for action, arguments in (
        ("enable", ()),
        ("grant", ("--read", "pages", "--publish", "pages/count.md")),
    ):
        registered = result(tmp_path, "plugin", action, "current", *arguments, *scope, no_wasm=True)
        assert registered["plugin_id"] == current
    outcome = result(tmp_path, *_invoke(wiki, current, "a" * 32))
    assert outcome["effects"][0]["status"] == "published"
    result(tmp_path, "plugin", "disable", current, *scope, no_wasm=True)
    blocked = cli(tmp_path, *_invoke(wiki, current, "b" * 32), no_wasm=True)
    assert json.loads(blocked.stdout)["error"]["code"] == "plugin.disabled"
    result(tmp_path, "plugin", "revoke", current, *scope, no_wasm=True)
    result(tmp_path, "plugin", "enable", current, *scope, no_wasm=True)
    revoked = cli(tmp_path, *_invoke(wiki, current, "b" * 32), no_wasm=True)
    assert json.loads(revoked.stdout)["error"]["code"] == "plugin.permission_denied"

    before = result(tmp_path, "plugin", "metadata-limit", *scope, no_wasm=True)
    configured = result(tmp_path, "plugin", "metadata-limit", "--pages", "24", *scope, no_wasm=True)
    assert configured["pages"] == 24
    assert result(tmp_path, "plugin", "metadata-limit", *scope, no_wasm=True) == configured
    result(
        tmp_path, "plugin", "metadata-limit", "--pages", str(before["pages"]), *scope, no_wasm=True
    )
    removed = result(
        tmp_path, "plugin", "uninstall", "current", "--uninstall-id", "d" * 32, *scope, no_wasm=True
    )
    assert removed["status"] == "removed" and removed["plugin_id"] == current
    assert result(tmp_path, "plugin", "commands", *scope, no_wasm=True)["commands"] == []
    assert (wiki / "pages/count.md").is_file()
