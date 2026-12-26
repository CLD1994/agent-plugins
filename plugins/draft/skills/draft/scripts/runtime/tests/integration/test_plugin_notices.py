"""真实核心 CLI、签名 Wasm 和发布结果共同验证确认通知。"""

from __future__ import annotations

import json
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Any

import pytest
from pytest_mock import MockerFixture

from tests.integration.plugin_support import FIXTURE, cli, manage, result

KINDS = (
    "page.created",
    "page.updated",
    "page.moved",
    "page.trashed",
    "page.restored",
    "links.changed",
)


@pytest.fixture
def wiki(tmp_path: Path) -> Path:
    root = tmp_path / "wiki"
    result(tmp_path, "init", str(root))
    for name in ("a", "b"):
        result(
            tmp_path,
            "create",
            f"pages/{name}.md",
            "--title",
            name,
            "--status",
            "pending",
            "--root",
            str(root),
        )
    page = root / "pages/a.md"
    page.write_text(page.read_text() + "\n[另一页](b.md)\n")
    return root


def install_recorder(
    tmp_path: Path,
    root: Path,
    *,
    subscriptions: tuple[str, ...] = KINDS,
    reads: tuple[str, ...] = ("pages", "index.md"),
) -> str:
    declaration = json.loads((FIXTURE / "manifest.json").read_text())
    declaration["name"] = "notice-recorder"
    declaration["runtime"]["subscriptions"] = subscriptions
    declaration["runtime"]["notification"]["arguments"]["target"] = "pages/notices.md"
    manifest = tmp_path / "recorder-manifest.json"
    manifest.write_text(json.dumps(declaration))
    package = tmp_path / "recorder"
    subprocess.run(
        [
            sys.executable,
            str(FIXTURE / "build.py"),
            str(package),
            "--wat",
            str(FIXTURE / "notices.wat"),
            "--manifest",
            str(manifest),
        ],
        check=True,
        capture_output=True,
    )
    plugin_id = manage(
        tmp_path, root, "install", str(package), "--publisher-key", str(package / "publisher.pub")
    )["plugin_id"]
    manage(tmp_path, root, "enable", plugin_id)
    grant = [argument for scope in reads for argument in ("--read", scope)]
    manage(tmp_path, root, "grant", plugin_id, *grant, "--publish", "pages/notices.md")
    return plugin_id


def delivered(root: Path, response: dict[str, Any]) -> list[dict[str, str]]:
    assert len(response["plugin_runs"]) == 1
    run = response["plugin_runs"][0]
    assert run["status"] == "completed", run
    assert len(run["effects"]) == 1 and run["effects"][0]["status"] == "published"
    guest = json.loads((root / "pages/notices.md").read_text().splitlines()[-1])
    assert guest["invocation_id"] == run["invocation_id"]
    assert guest["notices"] == run["notices"]
    assert len({notice["operation_id"] for notice in guest["notices"]}) == 1
    assert len({(notice["kind"], notice["path"]) for notice in guest["notices"]}) == len(
        guest["notices"]
    )
    assert all(set(notice) == {"operation_id", "kind", "path"} for notice in guest["notices"])
    return guest["notices"]


@pytest.mark.parametrize("action", ["create", "update", "move", "trash", "restore", "links"])
def test_six_notice_types_reach_real_wasm(tmp_path: Path, wiki: Path, action: str) -> None:
    restore_id = ""
    if action == "restore":
        restore_id = result(tmp_path, "trash", "pages/a.md", "--root", str(wiki))["operation_id"]
    install_recorder(tmp_path, wiki)
    commands = {
        "create": ("create", "pages/c.md", "--title", "C", "--status", "pending"),
        "update": ("status", "set", "pages/a.md", "proposed"),
        "move": ("move", "pages/b.md", "pages/c.md"),
        "trash": ("trash", "pages/a.md"),
        "restore": ("restore", restore_id),
        "links": ("relation", "add", "pages/a.md", "depends_on", "pages/b.md"),
    }
    response = result(tmp_path, *commands[action], "--root", str(wiki))
    notices = delivered(wiki, response)
    kinds = {notice["kind"] for notice in notices}
    expected: dict[str, str] = dict(
        zip(("create", "update", "move", "trash", "restore", "links"), KINDS, strict=True)
    )
    assert expected[action] in kinds
    if action == "update":
        assert kinds == {"page.updated"}
    if action == "move":
        assert {"page.moved", "page.updated", "links.changed"} <= kinds
        assert {(notice["kind"], notice["path"]) for notice in notices} >= {
            ("page.moved", "pages/b.md"),
            ("page.moved", "pages/c.md"),
            ("links.changed", "pages/a.md"),
        }
    assert not any(notice["path"].startswith(".draft/") for notice in notices)


