"""用安装后的签名模块提交一笔两页事务并查证中断后的结果。"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from tests.integration.metadata_support import (
    INTERRUPT_AFTER_ONE_PAGE,
    METADATA_TARGETS,
    build_module,
    install_metadata_writer,
    install_subscriber,
    metadata_invocation,
    metadata_pages,
    metadata_receipt,
)
from tests.integration.plugin_support import FIXTURE, cli, manage, result

pytestmark = pytest.mark.usefixtures("formal_plugin_packages")


def test_metadata_write_has_one_receipt_for_both_pages(tmp_path: Path) -> None:
    root, plugin = install_metadata_writer(tmp_path)
    written = result(tmp_path, *metadata_invocation(root, plugin))
    assert len(written["effects"]) == 1
    effect = written["effects"][0]
    assert effect["targets"] == METADATA_TARGETS and effect["status"] == "updated"
    assert metadata_receipt(tmp_path, root) == written
    a, b = metadata_pages(root)
    assert b'"$page": "pages/b.md"' in a and b'"$page": "pages/a.md"' in b
    assert plugin.encode() in a and plugin.encode() in b
    repeated = result(tmp_path, *metadata_invocation(root, plugin))
    assert repeated == written
    same = result(tmp_path, *metadata_invocation(root, plugin, "b" * 32))
    assert same["effects"][0]["status"] == "unchanged"
    assert (a, b) == metadata_pages(root)
    manage(tmp_path, root, "disable", plugin)
    result(tmp_path, "move", "pages/b.md", "pages/moved.md", "--root", str(root), no_wasm=True)
    assert b'"$page": "pages/moved.md"' in (root / METADATA_TARGETS[0]).read_bytes()
    assert b'"$page": "pages/a.md"' in (root / "pages/moved.md").read_bytes()


@pytest.mark.parametrize(
    ("read_b", "allow_b", "error"),
    [(False, True, "plugin.sources_changed"), (True, False, "plugin.permission_denied")],
)
def test_wasm_cannot_commit_a_partially_observed_or_granted_batch(
    tmp_path: Path, read_b: bool, allow_b: bool, error: str
) -> None:
    root, plugin = install_metadata_writer(tmp_path, read_b=read_b, allow_b=allow_b)
    old = metadata_pages(root)
    denied = cli(tmp_path, *metadata_invocation(root, plugin))
    assert denied.returncode == 3, denied.stdout + denied.stderr
    payload = json.loads(denied.stdout)
    assert payload["error"] == error
    assert payload["effects"][0]["status"] == "rejected"
    assert metadata_pages(root) == old


@pytest.mark.parametrize("targeted", [False, True], ids=["core", "plugin"])
def test_recover_completes_existing_batch_and_readonly_receipt_never_runs_guest(
    tmp_path: Path,
    targeted: bool,
) -> None:
    root, plugin = install_metadata_writer(tmp_path)
    died = cli(tmp_path, *metadata_invocation(root, plugin), guard=INTERRUPT_AFTER_ONE_PAGE)
    assert died.returncode == 87 and not died.stdout, died.stdout + died.stderr
    partial = metadata_pages(root)
    pending = metadata_receipt(tmp_path, root)
    assert pending["status"] == "unconfirmed"
    assert pending["metadata_evidence"][0]["state"] == "unconfirmed"
    operation = pending["effects"][0]["operation_id"]
    command = (
        "plugin",
        "recover-metadata",
        pending["invocation_id"],
        operation,
        "--root",
        str(root),
        "--experimental",
    )
    before = metadata_receipt(tmp_path, root)
    assert before == pending and metadata_pages(root) == partial
    if not targeted:
        assert result(tmp_path, "recover", "--root", str(root), no_wasm=True)["fixed_count"] == 1
        evidence = metadata_receipt(tmp_path, root)
        assert evidence["metadata_evidence"] == [
            {"operation_id": operation, "targets": METADATA_TARGETS, "state": "batch_confirmed"}
        ]
    confirmed = result(tmp_path, *command, no_wasm=True)
    assert confirmed["status"] == "unconfirmed"
    assert confirmed["effects"][0]["operation_id"] == operation
    assert confirmed["effects"][0]["status"] == "updated"
    assert result(tmp_path, *command, no_wasm=True) == confirmed
    committed = metadata_pages(root)
    assert b'"$page": "pages/b.md"' in committed[0] and b'"$page": "pages/a.md"' in committed[1]
    assert result(tmp_path, "recover", "--root", str(root), no_wasm=True)["fixed_count"] == 0
    assert confirmed == metadata_receipt(tmp_path, root) and metadata_pages(root) == committed
    second = root / METADATA_TARGETS[1]
    second.write_bytes(committed[1] + b"\nEdited after recovery.\n")
    assert confirmed == metadata_receipt(tmp_path, root)
    assert second.read_bytes().endswith(b"Edited after recovery.\n")


def test_common_publisher_keeps_core_yaml_authoritative(tmp_path: Path) -> None:
    from tests.integration.plugin_support import enable

    root = tmp_path / "wiki"
    result(tmp_path, "init", str(root), "--experimental-yaml")
    package = tmp_path / "legacy"
    subprocess.run(
        [sys.executable, str(FIXTURE / "build.py"), str(package)], check=True, capture_output=True
    )
    installed = manage(
        tmp_path, root, "install", str(package), "--publisher-key", str(package / "publisher.pub")
    )["plugin_id"]
    enable(tmp_path, root, installed)
    response = cli(
        tmp_path,
        "plugin",
        "invoke",
        installed,
        "refresh",
        "--arguments",
        '{"topic":"pages","target":"pages/count.md"}',
        "--invocation-id",
        "f" * 32,
        "--root",
        str(root),
        "--experimental",
    )
    assert response.returncode == 0, response.stdout + response.stderr
    assert json.loads(response.stdout)["effects"][0]["status"] == "published"
    page = (root / "pages/count.md").read_bytes()
    _, yaml, body = page.split(b"---", 2)
    assert yaml.strip() == b'status: pending\nparent: "index.md"'
    assert b"# " in body and b"draft:publication:" in body
    assert result(tmp_path, "check", "--root", str(root))["ok"]


@pytest.mark.parametrize("mode", [0, 1])
def test_host_binds_only_the_content_wasm_actually_read(tmp_path: Path, mode: int) -> None:
    root, plugin = install_metadata_writer(tmp_path, mode=mode)
    old_a, old_b = metadata_pages(root)
    guard = """
