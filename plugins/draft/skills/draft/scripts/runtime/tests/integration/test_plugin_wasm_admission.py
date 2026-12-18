"""通过签名插件及公开命令核对 Wasm 初始化与入口的先后边界。"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from tests.integration.plugin_support import FIXTURE, cli, enable, manage, result

_CONTEXT = """
(import "draft_experimental_1" "context" (func $context (param i32 i32) (result i32)))
(memory (export "memory") 1)
"""


@pytest.mark.parametrize(
    ("body", "status"),
    [
        pytest.param(
            '(func $init unreachable) (start $init) (func (export "run"))',
            "failed",
            id="invalid-entry-before-instantiation",
        ),
        pytest.param(
            _CONTEXT
            + """
(func $init (drop (call $context (i32.const 0) (i32.const 1024))))
(start $init)
(func (export "run") (result i32) (i32.const 0))""",
            "failed",
            id="no-host-read-during-initialization",
        ),
        pytest.param(
            _CONTEXT
            + """
(global $status (mut i32) (i32.const 1))
(func $init (global.set $status (i32.const 0)))
(start $init)
(func (export "run") (result i32)
  (drop (call $context (i32.const 0) (i32.const 1024)))
  (global.get $status))""",
            "completed",
            id="pure-initialization-then-authorized-run",
        ),
    ],
)
def test_host_calls_require_a_validated_running_entry(
    tmp_path: Path, body: str, status: str
) -> None:
    root = tmp_path / "wiki"
    result(tmp_path, "init", str(root), "--experimental-yaml")
    package = tmp_path / "package"
    wat = tmp_path / "entry.wat"
    wat.write_text(f"(module {body})", encoding="utf-8")
    subprocess.run(
        [sys.executable, str(FIXTURE / "build.py"), str(package), "--wat", str(wat)],
        check=True,
        capture_output=True,
    )
    installed = result(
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
    identifier = installed["plugin_id"]
    enable(tmp_path, root, identifier)
    request_id = "f" * 32
    reply = cli(
        tmp_path,
        "plugin",
        "invoke",
        identifier,
        "refresh",
        "--arguments",
        '{"topic":"pages","target":"pages/count.md"}',
        "--invocation-id",
        request_id,
        "--root",
        str(root),
        "--experimental",
    )
    outcome = json.loads(reply.stdout)
    assert outcome["status"] == status, reply.stdout + reply.stderr
    assert reply.returncode == (0 if status == "completed" else 3)
    assert outcome["error"] == (None if status == "completed" else "plugin.abi_invalid")
    assert outcome["effects"] == []
    assert manage(tmp_path, root, "receipt", request_id)["effects"] == []
    assert not (root / "pages/count.md").exists()
