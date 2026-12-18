"""显式启用的隔离 Wiki 从实际命令入口创建、重开及恢复。"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from tests.support.paths import RUNTIME_ROOT

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="本阶段仅验收 Linux 写入")

_CRASH_DURING_RELATION_WRITE = """
import os
import sys
from pathlib import Path
from draft.cli import main
from draft.operations import DurabilityStep, durability_observer_scope

root = Path(sys.argv[1])

class StopAfterFirstPage:
    def checkpoint(self, step):
        if step is not DurabilityStep.JOURNAL_WRITE:
            return
        forward = b"challenges" in (root / "pages/b.md").read_bytes()
        reverse = b"challenged_by" in (root / "pages/a.md").read_bytes()
        if forward != reverse:
            os._exit(87)

with durability_observer_scope(StopAfterFirstPage()):
    raise SystemExit(main(["relation", "add", "pages/b.md", "challenges", "pages/a.md",
        "--root", str(root), "--json"]))
"""


@dataclass(frozen=True)
class DraftProcess:
    cwd: Path

    def execute(self, entry: tuple[str, ...], *args: str) -> subprocess.CompletedProcess[str]:
        env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "DRAFT_ROOT")}
        # 安装包验收运行器提供独立解释器；常规回归通过源码模块启动新进程。
        executable = env.pop("DRAFT_TEST_INSTALLED_PYTHON", None)
        if executable is None:
            env["PYTHONPATH"] = str(RUNTIME_ROOT / "src")
        env["XDG_STATE_HOME"] = str(self.cwd / "test-machine-state")
        env["XDG_DATA_HOME"] = str(self.cwd / "test-data")
        return subprocess.run(
            [executable or sys.executable, *entry, *args],
            cwd=self.cwd,
            env=env,
            text=True,
            capture_output=True,
            timeout=30,
        )

    def command(self, *args: str, success: bool = True) -> dict[str, Any]:
        result = self.execute(("-m", "draft"), *args, "--json")
        assert (result.returncode == 0) is success, result.stdout + result.stderr
        return json.loads(result.stdout)


def test_reopened_yaml_cli_runs_the_core_lifecycle(tmp_path: Path) -> None:
    cli = DraftProcess(tmp_path)
    root = tmp_path / "隔离 Wiki"

    def run(*args: str, success: bool = True) -> dict[str, Any]:
        return cli.command(*args, "--root", str(root), success=success)

    cli.command("init", str(root), "--experimental-yaml")
    marker = root / ".draft/draft.json"
    assert json.loads(marker.read_text())["root_state"] == "registered"
    preview = run("create", "pages/a.md", "--title", "甲", "--status", "proposed", "--dry-run")
    assert preview["result_type"] == "plan" and not (root / "pages/a.md").exists()
    assert (
        run("create", "pages/a.md", "--title", "甲", "--status", "proposed")["result_type"]
        == "create"
    )
    run("create", "pages/b.md", "--title", "乙", "--status", "proposed")
    run("status", "set", "pages/a.md", "confirmed")
    run("relation", "add", "pages/b.md", "challenges", "pages/a.md")
    assert run("query", "page", "pages/a.md")["title"] == "甲"
    run("generate-conclusions")
    assert "## 受质疑结论" in (root / "conclusions.md").read_text()
    assert "结论汇总" in (root / "index.md").read_text()
    run("move", "pages/b.md", "pages/moved.md")
    assert "[乙](pages/moved.md)" in (root / "conclusions.md").read_text()
    run("relation", "remove", "pages/moved.md", "challenges", "pages/a.md")
    item = root / "pages/moved.md"
    original = item.read_bytes()
    identifier = run("trash", "pages/moved.md")["operation_id"]
    assert not item.exists()
    run("restore", identifier)
    assert item.read_bytes() == original
    assert run("check")["ok"] is True

    # Core acceptance must not accidentally enable the old plugin writer for YAML.
    before = {
        file.relative_to(root): file.read_bytes() for file in root.rglob("*") if file.is_file()
    }
    failure = run("plugin", "commands", "--experimental", success=False)
    assert failure["error"]["code"] == "plugin.page_protocol_unsupported"
    assert {
        file.relative_to(root): file.read_bytes() for file in root.rglob("*") if file.is_file()
    } == before
    assert not (tmp_path / "test-machine-state").exists()


def test_yaml_cli_recovers_an_interrupted_two_page_relation_in_a_fresh_process(
    tmp_path: Path,
) -> None:
    cli = DraftProcess(tmp_path)
    root = tmp_path / "恢复 Wiki"
    cli.command("init", str(root), "--experimental-yaml")
    for name in ("a", "b"):
        cli.command(
            "create",
            f"pages/{name}.md",
            "--title",
            name,
            "--status",
            "proposed",
            "--root",
            str(root),
        )
    cli.command("status", "set", "pages/a.md", "confirmed", "--root", str(root))

    interrupted = cli.execute(("-c", _CRASH_DURING_RELATION_WRITE), str(root))
    assert interrupted.returncode == 87, interrupted.stderr
    marker = root / ".draft/draft.json"
    admitted = marker.read_bytes()
    unadmitted = json.loads(admitted)
    unadmitted.pop("yaml_cli_enabled")
    marker.write_text(json.dumps(unadmitted) + "\n")
    a, b = root / "pages/a.md", root / "pages/b.md"
    partial = a.read_bytes(), b.read_bytes()
    assert (b"challenged_by" in partial[0]) != (b"challenges" in partial[1])
    blocked = cli.command("recover", "--root", str(root), success=False)
    assert blocked["error"]["code"] == "format.unsupported"
    assert (a.read_bytes(), b.read_bytes()) == partial
    old = tmp_path / "旧格式对照"
    cli.command("init", str(old))
    old_marker = (old / ".draft/draft.json").read_bytes()
    marker.write_bytes(old_marker)
    blocked = cli.command("recover", "--root", str(root), success=False)
    assert blocked["error"]["code"] == "operation.external_change"
    assert (a.read_bytes(), b.read_bytes()) == partial
    marker.write_bytes(admitted)

    assert cli.command("recover", "--root", str(root))["fixed_count"] == 1
    assert b"challenged_by" in a.read_bytes() and b"challenges" in b.read_bytes()
    assert cli.command("recover", "--root", str(root))["fixed_count"] == 0
    assert marker.read_bytes() == admitted
    assert cli.command("check", "--root", str(root))["ok"] is True


def test_yaml_opt_in_never_converts_an_existing_legacy_wiki(tmp_path: Path) -> None:
    cli = DraftProcess(tmp_path)
    root = tmp_path / "legacy"

    def run(*args: str, success: bool = True) -> dict[str, Any]:
        return cli.command(*args, "--root", str(root), success=success)

    cli.command("init", str(root))
    for name in ("a", "b"):
        run("create", f"pages/{name}.md", "--title", name, "--status", "proposed")
    run("relation", "add", "pages/a.md", "depends_on", "pages/b.md")
    before = {file: file.read_bytes() for file in (root / ".draft/draft.json", *root.rglob("*.md"))}
    prior = run("query", "relations", "pages/a.md", "--direction", "outgoing")
    assert (
        cli.command("init", str(root), "--experimental-yaml", success=False)["error"]["code"]
        == "init.not_empty"
    )
    assert run("query", "relations", "pages/a.md", "--direction", "outgoing") == prior
    assert run("check")["ok"] is True
    assert {file: file.read_bytes() for file in before} == before
    assert b"\n>" in (root / "pages/a.md").read_bytes()