@pytest.mark.parametrize(
    "subscriptions,reads,expected",
    [
        (("page.moved",), ("pages",), {("page.moved", "pages/b.md"), ("page.moved", "pages/c.md")}),
        (("page.moved", "links.changed"), ("pages/a.md",), {("links.changed", "pages/a.md")}),
        (("page.moved",), ("pages/b.md",), {("page.moved", "pages/b.md")}),
    ],
)
def test_subscription_and_scope_filter_before_single_call(
    tmp_path: Path,
    wiki: Path,
    subscriptions: tuple[str, ...],
    reads: tuple[str, ...],
    expected: set[tuple[str, str]],
) -> None:
    install_recorder(tmp_path, wiki, subscriptions=subscriptions, reads=reads)
    response = result(tmp_path, "move", "pages/b.md", "pages/c.md", "--root", str(wiki))
    notices = delivered(wiki, response)
    assert {(notice["kind"], notice["path"]) for notice in notices} == expected


def test_query_dry_run_noop_and_failed_write_do_not_notify(tmp_path: Path, wiki: Path) -> None:
    install_recorder(tmp_path, wiki)
    for arguments in (
        ("check",),
        ("query", "page", "pages/a.md"),
        ("status", "set", "pages/a.md", "pending"),
        ("move", "pages/b.md", "pages/c.md", "--dry-run"),
        ("trash", "pages/a.md", "--dry-run"),
    ):
        response = result(tmp_path, *arguments, "--root", str(wiki), no_wasm=True)
        assert "plugin_runs" not in response
    failed = cli(tmp_path, "move", "pages/b.md", "pages/a.md", "--root", str(wiki), no_wasm=True)
    assert failed.returncode != 0
    assert "plugin_runs" not in json.loads(failed.stdout)
    assert not (wiki / "pages/notices.md").exists()


def test_collapsed_parent_is_moved_not_trashed_or_restored(tmp_path: Path, wiki: Path) -> None:
    result(tmp_path, "promote", "pages/b.md", "pages/a.md", "--root", str(wiki))
    plugin_id = install_recorder(tmp_path, wiki)
    # 先创建派生页，后续通知仅更新它，保持恢复所需的父导航依据。
    manage(
        tmp_path,
        wiki,
        "invoke",
        plugin_id,
        "refresh",
        "--arguments",
        '{"topic":"pages","target":"pages/notices.md"}',
        "--invocation-id",
        uuid.uuid4().hex,
    )
    removed = result(tmp_path, "trash", "pages/b/a.md", "--root", str(wiki))
    notices = delivered(wiki, removed)
    actual = {(item["kind"], item["path"]) for item in notices}
    assert ("page.trashed", "pages/b/a.md") in actual
    assert ("page.moved", "pages/b/index.md") in actual
    assert ("page.moved", "pages/b.md") in actual
    assert ("page.trashed", "pages/b/index.md") not in actual
    restored = result(tmp_path, "restore", removed["operation_id"], "--root", str(wiki))
    actual = {(item["kind"], item["path"]) for item in delivered(wiki, restored)}
    assert ("page.restored", "pages/b/a.md") in actual
    assert ("page.moved", "pages/b.md") in actual
    assert ("page.moved", "pages/b/index.md") in actual
    assert ("page.restored", "pages/b/index.md") not in actual


def test_new_derived_page_does_not_bypass_existing_restore_conflict(
    tmp_path: Path, wiki: Path
) -> None:
    install_recorder(tmp_path, wiki)
    removed = result(tmp_path, "trash", "pages/a.md", "--root", str(wiki))
    delivered(wiki, removed)
    before = (wiki / "pages/notices.md").read_bytes()
    refused = cli(tmp_path, "restore", removed["operation_id"], "--root", str(wiki), no_wasm=True)
    assert refused.returncode != 0
    response = json.loads(refused.stdout)
    assert response["error"]["code"] == "trash.restore_conflict"
    assert "plugin_runs" not in response
    assert (wiki / "pages/notices.md").read_bytes() == before
    recoverable = result(tmp_path, "query", "recoverable", "--root", str(wiki), no_wasm=True)
    assert "plugin_runs" not in recoverable
    assert [(item["operation_id"], item["page"]) for item in recoverable["items"]] == [
        (removed["operation_id"], "pages/a.md")
    ]
    assert not (wiki / "pages/a.md").exists()


