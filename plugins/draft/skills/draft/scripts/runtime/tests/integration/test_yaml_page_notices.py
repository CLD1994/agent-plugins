"""在显式启用的 YAML Wiki 中运行核心命令和真实订阅者。"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

from draft.frontmatter import write_frontmatter_plugin_fields
from tests.integration.metadata_support import install_subscriber
from tests.integration.plugin_support import KINDS, cli, result

pytestmark = pytest.mark.usefixtures("formal_plugin_packages")


def prepare_wiki(tmp_path: Path) -> Path:
    root = tmp_path / "wiki"
    result(tmp_path, "init", str(root), "--experimental-yaml")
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
    return root


def notices(payload: dict[str, Any], plugin: str) -> set[tuple[str, str]]:
    outcomes = payload["plugin_runs"]
    assert len(outcomes) == 1 and outcomes[0]["plugin_id"] == plugin
    subscription = outcomes[0]
    assert subscription["status"] == "completed", subscription
    events = subscription["notices"]
    operations = {item["operation_id"] for item in events}
    assert len(operations) == 1 and re.fullmatch(r"[0-9a-f]{32}", next(iter(operations)))
    if "operation_id" in payload:
        assert operations == {payload["operation_id"]}
    assert all(set(item) == {"operation_id", "kind", "path"} for item in events)
    pairs = {(event["kind"], event["path"]) for event in events}
    assert len(pairs) == len(events)
    return pairs


def test_yaml_core_lifecycle_delivers_all_six_kinds_to_real_subscriber(tmp_path: Path) -> None:
    root = prepare_wiki(tmp_path)
    source = root / "pages/a.md"
    source.write_bytes(source.read_bytes() + b"\n[second](b.md)\n")
    plugin = install_subscriber(
        tmp_path, root, "lifecycle", "pages", subscriptions=KINDS, read_page=False
    )

    def run(*arguments: str) -> dict[str, Any]:
        return result(tmp_path, *arguments, "--root", str(root))

    created = run("create", "pages/c.md", "--title", "C", "--status", "pending")
    assert notices(created, plugin) == {("page.created", "pages/c.md")}

    updated = run("status", "set", "pages/a.md", "confirmed")
    assert notices(updated, plugin) == {("page.updated", "pages/a.md")}

    moved = run("move", "pages/b.md", "pages/renamed.md")
    changes = notices(moved, plugin)
    assert changes == {
        ("page.moved", "pages/b.md"),
        ("page.moved", "pages/renamed.md"),
        ("page.updated", "pages/a.md"),
        ("links.changed", "pages/a.md"),
    }
    assert b"[second](renamed.md)" in source.read_bytes()

    trashed = run("trash", "pages/c.md")
    assert notices(trashed, plugin) == {("page.trashed", "pages/c.md")}
    restored = run("restore", trashed["operation_id"])
    assert notices(restored, plugin) == {("page.restored", "pages/c.md")}
    assert (root / "pages/c.md").is_file()
    assert "plugin_runs" not in run("query", "page", "pages/a.md")


def test_yaml_move_treats_markdown_shaped_record_as_a_field_not_a_body_link(tmp_path: Path) -> None:
    root = prepare_wiki(tmp_path)
    result(tmp_path, "promote", "pages/b.md", "pages/a.md", "--root", str(root))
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
    )
    source = Path("pages/c.md")
    page = root / source
    note = "[phantom](absent.md)"
    page.write_text(
        write_frontmatter_plugin_fields(
            page.read_text(),
            source,
            f"ed25519:{'0' * 64}/demo",
            {"note": note},
        )
    )
    plugin = install_subscriber(
        tmp_path, root, "mover", "pages", subscriptions=KINDS, read_page=False
    )
    moved = result(tmp_path, "move", "pages/c.md", "pages/b/c.md", "--root", str(root))
    changes = notices(moved, plugin)
    assert ("page.moved", "pages/b/c.md") in changes
    assert ("links.changed", "pages/b/index.md") in changes
    assert ("links.changed", "pages/b/c.md") not in changes
    assert ("links.changed", "pages/c.md") not in changes
    assert note in (root / "pages/b/c.md").read_text()


def test_yaml_writes_that_never_happened_do_not_run_subscriber(tmp_path: Path) -> None:
    root = prepare_wiki(tmp_path)
    install_subscriber(tmp_path, root, "watcher", "pages", subscriptions=KINDS, read_page=False)
    for arguments in (
        ("check",),
        ("query", "page", "pages/a.md"),
        ("status", "set", "pages/a.md", "pending"),
        ("move", "pages/b.md", "pages/c.md", "--dry-run"),
        ("trash", "pages/b.md", "--dry-run"),
    ):
        assert "plugin_runs" not in result(tmp_path, *arguments, "--root", str(root), no_wasm=True)
    failed = cli(tmp_path, "move", "pages/b.md", "pages/a.md", "--root", str(root), no_wasm=True)
    assert failed.returncode != 0
    assert "plugin_runs" not in json.loads(failed.stdout)


def test_successful_yaml_query_can_reconcile_a_confirmed_core_write(tmp_path: Path) -> None:
    root = prepare_wiki(tmp_path)
    plugin = install_subscriber(
        tmp_path, root, "catchup", "pages", subscriptions=KINDS, read_page=False
    )
    interrupt = """
import os
from draft.plugin_host import cli
def stop(*args, **kwargs):
    os._exit(88)
cli.after_changes = stop
"""
    died = cli(
        tmp_path, "status", "set", "pages/a.md", "confirmed", "--root", str(root), guard=interrupt
    )
    assert died.returncode == 88 and not died.stdout, died.stdout + died.stderr
    for no_write in (
        ("check",),
        ("status", "set", "pages/a.md", "confirmed"),
        ("move", "pages/b.md", "pages/c.md", "--dry-run"),
    ):
        assert "plugin_runs" not in result(tmp_path, *no_write, "--root", str(root), no_wasm=True)
    args = ("query", "page", "pages/a.md", "--root", str(root))
    query = result(tmp_path, *args)
    runs = query["plugin_runs"]
    assert len(runs) == 1 and runs[0]["plugin_id"] == plugin
    assert runs[0]["status"] == "completed" and runs[0]["notices"] == []
    assert "plugin_runs" not in result(tmp_path, *args, no_wasm=True)


def test_collapsing_and_restoring_yaml_topic_moves_hub_without_replacing_it(tmp_path: Path) -> None:
    root = prepare_wiki(tmp_path)
    result(tmp_path, "promote", "pages/b.md", "pages/a.md", "--root", str(root))
    plugin = install_subscriber(
        tmp_path, root, "hub", "pages", subscriptions=KINDS, read_page=False
    )
    removed = result(tmp_path, "trash", "pages/b/a.md", "--root", str(root))
    removal = notices(removed, plugin)
    move = {("page.moved", "pages/b/index.md"), ("page.moved", "pages/b.md")}
    assert move | {("page.trashed", "pages/b/a.md")} <= removal
    assert ("page.trashed", "pages/b/index.md") not in removal
    added = result(tmp_path, "restore", removed["operation_id"], "--root", str(root))
    restoration = notices(added, plugin)
    assert move | {("page.restored", "pages/b/a.md")} <= restoration
    assert ("page.restored", "pages/b/index.md") not in restoration
