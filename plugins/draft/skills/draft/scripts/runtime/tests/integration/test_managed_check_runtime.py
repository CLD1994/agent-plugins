import json
from pathlib import Path

import pytest
from pytest_mock import MockerFixture

from draft.cli import main
from draft.diagnostic_codes import RootCode
from draft.errors import DraftError
from draft.models import CheckReport
from draft.paths import select_managed_root
from tests.integration.support import snapshot_tree


def test_managed_check_binds_once_after_normal_root_selection(
    registered_draft: Path, capsys: pytest.CaptureFixture[str], mocker: MockerFixture
) -> None:
    runtime_factory = mocker.patch("draft.cli.RuntimeFactory", autospec=True)
    selected = mocker.patch("draft.cli.select_managed_root", wraps=select_managed_root)
    runtime = runtime_factory.for_root.return_value
    runtime.read.return_value = CheckReport(issues=())

    assert (
        main(
            ["check", "--root", registered_draft.name, "--json"],
            environ={"DRAFT_ROOT": str(registered_draft / "ignored")},
            get_cwd=lambda: registered_draft.parent,
        )
        == 0
    )

    selected.assert_called_once()
    runtime_factory.for_root.assert_called_once_with(registered_draft.resolve())
    runtime.read.assert_called_once()
    assert runtime.read.call_args.args[0].query == "check"
    captured = capsys.readouterr()
    assert captured.err == ""
    assert json.loads(captured.out)["result_type"] == "check"


def test_invalid_explicit_root_fails_before_managed_factory(
    registered_draft: Path, capsys: pytest.CaptureFixture[str], mocker: MockerFixture
) -> None:
    runtime_factory = mocker.patch("draft.cli.RuntimeFactory", autospec=True)
    before = snapshot_tree(registered_draft)

    assert (
        main(
            ["check", "--root", "missing", "--json"],
            environ={"DRAFT_ROOT": str(registered_draft)},
            get_cwd=lambda: registered_draft,
        )
        == 2
    )

    runtime_factory.for_root.assert_not_called()
    assert json.loads(capsys.readouterr().out)["error"]["code"] == RootCode.NOT_FOUND.value
    assert snapshot_tree(registered_draft) == before


def test_managed_check_draft_error_does_not_reach_projection(
    registered_draft: Path, capsys: pytest.CaptureFixture[str], mocker: MockerFixture
) -> None:
    runtime_factory = mocker.patch("draft.cli.RuntimeFactory", autospec=True)
    runtime_factory.for_root.return_value.read.side_effect = DraftError(
        "test.read_error", Path("where")
    )
    projection = mocker.patch("draft.cli.project_check", autospec=True)

    assert main(["check", "--root", str(registered_draft), "--json"]) == 2

    projection.assert_not_called()
    err = json.loads(capsys.readouterr().out)["error"]
    assert err["code"] == "test.read_error"
    assert err["paths"] == ["where"]


def test_managed_check_preserves_legacy_oserror_propagation(
    registered_draft: Path, capsys: pytest.CaptureFixture[str], mocker: MockerFixture
) -> None:
    runtime_factory = mocker.patch("draft.cli.RuntimeFactory", autospec=True)
    failure = OSError("check backend failed")
    runtime_factory.for_root.return_value.read.side_effect = failure

    with pytest.raises(OSError) as caught:
        main(["check", "--root", str(registered_draft), "--json"])

    assert caught.value is failure
    assert capsys.readouterr().out == ""


def test_plain_wiki_check_never_binds_managed_runtime(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], mocker: MockerFixture
) -> None:
    runtime_factory = mocker.patch("draft.cli.RuntimeFactory", autospec=True)
    (tmp_path / "README.md").write_text("# Plain Wiki\n", encoding="utf-8")

    assert main(["wiki", "check", str(tmp_path), "--json"]) == 0

    runtime_factory.for_root.assert_not_called()
    assert json.loads(capsys.readouterr().out)["result_type"] == "wiki.check"
