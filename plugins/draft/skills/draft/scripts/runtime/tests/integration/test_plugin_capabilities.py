"""签名声明、本机授权、选择及静态发现的独立验收，不代表关系查询交付。"""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from draft.plugin_host.contracts import ResolutionStatus
from tests.integration.capability_support import build_capability_package
from tests.integration.plugin_support import cli, install_recorder, manage, result
from tests.integration.support import snapshot_tree

pytestmark = pytest.mark.usefixtures("formal_plugin_packages")


def install(tmp_path: Path, root: Path, package: Path) -> str:
    return manage(
        tmp_path, root, "install", str(package), "--publisher-key", str(package / "publisher.pub")
    )["plugin_id"]


def discover(
    tmp_path: Path, root: Path, caller: str, *, major: int = 1, scope: str = "pages"
) -> dict[str, Any]:
    return result(
        tmp_path,
        "plugin",
        "capabilities",
        caller,
        f"example.lookup@{major}",
        "--scope",
        scope,
        "--root",
        str(root),
        "--experimental",
        no_wasm=True,
    )


def choose(tmp_path: Path, root: Path, caller: str, provider: str | None) -> None:
    result(
        tmp_path,
        "plugin",
        "select-capability",
        caller,
        "example.lookup@1",
        "--scope",
        "pages",
        *(("--provider", provider) if provider is not None else ("--clear",)),
        "--root",
        str(root),
        "--experimental",
        no_wasm=True,
    )


def grant(tmp_path: Path, root: Path, plugin: str, access: str, scope: str = "pages") -> None:
    manage(tmp_path, root, "grant", plugin, "--read", scope, f"--{access}", "example.lookup@1")


@pytest.fixture
def prepared(tmp_path: Path) -> tuple[Path, str, Path]:
    root = tmp_path / "wiki"
    result(tmp_path, "init", str(root), "--experimental-yaml")
    package = build_capability_package(tmp_path / "packages", "client", uses=(1, 2))
    caller = install(tmp_path, root, package)
    manage(tmp_path, root, "enable", caller)
    grant(tmp_path, root, caller, "use")
    manage(tmp_path, root, "grant", caller, "--use", "example.lookup@2")
    return root, caller, package


def provider(tmp_path: Path, root: Path, name: str) -> str:
    package = build_capability_package(tmp_path / "packages", name, provides=(1,))
    plugin = install(tmp_path, root, package)
    manage(tmp_path, root, "enable", plugin)
    grant(tmp_path, root, plugin, "provide")
    return plugin


def test_discovery_and_selection_use_current_declarations_without_running_wasm(
    tmp_path: Path, prepared: tuple[Path, str, Path]
) -> None:
    root, caller, _ = prepared
    absent = discover(tmp_path, root, caller)
    assert absent["status"] == ResolutionStatus.ABSENT
    assert absent["providers"] == [] and absent["selected"] is None
    package = build_capability_package(tmp_path / "packages", "first", provides=(1,))
    first = install(tmp_path, root, package)
    for action in (None, "enable"):
        if action:
            manage(tmp_path, root, action, first)
        unavailable = discover(tmp_path, root, caller)
        assert unavailable["status"] == ResolutionStatus.UNAVAILABLE
        assert unavailable["providers"] == [] and unavailable["selected"] is None
    grant(tmp_path, root, first, "provide")
    single = discover(tmp_path, root, caller)
    digest = hashlib.sha256(
        b"draft-plugin-v1\0"
        + (package / "manifest.json").read_bytes()
        + b"\0"
        + (package / "module.wasm").read_bytes()
    ).hexdigest()
    first_info = {
        "plugin_id": first,
        "package_digest": digest,
        "plugin_version": "0.1.0",
        "command": "query",
    }
    assert single == {
        "result_type": "plugin_capabilities",
        "interface": {"name": "example.lookup", "major": 1},
        "scope": "pages",
        "status": ResolutionStatus.AVAILABLE,
        "providers": [first_info],
        "selected": first_info,
    }
    second = provider(tmp_path, root, "second")
    ambiguous = discover(tmp_path, root, caller)
    assert ambiguous["status"] == ResolutionStatus.AMBIGUOUS and ambiguous["selected"] is None
    assert [item["plugin_id"] for item in ambiguous["providers"]] == sorted((first, second))
    for selected in (second, first):
        choose(tmp_path, root, caller, selected)
        chosen = discover(tmp_path, root, caller)
        assert chosen["status"] == ResolutionStatus.AVAILABLE
        assert chosen["selected"]["plugin_id"] == selected
    choose(tmp_path, root, caller, None)
    assert discover(tmp_path, root, caller)["status"] == ResolutionStatus.AMBIGUOUS
    assert discover(tmp_path, root, caller, major=2)["status"] == ResolutionStatus.ABSENT
    newer = build_capability_package(tmp_path / "packages", "newer", provides=(2,))
    newer_id = install(tmp_path, root, newer)
    manage(tmp_path, root, "enable", newer_id)
    manage(tmp_path, root, "grant", newer_id, "--read", "pages", "--provide", "example.lookup@2")
    assert discover(tmp_path, root, caller, major=2)["selected"]["plugin_id"] == newer_id
    assert discover(tmp_path, root, caller)["status"] == ResolutionStatus.AMBIGUOUS


