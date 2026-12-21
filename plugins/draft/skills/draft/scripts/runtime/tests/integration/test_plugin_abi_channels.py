"""从公开安装与调用命令验收正式、实验包隔离。"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from tests.integration.plugin_support import FIXTURE, cli, enable, manage, result

_FORMAL = "draft_1"
_EXPERIMENTAL = "draft_experimental_1"


def _bundle(base: Path, name: str, abi: str, *, imports: str | None = None) -> Path:
    declaration = json.loads((FIXTURE / "manifest.json").read_text())
    declaration["name"] = name
    declaration["runtime"]["abi"] = abi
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
