"""用临时回收站验证插件交接，用户文件不参与。"""

from __future__ import annotations

import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import monotonic, sleep

import pytest

from draft.handoff_claim import read_handoff_claim
from draft.operations import operation_journal_path, read_journal, read_lock
from tests.integration.handoff_support import adapter_cli, read_received
from tests.integration.handoff_support import pending as pending
from tests.integration.plugin_support import FIXTURE, cli, manage, result

pytestmark = [
    pytest.mark.usefixtures("formal_plugin_packages"),
    pytest.mark.skipif(sys.platform != "linux", reason="仅验 Freedesktop 后端"),
    pytest.mark.parametrize("pending", ["yaml"], indirect=True),
]


def _install(tmp: Path, root: Path, *, grant: bool = True, discover: bool = False) -> str:
    manifest = tmp / "trash.json"
    manifest.write_text(
        json.dumps(
            {
                "interface": "1.0",
                "name": "trash-reference",
                "version": "0.1.0",
                "commands": [
                    {
                        "name": "send",
                        "summary": "Hand off one item",
                        "arguments": []
                        if discover
                        else [{"name": "trash", "type": "string", "required": True}],
                        "effects": [],
                    }
                ],
                "runtime": {
                    "abi": "draft_experimental_1",
                    "required_capabilities": ["pages.read", "trash.handoff"],
                    "subscriptions": ["page.trashed"] if discover else [],
                    "maintenance": discover,
                    "notification": {"command": "send", "arguments": {}} if discover else None,
                },
            }
        )
    )
    source = tmp / "trash.wat"
    source.write_text("""
(module
 (import "draft_experimental_1" "argument"
   (func $argument (param i32 i32 i32 i32) (result i32)))
 (import "draft_experimental_1" "trash_handoff"
   (func $handoff (param i32 i32 i32 i32) (result i32)))
 (memory (export "memory") 1)
 (data (i32.const 0) "trash")
 (func (export "run") (result i32)
   (local $length i32)
   (local.set $length (call $argument (i32.const 0) (i32.const 5) (i32.const 128) (i32.const 64)))
   (drop (call $handoff (i32.const 128) (local.get $length) (i32.const 512) (i32.const 2048)))
   (i32.const 0)))
""")
    if discover:
        source.write_text("""
(module
 (import "draft_experimental_1" "trash_candidates"
   (func $candidates (param i32 i32 i32) (result i32)))
 (import "draft_experimental_1" "trash_handoff"
   (func $handoff (param i32 i32 i32 i32) (result i32)))
 (memory (export "memory") 1)
 (func (export "run") (result i32)
   (local $length i32)
   (local.set $length (call $candidates (i32.const 8) (i32.const 128) (i32.const 2048)))
   (if (i32.lt_u (local.get $length) (i32.const 46)) (then (return (i32.const 4))))
   (drop (call $handoff (i32.const 142) (i32.const 32) (i32.const 4096) (i32.const 2048)))
   (i32.const 0)))
""")
    package = tmp / "plugin"
    subprocess.run(
        [
            sys.executable,
            str(FIXTURE / "build.py"),
            str(package),
            "--manifest",
            str(manifest),
            "--wat",
            str(source),
        ],
        check=True,
        capture_output=True,
    )
    plugin = manage(
        tmp, root, "install", str(package), "--publisher-key", str(package / "publisher.pub")
    )["plugin_id"]
    manage(tmp, root, "enable", plugin)
    more = ("--handoff", "pages") if grant else ()
    manage(tmp, root, "grant", plugin, "--read", "pages", *more)
    return plugin


def _invoke(root: Path, plugin: str, item: str, identifier: str = "1") -> tuple[str, ...]:
    return (
        "plugin",
        "invoke",
        plugin,
        "send",
        "--arguments",
        json.dumps({"trash": item}),
        "--invocation-id",
        identifier * 32,
        "--root",
        str(root),
        "--experimental",
    )


