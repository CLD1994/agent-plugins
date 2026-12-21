"""由真实 CLI 与 Wasm 验证维护机会、并发待办与已确认效果。"""

from __future__ import annotations

import json
import os
import select
import subprocess
import sys
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from pytest_mock import MockerFixture

from tests.integration.plugin_support import (
    FIXTURE,
    cli,
    enable,
    install_recorder,
    invoke,
    manage,
    result,
)

pytestmark = pytest.mark.usefixtures("formal_plugin_packages")


def installed_counter(
    tmp_path: Path,
    name: str = "wiki",
    *,
    wat: Path | None = None,
    subscriptions: tuple[str, ...] | None = None,
) -> tuple[Path, str]:
    root = tmp_path / name
    result(tmp_path, "init", str(root), "--experimental-yaml")
    result(
        tmp_path, "create", "pages/a.md", "--title", "A", "--status", "pending", "--root", str(root)
    )
    package = tmp_path / "counter"
    options: list[str] = []
    if wat is not None:
        options.extend(("--wat", str(wat)))
    if subscriptions is not None:
        manifest = json.loads((FIXTURE / "manifest.json").read_text())
        manifest["runtime"]["subscriptions"] = subscriptions
        declaration = tmp_path / "manifest.json"
        declaration.write_text(json.dumps(manifest))
        options.extend(("--manifest", str(declaration)))
    subprocess.run(
        [sys.executable, str(FIXTURE / "build.py"), str(package), *options],
        check=True,
        capture_output=True,
    )
    plugin_id = manage(
        tmp_path, root, "install", str(package), "--publisher-key", str(package / "publisher.pub")
    )["plugin_id"]
    enable(tmp_path, root, plugin_id)
    invoke(tmp_path, root, plugin_id)
    return root, plugin_id


