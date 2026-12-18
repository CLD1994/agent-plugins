"""Verify metadata operations across independent Wiki and CLI processes."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import monotonic, sleep

import pytest

from tests.integration.metadata_support import (
    install_metadata_writer,
    metadata_invocation,
    metadata_pages,
    metadata_receipt,
)
from tests.integration.plugin_support import cli, manage, result


def test_another_wiki_commits_metadata_while_first_wiki_is_paused(tmp_path: Path) -> None:
    a, plugin = install_metadata_writer(tmp_path)
    b = tmp_path / "other"
    result(tmp_path, "init", str(b), "--experimental-yaml")
    for name in ("pages/a.md", "pages/b.md"):
        result(tmp_path, "create", name, "--title", name, "--status", "proposed", "--root", str(b))
    assert (
        manage(
            tmp_path,
            b,
            "install",
            str(tmp_path / "package"),
            "--publisher-key",
            str(tmp_path / "package/publisher.pub"),
        )["plugin_id"]
        == plugin
    )
    manage(tmp_path, b, "enable", plugin)
    manage(tmp_path, b, "grant", plugin, "--read", "pages", "--write-metadata", "pages")
    initial = metadata_pages(b)
    guard = """
import sys, time
from contextlib import ExitStack
from pathlib import Path
from draft.operations import DurabilityStep, durability_observer_scope
root = Path(sys.argv[sys.argv.index("--root") + 1])
class Pause:
    def checkpoint(self, step):
        if step is DurabilityStep.JOURNAL_WRITE:
            a = b'"$page": "pages/b.md"' in (root / "pages/a.md").read_bytes()
            b = b'"$page": "pages/a.md"' in (root / "pages/b.md").read_bytes()
            if a != b:
                Path("paused").touch()
                until = time.monotonic() + 10
                while not Path("release").exists():
                    if time.monotonic() > until:
                        raise TimeoutError("test barrier")
                    time.sleep(.01)
scope = ExitStack()
scope.enter_context(durability_observer_scope(Pause()))
"""
    with ThreadPoolExecutor(max_workers=1) as worker:
        run_a = worker.submit(cli, tmp_path, *metadata_invocation(a, plugin), guard=guard)
        try:
            until = monotonic() + 8
            while not (tmp_path / "paused").exists():
                if run_a.done():
                    completed_early = run_a.result()
                    raise AssertionError(completed_early.stdout + completed_early.stderr)
                assert monotonic() < until, "first Wiki did not reach its commit checkpoint"
                sleep(0.01)
            ordinary = result(
                tmp_path,
                "create",
                "pages/c.md",
                "--title",
                "C",
                "--status",
                "proposed",
                "--root",
                str(b),
                no_wasm=True,
            )
            assert ordinary["path"] == "pages/c.md" and not run_a.done()
            completed = cli(tmp_path, *metadata_invocation(b, plugin))
            assert completed.returncode == 0, completed.stdout + completed.stderr
            outcome = json.loads(completed.stdout)
            assert outcome["effects"][0]["status"] == "updated"
            assert metadata_receipt(tmp_path, b) == outcome
            assert all(
                before != after for before, after in zip(initial, metadata_pages(b), strict=True)
            )
            assert not run_a.done()
        finally:
            (tmp_path / "release").touch()
        done = run_a.result(timeout=10)
    assert done.returncode == 0, done
    assert metadata_receipt(tmp_path, a)["effects"][0]["status"] == "updated"


def test_grant_change_does_not_modify_running_metadata_invocation(tmp_path: Path) -> None:
    root, plugin = install_metadata_writer(tmp_path)
    guard = """
import sys, subprocess
from draft.plugin_host.host import HostSession
update = HostSession.update_metadata
def update_after_config_change(host, body):
    subprocess.run(
        [sys.executable, "-c", "from draft.cli import main; raise SystemExit(main())",
         "plugin", "revoke", host.plugin.plugin_id,
         "--root", str(host.wiki), "--experimental", "--json"],
        check=True, capture_output=True,
    )
    return update(host, body)
