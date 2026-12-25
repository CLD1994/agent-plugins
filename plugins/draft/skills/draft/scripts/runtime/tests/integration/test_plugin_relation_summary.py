"""连通 YAML 字段批次、授权查询和派生发布的安装包样本。"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.integration.capability_support import build_capability_package, wat_literal
from tests.integration.metadata_support import install_metadata_writer, metadata_invocation
from tests.integration.plugin_support import cli, manage, result

pytestmark = pytest.mark.usefixtures("formal_plugin_packages")


@pytest.mark.parametrize("allow_unavailable_base", [False, True])
def test_same_yaml_wiki_relation_write_query_and_summary_publish(
    tmp_path: Path, allow_unavailable_base: bool
) -> None:
    root, writer = install_metadata_writer(tmp_path)
    scope = ("--root", str(root), "--experimental")
    a, b = root / "pages/a.md", root / "pages/b.md"
    request = json.dumps(
        {"name": "example.lookup", "major": 1, "scope": "pages/a.md", "arguments": {}},
        separators=(",", ":"),
    )
    base, enhanced = "# Summary\n\nBase only.\n", "# Summary\n\nA challenges B.\n"
    empty = "# Summary\n\nNo objections.\n"
    caller_src = tmp_path / "summary.wat"
    caller_src.write_text(f"""
(module
 (import "draft_experimental_1" "capability_query"
   (func $query (param i32 i32 i32 i32) (result i32)))
 (import "draft_experimental_1" "publish" (func $publish (param i32 i32 i32 i32) (result i32)))
 (memory (export "memory") 1)
 (data (i32.const 0) "{wat_literal(request)}")
 (data (i32.const 512) "{wat_literal(base)}")
 (data (i32.const 768) "{wat_literal(enhanced)}")
 (data (i32.const 1024) "pages/summary.md")
 (data (i32.const 1280) "{wat_literal(empty)}")
 (func (export "run") (result i32)
   (drop (call $query (i32.const 0) (i32.const {len(request)}) (i32.const 4096) (i32.const 512)))
   (if (i32.or
          (i32.eq (i32.load8_u (i32.const 4107)) (i32.const 97))
          (i32.and (i32.const {int(allow_unavailable_base)})
            (i32.eq (i32.load8_u (i32.const 4107)) (i32.const 117))))
       (then (drop (call $publish (i32.const 1024) (i32.const 16) (i32.const 512)
         (i32.const {len(base)}))) (return (i32.const 0))))
   (if (i32.eq (i32.load8_u (i32.const 4107)) (i32.const 111))
       (then
         (if (i32.eq (i32.load8_u (i32.const 4121)) (i32.const 116))
           (then (drop (call $publish (i32.const 1024) (i32.const 16) (i32.const 768)
             (i32.const {len(enhanced)}))))
           (else (drop (call $publish (i32.const 1024) (i32.const 16) (i32.const 1280)
             (i32.const {len(empty)})))))
         (return (i32.const 0))))
   (i32.const 1)))
""")
    provider_src = tmp_path / "relation.wat"
    provider_src.write_text("""
(module
 (import "draft_experimental_1" "context" (func $context (param i32 i32) (result i32)))
 (import "draft_experimental_1" "emit_notice" (func $emit (param i32 i32 i32 i32) (result i32)))
 (import "draft_experimental_1" "metadata_read"
   (func $read (param i32 i32 i32 i32 i32) (result i32)))
 (import "draft_experimental_1" "capability_result" (func $result (param i32 i32) (result i32)))
 (memory (export "memory") 1)
 (data (i32.const 0) "pages/a.md")
 (data (i32.const 64) "[true]")
 (data (i32.const 96) "[]")
 (data (i32.const 128) "example.lookup@1")
 (func (export "run") (result i32)
   (local $length i32) (local $p i32) (local $context_size i32)
   (local.set $length (call $read (i32.const 0) (i32.const 10) (i32.const 1)
     (i32.const 4096) (i32.const 4096)))
   (local.set $context_size (call $context (i32.const 16384) (i32.const 4096)))
   (local.set $p (i32.const 16384))
   (loop $notice
     (if (i32.eq (i32.load (local.get $p)) (i32.const 0x646e696b))
       (then (return (call $emit (i32.const 128) (i32.const 16) (i32.const 0) (i32.const 10)))))
     (local.set $p (i32.add (local.get $p) (i32.const 1)))
     (br_if $notice (i32.lt_u (local.get $p)
       (i32.add (i32.const 16384) (local.get $context_size)))))
   (local.set $p (i32.const 4096))
   (loop $find
     (if (i64.eq (i64.load (local.get $p)) (i64.const 0x676e656c6c616863))
       (then (return (call $result (i32.const 64) (i32.const 6)))))
     (local.set $p (i32.add (local.get $p) (i32.const 1)))
     (br_if $find (i32.lt_u (local.get $p) (i32.add (i32.const 4096) (local.get $length)))))
   (call $result (i32.const 96) (i32.const 2))))
