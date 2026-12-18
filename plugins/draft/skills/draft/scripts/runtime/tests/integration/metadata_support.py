"""用于真实 CLI 与签名 Wasm 场景的两页写入样本。"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from tests.integration.plugin_support import FIXTURE, manage, result

METADATA_TARGETS = ["pages/a.md", "pages/b.md"]
_FIELDS = [
    {"page": METADATA_TARGETS[0], "fields": {"challenges": {"$page": METADATA_TARGETS[1]}}},
    {"page": METADATA_TARGETS[1], "fields": {"challenged-by": {"$page": METADATA_TARGETS[0]}}},
]
METADATA_INVOCATION_ID = "a" * 32


def build_module(
    tmp_path: Path,
    *,
    read_b: bool = True,
    mode: int = 0,
    exit_code: int = 0,
    edits: list[dict[str, Any]] | None = None,
    subscriptions: tuple[str, ...] = (),
    repeat: bool = False,
    enumerate_pages: bool = False,
) -> Path:
    manifest = json.loads((FIXTURE / "manifest.json").read_text())
    manifest["name"] = "metadata-fixture"
    manifest["commands"][0]["arguments"] = []
    manifest["runtime"].update(
        required_capabilities=["pages.read", "pages.metadata.write"],
        subscriptions=list(subscriptions),
        notification={"command": "refresh", "arguments": {}} if subscriptions else None,
    )
    settings = tmp_path / "manifest.json"
    settings.write_text(json.dumps(manifest))
    fields = _FIELDS if edits is None else edits
    body = json.dumps(fields, separators=(",", ":")).encode()
    literal = "".join(f"\\{byte:02x}" for byte in body)
    wat = tmp_path / "metadata.wat"
    addresses = [(i * 128, edit["page"]) for i, edit in enumerate(fields)]
    data = "\n".join(f'(data (i32.const {offset}) "{page}")' for offset, page in addresses)
    reads = "\n".join(
        f"(drop (call $read (i32.const {offset}) (i32.const {len(page)}) "
        f"(i32.const {mode}) (i32.const 28672) (i32.const 4096)))"
        for i, (offset, page) in enumerate(addresses)
        if i != 1 or read_b
    )
    submit = f"(drop (call $update (i32.const 8192) (i32.const {len(body)})))"
    enumerate_imports = (
        """
  (import "draft_experimental_1" "pages" (func $pages (param i32 i32 i32 i32) (result i32)))
  (import "draft_experimental_1" "page_path" (func $path (param i32 i32 i32 i32) (result i32)))
"""
        if enumerate_pages
        else ""
    )
    enumerate_data = (
        '(data (i32.const 16384) "pages") (data (i32.const 16400) "pages/skip.md")'
        if enumerate_pages
        else ""
    )
    enumerate_code = (
        """
    (if (i32.ne
      (call $path
        (call $pages (i32.const 16384) (i32.const 5) (i32.const 16400) (i32.const 13))
        (i32.const 0) (i32.const 20480) (i32.const 256))
      (i32.const 10))
      (then (return (i32.const 4))))
"""
        if enumerate_pages
        else ""
    )
    wat.write_text(f"""
