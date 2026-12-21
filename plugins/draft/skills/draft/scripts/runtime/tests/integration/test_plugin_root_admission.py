"""同一根资格约束显式插件命令与核心通知，不替代核心准入。"""

import json
from pathlib import Path

import pytest

from draft.diagnostic_codes import CheckCode
from tests.integration.plugin_support import cli, delivered, install_recorder, result
from tests.integration.support import snapshot_tree


@pytest.mark.parametrize(
    ("kind", "code"),
    [
        ("legacy", "plugin.page_protocol_unsupported"),
        ("candidate", "plugin.root_scope_unverified"),
        ("unregistered", CheckCode.FORMAT_MISSING),
        ("yaml-disabled", CheckCode.FORMAT_UNSUPPORTED),
    ],
)
def test_plugin_root_rejects_management_and_execution(tmp_path: Path, kind: str, code: str) -> None:
    root = tmp_path / "wiki"
    if kind == "unregistered":
        root.mkdir()
    elif kind == "candidate":
        result(tmp_path, "init", str(root), "--candidate")
    elif kind == "yaml-disabled":
        result(tmp_path, "init", str(root), "--experimental-yaml")
        marker = root / ".draft/draft.json"
        state = json.loads(marker.read_text())
        state.pop("yaml_cli_enabled")
        marker.write_text(json.dumps(state))
    else:
        result(tmp_path, "init", str(root))

    before = snapshot_tree(tmp_path)
    ident = "a" * 32
    for args in (
        ("commands", "--experimental"),
        ("install", "never-opened", "--publisher-key", "never-opened", "--experimental"),
        (
            "invoke",
            "unknown",
            "refresh",
            "--arguments",
            "{}",
            "--invocation-id",
            ident,
            "--experimental",
        ),
        ("metadata-receipt", ident, ident),
        ("recover-metadata", ident, ident),
    ):
        rejected = cli(tmp_path, "plugin", *args, "--root", str(root), no_wasm=True)
        assert rejected.returncode != 0, rejected.stdout + rejected.stderr
        assert json.loads(rejected.stdout)["error"]["code"] == code
    assert snapshot_tree(tmp_path) == before


def test_legacy_core_does_not_consult_plugin_state(tmp_path: Path) -> None:
    root = tmp_path / "legacy"
    result(tmp_path, "init", str(root))
    # 状态目录不可读不会阻断旧格式的核心命令。
    (tmp_path / "state").write_text("not a directory")
    response = result(
        tmp_path,
        "create",
        "pages/a.md",
        "--title",
        "A",
        "--status",
        "pending",
        "--root",
        str(root),
        no_wasm=True,
    )
    assert "plugin_runs" not in response
    query = result(tmp_path, "query", "page", "pages/a.md", "--root", str(root), no_wasm=True)
    assert "plugin_runs" not in query
    assert (root / "pages/a.md").exists()


@pytest.mark.usefixtures("formal_plugin_packages")
def test_registered_yaml_receives_plugin_notification(tmp_path: Path) -> None:
    root = tmp_path / "yaml"
    result(tmp_path, "init", str(root), "--experimental-yaml")
    install_recorder(tmp_path, root)
    response = result(
        tmp_path,
        "create",
        "pages/a.md",
        "--title",
        "A",
        "--status",
        "pending",
        "--root",
        str(root),
    )
    notices = delivered(root, response)
    assert any(item["kind"] == "page.created" and item["path"] == "pages/a.md" for item in notices)


def test_plugin_help_explains_formal_and_compatibility_paths_without_wiki(tmp_path: Path) -> None:
    before = snapshot_tree(tmp_path)
    summary = cli(tmp_path, "plugin", "--help", no_wasm=True)
    assert summary.returncode == 0, summary.stderr
    assert "安装并核验签名插件包" in summary.stdout
    assert "实验插件入口" not in summary.stdout

    install = cli(tmp_path, "plugin", "install", "--help", no_wasm=True)
    assert install.returncode == 0, install.stderr
    assert "使用实验兼容入口" in install.stdout

    init = cli(tmp_path, "init", "--help", no_wasm=True)
    assert init.returncode == 0, init.stderr
    assert "创建已登记的 YAML Wiki" in init.stdout
    assert snapshot_tree(tmp_path) == before