""")

    def install(name: str, wat: Path, *, publisher: bool) -> str:
        package = build_capability_package(
            tmp_path / "parts",
            name,
            wat=wat,
            uses=(1,) if publisher else (),
            provides=() if publisher else (1,),
            publish=publisher,
            subscriptions=("page.updated", "example.lookup@1") if publisher else ("page.updated",),
            notices=() if publisher else ("example.lookup@1",),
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
        if publisher:
            manage(
                tmp_path,
                root,
                "grant",
                plugin,
                "--read",
                "pages",
                "--use",
                "example.lookup@1",
                "--publish",
                "pages/summary.md",
            )
        else:
            manage(
                tmp_path,
                root,
                "grant",
                plugin,
                "--read",
                "pages/a.md",
                "--provide",
                "example.lookup@1",
            )
        return plugin

    caller = install("summary", caller_src, publisher=True)

    def run(identifier: str, *, guard: str = ""):
        return cli(
            tmp_path,
            "plugin",
            "invoke",
            caller,
            "query",
            "--arguments",
            "{}",
            "--invocation-id",
            identifier * 32,
            *scope,
            guard=guard,
        )

    baseline = run("b")
    assert baseline.returncode == 0, baseline.stdout + baseline.stderr
    summary = root / "pages/summary.md"
    assert "Base only." in summary.read_text()
    provider = install("relation", provider_src, publisher=False)
    no_relation = run("a")
    assert no_relation.returncode == 0, no_relation.stdout + no_relation.stderr
    assert "No objections." in summary.read_text()
    written = result(tmp_path, *metadata_invocation(root, writer, "1" * 32))
    assert written["effects"][0]["status"] == "updated"
    assert b'"challenges"' in a.read_bytes() and b'"challenged-by"' in b.read_bytes()
    [relation_run, refresh] = written["plugin_runs"]
    assert [relation_run["plugin_id"], refresh["plugin_id"]] == [provider, caller]
    assert refresh["status"] == "completed" and refresh["effects"][0]["status"] == "published"
    operation = written["effects"][0]["operation_id"]
    assert {
        (notice["kind"], notice["path"], notice["operation_id"]) for notice in refresh["notices"]
    } == {
        ("page.updated", "pages/a.md", operation),
        ("page.updated", "pages/b.md", operation),
        ("example.lookup@1", "pages/a.md", operation),
    }
    assert "A challenges B." in summary.read_text()
    current = summary.stat().st_mtime_ns
    lookup = result(
        tmp_path, "query", "page", "pages/summary.md", "--root", str(root), no_wasm=True
    )
    assert "plugin_runs" not in lookup
    assert summary.stat().st_mtime_ns == current

    before = summary.read_bytes()
    cat = shutil.which("cat")
    if cat is not None:
        shell_read = subprocess.run([cat, str(a), str(summary)], check=True, capture_output=True)
        assert a.read_bytes() + before == shell_read.stdout
    else:
        assert b"A challenges B." in before
    assert summary.stat().st_mtime_ns == current
    help_result = cli(tmp_path, "plugin", "--help", no_wasm=True)
    assert help_result.returncode == 0, help_result.stdout + help_result.stderr
    assert "read-derived" not in help_result.stdout

    a.write_bytes(a.read_bytes() + b"\nSource changed under the existing relationship.\n")
    refreshed = run("5")
    assert refreshed.returncode == 0, refreshed.stdout + refreshed.stderr
    outcome = json.loads(refreshed.stdout)
    assert "content" not in outcome
    [effect] = outcome["effects"]
    assert effect["path"] == "pages/summary.md"
    assert effect["status"] in ("published", "unchanged")
    receipt = result(tmp_path, "plugin", "receipt", "5" * 32, *scope, no_wasm=True)
    assert receipt["effects"] == [effect]
    assert b"A challenges B." in summary.read_bytes()
    original = summary.read_bytes()
    stale = run(
        "d",
        guard="""
import subprocess, sys
from draft.plugin_host.host import HostSession
publish = HostSession.publish
def changed_source(host, target, body):
    subprocess.run(
        [sys.executable, "-c", "from draft.cli import main; raise SystemExit(main())",
         "status", "set", "pages/a.md", "confirmed", "--root", str(host.wiki), "--json"],
        capture_output=True, check=True,
    )
    return publish(host, target, body)
