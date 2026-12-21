"""用真实签名模块验证域事件归并、范围和不重放补办。"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from tests.integration.plugin_support import FIXTURE, cli, manage, result

pytestmark = pytest.mark.usefixtures("formal_plugin_packages")

KIND = "relations.changed@1"
A = "pages/a.md"
B = "pages/b.md"


def _install(
    tmp: Path,
    root: Path,
    name: str,
    *,
    subscriptions: tuple[str, ...],
    producer: bool = False,
    authorized: bool = True,
    mode: str = "emit",
    read_scope: str = "pages",
) -> str:
    package = tmp / name
    manifest = tmp / f"{name}.json"
    runtime: dict[str, object] = {
        "abi": "draft_experimental_1",
        "required_capabilities": ["pages.read"],
        "subscriptions": subscriptions,
        "notification": {"command": "handle", "arguments": {}},
    }
    if producer:
        runtime["provides"] = [{"name": "relations.changed", "major": 1, "command": "handle"}]
        runtime["publishes_notices"] = [KIND]
    manifest.write_text(
        json.dumps(
            {
                "interface": "1.0",
                "name": name,
                "version": "0.1.0",
                "commands": [
                    {"name": "handle", "summary": "Receive notices", "arguments": [], "effects": []}
                ],
                "runtime": runtime,
            }
        )
    )
    source = tmp / f"{name}.wat"
    event_path = B if mode == "foreign" else A
    action = ""
    if producer and mode != "empty":
        action = f"""
        (drop (call $read (i32.const 0) (i32.const {len(A)}) (i32.const 0)
          (i32.const 4096) (i32.const 4096)))
        (drop (call $emit (i32.const 128) (i32.const {len(KIND)}) (i32.const 64)
          (i32.const {len(event_path)})))
        (return (i32.const {1 if mode == "fail" else 0}))
"""
    checkpoint_data = ""
    comparator = ""
    if producer and mode == "compare":
        # A 保存当前关系；B 是测试给定的上一次投影。按字节比较插件自有字段。
        checkpoint_data = '(data (i32.const 192) "pages/b.md")'
        comparator = """
 (func $same (param $length i32) (result i32)
   (local $index i32)
   (block $finished
     (loop $compare
       (br_if $finished (i32.ge_u (local.get $index) (local.get $length)))
       (if (i32.ne
         (i32.load8_u (i32.add (i32.const 4096) (local.get $index)))
         (i32.load8_u (i32.add (i32.const 12288) (local.get $index))))
         (then (return (i32.const 0))))
       (local.set $index (i32.add (local.get $index) (i32.const 1)))
       (br $compare)))
   (i32.const 1))
"""
        action = f"""
        (local.set $snapshot (call $read (i32.const 0) (i32.const {len(A)}) (i32.const 0)
          (i32.const 4096) (i32.const 4096)))
        (local.set $previous (call $read (i32.const 192) (i32.const {len(B)}) (i32.const 0)
          (i32.const 12288) (i32.const 4096)))
        (if (i32.or (i32.ne (local.get $snapshot) (local.get $previous))
            (i32.eqz (call $same (local.get $snapshot))))
          (then (drop (call $emit (i32.const 128) (i32.const {len(KIND)})
            (i32.const 64) (i32.const {len(A)})))))
        (return (i32.const 0))
"""
    source.write_text(f"""
(module
 (import "draft_experimental_1" "context" (func $context (param i32 i32) (result i32)))
 (import "draft_experimental_1" "metadata_read"
   (func $read (param i32 i32 i32 i32 i32) (result i32)))
 (import "draft_experimental_1" "emit_notice" (func $emit (param i32 i32 i32 i32) (result i32)))
 (memory (export "memory") 1)
 (data (i32.const 0) "{A}")
 (data (i32.const 64) "{event_path}")
 (data (i32.const 128) "{KIND}")
 {checkpoint_data}
 {comparator}
 (func (export "run") (result i32)
   (local $size i32) (local $ptr i32) (local $snapshot i32) (local $previous i32)
   (local.set $size (call $context (i32.const 1024) (i32.const 2048)))
   (local.set $ptr (i32.const 1024))
   (loop $find
     (if (i32.eq (i32.load (local.get $ptr)) (i32.const 0x646e696b))
       (then {action}))
     (local.set $ptr (i32.add (local.get $ptr) (i32.const 1)))
     (br_if $find (i32.lt_u (local.get $ptr) (i32.add (i32.const 1024) (local.get $size)))))
   (i32.const 0)))
