from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

import pytest
from pytest_mock import MockerFixture

import draft.cli as cli
from draft import __version__
from draft.cli_results import CheckSlice, project_check
from draft.diagnostic_codes import (
    OPERATION_EXTERNAL_CHANGE,
    OPERATION_INDEX_UPDATE_FAILED,
    OPERATION_PLAN_INVALID,
    CheckCode,
    RootCode,
)
from draft.errors import DraftError
from draft.models import (
    CheckIssue,
    CheckReport,
    IssueSeverity,
    LifecycleWarning,
    OperationPhase,
    OperationResult,
    ResultWarning,
    RootState,
    TrashResult,
)
from draft.paths import ResolvedPath
from tests.support.cli import stub_managed_command

# ---------------------------------------------------------------------------
# 辅助构造器
# ---------------------------------------------------------------------------


def _resolved(relative: str) -> ResolvedPath:
    """构造受真实接口约束的 ResolvedPath：_page_operand 真实执行后返回 .relative。"""
    root = Path("/draft")
    return ResolvedPath(root=root, relative=Path(relative), absolute=root / relative)


def _operation_result(
    *,
    operation_id: str = "a" * 32,
    kind: str = "move",
    phase: OperationPhase = OperationPhase.COMPLETED,
    changed_paths: tuple[Path, ...] = (Path("pages/a.md"), Path("pages/b.md")),
    warnings: tuple[ResultWarning, ...] = (),
) -> OperationResult:
    return OperationResult(
        operation_id=operation_id,
        kind=kind,
        phase=phase,
        changed_paths=changed_paths,
        warnings=warnings,
    )


def _trash_result(
    *,
    operation_id: str = "b" * 32,
    phase: OperationPhase = OperationPhase.TRASH_RETAINED,
    package: Path = Path(".draft/trash/outgoing/bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"),
    restore_expires_at: datetime | None = None,
    purge_eligible_at: datetime | None = None,
    warnings: tuple[LifecycleWarning, ...] = (),
) -> TrashResult:
    return TrashResult(
        operation_id=operation_id,
        phase=phase,
        package=package,
        restore_expires_at=restore_expires_at,
        purge_eligible_at=purge_eligible_at,
        warnings=warnings,
    )


def _run_json(
    arguments: list[str], capsys: pytest.CaptureFixture[str]
) -> tuple[int, dict[str, object]]:
    code = cli.main([*arguments, "--json"], environ={}, get_cwd=lambda: Path("/"))
    output = capsys.readouterr()
    assert output.err == ""
    return code, cast("dict[str, object]", json.loads(output.out))


# ---------------------------------------------------------------------------
# build_parser
# ---------------------------------------------------------------------------


def test_build_parser_parses_version_flag() -> None:
    args = cli.build_parser().parse_args(["--version"])
    assert args.version is True


def test_build_parser_parses_init_command() -> None:
    args = cli.build_parser().parse_args(["init", "/draft"])
    assert args.command == "init"
    assert args.root == "/draft"
    assert args.candidate is False


def test_build_parser_parses_init_candidate_command() -> None:
    args = cli.build_parser().parse_args(["init", "--candidate", "/draft"])
    assert args.command == "init"
    assert args.root == "/draft"
    assert args.candidate is True


def test_build_parser_parses_check_with_root() -> None:
    args = cli.build_parser().parse_args(["check", "--root", "/draft"])
    assert args.command == "check"
    assert args.root == "/draft"


def test_build_parser_parses_promote_with_variable_children() -> None:
    args = cli.build_parser().parse_args(
        ["promote", "--root", "/draft", "pages/a.md", "pages/b.md", "pages/c.md"]
    )
    assert args.command == "promote"
    assert args.page == "pages/a.md"
    assert args.children == ["pages/b.md", "pages/c.md"]


def test_build_parser_json_flag_before_subcommand() -> None:
    args = cli.build_parser().parse_args(["--json", "check", "--root", "/draft"])
    assert args.json is True


def test_build_parser_json_flag_after_subcommand() -> None:
    args = cli.build_parser().parse_args(["check", "--root", "/draft", "--json"])
    assert args.json is True


# 公开命令： init / adopt
# ---------------------------------------------------------------------------


