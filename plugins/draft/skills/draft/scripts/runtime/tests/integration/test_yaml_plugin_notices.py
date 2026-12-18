"""通过签名 Wasm 验证字段写入通知与恢复后的现状补办。"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from tests.integration.metadata_support import (
    INTERRUPT_AFTER_ONE_PAGE,
    METADATA_TARGETS,
    install_metadata_writer,
    metadata_invocation,
    metadata_receipt,
)
from tests.integration.plugin_support import FIXTURE, cli, manage, result


def install_subscriber(
    tmp_path: Path, root: Path, name: str, scope: str, *, exit_code: int = 0
) -> str:
    manifest = json.loads((FIXTURE / "manifest.json").read_text())
    manifest["name"] = name
    manifest["commands"][0]["arguments"] = []
    manifest["runtime"].update(
        required_capabilities=["pages.read"],
        subscriptions=["page.updated", "links.changed"],
        notification={"command": "refresh", "arguments": {}},
    )
    declaration = tmp_path / f"{name}.json"
    declaration.write_text(json.dumps(manifest))
    watched = scope if scope.endswith(".md") else "pages/b.md"
    wat = tmp_path / f"{name}.wat"
    wat.write_text(f"""
(module
  (import "draft_experimental_1" "context"
    (func $context (param i32 i32) (result i32)))
  (import "draft_experimental_1" "metadata_read"
    (func $read (param i32 i32 i32 i32 i32) (result i32)))
  (memory (export "memory") 1)
  (data (i32.const 0) "{watched}")
  (func (export "run") (result i32)
    (drop (call $context (i32.const 512) (i32.const 4096)))
    (drop (call $read (i32.const 0) (i32.const {len(watched)}) (i32.const 1)
      (i32.const 8192) (i32.const 4096)))
    (i32.const {exit_code}))
)
""")
    package = tmp_path / name
    subprocess.run(
        [
            sys.executable,
            str(FIXTURE / "build.py"),
            str(package),
            "--manifest",
            str(declaration),
            "--wat",
            str(wat),
        ],
        check=True,
        capture_output=True,
    )
    uid = manage(
        tmp_path, root, "install", str(package), "--publisher-key", str(package / "publisher.pub")
    )["plugin_id"]
    manage(tmp_path, root, "grant", uid, "--read", scope)
    manage(tmp_path, root, "enable", uid)
    return uid


_LOCK_GUARD = """
from draft.operations import read_lock
from draft.plugin_host import registry, runner
run = runner.run_module
def verify_notification_dispatch(host):
    if host.request.notices:
        assert read_lock(host.wiki) is None, "Wiki write lock not released"
        with registry.database(write=True):
            assert b'"$page": "pages/b.md"' in (host.wiki / "pages/a.md").read_bytes()
            assert b'"$page": "pages/a.md"' in (host.wiki / "pages/b.md").read_bytes()
    run(host)
