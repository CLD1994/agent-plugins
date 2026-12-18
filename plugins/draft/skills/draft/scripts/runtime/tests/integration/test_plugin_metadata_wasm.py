"""用安装后的签名模块提交一笔两页事务并查证中断后的结果。"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from tests.integration.plugin_support import FIXTURE, cli, manage, result

_TARGETS = ["pages/a.md", "pages/b.md"]
_FIELDS = [
    {"page": _TARGETS[0], "fields": {"challenges": {"$page": _TARGETS[1]}}},
    {"page": _TARGETS[1], "fields": {"challenged-by": {"$page": _TARGETS[0]}}},
]
_INVOCATION = "a" * 32


def build_module(tmp_path: Path, *, read_b: bool = True, mode: int = 0) -> Path:
    manifest = json.loads((FIXTURE / "manifest.json").read_text())
    manifest["name"] = "metadata-fixture"
    manifest["commands"][0]["arguments"] = []
    manifest["runtime"].update(
        required_capabilities=["pages.read", "pages.metadata.write"],
        subscriptions=[],
        notification=None,
    )
    settings = tmp_path / "manifest.json"
    settings.write_text(json.dumps(manifest))
    body = json.dumps(_FIELDS, separators=(",", ":")).encode()
    literal = "".join(f"\\{byte:02x}" for byte in body)
    wat = tmp_path / "metadata.wat"
    extra = (
        f"(drop (call $read (i32.const 16) (i32.const 10) (i32.const {mode})"
        " (i32.const 2048) (i32.const 4096)))"
        if read_b
        else ""
    )
    wat.write_text(f"""
(module
  (import "draft_experimental_1" "metadata_read"
    (func $read (param i32 i32 i32 i32 i32) (result i32)))
  (import "draft_experimental_1" "metadata_update"
    (func $update (param i32 i32) (result i32)))
  (memory (export "memory") 1)
  (data (i32.const 0) "pages/a.md")
  (data (i32.const 16) "pages/b.md")
  (data (i32.const 32) "{literal}")
  (func (export "run") (result i32)
    (drop (call $read (i32.const 0) (i32.const 10) (i32.const {mode})
      (i32.const 2048) (i32.const 4096)))
    {extra}
    (call $update (i32.const 32) (i32.const {len(body)}))
  )
)
""")
    package = tmp_path / "package"
    subprocess.run(
        [
            sys.executable,
            str(FIXTURE / "build.py"),
            str(package),
            "--manifest",
            str(settings),
            "--wat",
            str(wat),
        ],
        check=True,
        capture_output=True,
    )
    return package


def prepare(
    tmp_path: Path, *, read_b: bool = True, allow_b: bool = True, mode: int = 0
) -> tuple[Path, str]:
    root = tmp_path / "wiki"
    result(tmp_path, "init", str(root), "--experimental-yaml")
    for name in _TARGETS:
        result(
            tmp_path, "create", name, "--title", name, "--status", "proposed", "--root", str(root)
        )
    package = build_module(tmp_path, read_b=read_b, mode=mode)
    plugin = manage(
        tmp_path, root, "install", str(package), "--publisher-key", str(package / "publisher.pub")
    )["plugin_id"]
    manage(tmp_path, root, "enable", plugin)
    scope = "pages" if allow_b else _TARGETS[0]
    manage(tmp_path, root, "grant", plugin, "--read", "pages", "--write-metadata", scope)
    return root, plugin


def invoke(root: Path, plugin: str, identifier: str = _INVOCATION) -> tuple[str, ...]:
    return (
        "plugin",
        "invoke",
        plugin,
        "refresh",
        "--arguments",
        "{}",
        "--invocation-id",
        identifier,
        "--root",
        str(root),
        "--experimental",
    )


def receipt(tmp_path: Path, root: Path) -> dict[str, Any]:
    return result(
        tmp_path,
        "plugin",
        "receipt",
        _INVOCATION,
        "--root",
        str(root),
        "--experimental",
        no_wasm=True,
    )


def pages(root: Path) -> tuple[bytes, ...]:
    return tuple((root / name).read_bytes() for name in _TARGETS)


def test_metadata_write_has_one_receipt_for_both_pages(tmp_path: Path) -> None:
    root, plugin = prepare(tmp_path)
    written = result(tmp_path, *invoke(root, plugin))
    assert len(written["effects"]) == 1
    effect = written["effects"][0]
    assert effect["targets"] == _TARGETS and effect["status"] == "updated"
    assert receipt(tmp_path, root) == written
    a, b = pages(root)
    assert b'"$page": "pages/b.md"' in a and b'"$page": "pages/a.md"' in b
    assert plugin.encode() in a and plugin.encode() in b
    repeated = result(tmp_path, *invoke(root, plugin))
    assert repeated == written
    same = result(tmp_path, *invoke(root, plugin, "b" * 32))
    assert same["effects"][0]["status"] == "unchanged"
    assert (a, b) == pages(root)
    manage(tmp_path, root, "disable", plugin)
    result(tmp_path, "move", "pages/b.md", "pages/moved.md", "--root", str(root), no_wasm=True)
    assert b'"$page": "pages/moved.md"' in (root / _TARGETS[0]).read_bytes()
    assert b'"$page": "pages/a.md"' in (root / "pages/moved.md").read_bytes()


@pytest.mark.parametrize(
    ("read_b", "allow_b", "error"),
    [(False, True, "plugin.sources_changed"), (True, False, "plugin.permission_denied")],
)
def test_wasm_cannot_commit_a_partially_observed_or_granted_batch(
    tmp_path: Path, read_b: bool, allow_b: bool, error: str
) -> None:
    root, plugin = prepare(tmp_path, read_b=read_b, allow_b=allow_b)
    old = pages(root)
    denied = cli(tmp_path, *invoke(root, plugin))
    assert denied.returncode == 3, denied.stdout + denied.stderr
    payload = json.loads(denied.stdout)
    assert payload["error"] == error
    assert payload["effects"][0]["status"] == "rejected"
    assert pages(root) == old


_CRASH = """
import os, sys
from pathlib import Path
from contextlib import ExitStack
from draft.operations import DurabilityStep, durability_observer_scope
root = Path(sys.argv[sys.argv.index("--root") + 1])
class Stop:
    def checkpoint(self, step):
        if step is DurabilityStep.JOURNAL_WRITE:
            a = b'"$page": "pages/b.md"' in (root / "pages/a.md").read_bytes()
            b = b'"$page": "pages/a.md"' in (root / "pages/b.md").read_bytes()
            if a != b:
                os._exit(87)
