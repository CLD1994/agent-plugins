"""通过命令入口执行单元场景；只替换根发现与真实生命周期边界。"""

from pathlib import Path
from unittest.mock import MagicMock

from pytest_mock import MockerFixture

from draft.graph import MarkerState
from draft.models import RootState
from draft.paths import ManagedRoot, RootSource


def stub_managed_command(mocker: MockerFixture, root: Path) -> MagicMock:
    marker = MarkerState(version=1, root_state=RootState.REGISTERED)
    mocker.patch(
        "draft.cli.select_managed_root",
        autospec=True,
        return_value=ManagedRoot(path=root, marker=marker, source=RootSource.CLI),
    )
    mocker.patch("draft.graph.read_marker", autospec=True, return_value=marker)
    return mocker.patch("draft.trash_lifecycle.prepare_managed_command", autospec=True)