""")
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
    identifier = manage(
        tmp, root, "install", str(package), "--publisher-key", str(package / "publisher.pub")
    )["plugin_id"]
    more = ("--provide", KIND) if producer and authorized else ()
    manage(tmp, root, "grant", identifier, "--read", read_scope, *more)
    manage(tmp, root, "enable", identifier)
    return identifier


def _wiki(tmp: Path) -> Path:
    root = tmp / "wiki"
    result(tmp, "init", str(root), "--experimental-yaml")
    for page in (A, B):
        result(tmp, "create", page, "--title", page, "--status", "proposed", "--root", str(root))
    return root


def test_producer_and_core_notices_are_delivered_together_once(tmp_path: Path) -> None:
    root = _wiki(tmp_path)
    summary = _install(tmp_path, root, "a-summary", subscriptions=("page.updated", KIND))
    other = _install(tmp_path, root, "b-unrelated", subscriptions=(KIND,), read_scope=B)
    producer = _install(
        tmp_path, root, "z-relation", subscriptions=("page.updated",), producer=True
    )
    response = result(tmp_path, "status", "set", A, "pending", "--root", str(root))
    runs = response["plugin_runs"]
    assert [run["plugin_id"] for run in runs] == [producer, summary]
    assert other not in response
    assert len(runs[1]["notices"]) == 2
    assert {event["kind"] for event in runs[1]["notices"]} == {"page.updated", KIND}
    assert {event["operation_id"] for event in runs[1]["notices"]} == {
        runs[0]["notices"][0]["operation_id"]
    }
    assert {event["path"] for event in runs[1]["notices"]} == {A}
    assert "plugin_runs" not in result(
        tmp_path, "query", "page", A, "--root", str(root), no_wasm=True
    )


@pytest.mark.parametrize("mode", ["empty", "fail", "foreign", "denied"])
def test_producer_cannot_deliver_an_unconfirmed_or_unauthorized_event(
    tmp_path: Path, mode: str
) -> None:
    root = _wiki(tmp_path)
    consumer = _install(tmp_path, root, "a-listener", subscriptions=(KIND,))
    producer = _install(
        tmp_path,
        root,
        "z-relation",
        subscriptions=("page.updated",),
        producer=True,
        authorized=mode != "denied",
        mode=mode,
    )
    response = result(tmp_path, "status", "set", A, "pending", "--root", str(root))
    runs = response["plugin_runs"]
    assert runs[0]["plugin_id"] == producer
    if mode == "empty":
        assert runs[0]["status"] == "completed"
        assert len(runs) == 1
        assert "plugin_runs" not in result(
            tmp_path, "query", "page", A, "--root", str(root), no_wasm=True
        )
    else:
        assert runs[0]["error"] == (
            "plugin.guest_failed" if mode == "fail" else "plugin.notice_permission_denied"
        )
        assert all(notice["kind"] != KIND for run in runs for notice in run["notices"])
        if mode == "denied":
            assert len(runs) == 1
        else:
            assert runs[1]["plugin_id"] == consumer and runs[1]["error"] == "plugin.notice_deferred"
            retried = result(tmp_path, "query", "page", A, "--root", str(root))
            assert [run["plugin_id"] for run in retried["plugin_runs"]] == [producer, consumer]
            assert all(run["notices"] == [] for run in retried["plugin_runs"])


def test_interruption_after_core_commit_recomputes_domain_subscribers(tmp_path: Path) -> None:
    root = _wiki(tmp_path)
    consumer = _install(tmp_path, root, "a-listener", subscriptions=(KIND,))
    producer = _install(
        tmp_path, root, "z-relation", subscriptions=("page.updated",), producer=True
    )
    stopped = cli(
        tmp_path,
        "status",
        "set",
        A,
        "pending",
        "--root",
        str(root),
        guard="""
import os
from draft.plugin_host import service
service.dispatch_notices = lambda *args, **kwargs: os._exit(86)
""",
    )
    assert stopped.returncode == 86
    after = result(tmp_path, "query", "page", A, "--root", str(root))
    assert [run["plugin_id"] for run in after["plugin_runs"]] == [producer, consumer]
    assert all(
        run["status"] == "completed" and run["notices"] == [] for run in after["plugin_runs"]
    )
    assert "plugin_runs" not in result(
        tmp_path, "query", "page", A, "--root", str(root), no_wasm=True
    )


def test_unrelated_body_edit_emits_no_relation_notice(tmp_path: Path) -> None:
    from draft.frontmatter import write_frontmatter_plugin_fields

    root = _wiki(tmp_path)
    interested = _install(tmp_path, root, "a-domain", subscriptions=(KIND,))
    ordinary = _install(tmp_path, root, "b-page", subscriptions=("page.updated",))
    producer = _install(
        tmp_path,
        root,
        "z-projection",
        subscriptions=("page.updated",),
        producer=True,
        mode="compare",
    )

    def save_relation_sample(path: str) -> None:
        page = root / path
        body = page.read_text()
        page.write_text(
            write_frontmatter_plugin_fields(
                body, Path(path), producer, {"challenges": {"$page": B}}
            )
        )

    save_relation_sample(A)
    relation_change = result(tmp_path, "status", "set", A, "pending", "--root", str(root))
    (relation_run,) = (
        run for run in relation_change["plugin_runs"] if run["plugin_id"] == interested
    )
    assert [notice["kind"] for notice in relation_run["notices"]] == [KIND]
    save_relation_sample(B)
    page = root / A
    page.write_bytes(page.read_bytes() + b"\nTypo correction in the body.\n")
    generic_change = result(tmp_path, "status", "set", A, "proposed", "--root", str(root))
    runs = generic_change["plugin_runs"]
    assert {run["plugin_id"] for run in runs} == {producer, ordinary}
    assert all(run["status"] == "completed" for run in runs)
    assert all(notice["kind"] != KIND for run in runs for notice in run["notices"])