runner.run_module = verify_notification_dispatch
"""


def test_confirmed_batch_notifies_once_after_locks_and_clips_notice_scope(tmp_path: Path) -> None:
    root, writer = install_metadata_writer(tmp_path)
    both = install_subscriber(tmp_path, root, "both", "pages")
    first = install_subscriber(tmp_path, root, "first", METADATA_TARGETS[0])

    reply = cli(tmp_path, *metadata_invocation(root, writer), guard=_LOCK_GUARD)
    assert reply.returncode == 0, reply.stdout + reply.stderr
    payload = json.loads(reply.stdout)
    opid = payload["effects"][0]["operation_id"]
    runs = payload["plugin_runs"]
    assert len(runs) == 2 and {run["plugin_id"] for run in runs} == {first, both}
    for run in runs:
        assert run["status"] == "completed"
        expected = METADATA_TARGETS if run["plugin_id"] == both else METADATA_TARGETS[:1]
        assert run["notices"] == [
            {"kind": "page.updated", "operation_id": opid, "path": p} for p in expected
        ]
    assert "plugin_runs" not in result(tmp_path, *metadata_invocation(root, writer), no_wasm=True)
    assert "plugin_runs" not in result(tmp_path, *metadata_invocation(root, writer, "b" * 32))
    assert "plugin_runs" not in result(
        tmp_path, "query", "page", METADATA_TARGETS[0], "--root", str(root), no_wasm=True
    )


def test_after_partial_write_recovery_query_recomputes_once_without_old_notices(
    tmp_path: Path,
) -> None:
    root, writer = install_metadata_writer(tmp_path)
    subscriber = install_subscriber(tmp_path, root, "reconcile", "pages")
    died = cli(tmp_path, *metadata_invocation(root, writer), guard=INTERRUPT_AFTER_ONE_PAGE)
    assert died.returncode == 87 and not died.stdout, died.stdout + died.stderr
    assert metadata_receipt(tmp_path, root)["metadata_evidence"][0]["state"] == "unconfirmed"
    assert result(tmp_path, "recover", "--root", str(root), no_wasm=True)["fixed_count"] == 1
    assert metadata_receipt(tmp_path, root)["metadata_evidence"][0]["state"] == "batch_confirmed"
    assert result(tmp_path, "recover", "--root", str(root), no_wasm=True)["fixed_count"] == 0

    runs = result(tmp_path, "query", "page", METADATA_TARGETS[0], "--root", str(root))[
        "plugin_runs"
    ]
    assert len(runs) == 1 and runs[0]["plugin_id"] == subscriber
    assert runs[0]["status"] == "completed"
    assert runs[0]["notices"] == []
    assert "plugin_runs" not in result(
        tmp_path, "query", "page", METADATA_TARGETS[0], "--root", str(root), no_wasm=True
    )


def test_rejected_batch_never_creates_maintenance_work(tmp_path: Path) -> None:
    root, writer = install_metadata_writer(tmp_path, allow_b=False)
    install_subscriber(tmp_path, root, "watcher", "pages")
    reply = cli(tmp_path, *metadata_invocation(root, writer))
    assert reply.returncode == 3, reply.stdout + reply.stderr
    assert "plugin_runs" not in json.loads(reply.stdout)
    assert "plugin_runs" not in result(
        tmp_path, "query", "page", METADATA_TARGETS[0], "--root", str(root), no_wasm=True
    )


def test_next_query_finds_committed_write_when_notification_scheduling_was_interrupted(
    tmp_path: Path,
) -> None:
    root, writer = install_metadata_writer(tmp_path)
    subscriber = install_subscriber(tmp_path, root, "reconcile", "pages")
    stop_before_dispatch = """
import os
from draft.plugin_host import cli
def stop(*args, **kwargs):
    os._exit(88)
cli.after_changes = stop
"""
    died = cli(tmp_path, *metadata_invocation(root, writer), guard=stop_before_dispatch)
    assert died.returncode == 88 and not died.stdout, died.stdout + died.stderr
    prior = metadata_receipt(tmp_path, root)
    assert prior["status"] == "completed"
    assert prior["effects"][0]["status"] == "updated"
    assert "plugin_runs" not in prior
    args = ("query", "page", METADATA_TARGETS[1], "--root", str(root))
    runs = result(tmp_path, *args)["plugin_runs"]
    assert [(run["plugin_id"], run["notices"], run["status"]) for run in runs] == [
        (subscriber, [], "completed")
    ]
    assert "plugin_runs" not in result(tmp_path, *args, no_wasm=True)
    assert metadata_receipt(tmp_path, root) == prior


def test_writer_failure_after_commit_does_not_hide_confirmed_change(tmp_path: Path) -> None:
    root, writer = install_metadata_writer(tmp_path, exit_code=1)
    subscriber = install_subscriber(tmp_path, root, "watcher", "pages")
    reply = cli(tmp_path, *metadata_invocation(root, writer))
    assert reply.returncode == 3, reply.stdout + reply.stderr
    response = json.loads(reply.stdout)
    assert response["error"] == "plugin.guest_failed"
    assert response["effects"][0]["status"] == "updated"
    runs = response["plugin_runs"]
    assert [(run["plugin_id"], run["status"]) for run in runs] == [(subscriber, "completed")]
    assert len(runs[0]["notices"]) == 2


def test_subscriber_failure_does_not_replace_the_saved_write_result(tmp_path: Path) -> None:
    root, writer = install_metadata_writer(tmp_path)
    subscriber = install_subscriber(tmp_path, root, "watcher", "pages", exit_code=1)
    response = result(tmp_path, *metadata_invocation(root, writer))
    assert response["status"] == "completed"
    assert response["effects"][0]["status"] == "updated"
    runs = response["plugin_runs"]
    assert [(run["plugin_id"], run["error"]) for run in runs] == [
        (subscriber, "plugin.guest_failed")
    ]
    assert metadata_receipt(tmp_path, root)["effects"] == response["effects"]
