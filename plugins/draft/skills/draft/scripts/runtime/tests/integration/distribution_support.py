"""共享同一 wheel 的隔离安装入口；子进程只从安装环境导入 Draft。"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from zipfile import ZipFile

from tests.integration.plugin_support import plugin_fixture_arguments
from tests.support.paths import RUNTIME_ROOT


@dataclass(frozen=True)
class InstalledRuntime:
    wheel: Path
    cache: Path
    python: Path | None = None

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
        if self.runtime.python is not None:
            command = [str(self.runtime.python), "-I"]
            if program == "draft":
                command.extend(("-c", "from draft.cli import main; raise SystemExit(main())"))
            elif program != "python":
                raise ValueError(f"unsupported installed test program: {program}")
        else:
            command = [
                "uvx",
                "--isolated",
                "--cache-dir",
                str(self.runtime.cache),
                "--from",
                str(self.runtime.wheel),
                program,
            ]
        return subprocess.run(
            [*command, *plugin_fixture_arguments(arguments)],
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
    if runtime.python is not None:
        package = Path(information["draft_path"]).parent
        with ZipFile(runtime.wheel) as archive:
            expected = {name for name in archive.namelist() if name.startswith("draft/")}
            assert expected
            installed_files = {
                "draft/" + item.relative_to(package).as_posix()
                for item in package.rglob("*")
                if item.is_file() and "__pycache__" not in item.parts
            }
            assert installed_files == expected
            for name in sorted(expected):
                assert (package.parent / name).read_bytes() == archive.read(name), name
    information["wheel_sha256"] = hashlib.sha256(runtime.wheel.read_bytes()).hexdigest()
    information["wheel"] = runtime.wheel.name
    return information


def supplied_runtime(prefix: str, directory: Path) -> InstalledRuntime | None:
    """供无网络的验收环境核对并使用同一份已安装的制品。"""
    wheel = os.environ.get(f"{prefix}_WHEEL")
    python = os.environ.get(f"{prefix}_PYTHON")
    sha256 = os.environ.get(f"{prefix}_SHA256")
    if all(value is None for value in (wheel, python, sha256)):
        return None
    if not (wheel and python and sha256):
        raise ValueError(f"set {prefix}_WHEEL, {prefix}_PYTHON and {prefix}_SHA256 together")
    artifact = Path(wheel).absolute()
    if hashlib.sha256(artifact.read_bytes()).hexdigest() != sha256:
        raise ValueError(f"unexpected SHA-256 for {prefix}_WHEEL")
    return InstalledRuntime(artifact, directory / "unused-cache", Path(python).absolute())
