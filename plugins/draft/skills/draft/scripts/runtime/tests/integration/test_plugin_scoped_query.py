"""用实际签名 Wasm 验证按请求范围交付查询结果。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.integration.capability_support import build_capability_package, wat_literal
from tests.integration.plugin_support import cli, manage, result

PUBLIC = "pages/public.md"
PRIVATE = "pages/private.md"


def _query(scope: str = PUBLIC) -> str:
    return json.dumps(
        {"name": "example.lookup", "major": 1, "scope": scope, "arguments": {}},
        separators=(",", ":"),
    )


def _install(tmp: Path, root: Path, name: str, body: str, *, provide: bool, scope: str) -> str:
    wat = tmp / f"{name}.wat"
    wat.write_text(body)
    package = build_capability_package(
        tmp / "packages",
        name,
        provides=(1,) if provide else (),
        uses=() if provide else (1,),
        wat=wat,
    )
    plugin = manage(
        tmp, root, "install", str(package), "--publisher-key", str(package / "publisher.pub")
    )["plugin_id"]
    manage(tmp, root, "enable", plugin)
    manage(
        tmp,
        root,
        "grant",
        plugin,
        "--read",
        scope,
        "--provide" if provide else "--use",
        "example.lookup@1",
    )
    return plugin


def _caller(expected: str, scope: str = PUBLIC) -> str:
    request = _query(scope)
    return f"""
(module
 (import "draft_experimental_1" "capability_query"
   (func $query (param i32 i32 i32 i32) (result i32)))
 (memory (export "memory") 1)
 (data (i32.const 0) "{wat_literal(request)}")
 (data (i32.const 1024) "{wat_literal(expected)}")
 (func (export "run") (result i32)
   (local $length i32) (local $i i32)
   (local.set $length (call $query (i32.const 0) (i32.const {len(request)})
     (i32.const 2048) (i32.const 1024)))
   (if (i32.ne (local.get $length) (i32.const {len(expected)})) (then (return (i32.const 1))))
   (loop $next
     (if (i32.ne
       (i32.load8_u (i32.add (i32.const 1024) (local.get $i)))
       (i32.load8_u (i32.add (i32.const 2048) (local.get $i))))
       (then (return (i32.const 2))))
     (local.set $i (i32.add (local.get $i) (i32.const 1)))
     (br_if $next (i32.lt_u (local.get $i) (local.get $length))))
   (i32.const 0)))
"""


def _provider(page: str, *, nested: bool) -> str:
    request = _query()
    hop = (
        f"(drop (call $query (i32.const 128) (i32.const {len(request)}) "
        "(i32.const 4096) (i32.const 1024)))"
        if nested
        else ""
    )
    return f"""
(module
 (import "draft_experimental_1" "capability_query"
   (func $query (param i32 i32 i32 i32) (result i32)))
 (import "draft_experimental_1" "capability_result" (func $result (param i32 i32) (result i32)))
 (import "draft_experimental_1" "metadata_read"
   (func $read (param i32 i32 i32 i32 i32) (result i32)))
 (memory (export "memory") 1)
 (data (i32.const 0) "{page}")
 (data (i32.const 128) "{wat_literal(request)}")
 (func (export "run") (result i32)
   (local $length i32)
   {hop}
   (local.set $length (call $read (i32.const 0) (i32.const {len(page)})
     (i32.const 0) (i32.const 2048) (i32.const 1024)))
   (call $result (i32.const 2048) (local.get $length))))