@contextmanager
def paused_write(
    tmp_path: Path,
    root: Path,
    *arguments: str,
) -> Generator[subprocess.Popen[str], None, None]:
    # 运行锁已经取得、Wasm 尚未计算。父进程可在确定时点发起第二个真实 CLI。
    script = """
import time
from draft.plugin_host import cli as plugin_cli, runner
from draft.cli import main

# 加载并运行真实模块；夹具等待其他进程期间不消耗插件执行时间。
plugin_cli.TIMEOUT_SECONDS = 25
run = runner.run_module
def pause(host):
    paused_at = time.monotonic()
    print("READY", flush=True)
    input()
    host.deadline += time.monotonic() - paused_at
    run(host)
runner.run_module = pause
raise SystemExit(main())
"""
    process = subprocess.Popen(
        [
            sys.executable,
            "-c",
            script,
            *(arguments or ("status", "set", "pages/a.md", "proposed")),
            "--root",
            str(root),
            "--json",
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        cwd=tmp_path,
        env={**os.environ, "XDG_STATE_HOME": str(tmp_path / "state")},
    )
    try:
        assert process.stdout is not None
        readable, _, _ = select.select([process.stdout], [], [], 15)
        assert readable and process.stdout.readline().strip() == "READY"
        yield process
    finally:
        if process.poll() is None:
            process.kill()
        process.communicate(timeout=15)


def finish(process: subprocess.Popen[str]) -> dict[str, Any]:
    stdout, stderr = process.communicate("\n", timeout=20)
    assert process.returncode == 0, stdout + stderr
    return json.loads(stdout)


def test_next_query_recomputes_after_saved_write_loses_dispatch(tmp_path: Path) -> None:
    root, _ = installed_counter(tmp_path)
    script = """
import os
from draft.cli import main
from draft.plugin_host import cli as plugins

def stop_after_core_save(*args, **kwargs):
    os._exit(79)

plugins.after_changes = stop_after_core_save
raise SystemExit(main())
"""
    interrupted = subprocess.run(
        [
            sys.executable,
            "-c",
            script,
            "create",
            "pages/b.md",
            "--title",
            "B",
            "--status",
            "pending",
            "--root",
            str(root),
            "--json",
        ],
        cwd=tmp_path,
        env={**os.environ, "XDG_STATE_HOME": str(tmp_path / "state")},
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert interrupted.returncode == 79 and not interrupted.stdout, interrupted.stderr
    assert (root / "pages/b.md").is_file()
    assert (root / "pages/count.md").read_text().endswith("1\n")
    checked = result(tmp_path, "check", "--root", str(root), no_wasm=True)
    assert "plugin_runs" not in checked

    after = result(tmp_path, "query", "page", "pages/b.md", "--root", str(root))
    runs = after["plugin_runs"]
    assert len(runs) == 1 and runs[0]["status"] == "completed"
    assert runs[0]["notices"] == []
    assert (root / "pages/count.md").read_text().endswith("2\n")
    again = result(tmp_path, "query", "page", "pages/b.md", "--root", str(root), no_wasm=True)
    assert "plugin_runs" not in again


def test_interrupted_delivery_only_recomputes_the_unfinished_subscriber(tmp_path: Path) -> None:
    root, counter_id = installed_counter(tmp_path)
    recorder_id = install_recorder(tmp_path, root, subscriptions=("page.created",))
    interrupted = cli(
        tmp_path,
        "create",
        "pages/b.md",
        "--title",
        "B",
        "--status",
        "pending",
        "--root",
        str(root),
        guard="""
import os
from draft.plugin_host import service
invoke = service._invoke
def stop_after_first_subscriber(*args, **kwargs):
    outcome = invoke(*args, **kwargs)
    if outcome is not None and outcome.plugin_id.endswith("/notice-recorder"):
        os._exit(80 if outcome.status == "completed" else 81)
    return outcome
service._invoke = stop_after_first_subscriber
""",
    )
    assert interrupted.returncode == 80 and not interrupted.stdout, interrupted.stderr
    notices = root / "pages/notices.md"
    previous = notices.read_bytes()
    assert b"page.created" in previous
    assert (root / "pages/count.md").read_text().endswith("1\n")

    resumed = result(tmp_path, "query", "page", "pages/b.md", "--root", str(root))
    runs = resumed["plugin_runs"]
    assert [run["plugin_id"] for run in runs] == [counter_id]
    assert runs[0]["status"] == "completed" and runs[0]["notices"] == []
    assert (root / "pages/count.md").read_text().endswith("3\n")
    assert notices.read_bytes() == previous
    assert recorder_id != counter_id


def test_busy_generation_survives_older_completion_and_isolated_wiki(tmp_path: Path) -> None:
    root, _ = installed_counter(tmp_path)
    other, _ = installed_counter(tmp_path, "other")
    with paused_write(tmp_path, root) as running:
        saved = result(
            tmp_path,
            "create",
            "pages/b.md",
            "--title",
            "B",
            "--status",
            "pending",
            "--root",
            str(root),
        )
        assert saved["plugin_runs"][0]["status"] == "busy"
        busy = result(tmp_path, "query", "page", "pages/a.md", "--root", str(root), no_wasm=True)
        assert busy["plugin_runs"][0]["status"] == "busy"
        assert busy["plugin_runs"][0]["notices"] == []
        isolated = result(
            tmp_path, "query", "page", "pages/a.md", "--root", str(other), no_wasm=True
        )
        assert "plugin_runs" not in isolated
        changed = result(tmp_path, "status", "set", "pages/a.md", "proposed", "--root", str(other))
        assert changed["plugin_runs"][0]["status"] == "completed"
        first = finish(running)["plugin_runs"][0]
    assert first["status"] == "completed", first
    assert (root / "pages/count.md").read_text().endswith("2\n")
    before = (root / "pages/count.md").stat().st_mtime_ns
    refreshed = result(tmp_path, "query", "page", "pages/a.md", "--root", str(root))["plugin_runs"]
    assert len(refreshed) == 1 and refreshed[0]["status"] == "completed"
    assert refreshed[0]["notices"] == []
    assert refreshed[0]["invocation_id"] != first["invocation_id"]
    assert refreshed[0]["effects"][0]["status"] == "unchanged"
    assert refreshed[0]["effects"][0]["operation_id"] == first["effects"][0]["operation_id"]
    assert (root / "pages/count.md").stat().st_mtime_ns == before
    settled = result(tmp_path, "query", "page", "pages/a.md", "--root", str(root), no_wasm=True)
    assert "plugin_runs" not in settled


def test_receipts_dry_run_failure_and_noop_do_not_consume_pending(tmp_path: Path) -> None:
    root, plugin_id = installed_counter(tmp_path)
    original = invoke(tmp_path, root, plugin_id)
    with paused_write(tmp_path, root) as running:
        result(
            tmp_path,
            "create",
            "pages/b.md",
            "--title",
            "B",
            "--status",
            "pending",
            "--root",
            str(root),
        )
        finish(running)
    receipt = result(
        tmp_path,
        "plugin",
        "receipt",
        original["invocation_id"],
        "--root",
        str(root),
        "--experimental",
        no_wasm=True,
    )
    assert receipt == original
    for arguments in (
        ("check",),
        ("recover",),
        ("notify", "files-changed"),
        ("status", "set", "pages/a.md", "proposed"),
        ("move", "pages/a.md", "pages/c.md", "--dry-run"),
        ("plugin", "commands", "--experimental"),
    ):
        response = result(tmp_path, *arguments, "--root", str(root), no_wasm=True)
        assert "plugin_runs" not in response
    failed = cli(tmp_path, "move", "pages/a.md", "pages/b.md", "--root", str(root), no_wasm=True)
    assert failed.returncode != 0 and "plugin_runs" not in json.loads(failed.stdout)
    failed_query = cli(
        tmp_path, "query", "page", "pages/missing.md", "--root", str(root), no_wasm=True
    )
    assert failed_query.returncode != 0 and "plugin_runs" not in json.loads(failed_query.stdout)
    assert cli(tmp_path, "plugin", "--help", no_wasm=True).returncode == 0
    response = result(tmp_path, "query", "page", "pages/a.md", "--root", str(root))
    assert response["plugin_runs"][0]["status"] == "completed"
    assert response["plugin_runs"][0]["notices"] == []


@pytest.mark.parametrize(
    "query",
    [
        ("page", "pages/a.md"),
        ("links", "pages/a.md"),
        ("backlinks", "pages/a.md"),
        ("relations", "pages/a.md", "--direction", "outgoing"),
        ("status", "pending"),
        ("recoverable",),
    ],
)
def test_approved_queries_maintain_without_fabricated_page_notice(
    tmp_path: Path,
    query: tuple[str, ...],
) -> None:
    root, _ = installed_counter(tmp_path)
    with paused_write(tmp_path, root) as running:
        result(
            tmp_path,
            "create",
            "pages/b.md",
            "--title",
            "B",
            "--status",
            "pending",
            "--root",
            str(root),
        )
        finish(running)
    response = result(tmp_path, "query", *query, "--root", str(root))
    assert len(response["plugin_runs"]) == 1
    assert response["plugin_runs"][0]["status"] == "completed"
    assert response["plugin_runs"][0]["notices"] == []


def test_successful_write_maintains_unmatched_pending_plugin_once(tmp_path: Path) -> None:
    root, _ = installed_counter(tmp_path, subscriptions=("page.created",))
    with paused_write(
        tmp_path, root, "create", "pages/b.md", "--title", "B", "--status", "pending"
    ) as running:
        saved = result(
            tmp_path,
            "create",
            "pages/c.md",
            "--title",
            "C",
            "--status",
            "pending",
            "--root",
            str(root),
        )
        assert len(saved["plugin_runs"]) == 1 and saved["plugin_runs"][0]["status"] == "busy"
        finish(running)
    response = result(tmp_path, "status", "set", "pages/a.md", "proposed", "--root", str(root))
    assert len(response["plugin_runs"]) == 1
    assert response["plugin_runs"][0]["status"] == "completed"
    assert response["plugin_runs"][0]["notices"] == []
    assert "status: proposed\n" in (root / "pages/a.md").read_text()


def test_confirmed_generation_provides_maintenance_without_page_notice(tmp_path: Path) -> None:
    root, _ = installed_counter(tmp_path)
    with paused_write(tmp_path, root) as running:
        result(tmp_path, "status", "set", "pages/a.md", "confirmed", "--root", str(root))
        finish(running)
    preview = result(
        tmp_path, "generate-conclusions", "--dry-run", "--root", str(root), no_wasm=True
    )
    assert "plugin_runs" not in preview
    generated = result(tmp_path, "generate-conclusions", "--root", str(root))
    assert generated["generated"] and generated["changed_paths"]
    assert generated["plugin_runs"][0]["status"] == "completed"
    assert generated["plugin_runs"][0]["notices"] == []


def timeout_module(tmp_path: Path, *, after_publish: bool) -> Path:
    # 同一参考计数器；收到非空通知才无限计算，空通知的补办重新执行实际计数。
    source = (
        (FIXTURE / "counter.wat")
        .read_text()
        .replace(
            "(module",
            '(module\n  (import "draft_experimental_1" "context" '
            "(func $context (param i32 i32) (result i32)))",
            1,
        )
        .replace('(func (export "run")', "(func $refresh", 1)
    )
    wait = "(if (local.get $notification) (then (loop $wait (br $wait))))"
    wrapper = f"""
  (func (export "run") (result i32)
    (local $size i32) (local $cursor i32) (local $notification i32)
    (local.set $size (call $context (i32.const 100000) (i32.const 8192)))
    (block $found
      (loop $scan
        (br_if $found (i32.ge_u (local.get $cursor) (local.get $size)))
        (if (i32.eq (i32.load8_u (i32.add (i32.const 100000) (local.get $cursor))) (i32.const 91))
          (then
            (local.set $notification (i32.ne
              (i32.load8_u (i32.add (i32.const 100001) (local.get $cursor))) (i32.const 93)))
            (br $found)))
        (local.set $cursor (i32.add (local.get $cursor) (i32.const 1)))
        (br $scan)))
    {"" if after_publish else wait}
    (drop (call $refresh))
    {wait if after_publish else ""}
    (i32.const 0)))
"""
    wat = tmp_path / "timeout.wat"
    wat.write_text(source.rstrip()[:-1] + wrapper)
    return wat


@pytest.mark.parametrize("after_publish", [False, True])
def test_timeout_recomputes_current_state_and_does_not_repeat_confirmed_publish(
    tmp_path: Path,
    after_publish: bool,
) -> None:
    root, plugin_id = installed_counter(
        tmp_path, wat=timeout_module(tmp_path, after_publish=after_publish)
    )
    script = """
from draft.plugin_host import service, runner
service.TIMEOUT_SECONDS = 0.5
runner.FUEL = 10**12
from draft.cli import main
raise SystemExit(main())
"""
    saved = subprocess.run(
        [
            sys.executable,
            "-c",
            script,
            "create",
            "pages/b.md",
            "--title",
            "B",
            "--status",
            "pending",
            "--root",
            str(root),
            "--json",
        ],
        text=True,
        capture_output=True,
        timeout=15,
        cwd=tmp_path,
        env={**os.environ, "XDG_STATE_HOME": str(tmp_path / "state")},
    )
    assert saved.returncode == 0, saved.stdout + saved.stderr
    runs = json.loads(saved.stdout)["plugin_runs"]
    assert len(runs) == 1
    timed_out = runs[0]
    assert timed_out["error"] == "plugin.timeout"
    assert (root / "pages/b.md").exists()
    before = (root / "pages/count.md").stat().st_mtime_ns
    if after_publish:
        assert timed_out["effects"][0]["status"] == "published"
        assert (root / "pages/count.md").read_text().endswith("2\n")
    else:
        assert timed_out["effects"] == []
        manage(tmp_path, root, "disable", plugin_id)
        result(
            tmp_path,
            "create",
            "pages/c.md",
            "--title",
            "C",
            "--status",
            "pending",
            "--root",
            str(root),
            no_wasm=True,
        )
        manage(tmp_path, root, "enable", plugin_id)
    receipt = result(
        tmp_path,
        "plugin",
        "receipt",
        timed_out["invocation_id"],
        "--root",
        str(root),
        "--experimental",
        no_wasm=True,
    )
    assert receipt == timed_out
    outcome = result(tmp_path, "query", "page", "pages/a.md", "--root", str(root))["plugin_runs"][0]
    assert outcome["status"] == "completed" and outcome["notices"] == []
    if after_publish:
        assert outcome["effects"][0]["status"] == "unchanged"
        assert outcome["effects"][0]["operation_id"] == timed_out["effects"][0]["operation_id"]
        assert (root / "pages/count.md").stat().st_mtime_ns == before
    else:
        assert (root / "pages/count.md").read_text().endswith("3\n")
    assert (
        result(
            tmp_path,
            "plugin",
            "receipt",
            timed_out["invocation_id"],
            "--root",
            str(root),
            "--experimental",
            no_wasm=True,
        )
        == timed_out
    )
    assert "plugin_runs" not in result(
        tmp_path, "query", "page", "pages/a.md", "--root", str(root), no_wasm=True
    )


@pytest.mark.parametrize("action", ["disable", "revoke"])
def test_pending_work_uses_current_enablement_and_permissions(tmp_path: Path, action: str) -> None:
    root, plugin_id = installed_counter(tmp_path)
    with paused_write(tmp_path, root) as running:
        result(
            tmp_path,
            "create",
            "pages/b.md",
            "--title",
            "B",
            "--status",
            "pending",
            "--root",
            str(root),
        )
        finish(running)
    manage(tmp_path, root, action, plugin_id)
    response = result(tmp_path, "query", "page", "pages/a.md", "--root", str(root), no_wasm=True)
    if action == "disable":
        assert "plugin_runs" not in response
    else:
        assert response["plugin_runs"][0]["error"] == "plugin.permission_denied"
    enable(tmp_path, root, plugin_id)
    refreshed = result(tmp_path, "query", "page", "pages/a.md", "--root", str(root))
    assert refreshed["plugin_runs"][0]["status"] == "completed"
    assert refreshed["plugin_runs"][0]["notices"] == []


def test_unknown_effect_blocks_maintenance_without_recovery(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    mocker: MockerFixture,
) -> None:
    from draft.cli import main

    root, _ = installed_counter(tmp_path)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    failed = mocker.patch(
        "draft.plugin_host.host.execute_plan",
        autospec=True,
        side_effect=OSError("write outcome unavailable"),
    )
    code = main(
        [
            "create",
            "pages/b.md",
            "--title",
            "B",
            "--status",
            "pending",
            "--root",
            str(root),
            "--json",
        ]
    )
    response = json.loads(capsys.readouterr().out)
    assert code == 0 and (root / "pages/b.md").exists()
    assert len(response["plugin_runs"]) == 1
    uncertain = response["plugin_runs"][0]
    assert uncertain["status"] == "failed" and uncertain["effects"][0]["status"] == "unconfirmed"
    assert uncertain["error"] == "plugin.host_io_failed"
    mocker.stop(failed)
    before = (root / "pages/count.md").read_bytes()
    maintenance = result(tmp_path, "query", "page", "pages/a.md", "--root", str(root), no_wasm=True)
    assert maintenance["plugin_runs"][0]["error"] == "plugin.recovery_required"
    receipt = result(
        tmp_path,
        "plugin",
        "receipt",
        uncertain["invocation_id"],
        "--root",
        str(root),
        "--experimental",
        no_wasm=True,
    )
    assert receipt.pop("publication_evidence") == [
        {
            "operation_id": uncertain["effects"][0]["operation_id"],
            "target": "pages/count.md",
            "state": "unconfirmed",
        }
    ]
    assert receipt == uncertain
    assert (root / "pages/count.md").read_bytes() == before


def test_missing_run_receipt_does_not_repeat_confirmed_effect(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    mocker: MockerFixture,
) -> None:
    from draft.cli import main

    root, _ = installed_counter(tmp_path)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    failed = mocker.patch(
        "draft.plugin_host.registry.finish_call",
        autospec=True,
        side_effect=OSError("receipt unavailable"),
    )
    code = main(
        [
            "create",
            "pages/b.md",
            "--title",
            "B",
            "--status",
            "pending",
            "--root",
            str(root),
            "--json",
        ]
    )
    response = json.loads(capsys.readouterr().out)
    assert code == 0
    uncertain = response["plugin_runs"][0]
    assert uncertain["error"] == "plugin.receipt_write_failed"
    assert uncertain["effects"][0]["status"] == "published"
    mocker.stop(failed)
    old_receipt = result(
        tmp_path,
        "plugin",
        "receipt",
        uncertain["invocation_id"],
        "--root",
        str(root),
        "--experimental",
        no_wasm=True,
    )
    before = (root / "pages/count.md").stat().st_mtime_ns
    maintained = result(tmp_path, "query", "page", "pages/a.md", "--root", str(root))[
        "plugin_runs"
    ][0]
    assert maintained["status"] == "completed"
    assert maintained["effects"][0]["status"] == "unchanged"
    assert maintained["effects"][0]["operation_id"] == uncertain["effects"][0]["operation_id"]
    assert (root / "pages/count.md").stat().st_mtime_ns == before
    assert (
        result(
            tmp_path,
            "plugin",
            "receipt",
            uncertain["invocation_id"],
            "--root",
            str(root),
            "--experimental",
            no_wasm=True,
        )
        == old_receipt
    )


def test_uninstall_drops_pending_but_preserves_receipts_and_unknown_files(tmp_path: Path) -> None:
    root, plugin_id = installed_counter(tmp_path)
    with paused_write(tmp_path, root) as running:
        result(
            tmp_path,
            "create",
            "pages/b.md",
            "--title",
            "B",
            "--status",
            "pending",
            "--root",
            str(root),
        )
        confirmed = finish(running)["plugin_runs"][0]
    unknown = root / ".draft/unclassified-plugin-data"
    unknown.write_bytes(b"unclassified data must remain")
    before = (root / "pages/count.md").read_bytes()
    manage(tmp_path, root, "uninstall", plugin_id)
    receipt = result(
        tmp_path,
        "plugin",
        "receipt",
        confirmed["invocation_id"],
        "--root",
        str(root),
        "--experimental",
        no_wasm=True,
    )
    assert receipt == confirmed
    assert unknown.read_bytes() == b"unclassified data must remain"
    assert (root / "pages/count.md").read_bytes() == before
    package = tmp_path / "counter"
    manage(
        tmp_path, root, "install", str(package), "--publisher-key", str(package / "publisher.pub")
    )
    enable(tmp_path, root, plugin_id)
    assert "plugin_runs" not in result(
        tmp_path, "query", "page", "pages/a.md", "--root", str(root), no_wasm=True
    )


def test_equal_candidate_still_rejects_changed_sources(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import uuid

    from draft.cli import main
    from draft.plugin_host.host import HostSession

    root, plugin_id = installed_counter(tmp_path)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    publish = HostSession.publish

    def change_source(host: HostSession, target: str, content: bytes) -> int:
        page = root / "pages/a.md"
        page.write_text(page.read_text() + "\n外部编辑\n")
        return publish(host, target, content)

    monkeypatch.setattr(HostSession, "publish", change_source)
    before = (root / "pages/count.md").stat().st_mtime_ns
    code = main(
        [
            "plugin",
            "invoke",
            plugin_id,
            "refresh",
            "--arguments",
            '{"topic":"pages","target":"pages/count.md"}',
            "--invocation-id",
            uuid.uuid4().hex,
            "--root",
            str(root),
            "--json",
        ]
    )
    response = json.loads(capsys.readouterr().out)
    assert code != 0 and response["error"] == "plugin.sources_changed"
    assert response["effects"][0]["status"] == "rejected"
    assert (root / "pages/count.md").stat().st_mtime_ns == before


def test_visible_candidate_without_matching_old_confirmation_is_new_publish(tmp_path: Path) -> None:
    root, plugin_id = installed_counter(tmp_path)
    prior = invoke(tmp_path, root, plugin_id)["effects"][0]
    manage(tmp_path, root, "disable", plugin_id)
    result(
        tmp_path, "create", "pages/b.md", "--title", "B", "--status", "pending", "--root", str(root)
    )
    target = root / "pages/count.md"
    target.write_text(target.read_text().removesuffix("1\n") + "2\n")
    manage(tmp_path, root, "enable", plugin_id)
    outcome = invoke(tmp_path, root, plugin_id)
    assert outcome["effects"][0]["status"] == "published"
    assert outcome["effects"][0]["operation_id"] != prior["operation_id"]
    assert target.read_text().endswith("2\n")


def test_earlier_registry_is_read_without_creating_maintenance_state(tmp_path: Path) -> None:
    import sqlite3

    root, _ = installed_counter(tmp_path)
    database = tmp_path / "state/draft/plugin-host/registry.sqlite3"
    with sqlite3.connect(database) as db:
        db.execute("DROP TABLE maintenance")
    response = result(tmp_path, "query", "page", "pages/a.md", "--root", str(root), no_wasm=True)
    assert "plugin_runs" not in response
    with sqlite3.connect(database) as db:
        assert (
            db.execute("SELECT name FROM sqlite_master WHERE name='maintenance'").fetchone() is None
        )
    saved = result(tmp_path, "status", "set", "pages/a.md", "proposed", "--root", str(root))
    assert saved["plugin_runs"][0]["status"] == "completed"


def test_maintenance_failure_keeps_already_confirmed_notification_result(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    mocker: MockerFixture,
) -> None:
    from draft.cli import main

    root, _ = installed_counter(tmp_path)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    mocker.patch(
        "draft.plugin_host.service.dispatch_maintenance",
        autospec=True,
        side_effect=OSError("maintenance state unavailable"),
    )
    code = main(
        [
            "create",
            "pages/b.md",
            "--title",
            "B",
            "--status",
            "pending",
            "--root",
            str(root),
            "--json",
        ]
    )
    response = json.loads(capsys.readouterr().out)
    assert code == 0 and (root / "pages/b.md").exists()
    assert (root / "pages/count.md").read_text().endswith("2\n")
    assert len(response["plugin_runs"]) == 2
    assert response["plugin_runs"][0]["status"] == "completed"
    assert response["plugin_runs"][0]["effects"][0]["status"] == "published"
    assert response["plugin_runs"][1]["error"] == "plugin.host_io_failed"


def test_completed_notification_survives_exit_without_acknowledging_database(
    tmp_path: Path,
) -> None:
    root, _ = installed_counter(tmp_path)
    scope = ("--root", str(root))
    stopped = cli(
        tmp_path,
        "create",
        "pages/b.md",
        "--title",
        "B",
        "--status",
        "pending",
        *scope,
        guard="""
import os
import sqlite3
from pathlib import Path
from draft.plugin_host import registry

finish = registry.finish_call
def exit_after_result(wiki, outcome, *, maintenance_generation):
    Path("invocation.txt").write_text(outcome.invocation_id)
    path = Path(os.environ["XDG_STATE_HOME"]) / "draft/plugin-host/registry.sqlite3"
    with sqlite3.connect(path) as db:
        db.execute("BEGIN IMMEDIATE")
        finish(wiki, outcome, maintenance_generation=maintenance_generation)
        os._exit(87)
registry.finish_call = exit_after_result
""",
    )
    assert stopped.returncode == 87, stopped.stdout + stopped.stderr
    assert (root / "pages/b.md").is_file()
    target = root / "pages/count.md"
    assert target.read_text().endswith("2\n")
    mtime = target.stat().st_mtime_ns
    identifier = (tmp_path / "invocation.txt").read_text()
    receipt = result(
        tmp_path, "plugin", "receipt", identifier, *scope, "--experimental", no_wasm=True
    )
    assert receipt["status"] == "completed"
    assert receipt["effects"][0]["status"] == "published"
    assert "plugin_runs" not in result(
        tmp_path, "query", "page", "pages/a.md", *scope, no_wasm=True
    )
    assert target.stat().st_mtime_ns == mtime

    # A later confirmed change must not be suppressed by the previous completion.
    saved = result(tmp_path, "create", "pages/c.md", "--title", "C", "--status", "pending", *scope)
    assert saved["plugin_runs"][0]["status"] == "completed"
    assert target.read_text().endswith("3\n")
