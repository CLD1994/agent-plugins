"""验证真实派生页发布的两库并发与同库恢复边界。"""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import monotonic, sleep

import pytest

from tests.integration.plugin_support import cli, enable, manage, result
from tests.integration.test_plugin_counter import counter as counter


def _command(root: Path, plugin: str, identifier: str) -> tuple[str, ...]:
    return (
        "plugin",
        "invoke",
        plugin,
        "refresh",
        "--invocation-id",
        identifier,
        "--arguments",
        '{"topic":"pages","target":"pages/count.md"}',
        "--root",
        str(root),
        "--experimental",
    )


def test_other_wiki_can_publish_before_first_wiki_records_ownership(
    tmp_path: Path, counter: tuple[Path, Path, str]
) -> None:
    a, package, plugin = counter
    enable(tmp_path, a, plugin)
    b = tmp_path / "other"
    result(tmp_path, "init", str(b), "--experimental-yaml")
    result(
        tmp_path,
        "create",
        "pages/a.md",
        "--title",
        "Other",
        "--status",
        "pending",
        "--root",
        str(b),
    )
    assert (
        manage(
            tmp_path, b, "install", str(package), "--publisher-key", str(package / "publisher.pub")
        )["plugin_id"]
        == plugin
    )
    enable(tmp_path, b, plugin)
    identifier = "a" * 32
    guard = """
import time
from pathlib import Path
from draft.plugin_host import cli as plugin_cli, host, service

# 为另一真实 CLI 的读回留时间；本用例核对锁范围而非超时预算。
plugin_cli.TIMEOUT_SECONDS = 25
service.TIMEOUT_SECONDS = plugin_cli.TIMEOUT_SECONDS
execute = host.execute_plan
def pause_after_page_commit(plan):
    result = execute(plan)
    Path("published").touch()
    until = time.monotonic() + 12
    while not Path("release").exists():
        if time.monotonic() > until:
            raise TimeoutError("ownership continuation did not run")
        time.sleep(0.01)
    return result
host.execute_plan = pause_after_page_commit
"""
    with ThreadPoolExecutor(max_workers=1) as worker:
        first = worker.submit(cli, tmp_path, *_command(a, plugin, identifier), guard=guard)
        try:
            until = monotonic() + 8
            while not (tmp_path / "published").exists():
                if first.done():
                    ended = first.result()
                    raise AssertionError(ended.stdout + ended.stderr)
                assert monotonic() < until
                sleep(0.01)
            query = ("plugin", "receipt", identifier, "--root", str(a), "--experimental")
            receipt = result(tmp_path, *query, no_wasm=True)
            assert receipt["effects"][0]["status"] == "unconfirmed"
            assert receipt["publication_evidence"][0]["state"] == "file_write_confirmed"
            operation = receipt["effects"][0]["operation_id"]
            recover = ("plugin", "recover-publication", identifier, operation, *query[3:])
            outcome = result(tmp_path, *_command(b, plugin, identifier))
            assert outcome["effects"][0]["status"] == "published"
            assert (b / "pages/count.md").read_text().endswith("1\n")
            assert (
                result(
                    tmp_path,
                    "plugin",
                    "receipt",
                    identifier,
                    "--root",
                    str(b),
                    "--experimental",
                    no_wasm=True,
                )
                == outcome
            )
            busy = cli(tmp_path, *recover, no_wasm=True)
            assert busy.returncode != 0
            assert json.loads(busy.stdout)["error"]["code"] == "plugin.busy"
            assert not first.done()
        finally:
            (tmp_path / "release").touch()
    completed = first.result(timeout=10)
    assert completed.returncode == 0, completed.stdout + completed.stderr
    finished = result(tmp_path, *query, no_wasm=True)
    assert finished["effects"][0]["status"] == "published"
    assert result(tmp_path, *recover, no_wasm=True) == finished


