"""同一条 Draft 命令的多订阅者授权、期限和待办证据。"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from tests.integration.plugin_support import FIXTURE, cli, manage, result

pytestmark = pytest.mark.usefixtures("formal_plugin_packages")


def _wiki(tmp: Path) -> Path:
    root = tmp / "wiki"
    result(tmp, "init", str(root), "--experimental-yaml")
    for name in ("a", "b"):
        result(
            tmp,
            "create",
            f"pages/{name}.md",
            "--title",
            name,
            "--status",
            "pending",
            "--root",
            str(root),
        )
    return root


def _subscribe(tmp: Path, root: Path, name: str, *, scope: str, reads_b: bool) -> str:
    manifest = tmp / f"{name}.json"
    manifest.write_text(
        json.dumps(
            {
                "interface": "1.0",
                "name": name,
                "version": "0.1.0",
                "commands": [
                    {"name": "run", "summary": "Read once", "arguments": [], "effects": []}
                ],
                "runtime": {
                    "abi": "draft_experimental_1",
                    "required_capabilities": ["pages.read"],
                    "subscriptions": ["page.updated"],
                    "notification": {"command": "run", "arguments": {}},
                },
            }
        )
    )
    module = tmp / f"{name}.wat"
    module.write_text(
        """
(module
 (import "draft_experimental_1" "metadata_read"
   (func $read (param i32 i32 i32 i32 i32) (result i32)))
 (memory (export "memory") 1)
 (data (i32.const 0) "pages/b.md")
 (func (export "run") (result i32)
   (drop (call $read (i32.const 0) (i32.const 10) (i32.const 1)
       (i32.const 4096) (i32.const 1024)))
   (i32.const 0)))
"""
        if reads_b
        else '(module (func (export "run") (result i32) (i32.const 0)))'
    )
    package = tmp / name
    subprocess.run(
        [
            sys.executable,
            str(FIXTURE / "build.py"),
            str(package),
            "--manifest",
            str(manifest),
            "--wat",
            str(module),
        ],
        capture_output=True,
        check=True,
    )
    plugin = manage(
        tmp, root, "install", str(package), "--publisher-key", str(package / "publisher.pub")
    )["plugin_id"]
    manage(tmp, root, "grant", plugin, "--read", scope)
    manage(tmp, root, "enable", plugin)
    return plugin


@pytest.mark.parametrize(
    ("before", "after", "first", "next_status"),
    [
        ("pages", "pages/a.md", "completed", "failed"),
        ("pages/a.md", "pages", "failed", "completed"),
    ],
)
def test_other_subscriber_keeps_startup_grant(
    tmp_path: Path, before: str, after: str, first: str, next_status: str
) -> None:
    root = _wiki(tmp_path)
    a = _subscribe(tmp_path, root, "a-first", scope="pages", reads_b=False)
    b = _subscribe(tmp_path, root, "b-reader", scope=before, reads_b=True)
    guard = f"""
import subprocess, sys
from draft.plugin_host import runner
actual = runner.run_module
def grant_between_handlers(host):
    if host.plugin.plugin_id == {a!r}:
        base = [sys.executable, "-I", "-c", "from draft.cli import main; raise SystemExit(main())",
                "plugin"]
        options = ["--root", {str(root)!r}, "--experimental", "--json"]
        subprocess.run([*base, "revoke", {b!r}, *options], check=True, capture_output=True)
        subprocess.run([*base, "grant", {b!r}, "--read", {after!r}, *options],
                       check=True, capture_output=True)
    return actual(host)
runner.run_module = grant_between_handlers
"""
    command = ("status", "set", "pages/a.md")
    options = ("--root", str(root))
    response = cli(tmp_path, *command, "proposed", *options, guard=guard)
    assert response.returncode == 0, response.stdout + response.stderr
    _, same = json.loads(response.stdout)["plugin_runs"]
    assert same["plugin_id"] == b and same["status"] == first
    _, next_run = result(tmp_path, *command, "pending", *options)["plugin_runs"]
    assert next_run["plugin_id"] == b and next_run["status"] == next_status


def test_maintenance_deadline_defers_other_subscribers(tmp_path: Path) -> None:
    root = _wiki(tmp_path)
    a = _subscribe(tmp_path, root, "a-first", scope="pages", reads_b=False)
    b = _subscribe(tmp_path, root, "b-second", scope="pages", reads_b=False)
    guard = f"""
import time
from draft.plugin_host import runner
original = runner.run_module
clock = time.monotonic
offset = 0.0
def monotonic():
    return clock() + offset
time.monotonic = monotonic
def consume(host):
    global offset
    if host.plugin.plugin_id == {a!r}:
        offset += 20.0
        host.check_budget()
    return original(host)
runner.run_module = consume
"""
    options = ("--root", str(root))
    response = cli(tmp_path, "status", "set", "pages/a.md", "proposed", *options, guard=guard)
    assert response.returncode == 0, response.stdout + response.stderr
    first, deferred = json.loads(response.stdout)["plugin_runs"]
    assert first["plugin_id"] == a and first["error"] == "plugin.timeout"
    assert deferred["plugin_id"] == b and deferred["error"] == "plugin.notice_deferred"
    maintenance = result(tmp_path, "query", "page", "pages/a.md", *options)["plugin_runs"]
    assert {run["plugin_id"] for run in maintenance} == {a, b}
    assert all(run["status"] == "completed" and run["notices"] == [] for run in maintenance)