from draft.plugin_host.host import HostSession
update = HostSession.update_metadata
def change_body_then_update(host, body):
    second = host.wiki / "pages/b.md"
    second.write_bytes(second.read_bytes() + b"\\nNew paragraph.\\n")
    return update(host, body)
HostSession.update_metadata = change_body_then_update
"""
    run = cli(tmp_path, *metadata_invocation(root, plugin), guard=guard)
    a, b = metadata_pages(root)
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


def test_wiki_limits_reject_or_accept_same_seventeen_page_request(tmp_path: Path) -> None:
    pages = [f"pages/p{idx:02}.md" for idx in range(17)]
    edits = [{"page": page, "fields": {"checked": True}} for page in pages]
    package = build_module(tmp_path, edits=edits)
    receipts: list[dict[str, object]] = []
    for label in ("default", "higher"):
        root = tmp_path / label
        scope = ("--root", str(root), "--experimental")
        result(tmp_path, "init", str(root), "--experimental-yaml")
        for page in pages:
            result(
                tmp_path,
                "create",
                page,
                "--title",
                page,
                "--status",
                "proposed",
                "--root",
                str(root),
            )
        plugin = manage(
            tmp_path,
            root,
            "install",
            str(package),
            "--publisher-key",
            str(package / "publisher.pub"),
        )["plugin_id"]
        manage(tmp_path, root, "enable", plugin)
        manage(tmp_path, root, "grant", plugin, "--read", "pages", "--write-metadata", "pages")
        assert result(tmp_path, "plugin", "metadata-limit", *scope, no_wasm=True)["pages"] == 16
        if label == "higher":
            assert (
                result(tmp_path, "plugin", "metadata-limit", "--pages", "17", *scope, no_wasm=True)[
                    "pages"
                ]
                == 17
            )
            bad = cli(tmp_path, "plugin", "metadata-limit", "--pages", "129", *scope, no_wasm=True)
            assert bad.returncode != 0
        before = [(root / page).read_bytes() for page in pages]
        invoked = cli(tmp_path, *metadata_invocation(root, plugin))
        outcome = json.loads(invoked.stdout)
        after = [(root / page).read_bytes() for page in pages]
        assert outcome == metadata_receipt(tmp_path, root)
        receipts.append(outcome)
        if label == "default":
            assert invoked.returncode == 3
            assert outcome["error"] == "plugin.metadata_limit_exceeded"
            assert outcome["details"] == ["requested_pages=17", "effective_limit=16"]
            assert outcome["effects"] == [] and before == after
        else:
            assert invoked.returncode == 0, invoked.stdout
            assert outcome["effects"][0]["targets"] == pages
            assert outcome["effects"][0]["status"] == "updated"
            assert all(b'"checked": true' in content for content in after)


def test_second_batch_cannot_cancel_first_batch(tmp_path: Path) -> None:
    root, plugin = install_metadata_writer(tmp_path, repeat=True)
    command = cli(tmp_path, *metadata_invocation(root, plugin))
    assert command.returncode == 3
    outcome = json.loads(command.stdout)
    assert outcome["error"] == "plugin.metadata_batch_already_requested"
    assert len(outcome["effects"]) == 1 and outcome["effects"][0]["status"] == "updated"
    assert metadata_receipt(tmp_path, root) == outcome


def test_writable_subscriber_notifies_other_plugin_without_receiving_its_own_write(
    tmp_path: Path,
) -> None:
    root, writer = install_metadata_writer(tmp_path, subscriptions=("page.updated",))
    watcher = install_subscriber(tmp_path, root, "watch-fields", "pages/b.md")
    options = ("--root", str(root))
    # The watcher cannot see the original update on A, so it can only receive the
    # confirmed metadata batch's update on B.
    payload = result(tmp_path, "status", "set", "pages/a.md", "pending", *options)
    runs = payload["plugin_runs"]
    assert [run["plugin_id"] for run in runs] == [writer, watcher]
    effect = runs[0]["effects"][0]
    assert effect["status"] == "updated" and effect["targets"] == METADATA_TARGETS
    assert runs[1]["notices"] == [
        {"kind": "page.updated", "operation_id": effect["operation_id"], "path": "pages/b.md"}
    ]
    saved = result(tmp_path, "status", "set", "pages/a.md", "proposed", *options)
    assert [run["plugin_id"] for run in saved["plugin_runs"]] == [writer]
    assert saved["plugin_runs"][0]["effects"][0]["status"] == "unchanged"


def test_interrupted_writable_notification_does_not_replay_to_origin(tmp_path: Path) -> None:
    root, _ = install_metadata_writer(tmp_path, subscriptions=("page.updated",))
    watcher = install_subscriber(tmp_path, root, "watch-fields", "pages/b.md")
    options = ("--root", str(root))
    interrupted = cli(
        tmp_path,
        "status",
        "set",
        "pages/a.md",
        "pending",
        *options,
        guard="""
