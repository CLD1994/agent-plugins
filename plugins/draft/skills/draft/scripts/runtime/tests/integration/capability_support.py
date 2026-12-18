"""构建签名能力声明样本，不加载 Draft 的能力解析器。"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from tests.integration.plugin_support import FIXTURE


def build_capability_package(
    directory: Path,
    name: str,
    *,
    uses: tuple[int, ...] = (),
    provides: tuple[int, ...] = (),
    wat: Path | None = None,
    publish: bool = False,
    subscriptions: tuple[str, ...] = (),
    notices: tuple[str, ...] = (),
) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    manifest = directory / f"{name}.json"
    manifest.write_text(
        json.dumps(
            {
                "interface": "1.0",
                "name": name,
                "version": "0.1.0",
                "commands": [
                    {"name": "query", "summary": "静态能力样本", "arguments": [], "effects": []}
                ],
                "runtime": {
                    "abi": "draft_experimental_1",
                    "required_capabilities": ["pages.read"]
                    + (["derived.publish"] if publish else []),
                    "subscriptions": subscriptions,
                    "notification": {"command": "query", "arguments": {}}
                    if subscriptions
                    else None,
                    **({"publishes_notices": notices} if notices else {}),
                    "uses": [{"name": "example.lookup", "major": major} for major in uses],
                    "provides": [
                        {"name": "example.lookup", "major": major, "command": "query"}
                        for major in provides
                    ],
                },
            }
        ),
        encoding="utf-8",
    )
    package = directory / name
    subprocess.run(
        [
            sys.executable,
            str(FIXTURE / "build.py"),
            str(package),
            "--manifest",
            str(manifest),
            "--wat",
            str(wat or FIXTURE.parent / "capabilities/probe.wat"),
        ],
        check=True,
        capture_output=True,
        timeout=30,
    )
    return package


def wat_literal(value: str) -> str:
    return "".join(f"\\{byte:02x}" for byte in value.encode())
