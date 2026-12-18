"""真实签名模块、卸载时缓存核对及重新授权。"""

from __future__ import annotations

import json
import uuid
from pathlib import Path

from tests.integration.plugin_support import cli, enable, invoke, manage, result
from tests.integration.test_plugin_lifecycle import installed as installed


def test_uninstall_removes_only_unchanged_engine_artifacts(
    tmp_path: Path, installed: tuple[Path, Path, str]
) -> None:
    wiki, package, plugin = installed
    cache_root = tmp_path / "state/draft/plugin-host/compile-cache"
    result(tmp_path, "plugin", "commands", "--root", str(wiki), "--experimental", no_wasm=True)
    assert not cache_root.exists()
    enable(tmp_path, wiki, plugin)
    call_id = uuid.uuid4().hex
    original = invoke(tmp_path, wiki, plugin, call_id)
    derived = (wiki / "pages/count.md").read_bytes()
    (owner,) = cache_root.glob("*/owned.json")
    directory = owner.parent / "artifacts"
    recorded = json.loads(owner.read_text())
    (native,) = [
        directory / path
        for path in recorded
        if path.startswith("modules/") and not path.endswith(".stats")
    ]
    stats = native.with_suffix(".stats")
    assert native.stat().st_size and stats.stat().st_size
    stats.write_bytes(b"modified by local maintainer")
    foreign = directory / "foreign"
    foreign.write_bytes(b"not owned by Draft")
    # A foreign file does not prevent execution from the signed package.
    invoke(tmp_path, wiki, plugin)
    assert native.is_file() and stats.read_bytes() == b"modified by local maintainer"
    removed = manage(tmp_path, wiki, "uninstall", plugin)
    assert removed["cache_cleanup"] == "preserved_unverified"
    assert not native.exists()
    assert foreign.read_bytes() == b"not owned by Draft"
    assert stats.read_bytes() == b"modified by local maintainer"
    assert (wiki / "pages/count.md").read_bytes() == derived
    assert (
        result(
            tmp_path,
            "plugin",
            "receipt",
            call_id,
            "--root",
            str(wiki),
            "--experimental",
            no_wasm=True,
        )
        == original
    )
    manage(
        tmp_path, wiki, "install", str(package), "--publisher-key", str(package / "publisher.pub")
    )
    manage(tmp_path, wiki, "enable", plugin)
    refused = cli(
        tmp_path,
        "plugin",
        "invoke",
        plugin,
        "refresh",
        "--arguments",
        '{"topic":"pages","target":"pages/count.md"}',
        "--invocation-id",
        uuid.uuid4().hex,
        "--root",
        str(wiki),
        "--experimental",
        no_wasm=True,
    )
    assert json.loads(refused.stdout)["error"]["code"] == "plugin.permission_denied"
    enable(tmp_path, wiki, plugin)
    assert invoke(tmp_path, wiki, plugin)["status"] == "completed"
    assert not native.exists()