def test_command_init_calls_initialize_and_returns_success(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = ["init", "/draft"]
    initialize = mocker.patch("draft.lifecycle.initialize", autospec=True)
    exit_code, payload = _run_json(argv, capsys)
    initialize.assert_called_once_with(Path("/draft"), root_state=RootState.REGISTERED)
    assert payload == {"result_type": "init", "root": "/draft"}
    assert exit_code == 0


def test_command_init_candidate_passes_candidate_root_state(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = ["init", "--candidate", "/draft"]
    initialize = mocker.patch("draft.lifecycle.initialize", autospec=True)
    exit_code, payload = _run_json(argv, capsys)
    initialize.assert_called_once_with(Path("/draft"), root_state=RootState.CANDIDATE)
    assert payload == {"result_type": "init", "root": "/draft"}
    assert exit_code == 0


def test_command_adopt_calls_adopt_and_returns_success(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = ["adopt", "--root", "/draft"]
    stub_managed_command(mocker, Path("/draft"))
    adopt = mocker.patch("draft.lifecycle.adopt", autospec=True)
    exit_code, payload = _run_json(argv, capsys)
    adopt.assert_called_once_with(Path("/draft"))
    assert payload == {"result_type": "adopt", "root": "/draft"}
    assert exit_code == 0


# ---------------------------------------------------------------------------
# 公开命令： move / promote / collapse / trash（经 _page_operand 隔离）
# ---------------------------------------------------------------------------


def test_command_move_calls_move_entries_with_operands(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = ["move", "--root", "/draft", "pages/a.md", "pages/b.md"]
    advance = stub_managed_command(mocker, Path("/draft"))
    move_entries = mocker.patch("draft.structure.move_entries", autospec=True)
    order = mocker.Mock()
    order.attach_mock(advance, "advance")
    order.attach_mock(move_entries, "move")
    move_entries.return_value = _operation_result(kind="move")
    exit_code, payload = _run_json(argv, capsys)
    assert [call[0] for call in order.mock_calls] == ["advance", "move"]
    advance.assert_called_once_with(Path("/draft"), now=mocker.ANY)
    move_entries.assert_called_once_with(Path("/draft"), ["pages/a.md"], "pages/b.md")
    assert payload == {
        "result_type": "move",
        "changed_paths": ["pages/a.md", "pages/b.md"],
    }
    assert exit_code == 0


def test_move_stops_before_business_operation_if_lifecycle_fails(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    root = Path("/draft")
    evidence = root / ".draft/operation.lock"
    advance = stub_managed_command(mocker, root)
    advance.side_effect = DraftError(CheckCode.OPERATION_RECOVERY_REQUIRED.value, evidence)
    move = mocker.patch("draft.structure.move_entries", autospec=True)

    code, payload = _run_json(["move", "--root", str(root), "pages/a.md", "pages/b.md"], capsys)

    assert code == 3
    assert payload == {
        "ok": False,
        "result_type": "error",
        "error": {
            "code": CheckCode.OPERATION_RECOVERY_REQUIRED.value,
            "severity": "error",
            "paths": [evidence.as_posix()],
            "details": [],
        },
    }
    advance.assert_called_once_with(root, now=mocker.ANY)
    move.assert_not_called()


def test_command_promote_calls_promote_page_with_paged_operands(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    operands = ("pages/./a.md", "pages/./b.md", "pages/./c.md")
    argv = ["promote", "--root", "/draft", *operands]
    stub_managed_command(mocker, Path("/draft"))
    resolve_page_operand = mocker.patch("draft.paths.resolve_page_operand", autospec=True)
    promote_page = mocker.patch("draft.structure.promote_page", autospec=True)
    resolve_page_operand.side_effect = [
        _resolved("pages/a.md"),
        _resolved("pages/b.md"),
        _resolved("pages/c.md"),
    ]
    promote_page.return_value = _operation_result(kind="promote")
    exit_code, payload = _run_json(argv, capsys)
    promote_page.assert_called_once_with(
        Path("/draft"), Path("pages/a.md"), [Path("pages/b.md"), Path("pages/c.md")]
    )
    assert resolve_page_operand.call_args_list == [
        mocker.call(Path("/draft"), operand) for operand in operands
    ]
    assert payload == {"result_type": "promote", "changed_paths": ["pages/a.md", "pages/b.md"]}
    assert exit_code == 0


def test_command_collapse_calls_collapse_hub_with_paged_operand(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = ["collapse", "--root", "/draft", "pages/hub/index.md"]
    stub_managed_command(mocker, Path("/draft"))
    resolve_page_operand = mocker.patch("draft.paths.resolve_page_operand", autospec=True)
    collapse_hub = mocker.patch("draft.structure.collapse_hub", autospec=True)
    resolve_page_operand.return_value = _resolved("pages/hub/index.md")
    collapse_hub.return_value = _operation_result(kind="collapse")
    exit_code, payload = _run_json(argv, capsys)
    collapse_hub.assert_called_once_with(Path("/draft"), Path("pages/hub/index.md"))
    assert payload["result_type"] == "collapse"
    assert exit_code == 0


def test_command_trash_calls_trash_page_with_paged_operand(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = ["trash", "--root", "/draft", "pages/a.md"]
    stub_managed_command(mocker, Path("/draft"))
    resolve_page_operand = mocker.patch("draft.paths.resolve_page_operand", autospec=True)
    trash_page = mocker.patch("draft.trash.trash_page", autospec=True)
    resolve_page_operand.return_value = _resolved("pages/a.md")
    trash_page.return_value = _trash_result()
    exit_code, payload = _run_json(argv, capsys)
    trash_page.assert_called_once_with(Path("/draft"), Path("pages/a.md"))
    assert payload["result_type"] == "trash"
    assert payload["operation_id"] == trash_page.return_value.operation_id
    assert "phase" not in payload
    assert exit_code == 0


def test_command_trash_includes_first_warning_in_human_text(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = ["trash", "--root", "/draft", "pages/a.md"]
    stub_managed_command(mocker, Path("/draft"))
    warning = LifecycleWarning(
        code="trash.handoff_failed",
        operation_id="b" * 32,
        details=("OSError", "disk full"),
    )
    resolve_page_operand = mocker.patch("draft.paths.resolve_page_operand", autospec=True)
    trash_page = mocker.patch("draft.trash.trash_page", autospec=True)
    resolve_page_operand.return_value = _resolved("pages/a.md")
    trash_page.return_value = _trash_result(warnings=(warning,))
    exit_code = cli.main(argv, environ={}, get_cwd=lambda: Path("/"))
    output = capsys.readouterr()
    assert output.err == ""
    assert warning.code in output.out
    assert warning.operation_id in output.out
    assert "disk full" in output.out
    assert exit_code == 0


# ---------------------------------------------------------------------------
# 公开命令： restore / recover
# ---------------------------------------------------------------------------


def test_command_restore_completed_returns_success_payload(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = ["restore", "--root", "/draft", "b" * 32]
    stub_managed_command(mocker, Path("/draft"))
    restore = mocker.patch("draft.trash.restore_retained_trash", autospec=True)
    restore.return_value = _operation_result(
        operation_id="b" * 32,
        kind="restore",
        phase=OperationPhase.COMPLETED,
        changed_paths=(Path("pages/a.md"), Path("pages/b.md")),
    )
    exit_code, payload = _run_json(argv, capsys)
    assert payload["result_type"] == "restore"
    restore.assert_called_once_with(Path("/draft"), "b" * 32)
    assert payload["operation_id"] == "b" * 32
    assert payload["changed_paths"] == ["pages/a.md", "pages/b.md"]
    assert "phase" not in payload
    assert exit_code == 0


def test_command_restore_rolled_back_returns_exit_three(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = ["restore", "--root", "/draft", "b" * 32]
    stub_managed_command(mocker, Path("/draft"))
    restore = mocker.patch("draft.trash.restore_retained_trash", autospec=True)
    restore.return_value = _operation_result(
        operation_id="b" * 32,
        kind="restore",
        phase=OperationPhase.ROLLED_BACK,
        changed_paths=(),
    )
    exit_code, payload = _run_json(argv, capsys)
    assert payload["result_type"] == "restore"
    assert payload["ok"] is False
    assert payload["operation_id"] == "b" * 32
    assert exit_code == 3


def test_command_recover_success_returns_fixed_payload(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = ["recover", "--root", "/draft"]
    stub_managed_command(mocker, Path("/draft"))
    result = _operation_result(
        operation_id="a" * 32,
        kind="restore",
        phase=OperationPhase.COMPLETED,
        changed_paths=(Path("pages/a.md"),),
    )
    recover = mocker.patch("draft.trash_lifecycle.recover_interrupted_operations", autospec=True)
    recover.return_value = (result,)
    exit_code, payload = _run_json(argv, capsys)
    assert payload == {
        "result_type": "recover",
        "fixed_count": 1,
        "paths": ["pages/a.md"],
    }
    assert exit_code == 0


def test_command_recover_error_raises_standard_envelope(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = ["recover", "--root", "/draft"]
    stub_managed_command(mocker, Path("/draft"))
    recover = mocker.patch("draft.trash_lifecycle.recover_interrupted_operations", autospec=True)
    recover.side_effect = DraftError(
        CheckCode.OPERATION_INCONSISTENT_STATE.value,
        Path(".draft/operations/cccccccccccccccccccccccccccccccc/journal.json"),
        details=("inconsistent",),
    )
    code, payload = _run_json(argv, capsys)

    assert code == 3
    error = cast("dict[str, object]", payload["error"])
    assert error["code"] == CheckCode.OPERATION_INCONSISTENT_STATE.value


# ---------------------------------------------------------------------------
# check：人类模式分组编排 / 空报告 / JSON 模式
# ---------------------------------------------------------------------------


def _mixed_severity_issues() -> tuple[CheckIssue, ...]:
    by_severity = {
        severity: tuple(
            CheckIssue(
                code=f"test.{severity.value}.{index}",
                severity=severity,
                path=Path(f"{severity.value}-{index}.md"),
                line=index + 1,
                details=(f"detail-{index}",),
            )
            for index in range(count)
        )
        for severity, count in (
            (IssueSeverity.ERROR, 1),
            (IssueSeverity.WARNING, 2),
            (IssueSeverity.INFO, 3),
            (IssueSeverity.REVIEW, 4),
        )
    }
    return (
        by_severity[IssueSeverity.REVIEW][0],
        by_severity[IssueSeverity.WARNING][0],
        by_severity[IssueSeverity.INFO][0],
        by_severity[IssueSeverity.REVIEW][1],
        by_severity[IssueSeverity.ERROR][0],
        by_severity[IssueSeverity.INFO][1],
        by_severity[IssueSeverity.WARNING][1],
        by_severity[IssueSeverity.REVIEW][2],
        by_severity[IssueSeverity.INFO][2],
        by_severity[IssueSeverity.REVIEW][3],
    )


def _check_report(mocker: MockerFixture, report: CheckReport) -> None:
    stub_managed_command(mocker, Path("/draft"))
    mocker.patch("draft.checker.check_draft", autospec=True, return_value=report)


def test_check_text_groups_issues_by_severity(
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    issues = _mixed_severity_issues()
    report = CheckReport(issues=issues)
    grouped = [*report.errors, *report.warnings, *report.infos, *report.reviews]
    _check_report(mocker, report)
    exit_code = cli.main(["check", "--root", "/draft"], environ={}, get_cwd=lambda: Path("/"))
    lines = capsys.readouterr().out.splitlines()

    assert exit_code == 1
    assert len(lines[:-1]) == len(grouped)
    assert all(issue.code in line for issue, line in zip(grouped, lines[:-1], strict=True))
    assert lines[-1]
    for count in (1, 2, 3, 4):
        assert str(count) in lines[-1]


def test_render_check_filtered_empty_with_errors_does_not_claim_pass(
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """过滤后无可见项但未过滤报告有错误时，不得声称检查通过（规格 §10）。"""
    issue = CheckIssue(
        CheckCode.PARENT_MISSING.value, IssueSeverity.ERROR, Path("pages/a.md"), None
    )
    _check_report(mocker, CheckReport(issues=(issue,)))
    exit_code = cli.main(
        ["check", "--root", "/draft", "--code", CheckCode.LINK_MISSING.value],
        environ={},
        get_cwd=lambda: Path("/"),
    )
    out = capsys.readouterr().out
    assert exit_code == 1
    assert "检查通过" not in out
    assert "1 个错误" in out


def test_render_check_clean_human_output_is_one_nonempty_line(
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _check_report(mocker, CheckReport(issues=()))
    exit_code = cli.main(["check", "--root", "/draft"], environ={}, get_cwd=lambda: Path("/"))
    lines = capsys.readouterr().out.splitlines()
    assert exit_code == 0
    assert len(lines) == 1
    assert lines[0]


def test_check_json_emits_only_structured_diagnostics(
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    issue = CheckIssue(
        CheckCode.PARENT_MISSING.value, IssueSeverity.ERROR, Path("pages/a.md"), None
    )
    _check_report(mocker, CheckReport(issues=(issue,)))
    exit_code, payload = _run_json(["check", "--root", "/draft"], capsys)
    assert exit_code == 1
    assert payload == {
        "ok": False,
        "result_type": "check",
        "severity_counts": {"error": 1, "warning": 0, "info": 0, "review": 0},
        "code_counts": [[CheckCode.PARENT_MISSING.value, 1]],
        "filtered_total": 1,
        "offset": 0,
        "limit": 20,
        "returned_count": 1,
        "has_more": False,
        "next_offset": None,
        "errors": [
            {
                "code": CheckCode.PARENT_MISSING.value,
                "severity": "error",
                "path": "pages/a.md",
                "line": None,
                "details": [],
            }
        ],
        "warnings": [],
        "infos": [],
        "reviews": [],
    }


# ---------------------------------------------------------------------------
# project_check：检查投影（过滤 → 分页 → 严重级别分组）
# ---------------------------------------------------------------------------


def _check_issue(
    code: CheckCode,
    path: str | None,
    severity: IssueSeverity = IssueSeverity.ERROR,
) -> CheckIssue:
    return CheckIssue(
        code.value,
        severity,
        None if path is None else Path(path),
        None,
    )


def _grouped(slice_: CheckSlice) -> list[CheckIssue]:
    return [*slice_.errors, *slice_.warnings, *slice_.infos, *slice_.reviews]


def test_check_filters_union_within_dimension_and_intersection_between_dimensions() -> None:
    report = CheckReport(
        issues=(
            _check_issue(CheckCode.PARENT_MISSING, "pages/a/index.md"),
            _check_issue(CheckCode.LINK_MISSING, "pages/ab.md"),
            _check_issue(CheckCode.LINK_MISSING, "pages/b/index.md"),
            _check_issue(CheckCode.PAGE_CAPACITY, "pages/a/oversized.md", IssueSeverity.REVIEW),
            _check_issue(CheckCode.ROOT_MISSING_FILE, None),
        )
    )
    result = project_check(
        report,
        codes=(CheckCode.PARENT_MISSING, CheckCode.LINK_MISSING),
        path_prefixes=(Path("pages/a"), Path("pages/b")),
        offset=0,
        limit=20,
        count_only=False,
    )
    assert tuple(issue.path for issue in _grouped(result)) == (
        Path("pages/a/index.md"),
        Path("pages/b/index.md"),
    )


def test_check_path_prefix_filters_root_relative_operation_diagnostic(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    """根内相对 evidence 诊断可由 --path-prefix .draft/operations/<id> 过滤（round-12 L1）。

    checker 的 trash.package_corrupt 诊断 path 必须是根内相对路径（.draft/...）；
    JSON 负载不得依赖临时根，--path-prefix 按完整段匹配该相对路径。
    """
    operation_id = "a" * 32
    evidence_path = Path(".draft/operations") / operation_id / "cleanup-evidence.json"
    report = CheckReport(
        issues=(
            CheckIssue(
                code=CheckCode.TRASH_PACKAGE_CORRUPT.value,
                severity=IssueSeverity.ERROR,
                path=evidence_path,
                line=None,
            ),
        )
    )
    result = project_check(
        report,
        path_prefixes=(Path(".draft/operations") / operation_id,),
        offset=0,
        limit=20,
        count_only=False,
    )
    assert tuple(issue.path for issue in result.errors) == (evidence_path,)
    stub_managed_command(mocker, Path("/draft"))
    mocker.patch("draft.checker.check_draft", autospec=True, return_value=report)
    exit_code, payload = _run_json(
        [
            "check",
            "--root",
            "/draft",
            "--path-prefix",
            (Path(".draft/operations") / operation_id).as_posix(),
        ],
        capsys,
    )
    assert exit_code == 1
    errors = cast("list[dict[str, object]]", payload["errors"])
    assert [error["path"] for error in errors] == [evidence_path.as_posix()]


def test_check_path_prefix_matches_path_segments_not_substrings() -> None:
    report = CheckReport(
        issues=(
            _check_issue(CheckCode.PARENT_MISSING, "pages/a/index.md"),
            _check_issue(CheckCode.PARENT_MISSING, "pages/ab.md"),
        )
    )
    result = project_check(
        report, path_prefixes=(Path("pages/a"),), offset=0, limit=20, count_only=False
    )
    assert tuple(issue.path for issue in _grouped(result)) == (Path("pages/a/index.md"),)


def test_check_repeated_filters_are_idempotent() -> None:
    match = _check_issue(CheckCode.PARENT_MISSING, "pages/a.md")
    report = CheckReport(
        issues=(
            match,
            _check_issue(CheckCode.PARENT_MISSING, "elsewhere/a.md"),
            _check_issue(CheckCode.DEPENDENCY_SELF, "pages/b.md"),
        )
    )
    single = project_check(
        report,
        codes=(CheckCode.PARENT_MISSING,),
        path_prefixes=(Path("pages"),),
        offset=0,
        limit=20,
        count_only=False,
    )
    repeated = project_check(
        report,
        codes=(CheckCode.PARENT_MISSING, CheckCode.PARENT_MISSING),
        path_prefixes=(Path("pages"), Path("pages")),
        offset=0,
        limit=20,
        count_only=False,
    )
    assert single.filtered_total == repeated.filtered_total == 1
    assert _grouped(single) == _grouped(repeated) == [match]


def test_check_root_diagnostic_does_not_match_any_path_prefix() -> None:
    report = CheckReport(issues=(_check_issue(CheckCode.ROOT_MISSING_FILE, None),))
    result = project_check(
        report, path_prefixes=(Path("pages"),), offset=0, limit=20, count_only=False
    )
    assert result.filtered_total == 0


def test_check_projection_returns_first_twenty_diagnostics_in_input_order() -> None:
    report = CheckReport(
        issues=tuple(_check_issue(CheckCode.PARENT_MISSING, f"pages/p{i}.md") for i in range(25))
    )
    result = project_check(report, offset=0, limit=20, count_only=False)
    assert tuple(issue.path for issue in result.errors) == tuple(
        Path(f"pages/p{i}.md") for i in range(20)
    )
    assert result.returned_count == 20
    assert result.filtered_total == 25
    assert result.has_more is True
    assert result.next_offset == 20


def test_check_count_only_keeps_counts_but_empties_arrays() -> None:
    report = CheckReport(
        issues=tuple(_check_issue(CheckCode.PARENT_MISSING, f"pages/p{i}.md") for i in range(3))
    )
    result = project_check(report, offset=0, limit=20, count_only=True)
    assert result.errors == ()
    assert result.warnings == ()
    assert result.infos == ()
    assert result.reviews == ()
    assert result.filtered_total == 3
    assert result.returned_count == 3
    assert dict(result.severity_counts)["error"] == 3


def test_check_severity_and_code_counts_come_from_unfiltered_scan() -> None:
    report = CheckReport(
        issues=(
            _check_issue(CheckCode.PARENT_MISSING, "pages/a.md"),
            _check_issue(CheckCode.PARENT_MISSING, "pages/b.md"),
            _check_issue(CheckCode.PAGE_CAPACITY, "pages/c.md", IssueSeverity.REVIEW),
        )
    )
    result = project_check(
        report, codes=(CheckCode.PAGE_CAPACITY,), offset=0, limit=20, count_only=False
    )
    assert result.filtered_total == 1
    assert dict(result.severity_counts) == {
        "error": 2,
        "warning": 0,
        "info": 0,
        "review": 1,
    }
    assert dict(result.code_counts) == {
        CheckCode.PARENT_MISSING.value: 2,
        CheckCode.PAGE_CAPACITY.value: 1,
    }
    assert result.ok is False


@pytest.mark.parametrize("value", ["", "/abs", "../up", "a/../../b"])
def test_check_rejects_invalid_path_prefix_before_using_checker(
    value: str, mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    check = mocker.patch("draft.checker.check_draft", autospec=True)

    with pytest.raises(SystemExit) as caught:
        cli.main(["check", "--path-prefix", value], environ={}, get_cwd=lambda: Path("/"))

    assert caught.value.code == 2
    output = capsys.readouterr()
    assert output.out == ""
    assert "--path-prefix" in output.err
    check.assert_not_called()


# ---------------------------------------------------------------------------
# collection_payload：集合查询双分页信封
# ---------------------------------------------------------------------------


def test_partial_query_pages_items_and_blockers_with_same_window() -> None:
    from draft.cli_results import collection_payload

    items = [{"page": f"pages/p{i:02}.md"} for i in range(25)]
    items[20:25] = reversed(items[20:25])
    blockers = [Path(f"pages/broken{i:02}.md") for i in reversed(range(45))]
    blockers.insert(0, Path("pages/broken22.md"))
    payload = collection_payload(
        items,
        blocking_paths=blockers,
        complete=False,
        offset=20,
        limit=20,
        count_only=False,
    )
    assert payload["offset"] == 20
    assert payload["limit"] == 20
    assert payload["total"] == 25
    assert payload["has_more"] is False
    assert payload["next_offset"] is None
    assert payload["items"] == [{"page": f"pages/p{i:02}.md"} for i in (24, 23, 22, 21, 20)]
    assert payload["blocking_total"] == 45
    assert payload["blocking_paths"] == [f"pages/broken{i:02}.md" for i in range(20, 40)]
    assert payload["blocking_has_more"] is True
    assert payload["blocking_next_offset"] == 40
    assert payload["complete"] is False


def test_collection_payload_complete_shows_zero_blockers() -> None:
    from draft.cli_results import collection_payload

    payload = collection_payload(
        [{"page": "pages/a.md"}],
        blocking_paths=[Path("pages/ignored.md")],
        complete=True,
        offset=0,
        limit=20,
        count_only=False,
    )
    assert payload["complete"] is True
    assert payload["items"] == [{"page": "pages/a.md"}]
    assert payload["blocking_total"] == 0
    assert payload["blocking_has_more"] is False
    assert payload["blocking_next_offset"] is None
    assert payload["blocking_paths"] == []


def test_collection_payload_count_only_empties_both_collections() -> None:
    from draft.cli_results import collection_payload

    payload = collection_payload(
        [{"page": "pages/a.md"}],
        blocking_paths=[Path("pages/broken.md")],
        complete=False,
        offset=0,
        limit=20,
        count_only=True,
    )
    assert payload["items"] == []
    assert payload["blocking_paths"] == []
    assert payload["total"] == 1
    assert payload["blocking_total"] == 1


# ---------------------------------------------------------------------------
# _operation_payload / _trash_payload
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("expires_at", [None, datetime(2026, 8, 13, 12, tzinfo=UTC)])
def test_trash_json_reports_public_expiration_without_package_location(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str], expires_at: datetime | None
) -> None:
    stub_managed_command(mocker, Path("/draft"))
    mocker.patch(
        "draft.paths.resolve_page_operand", autospec=True, return_value=_resolved("pages/a.md")
    )
    mocker.patch(
        "draft.trash.trash_page",
        autospec=True,
        return_value=_trash_result(restore_expires_at=expires_at),
    )

    code, payload = _run_json(["trash", "--root", "/draft", "pages/a.md"], capsys)

    assert code == 0
    assert payload == {
        "result_type": "trash",
        "operation_id": "b" * 32,
        "restore_expires_at": "2026-08-13T12:00:00Z" if expires_at is not None else None,
        "changed_paths": [],
    }


# ---------------------------------------------------------------------------
# main: check / version / error handling
# ---------------------------------------------------------------------------


def test_main_version_returns_zero(capsys: pytest.CaptureFixture[str]) -> None:
    code = cli.main(["--version"])
    assert code == 0
    output = capsys.readouterr()
    assert output.out == f"{__version__}\n"
    assert output.err == ""


def test_main_check_clean_returns_zero(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    stub_managed_command(mocker, Path("/draft"))
    check_draft = mocker.patch("draft.checker.check_draft", autospec=True)
    check_draft.return_value = CheckReport(issues=())
    code = cli.main(["check", "--root", "/draft", "--json"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["result_type"] == "check"


def test_main_check_with_errors_returns_one(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    report = CheckReport(
        issues=(
            CheckIssue(
                CheckCode.PARENT_MISSING.value, IssueSeverity.ERROR, Path("pages/a.md"), None
            ),
        )
    )
    stub_managed_command(mocker, Path("/draft"))
    check_draft = mocker.patch("draft.checker.check_draft", autospec=True)
    check_draft.return_value = report
    code = cli.main(["check", "--root", "/draft", "--json"])
    assert code == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is False


def test_main_check_draft_error_returns_domain_exit_code(
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    stub_managed_command(mocker, Path("/draft"))
    check_draft = mocker.patch("draft.checker.check_draft", autospec=True)
    check_draft.side_effect = DraftError("root.missing", Path("/draft"))
    code, payload = _run_json(["check", "--root", "/draft"], capsys)
    assert code == 2
    assert payload["ok"] is False
    error = cast("dict[str, object]", payload["error"])
    assert error["code"] == "root.missing"


def test_main_dispatch_draft_error_returns_domain_exit_code(
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    initialize = mocker.patch("draft.lifecycle.initialize", autospec=True)
    initialize.side_effect = DraftError("init.not_empty", Path("/draft"))
    code, payload = _run_json(["init", "/draft"], capsys)
    assert code == 2
    assert payload["ok"] is False
    error = cast("dict[str, object]", payload["error"])
    assert error["code"] == "init.not_empty"


def test_main_dispatch_os_error_returns_runtime_exit_code(
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    initialize = mocker.patch("draft.lifecycle.initialize", autospec=True)
    initialize.side_effect = OSError("disk full")
    code, payload = _run_json(["init", "/draft"], capsys)
    assert code == 4
    assert payload["ok"] is False
    error = cast("dict[str, object]", payload["error"])
    assert error["code"] == "runtime.os_error"


# ---------------------------------------------------------------------------
# notify files-changed：parser / dispatch / 吸收集合（spec §13）
# ---------------------------------------------------------------------------


def test_notify_files_changed_parser_has_no_path_operands() -> None:
    args = cli.build_parser().parse_args(["notify", "files-changed", "--root", "/draft", "--json"])
    assert args.command == "notify"
    assert args.notify_command == "files-changed"
    assert not hasattr(args, "paths")


def test_notify_parser_rejects_path_operands() -> None:
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args(["notify", "files-changed", "--root", "/draft", "pages/a.md"])


def test_notify_parser_requires_subcommand() -> None:
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args(["notify", "--root", "/draft"])


def test_main_notify_does_not_advance_lifecycle(
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    advance = stub_managed_command(mocker, Path("/draft"))
    notify = mocker.patch("draft.cli.notify_files_changed", autospec=True)
    code = cli.main(["notify", "files-changed", "--root", "/draft", "--json"])
    assert code == 0
    advance.assert_not_called()
    notify.assert_called_once_with(Path("/draft"))
    payload = json.loads(capsys.readouterr().out)
    assert payload == {"result_type": "files_changed_notification"}


def test_main_recover_does_not_advance_lifecycle(
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    advance = stub_managed_command(mocker, Path("/draft"))
    recover = mocker.patch(
        "draft.trash_lifecycle.recover_interrupted_operations",
        autospec=True,
        return_value=(),
    )

    code = cli.main(["recover", "--root", "/draft", "--json"])

    assert code == 0
    advance.assert_not_called()
    recover.assert_called_once_with(Path("/draft"))
    payload = json.loads(capsys.readouterr().out)
    assert payload == {"result_type": "recover", "fixed_count": 0, "paths": []}


def test_is_expected_link_index_maintenance_error_absorbs_classified_codes() -> None:
    codes = (
        CheckCode.OPERATION_RECOVERY_REQUIRED.value,
        CheckCode.OPERATION_JOURNAL_CORRUPT.value,
        CheckCode.OPERATION_INCONSISTENT_STATE.value,
        CheckCode.OPERATION_DURABILITY_FAILED.value,
        CheckCode.PATH_SYMLINK_ESCAPE.value,
        CheckCode.OPERATION_JOURNAL_VERSION_UNSUPPORTED.value,
        OPERATION_EXTERNAL_CHANGE,
        OPERATION_INDEX_UPDATE_FAILED,
    )
    for code in codes:
        assert cli.is_expected_link_index_maintenance_error(DraftError(code))


def test_is_expected_link_index_maintenance_error_rejects_program_contract_errors() -> None:
    assert not cli.is_expected_link_index_maintenance_error(DraftError(OPERATION_PLAN_INVALID))
    assert not cli.is_expected_link_index_maintenance_error(DraftError("cli.unknown_command"))
    assert not cli.is_expected_link_index_maintenance_error(DraftError(RootCode.NOT_FOUND.value))
