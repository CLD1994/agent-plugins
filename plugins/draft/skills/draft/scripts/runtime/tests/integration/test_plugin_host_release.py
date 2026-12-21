"""用指定候选安装包验证六类通知、普通 Markdown 与旧关系相容行为。"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import tarfile
import uuid
from pathlib import Path
from typing import Any

import pytest

from tests.integration.distribution_support import (
    InstalledCli,
    InstalledRuntime,
    build_runtime,
    inspect_installation,
    supplied_runtime,
)
from tests.integration.plugin_support import KINDS, build_recorder, delivered
from tests.support.paths import RUNTIME_ROOT

pytestmark = [
    pytest.mark.usefixtures("formal_plugin_packages"),
    pytest.mark.network,
    pytest.mark.skipif(sys.platform != "linux", reason="本阶段只在 Linux 验收写入和恢复"),
]
OLD_REVISION = "50b91274c705a818c13514d703a1db5b966547f6"


@pytest.fixture(scope="module")
def old_runtime(tmp_path_factory: pytest.TempPathFactory) -> InstalledRuntime:
    directory = tmp_path_factory.mktemp("old-install")
    supplied = supplied_runtime("DRAFT_BASELINE", directory)
    if supplied is not None:
        information = inspect_installation(supplied)
        assert "wasmtime" not in information["versions"]
        print("OLD_INSTALL " + json.dumps({"revision": OLD_REVISION, **information}))
        return supplied
    repo = Path(
        subprocess.check_output(
            ["git", "rev-parse", "--show-toplevel"], cwd=RUNTIME_ROOT, text=True
        ).strip()
    )
    archive = directory / "source.tar"
    relative = RUNTIME_ROOT.relative_to(repo)
    subprocess.run(
        ["git", "archive", "--format=tar", "-o", str(archive), OLD_REVISION, str(relative)],
        cwd=repo,
        check=True,
        capture_output=True,
        timeout=30,
    )
    with tarfile.open(archive) as source:
        source.extractall(directory / "source", filter="data")
    runtime = build_runtime(directory / "source" / relative, directory / "install")
    information = inspect_installation(runtime)
    assert "wasmtime" not in information["versions"]
    print("OLD_INSTALL " + json.dumps({"revision": OLD_REVISION, **information}))
    return runtime


def test_same_wheel_delivers_all_six_notices(
    tmp_path: Path, candidate_runtime: InstalledRuntime
) -> None:
    command = candidate_runtime.at(tmp_path)
    root = tmp_path / "wiki"
    command("init", str(root), "--experimental-yaml")
    for name in ("a", "b"):
        command(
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
    page.write_bytes(page.read_bytes() + b"\n[Other](b.md)\n")
    package = build_recorder(tmp_path)

    def plugin(action: str, *args: str) -> dict[str, Any]:
        return command("plugin", action, *args, "--root", str(root), "--experimental")

    plugin_id = plugin("install", str(package), "--publisher-key", str(package / "publisher.pub"))[
        "plugin_id"
    ]
    plugin("enable", plugin_id)
    plugin(
        "grant", plugin_id, "--read", "pages", "--read", "index.md", "--publish", "pages/notices.md"
    )
    # 先创建此参考插件的派生页，避免回收期间新建同父级页面改变恢复依据。
    plugin(
        "invoke",
        plugin_id,
        "refresh",
        "--arguments",
        '{"topic":"pages","target":"pages/notices.md"}',
        "--invocation-id",
        uuid.uuid4().hex,
    )
    seen: set[str] = set()
    for expected, args in (
        ("page.created", ("create", "pages/c.md", "--title", "C", "--status", "pending")),
        ("page.updated", ("status", "set", "pages/a.md", "proposed")),
        ("links.changed", ("move", "pages/b.md", "pages/d.md")),
        ("page.moved", ("move", "pages/d.md", "pages/e.md")),
    ):
        response = command(*args, "--root", str(root))
        kinds = {notice["kind"] for notice in delivered(root, response)}
        assert expected in kinds
        seen.update(kinds)
    removed = command("trash", "pages/c.md", "--root", str(root))
    seen.update(item["kind"] for item in delivered(root, removed))
    restored = command("restore", removed["operation_id"], "--root", str(root))
    seen.update(item["kind"] for item in delivered(root, restored))
    assert seen == set(KINDS)
    assert command("check", "--root", str(root))["ok"] is True


def _markdown(root: Path) -> dict[str, bytes]:
    return {path.relative_to(root).as_posix(): path.read_bytes() for path in root.rglob("*.md")}


def test_same_wheel_plain_wiki_bytes_and_interrupted_move(
    tmp_path: Path, candidate_runtime: InstalledRuntime
) -> None:
    command = candidate_runtime.at(tmp_path)
    root = tmp_path / "plain"
    initial = {
        "index.md": b"# Home\n[Topic](notes/topic.md#topic)\n",
        "notes/topic.md": b"# Topic\r\n[Peer](peer.md?view=1#peer)\r\n",
        "notes/peer.md": b"# Peer\n[Topic](topic.md#topic)\n",
    }
    for name, raw in initial.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
    (root / "archive").mkdir()
    assert command("wiki", "search", str(root), "Peer")["matches"] == [
        {"path": "notes/peer.md", "line": 1, "text": "# Peer"},
        {"path": "notes/topic.md", "line": 2, "text": "[Peer](peer.md?view=1#peer)"},
    ]
    before = command("wiki", "read", str(root), "notes/topic.md")
    assert before["content"].encode() == initial["notes/topic.md"]
    assert before["sha256"] == hashlib.sha256(initial["notes/topic.md"]).hexdigest()
    addition = "\r\n追加正文。  \r\n".encode()
    payload = tmp_path / "append.md"
    payload.write_bytes(addition)
    command(
        "wiki",
        "append",
        str(root),
        "notes/topic.md",
        "--from-file",
        str(payload),
        "--expect-sha256",
        before["sha256"],
    )
    initial["notes/topic.md"] += addition
    assert _markdown(root) == initial
    assert not command("wiki", "check", str(root))["issues"]
    backlinks = command("wiki", "backlinks", str(root), "notes/topic.md")["backlinks"]
    assert [(item["path"], item["destination"]) for item in backlinks] == [
        ("index.md", "notes/topic.md#topic"),
        ("notes/peer.md", "topic.md#topic"),
    ]
    command("wiki", "move-plan", str(root), "notes/topic.md", "archive/topic.md")
    assert _markdown(root) == initial
    assert not (root / ".draft/draft.json").exists()
    interrupted = command.execute(
        "python",
        "-c",
        """
