"""插件集成测试共用的真实 CLI 与隔离本机状态。"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Any

FIXTURE = Path(__file__).parents[1] / "fixtures" / "plugin_host" / "counter"


def plugin_fixture_arguments(args: tuple[str, ...]) -> tuple[str, ...]:
    """由明确选用正式参考包的测试选择匹配的公开 CLI 入口。"""
    if os.environ.get("DRAFT_TEST_FORMAL_PACKAGES") == "1" and args[:2] in (
        ("plugin", "install"),
        ("plugin", "invoke"),
    ):
        return tuple(arg for arg in args if arg != "--experimental")
    return args


def cli(
    tmp_path: Path, *args: str, no_wasm: bool = False, guard: str = ""
) -> subprocess.CompletedProcess[str]:
    script = (
        (
            "import sys\nclass NoWasm:\n"
            " def find_spec(self, fullname, *args):\n"
            '  if fullname == "wasmtime": raise AssertionError("runtime loaded")\n'
            "sys.meta_path.insert(0, NoWasm())\n"
        )
        if no_wasm
        else ""
    )
    return subprocess.run(
        [
            sys.executable,
            "-c",
            script + guard + "\nfrom draft.cli import main; raise SystemExit(main())",
            *plugin_fixture_arguments(args),
            "--json",
        ],
        env={**os.environ, "XDG_STATE_HOME": str(tmp_path / "state")},
        cwd=tmp_path,
        text=True,
        capture_output=True,
        timeout=30,
    )


def result(tmp_path: Path, *args: str, no_wasm: bool = False) -> dict[str, Any]:
    completed = cli(tmp_path, *args, no_wasm=no_wasm)
    assert completed.returncode == 0, completed.stdout + completed.stderr
    return json.loads(completed.stdout)


def manage(tmp_path: Path, root: Path, action: str, *args: str) -> dict[str, Any]:
    return result(tmp_path, "plugin", action, *args, "--root", str(root), "--experimental")


def enable(tmp_path: Path, root: Path, plugin_id: str) -> None:
    manage(tmp_path, root, "enable", plugin_id)
    manage(tmp_path, root, "grant", plugin_id, "--read", "pages", "--publish", "pages/count.md")


def invoke(
    tmp_path: Path, root: Path, plugin_id: str, invocation_id: str | None = None
) -> dict[str, Any]:
    return manage(
        tmp_path,
        root,
        "invoke",
        plugin_id,
        "refresh",
        "--arguments",
        '{"topic":"pages","target":"pages/count.md"}',
        "--invocation-id",
        invocation_id or uuid.uuid4().hex,
    )


KINDS = (
    "page.created",
    "page.updated",
    "page.moved",
    "page.trashed",
    "page.restored",
    "links.changed",
)


def build_recorder(
    tmp_path: Path,
    *,
    subscriptions: tuple[str, ...] = KINDS,
) -> Path:
    declaration = json.loads((FIXTURE / "manifest.json").read_text())
    declaration["name"] = "notice-recorder"
    declaration["runtime"]["subscriptions"] = subscriptions
    declaration["runtime"]["notification"]["arguments"]["target"] = "pages/notices.md"
    manifest = tmp_path / "recorder-manifest.json"
    manifest.write_text(json.dumps(declaration))
    package = tmp_path / "recorder"
    subprocess.run(
        [
            sys.executable,
            str(FIXTURE / "build.py"),
            str(package),
            "--wat",
            str(FIXTURE / "notices.wat"),
            "--manifest",
            str(manifest),
        ],
        check=True,
        capture_output=True,
    )
    return package


def install_recorder(
    tmp_path: Path,
    root: Path,
    *,
    subscriptions: tuple[str, ...] = KINDS,
    reads: tuple[str, ...] = ("pages", "index.md"),
) -> str:
    package = build_recorder(tmp_path, subscriptions=subscriptions)
    plugin_id = manage(
        tmp_path, root, "install", str(package), "--publisher-key", str(package / "publisher.pub")
    )["plugin_id"]
    manage(tmp_path, root, "enable", plugin_id)
    grant = [argument for scope in reads for argument in ("--read", scope)]
    manage(tmp_path, root, "grant", plugin_id, *grant, "--publish", "pages/notices.md")
    return plugin_id


def delivered(root: Path, response: dict[str, Any]) -> list[dict[str, str]]:
    assert len(response["plugin_runs"]) == 1
    run = response["plugin_runs"][0]
    assert run["status"] == "completed", run
    assert len(run["effects"]) == 1 and run["effects"][0]["status"] == "published"
    guest = json.loads((root / "pages/notices.md").read_text().splitlines()[-1])
    assert guest["invocation_id"] == run["invocation_id"]
    assert guest["notices"] == run["notices"]
    assert len({notice["operation_id"] for notice in guest["notices"]}) == 1
    assert len({(notice["kind"], notice["path"]) for notice in guest["notices"]}) == len(
        guest["notices"]
    )
    assert all(set(notice) == {"operation_id", "kind", "path"} for notice in guest["notices"])
    return guest["notices"]