(module
  {enumerate_imports}
  (import "draft_experimental_1" "metadata_read"
    (func $read (param i32 i32 i32 i32 i32) (result i32)))
  (import "draft_experimental_1" "metadata_update"
    (func $update (param i32 i32) (result i32)))
  (memory (export "memory") 1)
  {data}
  {enumerate_data}
  (data (i32.const 8192) "{literal}")
  (func (export "run") (result i32)
    {enumerate_code}
    {reads}
    {submit}
    {submit if repeat else ""}
    (i32.const {exit_code})
  )
)
""")
    package = tmp_path / "package"
    subprocess.run(
        [
            sys.executable,
            str(FIXTURE / "build.py"),
            str(package),
            "--manifest",
            str(settings),
            "--wat",
            str(wat),
        ],
        check=True,
        capture_output=True,
    )
    return package


def install_metadata_writer(
    tmp_path: Path,
    *,
    read_b: bool = True,
    allow_b: bool = True,
    mode: int = 0,
    exit_code: int = 0,
    subscriptions: tuple[str, ...] = (),
    repeat: bool = False,
    enumerate_pages: bool = False,
) -> tuple[Path, str]:
    root = tmp_path / "wiki"
    result(tmp_path, "init", str(root), "--experimental-yaml")
    for name in METADATA_TARGETS:
        result(
            tmp_path, "create", name, "--title", name, "--status", "proposed", "--root", str(root)
        )
    package = build_module(
        tmp_path,
        read_b=read_b,
        mode=mode,
        exit_code=exit_code,
        subscriptions=subscriptions,
        repeat=repeat,
        enumerate_pages=enumerate_pages,
    )
    plugin = manage(
        tmp_path, root, "install", str(package), "--publisher-key", str(package / "publisher.pub")
    )["plugin_id"]
    manage(tmp_path, root, "enable", plugin)
    scope = "pages" if allow_b else METADATA_TARGETS[0]
    manage(tmp_path, root, "grant", plugin, "--read", "pages", "--write-metadata", scope)
    return root, plugin


def metadata_invocation(
    root: Path, plugin: str, identifier: str = METADATA_INVOCATION_ID
) -> tuple[str, ...]:
    return (
        "plugin",
        "invoke",
        plugin,
        "refresh",
        "--arguments",
        "{}",
        "--invocation-id",
        identifier,
        "--root",
        str(root),
        "--experimental",
    )


def metadata_receipt(tmp_path: Path, root: Path) -> dict[str, Any]:
    return result(
        tmp_path,
        "plugin",
        "receipt",
        METADATA_INVOCATION_ID,
        "--root",
        str(root),
        "--experimental",
        no_wasm=True,
    )


def metadata_pages(root: Path) -> tuple[bytes, ...]:
    return tuple((root / name).read_bytes() for name in METADATA_TARGETS)


INTERRUPT_AFTER_ONE_PAGE = """
import os, sys
from pathlib import Path
from contextlib import ExitStack
from draft.operations import DurabilityStep, durability_observer_scope
root = Path(sys.argv[sys.argv.index("--root") + 1])
class Stop:
    def checkpoint(self, step):
        if step is DurabilityStep.JOURNAL_WRITE:
            a = b'"$page": "pages/b.md"' in (root / "pages/a.md").read_bytes()
            b = b'"$page": "pages/a.md"' in (root / "pages/b.md").read_bytes()
            if a != b:
                os._exit(87)
scope = ExitStack()
scope.enter_context(durability_observer_scope(Stop()))
"""


def install_subscriber(
    tmp_path: Path,
    root: Path,
    name: str,
    scope: str,
    *,
    exit_code: int = 0,
    subscriptions: tuple[str, ...] = ("page.updated", "links.changed"),
    read_page: bool = True,
) -> str:
    manifest = json.loads((FIXTURE / "manifest.json").read_text())
    manifest["name"] = name
    manifest["commands"][0]["arguments"] = []
    manifest["runtime"].update(
        required_capabilities=["pages.read"],
        subscriptions=subscriptions,
        notification={"command": "refresh", "arguments": {}},
    )
    declaration = tmp_path / f"{name}.json"
    declaration.write_text(json.dumps(manifest))
    watched = scope if scope.endswith(".md") else "pages/b.md"
    watch_source = (
        f"(drop (call $read (i32.const 0) (i32.const {len(watched)}) (i32.const 1)"
        " (i32.const 8192) (i32.const 4096)))"
        if read_page
        else ""
    )
    wat = tmp_path / f"{name}.wat"
    wat.write_text(f"""
(module
  (import "draft_experimental_1" "context"
    (func $context (param i32 i32) (result i32)))
  (import "draft_experimental_1" "metadata_read"
    (func $read (param i32 i32 i32 i32 i32) (result i32)))
  (memory (export "memory") 1)
  (data (i32.const 0) "{watched}")
  (func (export "run") (result i32)
    (drop (call $context (i32.const 512) (i32.const 4096)))
    {watch_source}
    (i32.const {exit_code}))
)
""")
    package = tmp_path / name
    subprocess.run(
        [
            sys.executable,
            str(FIXTURE / "build.py"),
            str(package),
            "--manifest",
            str(declaration),
            "--wat",
            str(wat),
        ],
        check=True,
        capture_output=True,
    )
    uid = manage(
        tmp_path, root, "install", str(package), "--publisher-key", str(package / "publisher.pub")
    )["plugin_id"]
    manage(tmp_path, root, "grant", uid, "--read", scope)
    manage(tmp_path, root, "enable", uid)
    return uid