@pytest.mark.parametrize("action", ["disable", "revoke", "uninstall"])
def test_selected_provider_becoming_unavailable_does_not_fall_back(
    tmp_path: Path, prepared: tuple[Path, str, Path], action: str
) -> None:
    root, caller, _ = prepared
    first = provider(tmp_path, root, "first")
    second = provider(tmp_path, root, "second")
    choose(tmp_path, root, caller, first)
    manage(tmp_path, root, action, first)
    response = discover(tmp_path, root, caller)
    assert response["status"] == ResolutionStatus.UNAVAILABLE and response["selected"] is None
    assert [item["plugin_id"] for item in response["providers"]] == [second]
    assert first not in json.dumps(response)
    if action == "uninstall":
        install(tmp_path, root, tmp_path / "packages/first")
    manage(tmp_path, root, "enable", first)
    if action != "disable":
        assert discover(tmp_path, root, caller)["status"] == ResolutionStatus.UNAVAILABLE
        grant(tmp_path, root, first, "provide")
    assert discover(tmp_path, root, caller)["selected"]["plugin_id"] == first


def test_discovery_checks_both_scopes_and_explicit_capability_grants(
    tmp_path: Path, prepared: tuple[Path, str, Path]
) -> None:
    root, caller, _ = prepared
    target = provider(tmp_path, root, "source")
    manage(tmp_path, root, "revoke", target)
    manage(tmp_path, root, "grant", target, "--read", "pages")
    assert discover(tmp_path, root, caller)["status"] == ResolutionStatus.UNAVAILABLE
    manage(tmp_path, root, "revoke", target)
    grant(tmp_path, root, target, "provide", "pages/public")
    assert discover(tmp_path, root, caller)["status"] == ResolutionStatus.AVAILABLE
    assert (
        discover(tmp_path, root, caller, scope="pages/other")["status"]
        == ResolutionStatus.UNAVAILABLE
    )
    assert (
        discover(tmp_path, root, caller, scope="pages/public")["status"]
        == ResolutionStatus.AVAILABLE
    )
    manage(tmp_path, root, "revoke", caller)
    manage(tmp_path, root, "grant", caller, "--read", "pages")
    denied(tmp_path, root, "capabilities", caller, "example.lookup@1", "--scope", "pages")
    manage(tmp_path, root, "revoke", caller)
    grant(tmp_path, root, caller, "use", "pages/public")
    denied(tmp_path, root, "capabilities", caller, "example.lookup@1", "--scope", "pages/other")
    assert discover(tmp_path, root, caller)["selected"]["plugin_id"] == target
    assert discover(tmp_path, root, caller, scope="pages/public")["selected"]["plugin_id"] == target
    before = snapshot_tree(tmp_path / "state")
    denied(tmp_path, root, "grant", caller, "--read", "private", "--use", "unknown.interface@1")
    denied(tmp_path, root, "grant", target, "--provide", "example.lookup@2")
    assert snapshot_tree(tmp_path / "state") == before


