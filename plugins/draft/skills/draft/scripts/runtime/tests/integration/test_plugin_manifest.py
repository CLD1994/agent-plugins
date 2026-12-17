from __future__ import annotations

import json
import os
import subprocess
import sys
from copy import deepcopy
from pathlib import Path
from typing import cast

import pytest

from draft.cli_results import ResultType


def _write_manifest(path: Path, interface: str = "1.0") -> None:
    path.write_text(
        json.dumps(
            {
                "interface": interface,
                "name": "topic-counter",
                "version": "0.1.0",
                "commands": [
                    {
                        "name": "refresh",
                        "summary": "统计主题页面",
                        "arguments": [{"name": "topic", "type": "string", "required": True}],
                        "effects": ["发布统计结果"],
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def _inspect(path: Path) -> subprocess.CompletedProcess[str]:
    # Run the real entry point and fail the process if inspection even tries to import Wasmtime.
    return subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys\n"
            "class NoRuntime:\n"
            "    def find_spec(self, fullname, *args):\n"
            "        if fullname == 'wasmtime':\n"
            "            raise AssertionError('inspection started the runtime')\n"
            "sys.meta_path.insert(0, NoRuntime())\n"
            "from draft.cli import main\n"
            "raise SystemExit(main())\n",
            "plugin",
            "inspect",
            str(path),
            "--json",
        ],
        cwd=path.parent,
        env={**os.environ, "DRAFT_ROOT": str(path.parent / "not-a-wiki")},
        capture_output=True,
        text=True,
        check=False,
    )


def test_inspect_reports_uninstalled_command_without_wiki_or_wasm(tmp_path: Path) -> None:
    manifest = tmp_path / "manifest.json"
    _write_manifest(manifest)

    result = _inspect(manifest)

    assert result.returncode == 0, result.stderr
    payload = cast(dict[str, object], json.loads(result.stdout))
    assert payload == {
        "result_type": ResultType.PLUGIN_INSPECT,
        "interface": "1.0",
        "name": "topic-counter",
        "version": "0.1.0",
        "commands": [
            {
                "name": "refresh",
                "summary": "统计主题页面",
                "arguments": [{"name": "topic", "type": "string", "required": True}],
                "effects": ["发布统计结果"],
            }
        ],
    }
    assert list(tmp_path.iterdir()) == [manifest]


@pytest.mark.parametrize(
    ("body", "error_code"),
    [
        ('{"interface":"1.0","interface":"2.0"}', "plugin.manifest_invalid"),
        ('{"interface":"2.0","name":"topic-counter"}', "plugin.interface_incompatible"),
        ('{"interface":"1.0","name":"counter","commands":null}', "plugin.manifest_invalid"),
    ],
)
def test_inspect_rejects_an_unusable_manifest(tmp_path: Path, body: str, error_code: str) -> None:
    manifest = tmp_path / "manifest.json"
    manifest.write_text(body, encoding="utf-8")

    result = _inspect(manifest)

    assert result.returncode == 2, result.stderr
    payload = cast(dict[str, object], json.loads(result.stdout))
    assert payload["result_type"] == ResultType.ERROR
    assert cast(dict[str, object], payload["error"])["code"] == error_code
    assert list(tmp_path.iterdir()) == [manifest]


def test_inspect_rejects_an_unreadable_manifest_with_json(tmp_path: Path) -> None:
    result = _inspect(tmp_path / "manifest.json")

    assert result.returncode == 4, result.stderr
    payload = cast(dict[str, object], json.loads(result.stdout))
    assert cast(dict[str, object], payload["error"])["code"] == "runtime.os_error"
    assert list(tmp_path.iterdir()) == []


def test_inspect_rejects_control_characters_in_display_text(tmp_path: Path) -> None:
    manifest = tmp_path / "manifest.json"
    _write_manifest(manifest)
    altered = cast(dict[str, object], json.loads(manifest.read_text(encoding="utf-8")))
    commands = cast(list[dict[str, object]], altered["commands"])
    commands[0]["summary"] = "\x1b[2J刷新"
    manifest.write_text(json.dumps(altered), encoding="utf-8")

    result = _inspect(manifest)

    assert result.returncode == 2, result.stderr
    payload = cast(dict[str, object], json.loads(result.stdout))
    assert cast(dict[str, object], payload["error"])["code"] == "plugin.manifest_invalid"


def test_inspect_rejects_two_commands_with_the_same_name(tmp_path: Path) -> None:
    manifest = tmp_path / "manifest.json"
    _write_manifest(manifest)
    altered = cast(dict[str, object], json.loads(manifest.read_text(encoding="utf-8")))
    commands = cast(list[dict[str, object]], altered["commands"])
    second = deepcopy(commands[0])
    second["summary"] = "另一项统计"
    commands.append(second)
    manifest.write_text(json.dumps(altered), encoding="utf-8")

    result = _inspect(manifest)

    assert result.returncode == 2, result.stderr
    payload = cast(dict[str, object], json.loads(result.stdout))
    assert cast(dict[str, object], payload["error"])["code"] == "plugin.manifest_invalid"