HostSession.publish = changed_source
""",
    )
    assert stale.returncode != 0
    assert json.loads(stale.stdout)["error"] == "plugin.sources_changed"
    assert summary.read_bytes() == original
    rejected_refresh = run(
        "8",
        guard=r"""
from draft.plugin_host.host import HostSession

publish = HostSession.publish

def change_source_during_refresh(host, target, body):
    with (host.wiki / "pages/a.md").open("ab") as source:
        source.write(b"\nChanged again while generating.\n")
    return publish(host, target, body)

HostSession.publish = change_source_during_refresh
""",
    )
    assert rejected_refresh.returncode != 0, rejected_refresh.stdout + rejected_refresh.stderr
    assert rejected_refresh.stdout, rejected_refresh.stderr
    rejected = json.loads(rejected_refresh.stdout)
    assert rejected["error"] == "plugin.sources_changed"
    assert "content" not in rejected
    assert summary.read_bytes() == original
    before_unchallenge = a.read_bytes()
    a.write_bytes(before_unchallenge.replace(b'"challenges"', b'"resolved"'))
    missing_receipt = run(
        "9",
        guard="""
from draft.plugin_host import registry

def fail_receipt(*args, **kwargs):
    raise OSError("test: receipt could not be saved")

registry.finish_call = fail_receipt
""",
    )
    assert missing_receipt.returncode != 0, missing_receipt.stdout + missing_receipt.stderr
    outcome = json.loads(missing_receipt.stdout)
    assert outcome["error"] == "plugin.receipt_write_failed"
    assert "content" not in outcome
    assert summary.read_bytes() != original
    assert "No objections." in summary.read_text()
    [effect] = outcome["effects"]
    assert effect["status"] == "published"
    receipt = result(tmp_path, "plugin", "receipt", "9" * 32, *scope, no_wasm=True)
    assert receipt["effects"] == [effect]
    a.write_bytes(before_unchallenge)
    original = summary.read_bytes()
    manage(tmp_path, root, "disable", provider)
    if allow_unavailable_base:
        fallback = run("e")
        assert fallback.returncode == 0, fallback.stdout + fallback.stderr
        assert "Base only." in summary.read_text()
        old_base = summary.read_bytes()
        still_unavailable = run("7")
        assert still_unavailable.returncode == 0
        assert "content" not in json.loads(still_unavailable.stdout)
        assert summary.read_bytes() == old_base
        manage(tmp_path, root, "enable", provider)
        resumed = run("2")
        assert resumed.returncode == 0, resumed.stdout + resumed.stderr
        restored = json.loads(resumed.stdout)
        assert "content" not in restored
        assert restored["effects"][0]["status"] == "published"
        assert "A challenges B." in summary.read_text()
        return
    failed = run("e")
    assert failed.returncode != 0 and summary.read_bytes() == original
    failure = json.loads(failed.stdout)
    assert "content" not in failure
    assert summary.read_bytes() == original
    manage(tmp_path, root, "disable", caller)
    before_move = a.read_bytes()
    assert b"status: confirmed" in before_move and b'"pages/b.md"}}' in before_move
    before_move = (
        before_move.replace(b'"pages/b.md"}}', b'"pages/b.md"}, "note": "pages/b.md"}')
        + b"\n[Target](b.md)\n"
    )
    a.write_bytes(before_move)
    assert result(tmp_path, "check", "--root", str(root))["ok"]
    interrupted = cli(
        tmp_path,
        "move",
        "pages/b.md",
        "pages/renamed.md",
        "--root",
        str(root),
        guard="""
import os, sys
from pathlib import Path
from draft.cli import main
from draft.operations import DurabilityStep, durability_observer_scope
wiki = Path(sys.argv[sys.argv.index("--root") + 1])
class AfterFirstEffect:
    def checkpoint(self, step):
        if step is DurabilityStep.JOURNAL_WRITE and (
            (wiki / "pages/renamed.md").exists()
            or b'"$page": "pages/renamed.md"' in (wiki / "pages/a.md").read_bytes()
        ):
            os._exit(88)
with durability_observer_scope(AfterFirstEffect()):
    raise SystemExit(main())
""",
    )
    assert interrupted.returncode == 88, interrupted.stdout + interrupted.stderr
    assert result(tmp_path, "recover", "--root", str(root))["fixed_count"] == 1
    assert result(tmp_path, "recover", "--root", str(root))["fixed_count"] == 0
    assert a.read_bytes() == before_move.replace(
        b'"$page": "pages/b.md"', b'"$page": "pages/renamed.md"'
    ).replace(b"[Target](b.md)", b"[Target](renamed.md)")
    assert not b.exists() and (root / "pages/renamed.md").is_file()
    assert summary.read_bytes() == original
    assert result(tmp_path, "check", "--root", str(root))["ok"]