def denied(tmp_path: Path, root: Path, *args: str, code: str = "plugin.permission_denied") -> None:
    completed = cli(tmp_path, "plugin", *args, "--root", str(root), "--experimental", no_wasm=True)
    assert completed.returncode == 2, completed.stdout + completed.stderr
    assert json.loads(completed.stdout)["error"]["code"] == code


def test_selection_requires_full_eligible_identity_and_caller_removal_clears_it(
    tmp_path: Path, prepared: tuple[Path, str, Path]
) -> None:
    root, caller, package = prepared
    first = provider(tmp_path, root, "first")
    provider(tmp_path, root, "second")
    for choice in ("first", first + "-unknown"):
        denied(
            tmp_path,
            root,
            "select-capability",
            caller,
            "example.lookup@1",
            "--scope",
            "pages",
            "--provider",
            choice,
            code="plugin.capability_unavailable",
        )
    choose(tmp_path, root, caller, first)
    manage(tmp_path, root, "disable", caller)
    denied(
        tmp_path,
        root,
        "capabilities",
        caller,
        "example.lookup@1",
        "--scope",
        "pages",
        code="plugin.disabled",
    )
    manage(tmp_path, root, "enable", caller)
    assert discover(tmp_path, root, caller)["selected"]["plugin_id"] == first
    manage(tmp_path, root, "uninstall", caller)
    install(tmp_path, root, package)
    manage(tmp_path, root, "enable", caller)
    denied(tmp_path, root, "capabilities", caller, "example.lookup@1", "--scope", "pages")
    grant(tmp_path, root, caller, "use")
    assert discover(tmp_path, root, caller)["status"] == ResolutionStatus.AMBIGUOUS


def test_copied_wiki_does_not_copy_installation_grants_or_selection(
    tmp_path: Path, prepared: tuple[Path, str, Path]
) -> None:
    root, caller, package = prepared
    first = provider(tmp_path, root, "first")
    second = provider(tmp_path, root, "second")
    choose(tmp_path, root, caller, second)
    other = tmp_path / "other-wiki"
    shutil.copytree(root, other)
    denied(
        tmp_path,
        other,
        "capabilities",
        caller,
        "example.lookup@1",
        "--scope",
        "pages",
        code="plugin.not_installed",
    )
    install(tmp_path, other, package)
    manage(tmp_path, other, "enable", caller)
    denied(tmp_path, other, "capabilities", caller, "example.lookup@1", "--scope", "pages")
    grant(tmp_path, other, caller, "use")
    assert discover(tmp_path, other, caller)["status"] == ResolutionStatus.ABSENT
    for name in ("first", "second"):
        identity = install(tmp_path, other, tmp_path / "packages" / name)
        manage(tmp_path, other, "enable", identity)
        grant(tmp_path, other, identity, "provide")
    assert discover(tmp_path, other, caller)["status"] == ResolutionStatus.AMBIGUOUS
    choose(tmp_path, other, caller, first)
    assert discover(tmp_path, root, caller)["selected"]["plugin_id"] == second


def test_static_discovery_and_help_do_not_write_or_consume_maintenance(
    tmp_path: Path, prepared: tuple[Path, str, Path]
) -> None:
    root, caller, _ = prepared
    provider(tmp_path, root, "source")
    recorder = install_recorder(tmp_path, root)
    manage(tmp_path, root, "revoke", recorder)
    manage(tmp_path, root, "grant", recorder, "--read", "pages")
    changed = result(
        tmp_path, "create", "pages/a.md", "--title", "A", "--status", "pending", "--root", str(root)
    )
    assert changed["plugin_runs"][0]["error"] == "plugin.permission_denied"
    manage(tmp_path, root, "grant", recorder, "--publish", "pages/notices.md")
    before_root, before_state = snapshot_tree(root), snapshot_tree(tmp_path / "state")
    assert discover(tmp_path, root, caller)["status"] == ResolutionStatus.AVAILABLE
    result(tmp_path, "plugin", "commands", "--root", str(root), "--experimental", no_wasm=True)
    # 帮助不需要 root；命令行帮助是纯文本。
    for action in ("capabilities", "select-capability"):
        help_result = cli(tmp_path, "plugin", action, "--help", no_wasm=True)
        assert help_result.returncode == 0, help_result.stdout + help_result.stderr
    assert snapshot_tree(root) == before_root
    assert snapshot_tree(tmp_path / "state") == before_state
    maintained = result(tmp_path, "query", "page", "pages/a.md", "--root", str(root))
    assert maintained["plugin_runs"][0]["status"] == "completed"