scope = ExitStack()
scope.enter_context(durability_observer_scope(Stop()))
"""


def test_recover_completes_existing_batch_and_readonly_receipt_never_runs_guest(
    tmp_path: Path,
) -> None:
    root, plugin = prepare(tmp_path)
    died = cli(tmp_path, *invoke(root, plugin), guard=_CRASH)
    assert died.returncode == 87 and not died.stdout, died.stdout + died.stderr
    partial = pages(root)
    pending = receipt(tmp_path, root)
    assert pending["status"] == "unconfirmed"
    assert pending["metadata_evidence"][0]["state"] == "unconfirmed"
    assert pages(root) == partial
    assert result(tmp_path, "recover", "--root", str(root), no_wasm=True)["fixed_count"] == 1
    confirmed = receipt(tmp_path, root)
    assert confirmed["status"] == "unconfirmed"
    assert confirmed["metadata_evidence"] == [
        {
            "operation_id": pending["effects"][0]["operation_id"],
            "targets": _TARGETS,
            "state": "batch_confirmed",
        }
    ]
    committed = pages(root)
    assert b'"$page": "pages/b.md"' in committed[0] and b'"$page": "pages/a.md"' in committed[1]
    assert result(tmp_path, "recover", "--root", str(root), no_wasm=True)["fixed_count"] == 0
    assert confirmed == receipt(tmp_path, root) and pages(root) == committed
    second = root / _TARGETS[1]
    second.write_bytes(committed[1] + b"\nEdited after recovery.\n")
    assert confirmed == receipt(tmp_path, root)
    assert second.read_bytes().endswith(b"Edited after recovery.\n")


def test_yaml_cannot_install_legacy_publisher(tmp_path: Path) -> None:
    root = tmp_path / "wiki"
    result(tmp_path, "init", str(root), "--experimental-yaml")
    package = tmp_path / "legacy"
    subprocess.run(
        [sys.executable, str(FIXTURE / "build.py"), str(package)], check=True, capture_output=True
    )
    reply = cli(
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
    assert reply.returncode != 0
    assert json.loads(reply.stdout)["error"]["code"] == "plugin.page_protocol_unsupported"


@pytest.mark.parametrize("mode", [0, 1])
def test_host_binds_only_the_content_wasm_actually_read(tmp_path: Path, mode: int) -> None:
    root, plugin = prepare(tmp_path, mode=mode)
    old_a, old_b = pages(root)
    guard = """
from draft.plugin_host.host import HostSession
update = HostSession.update_metadata
def change_body_then_update(host, body):
    second = host.wiki / "pages/b.md"
    second.write_bytes(second.read_bytes() + b"\\nNew paragraph.\\n")
    return update(host, body)
HostSession.update_metadata = change_body_then_update
"""
    run = cli(tmp_path, *invoke(root, plugin), guard=guard)
    a, b = pages(root)
    assert b.endswith(b"\nNew paragraph.\n")
    payload = json.loads(run.stdout)
    if mode == 0:
        assert run.returncode == 0, run.stdout + run.stderr
        assert payload["effects"][0]["status"] == "updated"
        assert b'"$page": "pages/b.md"' in a and b'"$page": "pages/a.md"' in b
    else:
        assert run.returncode == 3, run.stdout + run.stderr
        assert payload["error"] == "plugin.sources_changed"
        assert (a, b) == (old_a, old_b + b"\nNew paragraph.\n")