def _isolated_home(tmp: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp / "worker-home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp / "data"))


def test_worker_wait_does_not_own_wiki_lock_and_only_one_route_sends(
    tmp_path: Path,
    pending: tuple[Path, str, str, dict[str, bytes]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root, expired, _, expected = pending
    _isolated_home(tmp_path, monkeypatch)
    plugin = _install(tmp_path, root)
    guard = """
import time
from pathlib import Path
from draft.plugin_host import handoff
launch = handoff.subprocess.run
def pause_worker(*args, **kwargs):
    Path("worker-wait").touch()
    until = time.monotonic() + 6
    while not Path("release-worker").exists():
        if time.monotonic() > until:
            raise TimeoutError("test worker barrier")
        time.sleep(0.01)
    return launch(*args, **kwargs)
handoff.subprocess.run = pause_worker
"""
    with ThreadPoolExecutor(max_workers=1) as worker:
        sending = worker.submit(cli, tmp_path, *_invoke(root, plugin, expired), guard=guard)
        try:
            until = monotonic() + 5
            while not (tmp_path / "worker-wait").exists():
                if sending.done():
                    ended = sending.result()
                    raise AssertionError(ended.stdout + ended.stderr)
                assert monotonic() < until
                sleep(0.01)
            claim = read_handoff_claim(read_journal(operation_journal_path(root, expired)).metadata)
            assert claim is not None
            assert read_lock(root) is None
            first = result(
                tmp_path,
                "plugin",
                "handoff-receipt",
                expired,
                "--attempt",
                claim.attempt,
                "--root",
                str(root),
                "--experimental",
                no_wasm=True,
            )
            assert first["status"] == "unconfirmed"
            ordinary = adapter_cli(tmp_path, root, "status", "set", "index.md", "proposed")
            assert ordinary.returncode == 0, ordinary.stdout + ordinary.stderr
            assert read_lock(root) is None
            assert not sending.done()
            assert len(list((tmp_path / "data/Trash" / "info").iterdir())) == 1
        finally:
            (tmp_path / "release-worker").touch()
    done = sending.result(timeout=10)
    assert done.returncode == 0, done.stdout + done.stderr
    read_received(tmp_path, root, expired, expected)
    receipt = result(
        tmp_path,
        "plugin",
        "handoff-receipt",
        expired,
        "--attempt",
        claim.attempt,
        "--root",
        str(root),
        "--experimental",
        no_wasm=True,
    )
    assert receipt["status"] == "confirmed"


@pytest.mark.parametrize("boundary", ["after-claim", "accepted-before-reply"])
def test_restart_keeps_unknown_or_finalizes_accepted_without_second_delivery(
    tmp_path: Path,
    pending: tuple[Path, str, str, dict[str, bytes]],
    monkeypatch: pytest.MonkeyPatch,
    boundary: str,
) -> None:
    root, expired, retained, expected = pending
    _isolated_home(tmp_path, monkeypatch)
    plugin = _install(tmp_path, root)
    prelude = """
import os
from draft.plugin_host import handoff
launch = handoff.subprocess.run
def interrupted(*args, **kwargs):
"""
    guard = (
        prelude
        + ("    launch(*args, **kwargs)\n" if boundary == "accepted-before-reply" else "")
        + "    os._exit(85)\nhandoff.subprocess.run = interrupted\n"
    )
    stopped = cli(tmp_path, *_invoke(root, plugin, expired), guard=guard)
    assert stopped.returncode == 85, stopped.stdout + stopped.stderr
    claim = read_handoff_claim(read_journal(operation_journal_path(root, expired)).metadata)
    assert claim is not None and read_lock(root) is None
    locator = (expired, "--root", str(root), "--experimental")
    assert (
        result(tmp_path, "plugin", "handoff-receipt", *locator, no_wasm=True)["attempt"]
        == claim.attempt
    )
    receipt = result(tmp_path, "plugin", "handoff-receipt", *locator, no_wasm=True)
    assert receipt["status"] == (
        "accepted" if boundary == "accepted-before-reply" else "unconfirmed"
    )
    query = ("plugin", "handoff-receipt", expired, "--root", str(root))
    assert result(tmp_path, *query, no_wasm=True) == {
        "trash_id": expired,
        "attempt": claim.attempt,
        "status": receipt["status"],
    }
    wrong = cli(tmp_path, *query, "--attempt", "f" * 32, no_wasm=True)
    assert wrong.returncode != 0
    assert json.loads(wrong.stdout) == {"error": {"code": "plugin.handoff_lookup_mismatch"}}
    builtin = cli(
        tmp_path, "plugin", "handoff-receipt", retained, "--root", str(root), no_wasm=True
    )
    assert builtin.returncode != 0
    assert json.loads(builtin.stdout) == {"error": {"code": "plugin.handoff_receipt_missing"}}
    formal_recovery = result(
        tmp_path,
        "plugin",
        "recover-handoff",
        expired,
        "--root",
        str(root),
        "--attempt",
        claim.attempt,
        no_wasm=True,
    )
    assert formal_recovery == result(tmp_path, *query, no_wasm=True)
    recovered = result(tmp_path, "plugin", "recover-handoff", *locator, no_wasm=True)
    assert recovered["status"] == (
        "confirmed" if boundary == "accepted-before-reply" else "unconfirmed"
    )
    assert result(tmp_path, *query, "--attempt", claim.attempt, no_wasm=True) == {
        "trash_id": expired,
        "attempt": claim.attempt,
        "status": recovered["status"],
    }
    assert result(tmp_path, "plugin", "recover-handoff", *locator, no_wasm=True) == recovered
    if boundary == "accepted-before-reply":
        read_received(tmp_path, root, expired, expected)
    else:
        assert len(list((tmp_path / "data/Trash/info").iterdir())) == 1
        assert (root / ".draft/trash/outgoing" / expired).is_dir()


def test_ungranted_handoff_cannot_create_a_claim(
    tmp_path: Path, pending: tuple[Path, str, str, dict[str, bytes]]
) -> None:
    root, expired, _, _ = pending
    plugin = _install(tmp_path, root, grant=False)
    denied = cli(tmp_path, *_invoke(root, plugin, expired), no_wasm=True)
    assert denied.returncode != 0
    assert json.loads(denied.stdout)["error"]["code"] == "plugin.permission_denied"
    assert read_handoff_claim(read_journal(operation_journal_path(root, expired)).metadata) is None


def test_real_delivery_before_acceptance_record_stays_unconfirmed(
    tmp_path: Path,
    pending: tuple[Path, str, str, dict[str, bytes]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root, expired, _, expected = pending
    _isolated_home(tmp_path, monkeypatch)
    plugin = _install(tmp_path, root)
    locator = (expired, "--root", str(root), "--experimental")
    before = result(tmp_path, "plugin", "handoff-receipt", *locator, no_wasm=True)
    assert before["status"] == "not_started"
    worker = """
import os
import sys
from pathlib import Path
from draft.plugin_host import handoff_worker
original = handoff_worker.create_record
def interrupted(directory, path, value):
    if "handoff-accepted" in path.parts:
        os._exit(86)
    return original(directory, path, value)
handoff_worker.create_record = interrupted
handoff_worker.accept_item(Path(sys.argv[1]), sys.argv[2], sys.argv[3])
"""
    parent = f"""
from draft.plugin_host import handoff
original = handoff.subprocess.run
def launch(argv, **kwargs):
    return original([argv[0], "-I", "-c", {worker!r}, *argv[4:]], **kwargs)
handoff.subprocess.run = launch
"""
    response = cli(tmp_path, *_invoke(root, plugin, expired), guard=parent)
    assert response.returncode == 0, response.stdout + response.stderr
    read_received(tmp_path, root, expired, expected)
    before_info = set((tmp_path / "data/Trash/info").iterdir())
    observed = result(tmp_path, "plugin", "handoff-receipt", *locator, no_wasm=True)
    assert observed["status"] == "unconfirmed"
    assert result(tmp_path, "plugin", "recover-handoff", *locator, no_wasm=True) == observed
    [effect] = json.loads(response.stdout)["effects"]
    assert effect["trash_id"] == expired and effect["status"] == "unconfirmed"
    assert effect["kind"] == "trash_handoff" and effect["attempt"] == observed["attempt"]
    original_call = result(
        tmp_path,
        "plugin",
        "receipt",
        "1" * 32,
        "--root",
        str(root),
        "--experimental",
        no_wasm=True,
    )
    assert original_call["effects"] == [effect]

    retry = cli(tmp_path, *_invoke(root, plugin, expired, "2"))
    assert retry.returncode != 0
    assert set((tmp_path / "data/Trash/info").iterdir()) == before_info


def test_invalid_reference_or_unverified_backend_cannot_stage_delivery(
    tmp_path: Path,
    pending: tuple[Path, str, str, dict[str, bytes]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root, expired, _, _ = pending
    _isolated_home(tmp_path, monkeypatch)
    plugin = _install(tmp_path, root)
    guard = """
import send2trash
def unsupported_backend(path):
    raise AssertionError("an unverified backend must not run")
send2trash.send2trash = unsupported_backend
"""
    for number, input_id, replacement, code in (
        ("1", "../outside.md", "", "plugin.handoff_lookup_invalid"),
        ("2", expired, guard, "plugin.platform_unverified"),
    ):
        rejected = cli(tmp_path, *_invoke(root, plugin, input_id, number), guard=replacement)
        assert rejected.returncode != 0
        assert json.loads(rejected.stdout)["error"] == code
    assert read_handoff_claim(read_journal(operation_journal_path(root, expired)).metadata) is None
    assert len(list((tmp_path / "data/Trash/info").iterdir())) == 1


@pytest.mark.parametrize("trigger", ["trash", "query"])
def test_new_trash_finds_only_authorized_older_due_item(
    tmp_path: Path,
    pending: tuple[Path, str, str, dict[str, bytes]],
    monkeypatch: pytest.MonkeyPatch,
    trigger: str,
) -> None:
    from datetime import UTC, datetime, timedelta

    from draft.trash import trash_page

    root, expired, young, expected = pending
    _isolated_home(tmp_path, monkeypatch)
    options = ("--root", str(root))
    private = trash_page(root, Path("pages/private.md"), now=datetime.now(UTC) - timedelta(days=9))
    plugin = _install(tmp_path, root, grant=False, discover=True)
    manage(tmp_path, root, "grant", plugin, "--read", "pages", "--handoff", "pages/expired.md")
    if trigger == "trash":
        response = result(tmp_path, "trash", "pages/a.md", *options)
        removed = response["operation_id"]
    else:
        response = result(tmp_path, "query", "page", "index.md", *options)
        removed = None
    [run] = response["plugin_runs"]
    assert run["plugin_id"] == plugin and run["status"] == "completed", json.dumps(run)
    [effect] = run["effects"]
    assert effect["kind"] == "trash_handoff" and effect["status"] == "confirmed"
    assert effect["trash_id"] == expired != removed
    if trigger == "query":
        assert run["notices"] == []
    read_received(tmp_path, root, expired, expected)
    for untouched in (young, private.operation_id, removed):
        if untouched is not None:
            assert (root / ".draft/trash/outgoing" / untouched).is_dir()
    receipt = result(
        tmp_path,
        "plugin",
        "receipt",
        run["invocation_id"],
        *options,
        "--experimental",
        no_wasm=True,
    )
    assert receipt["effects"] == [effect]
    total = result(tmp_path, "plugin", "receipt", run["invocation_id"], *options, no_wasm=True)
    assert total["effects"] == [effect]


def test_experimental_handoff_plugin_does_not_block_builtin_recycling(
    tmp_path: Path,
    pending: tuple[Path, str, str, dict[str, bytes]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root, expired, young, expected = pending
    _isolated_home(tmp_path, monkeypatch)
    monkeypatch.delenv("DRAFT_TEST_FORMAL_PACKAGES", raising=False)
    _install(tmp_path, root, discover=True)

    observed = adapter_cli(tmp_path, root, "query", "page", "index.md")
    assert observed.returncode == 0, observed.stdout + observed.stderr
    assert "plugin_runs" not in json.loads(observed.stdout)
    assert read_handoff_claim(read_journal(operation_journal_path(root, expired)).metadata) is None
    assert (root / ".draft/trash/outgoing" / young).is_dir()
    read_received(tmp_path, root, expired, expected)