@pytest.mark.parametrize("action", ["move", "trash", "restore"])
def test_plugin_failure_preserves_confirmed_structural_result(
    tmp_path: Path,
    wiki: Path,
    action: str,
) -> None:
    result(
        tmp_path,
        "create",
        "pages/notices.md",
        "--title",
        "用户页面",
        "--status",
        "pending",
        "--root",
        str(wiki),
    )
    restore_id = ""
    if action == "restore":
        restore_id = result(tmp_path, "trash", "pages/a.md", "--root", str(wiki))["operation_id"]
    install_recorder(tmp_path, wiki)
    before = (wiki / "pages/notices.md").read_bytes()
    command = {
        "move": ("move", "pages/b.md", "pages/c.md"),
        "trash": ("trash", "pages/a.md"),
        "restore": ("restore", restore_id),
    }
    response = result(tmp_path, *command[action], "--root", str(wiki))
    assert len(response["plugin_runs"]) == 1
    assert response["plugin_runs"][0]["error"] == "plugin.target_unowned"
    assert (wiki / "pages/notices.md").read_bytes() == before
    if action == "move":
        assert (wiki / "pages/c.md").exists() and not (wiki / "pages/b.md").exists()
    else:
        assert (wiki / "pages/a.md").exists() is (action == "restore")


@pytest.mark.parametrize("action", ["move", "trash"])
def test_visible_but_unconfirmed_structural_write_does_not_notify(
    tmp_path: Path,
    wiki: Path,
    action: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from draft.cli import main
    from draft.operations import DurabilityStep, durability_observer_scope

    install_recorder(tmp_path, wiki)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    before = (wiki / "index.md").read_bytes()

    class FailAfterVisibleWrite:
        def checkpoint(self, step: DurabilityStep) -> None:
            if step is DurabilityStep.JOURNAL_WRITE and (wiki / "index.md").read_bytes() != before:
                raise OSError("cannot confirm after the page changed")

    args = ["move", "pages/b.md", "pages/c.md"] if action == "move" else ["trash", "pages/a.md"]
    with durability_observer_scope(FailAfterVisibleWrite()):
        code = main([*args, "--root", str(wiki), "--json"])
    response = json.loads(capsys.readouterr().out)
    assert code != 0
    assert (wiki / "index.md").read_bytes() != before
    assert "plugin_runs" not in response
    assert not (wiki / "pages/notices.md").exists()
    result(tmp_path, "recover", "--root", str(wiki))


def test_restored_files_are_not_confirmation_before_cleanup(
    tmp_path: Path,
    wiki: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    mocker: MockerFixture,
) -> None:
    from draft.cli import main
    from draft.operations import read_lock

    removed = result(tmp_path, "trash", "pages/a.md", "--root", str(wiki))
    install_recorder(tmp_path, wiki)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    cleanup = mocker.patch(
        "draft.trash.clean_authoritative_package",
        autospec=True,
        side_effect=OSError("cleanup unavailable"),
    )
    code = main(["restore", removed["operation_id"], "--root", str(wiki), "--json"])
    response = json.loads(capsys.readouterr().out)
    assert code != 0 and cleanup.call_count == 1
    assert (wiki / "pages/a.md").exists() and read_lock(wiki) is not None
    assert "plugin_runs" not in response
    assert not (wiki / "pages/notices.md").exists()
    mocker.stop(cleanup)
    recovered = result(tmp_path, "recover", "--root", str(wiki), no_wasm=True)
    assert "plugin_runs" not in recovered and read_lock(wiki) is None


def test_notification_rechecks_permission_before_guest_receives_context(
    tmp_path: Path,
    wiki: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from draft.cli import main
    from draft.plugin_host import runner
    from draft.plugin_host.host import HostSession

    plugin_id = install_recorder(tmp_path, wiki)
    run = runner.run_module

    def change_scope(host: HostSession) -> None:
        manage(tmp_path, wiki, "revoke", plugin_id)
        manage(
            tmp_path,
            wiki,
            "grant",
            plugin_id,
            "--read",
            "pages/notices.md",
            "--publish",
            "pages/notices.md",
        )
        run(host)

    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setattr(runner, "run_module", change_scope)
    code = main(["move", "pages/b.md", "pages/c.md", "--root", str(wiki), "--json"])
    response = json.loads(capsys.readouterr().out)
    assert code == 0 and (wiki / "pages/c.md").exists()
    assert response["plugin_runs"][0]["error"] == "plugin.permission_denied"
    assert not (wiki / "pages/notices.md").exists()


@pytest.mark.parametrize(
    "reads,subscriptions",
    [
        (("pages",), ("page.restored",)),
        (("pages/notices.md",), KINDS),
    ],
)
def test_unmatched_type_or_scope_does_not_load_wasm(
    tmp_path: Path,
    wiki: Path,
    reads: tuple[str, ...],
    subscriptions: tuple[str, ...],
) -> None:
    install_recorder(tmp_path, wiki, reads=reads, subscriptions=subscriptions)
    response = result(
        tmp_path, "move", "pages/b.md", "pages/c.md", "--root", str(wiki), no_wasm=True
    )
    assert "plugin_runs" not in response
    assert not (wiki / "pages/notices.md").exists()
