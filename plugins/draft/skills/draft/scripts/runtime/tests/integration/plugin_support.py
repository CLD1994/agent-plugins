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


def cli(tmp_path: Path, *args: str, no_wasm: bool = False) -> subprocess.CompletedProcess[str]:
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
            script + "from draft.cli import main; raise SystemExit(main())",
            *args,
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
