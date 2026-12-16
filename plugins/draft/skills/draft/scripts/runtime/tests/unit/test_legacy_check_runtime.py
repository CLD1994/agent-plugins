from pathlib import Path

from pytest_mock import MockerFixture

from draft._legacy_check_runtime import LegacyCheckRead, RuntimeFactory
from draft.models import CheckReport


def test_bound_check_preserves_checker_index_maintenance(mocker: MockerFixture) -> None:
    report = CheckReport(issues=())
    checker = mocker.patch("draft.checker.check_draft", return_value=report)
    root = Path("/test-draft")
    runtime = RuntimeFactory.for_root(root)

    checker.assert_not_called()
    assert runtime.read(LegacyCheckRead(query="check")) is report
    checker.assert_called_once_with(root, maintain_index=True)
