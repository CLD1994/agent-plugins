"""使用签名模块验收统一 YAML Wiki 的受限公开读取接口。"""

from __future__ import annotations

import json
import subprocess
import sys
import uuid
from pathlib import Path

from tests.integration.metadata_support import (
    install_metadata_writer,
    metadata_invocation,
    metadata_pages,
)
from tests.integration.plugin_support import FIXTURE, cli, manage, result


def _yaml_wiki(tmp: Path) -> Path:
    root = tmp / "wiki"
    result(tmp, "init", str(root), "--experimental-yaml")
    for name in ("a", "b", "private"):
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


def _pack(tmp: Path, wat: Path, manifest: Path) -> Path:
    package = tmp / "package"
    subprocess.run(
        [
            sys.executable,
            str(FIXTURE / "build.py"),
            str(package),
            "--wat",
            str(wat),
            "--manifest",
            str(manifest),
        ],
        check=True,
        capture_output=True,
        timeout=30,
    )
    return package


def test_same_yaml_wiki_reads_settings_enumerates_and_publishes(tmp_path: Path) -> None:
    root = _yaml_wiki(tmp_path)
    package = _pack(tmp_path, FIXTURE / "settings-counter.wat", FIXTURE / "settings-manifest.json")
    plugin = manage(
        tmp_path,
        root,
        "install",
        str(package),
        "--publisher-key",
        str(package / "publisher.pub"),
    )["plugin_id"]
    setting = root / "configuration/counter.json"
    setting.parent.mkdir()
    setting.write_text(
        json.dumps(
            {
                "version": 1,
                "plugin_id": plugin,
                "values": {"topic": "pages", "target": "pages/count.md"},
            }
        )
    )
    manage(tmp_path, root, "enable", plugin)
    manage(tmp_path, root, "grant", plugin, "--read", "pages", "--publish", "pages/count.md")
    response = cli(
        tmp_path,
        "plugin",
        "invoke",
        plugin,
        "refresh",
        "--arguments",
        "{}",
        "--invocation-id",
        uuid.uuid4().hex,
        "--root",
        str(root),
        "--experimental",
        no_wasm=True,
    )
    assert response.returncode != 0
    assert json.loads(response.stdout)["error"]["code"] == "plugin.permission_denied"
    manage(
        tmp_path,
        root,
        "grant",
        plugin,
        "--read",
        "pages",
        "--publish",
        "pages/count.md",
        "--settings",
        "configuration/counter.json",
    )
    published = manage(
        tmp_path,
        root,
        "invoke",
        plugin,
        "refresh",
        "--arguments",
        "{}",
        "--invocation-id",
        uuid.uuid4().hex,
    )
    assert published["effects"][0]["status"] == "published"
    assert (root / "pages/count.md").read_text().splitlines()[-1] == "3"
    assert result(tmp_path, "check", "--root", str(root))["ok"]
    old = (root / "pages/count.md").read_bytes()
    for action in ("edit-settings", "edit-content", "new-page"):
        guard = f"""
import sys, subprocess
from pathlib import Path
from draft.plugin_host.host import HostSession
original_publish = HostSession.publish
def change_source(host, target, content):
    if {action!r} == "edit-settings":
        setting = Path({str(setting)!r})
        setting.write_text(setting.read_text() + " ")
    elif {action!r} == "edit-content":
        original_content = host.wiki / "pages/b.md"
        original_content.write_bytes(original_content.read_bytes() + b"\\nEdit.\\n")
    else:
        subprocess.run(
            [sys.executable, "-I", "-c", "from draft.cli import main; raise SystemExit(main())",
             "create", "pages/new.md", "--title", "New", "--status", "pending", "--root",
             {str(root)!r}, "--json"], check=True, capture_output=True,
        )
    return original_publish(host, target, content)
HostSession.publish = change_source
"""
        rejected = cli(
            tmp_path,
            "plugin",
            "invoke",
            plugin,
            "refresh",
            "--arguments",
            "{}",
            "--invocation-id",
            uuid.uuid4().hex,
            "--root",
            str(root),
            "--experimental",
            guard=guard,
        )
        assert rejected.returncode == 3
        assert json.loads(rejected.stdout)["error"] in {
            "plugin.sources_changed",
            "operation.external_change",
        }
        assert (root / "pages/count.md").read_bytes() == old