"""


@pytest.mark.parametrize(
    ("mode", "status", "value"),
    [
        ("public", "ok", {}),
        ("private", "failed", None),
        ("nested", "failed", None),
        ("absent", "absent", None),
    ],
)
def test_scoped_capability_query_preserves_private_data(
    tmp_path: Path, mode: str, status: str, value: object
) -> None:
    root = tmp_path / "wiki"
    result(tmp_path, "init", str(root), "--experimental-yaml")
    for page in (PUBLIC, PRIVATE):
        result(
            tmp_path, "create", page, "--title", page, "--status", "proposed", "--root", str(root)
        )
    expected = json.dumps({"status": status, "result": value}, separators=(",", ":"))
    caller = _install(
        tmp_path, root, "client", _caller(expected), provide=False, scope="pages/public.md"
    )
    if mode != "absent":
        _install(
            tmp_path,
            root,
            "provider",
            _provider(PRIVATE if mode == "private" else PUBLIC, nested=mode == "nested"),
            provide=True,
            scope="pages",
        )
    for index in range(2):
        if index:
            result(tmp_path, "status", "set", PRIVATE, "confirmed", "--root", str(root))
        before = [(root / page).read_bytes() for page in (PUBLIC, PRIVATE)]
        invoked = cli(
            tmp_path,
            "plugin",
            "invoke",
            caller,
            "query",
            "--arguments",
            "{}",
            "--invocation-id",
            f"{index:032x}",
            "--root",
            str(root),
            "--experimental",
        )
        assert invoked.returncode == 0, invoked.stdout + invoked.stderr
        assert json.loads(invoked.stdout)["effects"] == []
        assert [(root / page).read_bytes() for page in (PUBLIC, PRIVATE)] == before


def _list_provider() -> str:
    return """
(module
 (import "draft_experimental_1" "pages" (func $pages (param i32 i32 i32 i32) (result i32)))
 (import "draft_experimental_1" "page_count" (func $count (param i32) (result i32)))
 (import "draft_experimental_1" "page_path" (func $path (param i32 i32 i32 i32) (result i32)))
 (import "draft_experimental_1" "capability_result" (func $result (param i32 i32) (result i32)))
 (memory (export "memory") 1)
 (data (i32.const 0) "pages")
 (data (i32.const 32) "pages/excluded.md")
 (func (export "run") (result i32)
   (local $handle i32)
   (local $size i32)
   (local.set $handle (call $pages (i32.const 0) (i32.const 5) (i32.const 32) (i32.const 17)))
   (if (i32.ne (call $count (local.get $handle)) (i32.const 1)) (then (return (i32.const 1))))
   (i32.store8 (i32.const 511) (i32.const 34))
   (local.set $size (call $path (local.get $handle) (i32.const 0) (i32.const 512) (i32.const 128)))
   (i32.store8 (i32.add (i32.const 512) (local.get $size)) (i32.const 34))
   (call $result (i32.const 511) (i32.add (local.get $size) (i32.const 2)))))
"""


@pytest.mark.parametrize(
    ("caller_scope", "provider_scope", "status", "value"),
    [
        ("pages", PUBLIC, "ok", PUBLIC),
        (PUBLIC, "pages", "ok", PUBLIC),
        (PRIVATE, PUBLIC, "unavailable", None),
    ],
)
def test_directory_query_exposes_only_the_shared_page(
    tmp_path: Path, caller_scope: str, provider_scope: str, status: str, value: object
) -> None:
    root = tmp_path / "wiki"
    result(tmp_path, "init", str(root), "--experimental-yaml")
    for page in (PUBLIC, PRIVATE):
        result(
            tmp_path, "create", page, "--title", page, "--status", "proposed", "--root", str(root)
        )
    expected = json.dumps({"status": status, "result": value}, separators=(",", ":"))
    caller = _install(
        tmp_path, root, "client", _caller(expected, "pages"), provide=False, scope=caller_scope
    )
    _install(tmp_path, root, "provider", _list_provider(), provide=True, scope=provider_scope)
    invoked = cli(
        tmp_path,
        "plugin",
        "invoke",
        caller,
        "query",
        "--arguments",
        "{}",
        "--invocation-id",
        "1" * 32,
        "--root",
        str(root),
        "--experimental",
    )
    assert invoked.returncode == 0, invoked.stdout + invoked.stderr