@pytest.mark.parametrize("edited", [False, True], ids=["original-page", "external-edit"])
def test_new_process_recovers_page_commit_after_publisher_exits(
    tmp_path: Path, counter: tuple[Path, Path, str], edited: bool
) -> None:
    root, _, plugin = counter
    enable(tmp_path, root, plugin)
    identifier = "a" * 32
    died = cli(
        tmp_path,
        *_command(root, plugin, identifier),
        guard="""
import os
from draft.plugin_host import host
execute = host.execute_plan
def stop_before_ownership(plan):
    execute(plan)
    os._exit(87)
host.execute_plan = stop_before_ownership
""",
    )
    assert died.returncode == 87 and not died.stdout
    page = root / "pages/count.md"
    content = page.read_bytes()
    mtime = page.stat().st_mtime_ns
    scope = ("--root", str(root), "--experimental")
    before = result(tmp_path, "plugin", "receipt", identifier, *scope, no_wasm=True)
    assert before["status"] == "unconfirmed"
    assert before["effects"][0]["status"] == "unconfirmed"
    assert before["publication_evidence"][0]["state"] == "file_write_confirmed"
    operation = before["effects"][0]["operation_id"]
    recover = ("plugin", "recover-publication", identifier, operation, *scope)
    formal_query = ("plugin", "receipt", identifier, *scope[:-1])
    formal_recover = recover[:-1]
    if edited:
        page.write_bytes(content + b"\nExternal edit retains the original publication marker.\n")
        external = page.read_bytes()
        legacy = cli(tmp_path, *recover, no_wasm=True)
        assert legacy.returncode != 0, legacy.stdout + legacy.stderr
        assert json.loads(legacy.stdout)["error"]["code"] == "operation.external_change"
        refused = cli(tmp_path, *formal_recover, no_wasm=True)
        assert refused.returncode != 0
        assert json.loads(refused.stdout) == {"error": {"code": "operation.external_change"}}
        assert page.read_bytes() == external
        assert result(tmp_path, "plugin", "receipt", identifier, *scope, no_wasm=True) == before
        return
    formal = result(tmp_path, *formal_query, no_wasm=True)
    assert formal == {
        "invocation_id": identifier,
        "plugin_id": plugin,
        "status": "unconfirmed",
        "effects": [
            {
                "kind": "publication",
                "operation_id": operation,
                "target": "pages/count.md",
                "status": "unconfirmed",
                "reason": "file_write_confirmed",
            }
        ],
    }
    wrong = cli(
        tmp_path, "plugin", "recover-publication", identifier, "f" * 32, *scope[:-1], no_wasm=True
    )
    assert wrong.returncode != 0
    assert json.loads(wrong.stdout) == {"error": {"code": "plugin.publication_effect_missing"}}
    expected = {"operation_id": operation, "target": "pages/count.md", "status": "published"}
    assert result(tmp_path, *formal_recover, no_wasm=True) == expected
    assert result(tmp_path, *formal_recover, no_wasm=True) == expected
    assert result(tmp_path, *formal_query, no_wasm=True) == {
        **formal,
        "effects": [{"kind": "publication", **expected}],
    }
    recovered = result(tmp_path, *recover, no_wasm=True)
    assert recovered["status"] == "unconfirmed"
    assert recovered["effects"][0]["status"] == "published"
    assert result(tmp_path, *recover, no_wasm=True) == recovered
    repeat = result(tmp_path, *_command(root, plugin, "b" * 32))
    assert repeat["effects"][0]["status"] == "unchanged"
    assert repeat["effects"][0]["operation_id"] == operation
    assert page.read_bytes() == content and page.stat().st_mtime_ns == mtime


def test_invocation_admission_does_not_wait_for_shared_database_writer(
    tmp_path: Path, counter: tuple[Path, Path, str]
) -> None:
    import sqlite3

    root, _, plugin = counter
    enable(tmp_path, root, plugin)
    identifier = "c" * 32
    database = tmp_path / "state/draft/plugin-host/registry.sqlite3"
    db = sqlite3.connect(database)
    try:
        db.execute("BEGIN IMMEDIATE")
        stopped = cli(
            tmp_path,
            *_command(root, plugin, identifier),
            guard="""
import os
from draft.plugin_host import runner
runner.run_module = lambda host: os._exit(87)
""",
        )
        assert stopped.returncode == 87, stopped.stdout + stopped.stderr
        read = ("plugin", "receipt", identifier, "--root", str(root), "--experimental")
        receipt = result(tmp_path, *read, no_wasm=True)
        assert receipt["status"] == "unconfirmed"
        assert receipt["effects"] == []
    finally:
        db.close()

    same_request = cli(tmp_path, *_command(root, plugin, identifier), no_wasm=True)
    assert json.loads(same_request.stdout) == receipt
    command = list(_command(root, plugin, identifier))
    command[command.index("--arguments") + 1] = '{"topic":"pages","target":"pages/other.md"}'
    conflict = cli(tmp_path, *command, no_wasm=True)
    assert conflict.returncode != 0
    assert json.loads(conflict.stdout)["error"]["code"] == "plugin.invocation_conflict"
    assert not (root / "pages/count.md").exists()