def test_yaml_link_projection_omits_targets_outside_grant(tmp_path: Path) -> None:
    root = _yaml_wiki(tmp_path)
    note = root / "pages/a.md"
    note.write_bytes(note.read_bytes() + b"\n[Public](b.md) and [Private](private.md)\n")
    module = tmp_path / "links.wat"
    module.write_text(r"""
(module
 (import "draft_experimental_1" "page_links"
   (func $links (param i32 i32 i32 i32) (result i32)))
 (import "draft_experimental_1" "publish"
   (func $publish (param i32 i32 i32 i32) (result i32)))
 (memory (export "memory") 1)
 (data (i32.const 0) "pages/a.md")
 (data (i32.const 64) "pages/links.md")
 (data (i32.const 512) "# Visible links\0a\0a")
 (func (export "run") (result i32)
   (local $size i32)
   (local.set $size (call $links (i32.const 0) (i32.const 10) (i32.const 529) (i32.const 512)))
   (drop (call $publish (i32.const 64) (i32.const 14) (i32.const 512)
      (i32.add (local.get $size) (i32.const 17))))
   (i32.const 0)))
""")
    package = _pack(tmp_path, module, FIXTURE / "manifest.json")
    plugin = manage(
        tmp_path,
        root,
        "install",
        str(package),
        "--publisher-key",
        str(package / "publisher.pub"),
    )["plugin_id"]
    manage(tmp_path, root, "enable", plugin)
    manage(
        tmp_path,
        root,
        "grant",
        plugin,
        "--read",
        "pages/a.md",
        "--read",
        "pages/b.md",
        "--publish",
        "pages/links.md",
    )
    invocation = manage(
        tmp_path,
        root,
        "invoke",
        plugin,
        "refresh",
        "--arguments",
        '{"topic":"pages","target":"pages/links.md"}',
        "--invocation-id",
        uuid.uuid4().hex,
    )
    assert invocation["effects"][0]["status"] == "published"
    payload = (root / "pages/links.md").read_text()
    assert "pages/b.md" in payload
    assert "private.md" not in payload and "Private" not in payload

    written = (root / "pages/links.md").read_bytes()
    manage(tmp_path, root, "revoke", plugin)
    manage(tmp_path, root, "grant", plugin, "--read", "pages/b.md", "--publish", "pages/links.md")
    denied = cli(
        tmp_path,
        "plugin",
        "invoke",
        plugin,
        "refresh",
        "--arguments",
        '{"topic":"pages","target":"pages/links.md"}',
        "--invocation-id",
        uuid.uuid4().hex,
        "--root",
        str(root),
        "--experimental",
    )
    assert denied.returncode == 3
    assert json.loads(denied.stdout)["error"] == "plugin.permission_denied"
    assert (root / "pages/links.md").read_bytes() == written


def test_yaml_metadata_write_validates_enumerated_membership(tmp_path: Path) -> None:
    root, plugin = install_metadata_writer(tmp_path, enumerate_pages=True)
    old = metadata_pages(root)
    interrupted = cli(
        tmp_path,
        *metadata_invocation(root, plugin, "1" * 32),
        guard="""
import sys, subprocess
from draft.plugin_host.host import HostSession
original = HostSession.update_metadata
def edit_members(host, body):
    subprocess.run(
        [sys.executable, "-I", "-c", "from draft.cli import main; raise SystemExit(main())",
         "create", "pages/c.md", "--title", "New", "--status", "pending",
         "--root", str(host.wiki), "--json"], check=True, capture_output=True
    )
    return original(host, body)
HostSession.update_metadata = edit_members
""",
    )
    assert interrupted.returncode == 3
    assert json.loads(interrupted.stdout)["error"] in {
        "plugin.sources_changed",
        "operation.external_change",
    }
    assert metadata_pages(root) == old
    reply = result(tmp_path, *metadata_invocation(root, plugin, "2" * 32))
    assert reply["effects"][0]["status"] == "updated"
    assert b'"challenges"' in metadata_pages(root)[0]
    assert result(tmp_path, "check", "--root", str(root))["ok"]