import os
import sys
from draft.cli import main
from draft import wiki_move_apply
original = wiki_move_apply._replace_backlink
def interrupt(*args, **kwargs):
    original(*args, **kwargs)
    os._exit(81)
wiki_move_apply._replace_backlink = interrupt
raise SystemExit(main(sys.argv[1:]))
""",
        "wiki",
        "move",
        str(root),
        "notes/topic.md",
        "archive/topic.md",
        "--json",
    )
    assert interrupted.returncode == 81 and interrupted.stdout == "", interrupted.stderr
    assert (root / "notes/topic.md").read_bytes() == initial["notes/topic.md"]
    assert (root / "archive/topic.md").is_file()
    assert (
        sum((root / name).read_bytes() != initial[name] for name in ("index.md", "notes/peer.md"))
        == 1
    )
    expected = {
        "index.md": initial["index.md"].replace(b"notes/topic.md", b"archive/topic.md"),
        "notes/peer.md": initial["notes/peer.md"].replace(b"](topic.md", b"](../archive/topic.md"),
        "archive/topic.md": initial["notes/topic.md"].replace(b"](peer.md", b"](../notes/peer.md"),
    }
    command("wiki", "move-recover", str(root))
    assert _markdown(root) == expected
    assert command("wiki", "move-recover", str(root))["status"] == "no_pending"
    assert _markdown(root) == expected
    assert not command("wiki", "check", str(root))["issues"]
    assert (
        command("wiki", "read", str(root), "archive/topic.md")["content"].encode()
        == expected["archive/topic.md"]
    )
    assert [
        item["path"]
        for item in command("wiki", "backlinks", str(root), "archive/topic.md")["backlinks"]
    ] == ["index.md", "notes/peer.md"]
    assert not (root / ".draft/draft.json").exists()
    assert not (tmp_path / "machine-state").exists()
    # 再走一次完整 move 回复路径；往返后仍逐字保留追加正文与原链接。
    command("wiki", "move", str(root), "archive/topic.md", "notes/topic.md")
    assert _markdown(root) == initial
    assert not command("wiki", "check", str(root))["issues"]
    assert not (root / ".draft/draft.json").exists()


def _legacy_commands(
    command: InstalledCli, root: Path
) -> tuple[list[dict[str, Any]], list[dict[str, bytes]]]:
    results: list[dict[str, Any]] = []
    snapshots: list[dict[str, bytes]] = []
    for args in (
        ("query", "page", "pages/a.md"),
        ("query", "relations", "pages/a.md", "--direction", "outgoing"),
        ("query", "relations", "pages/b.md", "--direction", "incoming"),
        ("relation", "remove", "pages/a.md", "challenges", "pages/b.md"),
        ("relation", "add", "pages/c.md", "challenges", "pages/a.md"),
        ("relation", "add", "pages/a.md", "depends_on", "pages/b.md"),
        ("relation", "add", "pages/a.md", "depends_on", "pages/b.md"),
        ("move", "pages/b.md", "pages/d.md"),
        ("query", "relations", "pages/a.md", "--direction", "outgoing"),
        ("query", "page", "pages/d.md"),
        ("check",),
        ("generate-conclusions",),
        ("generate-conclusions",),
        ("check",),
    ):
        completed = command.execute(
            "python",
            "-c",
            """