import os
from draft.plugin_host import service
dispatch = service.dispatch_notices
def leave_before_followups(*args, **kwargs):
    dispatch(*args, **kwargs)
    os._exit(87)
service.dispatch_notices = leave_before_followups
""",
    )
    assert interrupted.returncode == 87, interrupted.stdout + interrupted.stderr
    committed = metadata_pages(root)
    assert b'"$page": "pages/a.md"' in committed[1]
    refreshed = result(tmp_path, "query", "page", "pages/a.md", *options)
    assert [run["plugin_id"] for run in refreshed["plugin_runs"]] == [watcher]
    assert refreshed["plugin_runs"][0]["notices"] == []
    assert refreshed["plugin_runs"][0]["status"] == "completed"
    assert metadata_pages(root) == committed
    assert "plugin_runs" not in result(
        tmp_path, "query", "page", "pages/a.md", *options, no_wasm=True
    )


def test_recovery_records_core_rollback_without_retrying_guest(tmp_path: Path) -> None:
    root, plugin = install_metadata_writer(tmp_path, allow_b=False)
    initial = metadata_pages(root)
    stopped = cli(
        tmp_path,
        *metadata_invocation(root, plugin),
        guard="""
import os
from draft.plugin_host import metadata_records
def stop_after_rollback(*args, **kwargs):
    os._exit(87)
metadata_records.settle_metadata_effect = stop_after_rollback
""",
    )
    assert stopped.returncode == 87, stopped.stdout + stopped.stderr
    pending = metadata_receipt(tmp_path, root)
    assert pending["status"] == "unconfirmed"
    assert pending["metadata_evidence"][0]["state"] == "batch_rolled_back"
    operation = pending["effects"][0]["operation_id"]
    command = (
        "plugin",
        "recover-metadata",
        pending["invocation_id"],
        operation,
        "--root",
        str(root),
        "--experimental",
    )
    verified = result(tmp_path, *command, no_wasm=True)
    assert verified["status"] == "unconfirmed"
    assert verified["effects"][0]["status"] == "rolled_back"
    assert verified["effects"][0]["operation_id"] == operation
    assert result(tmp_path, *command, no_wasm=True) == verified
    assert metadata_pages(root) == initial