HostSession.update_metadata = update_after_config_change
"""
    first = cli(tmp_path, *metadata_invocation(root, plugin), guard=guard)
    assert first.returncode == 0, first.stdout + first.stderr
    outcome = json.loads(first.stdout)
    assert outcome["effects"][0]["status"] == "updated"
    committed = metadata_pages(root)
    assert metadata_receipt(tmp_path, root) == outcome
    second = cli(tmp_path, *metadata_invocation(root, plugin, "b" * 32))
    assert second.returncode != 0
    assert json.loads(second.stdout)["error"]["code"] == "plugin.permission_denied"
    assert metadata_pages(root) == committed


@pytest.mark.parametrize("before_core", [True, False], ids=["before-core", "after-batch"])
def test_metadata_receipt_survives_process_exit_with_database_writer(
    tmp_path: Path,
    before_core: bool,
) -> None:
    import sqlite3

    root, plugin = install_metadata_writer(tmp_path)
    initial = metadata_pages(root)
    database = tmp_path / "state/draft/plugin-host/registry.sqlite3"
    checkpoint = (
        "from draft.plugin_host import host; host.commit_metadata_batch = stop"
        if before_core
        else "from draft.plugin_host import registry; registry.finish_call = stop"
    )
    with sqlite3.connect(database) as db:
        db.execute("BEGIN IMMEDIATE")
        stopped = cli(
            tmp_path,
            *metadata_invocation(root, plugin),
            guard="import os\ndef stop(*args, **kwargs): os._exit(87)\n" + checkpoint,
        )
        assert stopped.returncode == 87, stopped.stdout + stopped.stderr
        receipt = metadata_receipt(tmp_path, root)

    assert receipt["status"] == "unconfirmed"
    assert len(receipt["effects"]) == 1
    assert receipt["effects"][0]["targets"] == ["pages/a.md", "pages/b.md"]
    committed = metadata_pages(root)
    if before_core:
        assert receipt["effects"][0]["status"] == "unconfirmed"
        assert receipt["metadata_evidence"][0]["state"] == "unconfirmed"
        assert committed == initial
    else:
        assert receipt["effects"][0]["status"] == "updated"
        assert all(before != after for before, after in zip(initial, committed, strict=True))

    repeat = cli(tmp_path, *metadata_invocation(root, plugin), no_wasm=True)
    replayed = json.loads(repeat.stdout)
    assert replayed["status"] == receipt["status"]
    assert replayed["effects"] == receipt["effects"]
    assert metadata_pages(root) == committed

    if before_core:
        operation = receipt["effects"][0]["operation_id"]
        scope = ("--root", str(root), "--experimental")
        wrong = cli(
            tmp_path, "plugin", "recover-metadata", "a" * 32, "f" * 32, *scope, no_wasm=True
        )
        assert json.loads(wrong.stdout)["error"]["code"] == "plugin.metadata_effect_missing"
        command = ("plugin", "recover-metadata", "a" * 32, operation, *scope)
        recovered = result(tmp_path, *command, no_wasm=True)
        assert recovered["status"] == "unconfirmed"
        assert recovered["effects"][0]["status"] == "not_written"
        assert recovered["effects"][0]["operation_id"] == operation
        assert result(tmp_path, *command, no_wasm=True) == recovered
        assert metadata_receipt(tmp_path, root) == recovered
        assert metadata_pages(root) == initial
        retry = cli(tmp_path, *metadata_invocation(root, plugin), no_wasm=True)
        assert json.loads(retry.stdout) == recovered
        assert metadata_pages(root) == initial
        renewed = result(tmp_path, *metadata_invocation(root, plugin, "b" * 32))
        assert renewed["effects"][0]["status"] == "updated"
        assert renewed["effects"][0]["operation_id"] != operation


def test_metadata_recovery_cannot_close_batch_while_original_plugin_can_write(
    tmp_path: Path,
) -> None:
    root, plugin = install_metadata_writer(tmp_path)
    guard = """
import time
from pathlib import Path
from draft.plugin_host import host
commit = host.commit_metadata_batch
def pause_before_core(*args, **kwargs):
    Path("before-core").touch()
    until = time.monotonic() + 12
    while not Path("release").exists():
        if time.monotonic() >= until:
            raise TimeoutError("core barrier timed out")
        time.sleep(0.01)
    return commit(*args, **kwargs)
host.commit_metadata_batch = pause_before_core
"""
    with ThreadPoolExecutor(max_workers=1) as worker:
        first = worker.submit(cli, tmp_path, *metadata_invocation(root, plugin), guard=guard)
        try:
            until = monotonic() + 8
            while not (tmp_path / "before-core").exists():
                if first.done():
                    ended = first.result()
                    raise AssertionError(ended.stdout + ended.stderr)
                assert monotonic() < until
                sleep(0.01)
            receipt = metadata_receipt(tmp_path, root)
            effect = receipt["effects"][0]
            blocked = cli(
                tmp_path,
                "plugin",
                "recover-metadata",
                "a" * 32,
                effect["operation_id"],
                "--root",
                str(root),
                "--experimental",
                no_wasm=True,
            )
            assert blocked.returncode != 0
            assert json.loads(blocked.stdout)["error"]["code"] == "plugin.busy"
            assert metadata_receipt(tmp_path, root) == receipt
        finally:
            (tmp_path / "release").touch()

    assert first.result(timeout=10).returncode == 0
    assert metadata_receipt(tmp_path, root)["effects"][0]["status"] == "updated"


def test_batch_limit_change_is_visible_to_the_next_invocation(tmp_path: Path) -> None:
    root, plugin = install_metadata_writer(tmp_path)
    guard = """
import subprocess
import sys
from draft.plugin_host.host import HostSession

update = HostSession.update_metadata
def lower_limit_before_update(host, body):
    subprocess.run(
        [sys.executable, "-c", "from draft.cli import main; raise SystemExit(main())",
         "plugin", "metadata-limit", "--pages", "1", "--root", str(host.wiki),
         "--experimental", "--json"],
        check=True, capture_output=True,
    )
    return update(host, body)
HostSession.update_metadata = lower_limit_before_update
"""
    allowed = cli(tmp_path, *metadata_invocation(root, plugin), guard=guard)
    assert allowed.returncode == 0, allowed.stdout + allowed.stderr
    committed = metadata_pages(root)
    blocked = cli(tmp_path, *metadata_invocation(root, plugin, "b" * 32))
    assert blocked.returncode == 3
    outcome = json.loads(blocked.stdout)
    assert outcome["error"] == "plugin.metadata_limit_exceeded"
    assert outcome["details"] == ["requested_pages=2", "effective_limit=1"]
    assert outcome["effects"] == []
    assert metadata_pages(root) == committed
