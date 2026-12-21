"""隔离根复制、停用与卸载的权限和回执边界。"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

from tests.integration.plugin_support import FIXTURE, cli, enable, invoke, manage, result


@pytest.fixture
def installed(tmp_path: Path) -> tuple[Path, Path, str]:
    root = tmp_path / "wiki"
    result(tmp_path, "init", str(root), "--experimental-yaml")
    result(
        tmp_path, "create", "pages/a.md", "--title", "A", "--status", "pending", "--root", str(root)
    )
    package = tmp_path / "package"
    subprocess.run(
        [sys.executable, str(FIXTURE / "build.py"), str(package)], check=True, capture_output=True
    )
    plugin_id = manage(
        tmp_path, root, "install", str(package), "--publisher-key", str(package / "publisher.pub")
    )["plugin_id"]
    return root, package, plugin_id


def test_copying_wiki_does_not_copy_local_installation_or_grants(
    tmp_path: Path,
    installed: tuple[Path, Path, str],
) -> None:
    root, package, plugin_id = installed
    enable(tmp_path, root, plugin_id)
    invoke(tmp_path, root, plugin_id)
    copied = tmp_path / "copied"
    shutil.copytree(root, copied)
    commands = result(
        tmp_path, "plugin", "commands", "--root", str(copied), "--experimental", no_wasm=True
    )
    assert commands["commands"] == []
    manage(
        tmp_path, copied, "install", str(package), "--publisher-key", str(package / "publisher.pub")
    )
    manage(tmp_path, copied, "enable", plugin_id)
    refused = cli(
        tmp_path,
        "plugin",
        "invoke",
        plugin_id,
        "refresh",
        "--arguments",
        '{"topic":"pages","target":"pages/count.md"}',
        "--invocation-id",
        uuid.uuid4().hex,
        "--root",
        str(copied),
        "--experimental",
        no_wasm=True,
    )
    assert refused.returncode != 0
    assert json.loads(refused.stdout)["error"]["code"] == "plugin.permission_denied"
    assert (copied / "pages/count.md").read_bytes() == (root / "pages/count.md").read_bytes()


def test_disable_and_uninstall_preserve_published_page_and_readonly_receipt(
    tmp_path: Path,
    installed: tuple[Path, Path, str],
) -> None:
    root, _, plugin_id = installed
    enable(tmp_path, root, plugin_id)
    call_id = uuid.uuid4().hex
    outcome = invoke(tmp_path, root, plugin_id, call_id)
    before = (root / "pages/count.md").read_bytes()
    for action in ("disable", "uninstall"):
        manage(tmp_path, root, action, plugin_id)
        receipt = result(
            tmp_path,
            "plugin",
            "receipt",
            call_id,
            "--root",
            str(root),
            "--experimental",
            no_wasm=True,
        )
        assert receipt == outcome
        assert (root / "pages/count.md").read_bytes() == before