def test_tampering_with_signed_capability_declaration_is_rejected(
    tmp_path: Path, prepared: tuple[Path, str, Path]
) -> None:
    root, _, _ = prepared
    package = build_capability_package(tmp_path / "packages", "tampered", provides=(1,))
    path = package / "manifest.json"
    document = json.loads(path.read_text())
    document["runtime"]["provides"][0]["major"] = 2
    path.write_text(json.dumps(document))
    before = snapshot_tree(tmp_path / "state")
    denied(
        tmp_path,
        root,
        "install",
        str(package),
        "--publisher-key",
        str(package / "publisher.pub"),
        code="plugin.signature_invalid",
    )
    assert snapshot_tree(tmp_path / "state") == before


def test_old_registry_remains_read_only_and_no_grants_are_inferred(
    tmp_path: Path, prepared: tuple[Path, str, Path]
) -> None:
    root, caller, _ = prepared
    provider(tmp_path, root, "source")
    db_path = tmp_path / "state/draft/plugin-host/registry.sqlite3"
    with sqlite3.connect(db_path) as db:
        db.execute("CREATE TABLE capability_grants (wiki, plugin, access, name, major)")
        db.execute(
            "INSERT INTO capability_grants SELECT wiki, plugin, 'use', 'example.lookup', 1 "
            "FROM installations WHERE plugin=?",
            (caller,),
        )
    [caller_grant] = (
        path
        for path in (tmp_path / "state/draft/plugin-host/grants").glob("*/*.json")
        if json.loads(path.read_text())["plugin"] == caller
    )
    caller_grant.unlink()
    before = snapshot_tree(tmp_path / "state")
    denied(tmp_path, root, "capabilities", caller, "example.lookup@1", "--scope", "pages")
    result(tmp_path, "plugin", "commands", "--root", str(root), "--experimental", no_wasm=True)
    assert snapshot_tree(tmp_path / "state") == before


def test_capability_discovery_requires_registered_root_with_or_without_experiment(
    tmp_path: Path,
) -> None:
    root = tmp_path / "candidate"
    result(tmp_path, "init", str(root), "--candidate")
    denied(
        tmp_path,
        root,
        "capabilities",
        "client",
        "example.lookup@1",
        "--scope",
        "pages",
        code="plugin.root_scope_unverified",
    )
    no_flag = cli(
        tmp_path,
        "plugin",
        "capabilities",
        "client",
        "example.lookup@1",
        "--scope",
        "pages",
        "--root",
        str(root),
        no_wasm=True,
    )
    assert no_flag.returncode == 2
    assert json.loads(no_flag.stdout)["error"]["code"] == "plugin.root_scope_unverified"
    assert not (tmp_path / "state").exists()


def test_formal_capability_discovery_and_selection_exclude_other_abi(
    tmp_path: Path, prepared: tuple[Path, str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    root, caller, _ = prepared
    with monkeypatch.context() as compatibility:
        compatibility.delenv("DRAFT_TEST_FORMAL_PACKAGES")
        old = provider(tmp_path, root, "previous-provider")
    new = provider(tmp_path, root, "current-provider")
    request = (caller, "example.lookup@1", "--scope", "pages", "--root", str(root))
    discovered = result(tmp_path, "plugin", "capabilities", *request, no_wasm=True)
    assert [item["plugin_id"] for item in discovered["providers"]] == [new]
    denied = cli(tmp_path, "plugin", "select-capability", *request, "--provider", old, no_wasm=True)
    assert denied.returncode != 0
    assert json.loads(denied.stdout)["error"]["code"] == "plugin.capability_unavailable"
    result(tmp_path, "plugin", "select-capability", *request, "--provider", new, no_wasm=True)
    assert (
        result(tmp_path, "plugin", "capabilities", *request, no_wasm=True)["selected"]["plugin_id"]
        == new
    )
    result(tmp_path, "plugin", "select-capability", *request, "--clear", no_wasm=True)