import sys
class NoWasm:
    def find_spec(self, fullname, *args):
        if fullname == 'wasmtime':
            raise AssertionError('disabled plugins loaded Wasmtime')
sys.meta_path.insert(0, NoWasm())
from draft.cli import main
raise SystemExit(main(sys.argv[1:]))
""",
            *args,
            "--root",
            str(root),
            "--json",
        )
        assert completed.returncode == 0, completed.stdout + completed.stderr
        response = json.loads(completed.stdout)
        assert "plugin_runs" not in response
        # 只归一化两份样本的根路径；其他公共字段逐项比较。
        results.append(json.loads(json.dumps(response).replace(str(root), "<ROOT>")))
        snapshots.append(
            {**_markdown(root), ".draft/draft.json": (root / ".draft/draft.json").read_bytes()}
        )
    return results, snapshots


def test_old_relations_match_without_plugins_or_migration(
    tmp_path: Path, candidate_runtime: InstalledRuntime, old_runtime: InstalledRuntime
) -> None:
    old = old_runtime.at(tmp_path / "old-client")
    current = candidate_runtime.at(tmp_path / "candidate-client")
    root = tmp_path / "old-wiki"
    old("init", str(root))
    for name in ("a", "b", "c"):
        old(
            "create",
            f"pages/{name}.md",
            "--title",
            name,
            "--status",
            "pending",
            "--root",
            str(root),
        )
        page = root / f"pages/{name}.md"
        page.write_bytes(page.read_bytes() + "\n保留正文，普通文本 pages/b.md。  \r\n".encode())
    old("relation", "add", "pages/a.md", "challenges", "pages/b.md", "--root", str(root))
    old("status", "set", "pages/a.md", "confirmed", "--root", str(root))
    old("check", "--root", str(root))
    copied = tmp_path / "candidate-wiki"
    shutil.copytree(root, copied)
    original = _markdown(root)
    marker = (root / ".draft/draft.json").read_bytes()
    assert _markdown(copied) == original
    assert b"> " in original["pages/a.md"] and not original["pages/a.md"].startswith(b"---")
    package = build_recorder(tmp_path)
    refused = current(
        "plugin",
        "install",
        str(package),
        "--publisher-key",
        str(package / "publisher.pub"),
        "--root",
        str(copied),
        success=False,
    )
    assert refused["error"]["code"] == "plugin.page_protocol_unsupported"
    assert _markdown(copied) == original
    assert (copied / ".draft/draft.json").read_bytes() == marker
    old_results, old_bytes = _legacy_commands(old, root)
    new_results, new_bytes = _legacy_commands(current, copied)
    assert new_results == old_results
    assert new_bytes == old_bytes
    assert "[依赖](d.md)".encode() in new_bytes[-1]["pages/a.md"]
    assert "普通文本 pages/b.md。  \r\n".encode() in new_bytes[-1]["pages/a.md"]
    assert new_results[6]["changed_paths"] == []
    assert new_results[12]["changed_paths"] == []
