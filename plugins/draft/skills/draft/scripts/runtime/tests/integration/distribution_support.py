"""共享同一 wheel 的隔离安装入口；子进程只从安装环境导入 Draft。"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tests.support.paths import RUNTIME_ROOT


@dataclass(frozen=True)
class InstalledRuntime:
    wheel: Path
    cache: Path

    def at(self, directory: Path) -> InstalledCli:
        directory.mkdir(parents=True, exist_ok=True)
        return InstalledCli(self, directory)


@dataclass(frozen=True)
class InstalledCli:
    runtime: InstalledRuntime
    directory: Path

    def execute(self, program: str, *arguments: str) -> subprocess.CompletedProcess[str]:
        env = {
            key: value
            for key, value in os.environ.items()
            if key not in ("VIRTUAL_ENV", "PYTHONPATH", "DRAFT_ROOT", "UV_PROJECT_ENVIRONMENT")
        }
        env["XDG_STATE_HOME"] = str(self.directory / "machine-state")
        env["XDG_DATA_HOME"] = str(self.directory / "data")
        return subprocess.run(
            [
                "uvx",
                "--isolated",
                "--cache-dir",
                str(self.runtime.cache),
                "--from",
                str(self.runtime.wheel),
                program,
                *arguments,
            ],
            cwd=self.directory,
            env=env,
            text=True,
            capture_output=True,
            timeout=120,
        )

    def __call__(self, *arguments: str, success: bool = True) -> dict[str, Any]:
        completed = self.execute("draft", *arguments, "--json")
        assert (completed.returncode == 0) is success, completed.stdout + completed.stderr
        return json.loads(completed.stdout)


def build_runtime(source: Path, directory: Path) -> InstalledRuntime:
    directory.mkdir(parents=True, exist_ok=True)
    built = subprocess.run(
        ["uv", "build", "--wheel", "--out-dir", str(directory / "dist"), str(source)],
        cwd=directory,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert built.returncode == 0, built.stdout + built.stderr
    (wheel,) = (directory / "dist").glob("draft_runtime-*.whl")
    runtime = InstalledRuntime(wheel, directory / "cold-cache")
    assert not runtime.cache.exists()
    return runtime


def inspect_installation(runtime: InstalledRuntime) -> dict[str, Any]:
    inspected = runtime.at(runtime.wheel.parent.parent / "outside-source").execute(
        "python",
        "-c",
        """
import importlib.metadata as metadata
import json
import platform
import sys
import draft
versions = {name: metadata.version(name) for name in ('draft-runtime', 'Send2Trash')}
try:
    import wasmtime
except ImportError:
    wasm_path = None
else:
    wasm_path = wasmtime.__file__
    versions['wasmtime'] = metadata.version('wasmtime')
print(json.dumps(dict(python=platform.python_version(), platform=platform.platform(),
    executable=sys.executable, draft_path=draft.__file__, wasm_path=wasm_path, versions=versions)))
""",
    )
    assert inspected.returncode == 0, inspected.stderr
    information = json.loads(inspected.stdout)
    assert str(RUNTIME_ROOT) not in information["draft_path"]
    assert "site-packages/draft/" in information["draft_path"]
    if information["wasm_path"] is not None:
        assert "site-packages/wasmtime/" in information["wasm_path"]
    information["wheel_sha256"] = hashlib.sha256(runtime.wheel.read_bytes()).hexdigest()
    information["wheel"] = runtime.wheel.name
    return information
