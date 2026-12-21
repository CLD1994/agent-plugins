"""安装验收共用一个构建制品；普通测试不触发构建或下载。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from draft.lifecycle import initialize
from draft.models import RootState
from tests.integration.distribution_support import (
    InstalledRuntime,
    build_runtime,
    inspect_installation,
    supplied_runtime,
)
from tests.integration.support import DraftFactory, managed_marker_text
from tests.support.paths import RUNTIME_ROOT


@pytest.fixture
def draft_factory(tmp_path: Path) -> DraftFactory:
    def create(
        files: dict[str, str],
        *,
        root_state: RootState | None = RootState.REGISTERED,
        precreate_internal: bool = False,
    ) -> Path:
        # 默认最小受管根：与真实 init 产物一致，不预创建按需内部目录（operations/trash）。
        # 需要直接写入内部目录的测试显式传 precreate_internal=True。
        root = tmp_path / "topic"
        root.mkdir()
        for relative, text in files.items():
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        (root / "pages").mkdir(exist_ok=True)
        if root_state is not None:
            internal = root / ".draft"
            internal.mkdir()
            if precreate_internal:
                (internal / "operations").mkdir()
                (internal / "trash" / "outgoing").mkdir(parents=True)
            # conclusions.md 只属于机器所有权下的 generated 状态；夹具携带该文件时
            # 所有权状态必须同步为 generated（规格 §12.1/§12.2）。
            from draft.vocabulary import ConclusionsState

            state = (
                ConclusionsState.GENERATED
                if "conclusions.md" in files
                else ConclusionsState.NOT_GENERATED
            )
            (internal / "draft.json").write_text(
                managed_marker_text(root_state=root_state, conclusions_state=state),
                encoding="utf-8",
            )
        return root

    return create


@pytest.fixture
def registered_draft(tmp_path: Path) -> Path:
    root = tmp_path / "registered"
    initialize(root)
    return root


@pytest.fixture
def unresolvable_home(monkeypatch: pytest.MonkeyPatch) -> None:
    """Simulate an environment where Path.expanduser() cannot determine the home directory."""

    def raise_runtime_error(self: Path) -> Path:
        raise RuntimeError("Could not determine home directory")

    monkeypatch.setattr(Path, "expanduser", raise_runtime_error)


@pytest.fixture(scope="session")
def candidate_runtime(tmp_path_factory: pytest.TempPathFactory) -> InstalledRuntime:
    directory = tmp_path_factory.mktemp("candidate-install")
    runtime = supplied_runtime("DRAFT_RELEASE", directory) or build_runtime(RUNTIME_ROOT, directory)
    information = inspect_installation(runtime)
    assert "wasmtime" in information["versions"]
    print("CANDIDATE_INSTALL " + json.dumps(information, ensure_ascii=False))
    return runtime


@pytest.fixture
def formal_plugin_packages(monkeypatch: pytest.MonkeyPatch) -> None:
    """签名测试包与公开的安装、调用指令使用正式 ABI，不修改生产运行环境。"""
    monkeypatch.setenv("DRAFT_TEST_FORMAL_PACKAGES", "1")
