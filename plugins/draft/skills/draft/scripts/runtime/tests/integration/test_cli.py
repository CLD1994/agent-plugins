import errno
import hashlib
import json
import os
import shutil
import stat
import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast

import pytest

from draft import __version__
from draft.cli import main
from draft.diagnostic_codes import (
    LINK_INDEX_REBUILD_FLAG_UPDATE_FAILED,
    LINK_INDEX_REBUILD_REQUIRED,
    OPERATION_PLAN_INVALID,
    CheckCode,
)
from draft.errors import DraftError
from draft.models import ResultWarning, RootState
from draft.operations import DurabilityStep, durability_observer_scope, read_lock
from draft.vocabulary import ConclusionsState
from tests.integration.support import (
    DraftFactory,
    FailingDurability,
    build_valid_candidate,
    managed_marker_text,
    snapshot_tree,
)

PAGE_INDEX = """# 根

> 状态：`已确认：根索引`

正文。
"""


def test_version_prints_package_version(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--version"]) == 0
    assert capsys.readouterr().out.strip() == __version__


def run_json(args: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, dict[str, object]]:
    code = main(args)
    output = capsys.readouterr().out
    return code, cast("dict[str, object]", json.loads(output))


def as_dicts(value: object) -> list[dict[str, object]]:
    assert isinstance(value, list)
    return [cast("dict[str, object]", item) for item in cast("list[object]", value)]


def assert_human_output_facts(
    output: str,
    facts_by_line: tuple[tuple[object, ...], ...],
) -> list[str]:
    lines = output.splitlines()
    assert len(lines) == len(facts_by_line)
    for line, facts in zip(lines, facts_by_line, strict=True):
        assert line
        for fact in facts:
            assert str(fact) in line
    return lines


def test_init_success_and_not_empty_failure(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "topic"
    code, payload = run_json(["init", str(root), "--json"], capsys)
    assert code == 0
    assert "ok" not in payload
    assert payload["result_type"] == "init"

    code, payload = run_json(["init", str(root), "--json"], capsys)
    assert code == 2
    assert payload["ok"] is False
    assert payload["result_type"] == "error"
    error = payload["error"]
    assert isinstance(error, dict)
    assert error["code"] == "init.not_empty"


def test_init_candidate_writes_exact_marker(tmp_path: Path) -> None:
    root = tmp_path / "candidate"
    assert main(["init", "--candidate", str(root), "--json"]) == 0
    assert json.loads((root / ".draft/draft.json").read_text()) == {
        "format_version": 1,
        "root_state": "candidate",
        "conclusions_state": "not_generated",
    }


def test_init_registered_writes_exact_marker(tmp_path: Path) -> None:
    root = tmp_path / "registered"
    assert main(["init", str(root), "--json"]) == 0
    assert json.loads((root / ".draft/draft.json").read_text()) == {
        "format_version": 1,
        "root_state": "registered",
        "conclusions_state": "not_generated",
    }


def test_adopt_success_and_invalid_candidate(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "candidate"
    build_valid_candidate(root)
    code, payload = run_json(["adopt", "--root", str(root), "--json"], capsys)
    assert code == 0
    assert "ok" not in payload

    # 未受管目录（无 marker）在根定位阶段就以 format.missing 拒绝。
    broken = tmp_path / "broken"
    broken.mkdir()
    code, payload = run_json(["adopt", "--root", str(broken), "--json"], capsys)
    assert code == 2
    error = payload["error"]
    assert isinstance(error, dict)
    assert error["code"] == CheckCode.FORMAT_MISSING.value


def test_migrate_subcommand_is_removed(tmp_path: Path) -> None:
    with pytest.raises(SystemExit):
        main(["migrate", str(tmp_path), "--from", "legacy-v0", "--to", str(tmp_path)])


def test_check_candidate_root_scans_unified_protocol(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "candidate"
    build_valid_candidate(root)

    code, payload = run_json(["check", "--root", str(root), "--json"], capsys)

    assert code == 0
    assert payload["ok"] is True


# ---------------------------------------------------------------------------
# round-16 M1：CLI 真实入口（main/check）对表一逐行成立，失败路径树不变。
# 每个非 init 命令的第一个 marker 读取器 select_managed_root 与 snapshot 读取器
# 对同一 .draft 事实给出同一 code/path。
# ---------------------------------------------------------------------------


def _tree_state(root: Path) -> dict[str, object]:
    """递归捕获根树文件 bytes 与符号链接目标，用于失败路径的树不变断言。"""
    state: dict[str, object] = {}
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root).as_posix()
        if path.is_symlink():
            state[relative] = ("symlink", os.readlink(path))
        elif path.is_file():
            state[relative] = ("file", path.read_bytes().hex())
    return state


def _assert_check_error(
    payload: dict[str, object],
    code: str,
    paths: list[str],
) -> None:
    assert payload["ok"] is False
    assert payload["result_type"] == "error"
    error = payload["error"]
    assert isinstance(error, dict)
    assert error["code"] == code
    assert error["paths"] == paths


def test_check_draft_symlink_fails_without_mutation(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """.draft 是 symlink：main 经 select_managed_root 报 path.symlink_escape @ .draft，树不变。

    基线旧分类器报 format.invalid @ marker（红）；修复后与 snapshot 读取器一致。
    """
    root = tmp_path / "candidate"
    build_valid_candidate(root)
    outside = tmp_path / "outside"
    outside.mkdir()
    shutil.rmtree(root / ".draft")
    (root / ".draft").symlink_to(outside, target_is_directory=True)

    before = _tree_state(root)
    code, payload = run_json(["check", "--root", str(root), "--json"], capsys)
    after = _tree_state(root)

    assert code != 0
    _assert_check_error(
        payload,
        CheckCode.PATH_SYMLINK_ESCAPE.value,
        [
            (root.resolve() / ".draft").as_posix(),
        ],
    )
    assert before == after


def test_check_draft_lstat_eio_fails_without_mutation(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """.draft 无法 stat（EIO）：main 报 format.invalid @ marker 而非泄漏 OSError，树不变。

    注入同时命中 os.lstat 与 os.stat（真实 .draft stat 失败同时影响两个 syscall）。
    基线 managed_at 的 Path.is_symlink 泄漏原始 OSError，main 未捕获（红）。
    """
    root = tmp_path / "candidate"
    build_valid_candidate(root)
    marker = root.resolve() / ".draft/draft.json"
    real_lstat = os.lstat
    real_stat = os.stat

    def fail_draft_lstat(
        path: str | bytes | os.PathLike[str], *args: object, **kwargs: object
    ) -> os.stat_result:
        if os.fsdecode(path).endswith("/.draft"):
            raise OSError(errno.EIO, "Input/output error")
        return real_lstat(path, *args, **kwargs)  # type: ignore[return-value]

    def fail_draft_stat(
        path: str | bytes | os.PathLike[str], *args: object, **kwargs: object
    ) -> os.stat_result:
        if os.fsdecode(path).endswith("/.draft"):
            raise OSError(errno.EIO, "Input/output error")
        return real_stat(path, *args, **kwargs)  # type: ignore[return-value]

    before = _tree_state(root)
    with monkeypatch.context() as patched:
        patched.setattr(os, "lstat", fail_draft_lstat)
        patched.setattr(os, "stat", fail_draft_stat)
        code, payload = run_json(["check", "--root", str(root), "--json"], capsys)
    after = _tree_state(root)

    assert code != 0
    _assert_check_error(payload, CheckCode.FORMAT_INVALID.value, [marker.as_posix()])
    assert before == after


def test_check_draft_regular_file_fails_without_mutation(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """.draft 是普通文件（非目录）：format.invalid @ marker（保持用例，防回归）。"""
    root = tmp_path / "candidate"
    build_valid_candidate(root)
    shutil.rmtree(root / ".draft")
    (root / ".draft").write_text("not a directory\n", encoding="utf-8")

    before = _tree_state(root)
    code, payload = run_json(["check", "--root", str(root), "--json"], capsys)
    after = _tree_state(root)

    assert code != 0
    _assert_check_error(
        payload,
        CheckCode.FORMAT_INVALID.value,
        [
            (root.resolve() / ".draft/draft.json").as_posix(),
        ],
    )
    assert before == after


def test_check_without_draft_fails_without_mutation(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """无 `.draft`：format.missing @ marker（保持用例，防回归）。"""
    root = tmp_path / "candidate"
    build_valid_candidate(root)
    shutil.rmtree(root / ".draft")

    before = _tree_state(root)
    code, payload = run_json(["check", "--root", str(root), "--json"], capsys)
    after = _tree_state(root)

    assert code != 0
    _assert_check_error(
        payload,
        CheckCode.FORMAT_MISSING.value,
        [
            (root.resolve() / ".draft/draft.json").as_posix(),
        ],
    )
    assert before == after


@pytest.mark.parametrize("precreate_internal", [False, True])
def test_candidate_check_and_adopt_accept_both_internal_layouts(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    precreate_internal: bool,
) -> None:
    """候选根按需目录缺失与已存在两类布局，check 与 adopt 都必须正常工作。

    check 检查内部命名空间、adopt 按需创建 operations/trash；目录存在性不得
    改变任一入口的控制流结果（规格 §12.2 与按需内部目录协议）。
    """
    root = tmp_path / "candidate"
    build_valid_candidate(root, precreate_internal=precreate_internal)

    code, payload = run_json(["check", "--root", str(root), "--json"], capsys)
    assert code == 0
    assert payload["ok"] is True

    code, payload = run_json(["adopt", "--root", str(root), "--json"], capsys)
    assert code == 0
    assert "ok" not in payload
    # adopt 按需创建操作目录（最小布局下由 adopt 补建，预建布局下沿用）。
    assert (root / ".draft/operations").is_dir()


def test_check_maintains_index_on_candidate_root(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """check 对 candidate 根机会式维护：完整检查并发布索引（spec §14 不是只读命令）。"""
    root = tmp_path / "candidate"
    build_valid_candidate(root)

    code, payload = run_json(["check", "--root", str(root), "--json"], capsys)

    assert code == 0
    assert payload["ok"] is True
    journal = _journal_payload(root)
    assert journal["link_index_result"] == "published"
    assert journal["root_state"] == "candidate"


def test_check_journal_durability_failure_uses_error_envelope(
    registered_draft: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = registered_draft

    with durability_observer_scope(FailingDurability({DurabilityStep.JOURNAL_WRITE: 1})):
        code, payload = run_json(["check", "--root", str(root), "--json"], capsys)

    assert code == 1
    assert payload["result_type"] == "check"
    assert CheckCode.OPERATION_DURABILITY_FAILED.value in {
        str(issue["code"]) for issue in as_dicts(payload["errors"])
    }


def test_query_journal_durability_failure_returns_exit_three(
    registered_draft: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with durability_observer_scope(FailingDurability({DurabilityStep.JOURNAL_WRITE: 1})):
        code, payload = run_json(
            ["query", "backlinks", "--root", str(registered_draft), "index.md", "--json"],
            capsys,
        )

    assert code == 3
    assert payload["result_type"] == "error"
    error = payload["error"]
    assert isinstance(error, dict)
    assert error["code"] == CheckCode.OPERATION_DURABILITY_FAILED.value


def test_query_backlinks_rejects_old_sha_when_probe_metadata_is_unchanged(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], draft_factory: DraftFactory
) -> None:
    root = draft_factory(
        {
            "index.md": "# Index\n\n[A](pages/a.md)\n",
            "pages/a.md": "# A\n",
        },
        root_state=RootState.CANDIDATE,
    )
    code, before_payload = run_json(
        ["query", "backlinks", "--root", str(root), "pages/a.md", "--json"], capsys
    )
    assert code == 0
    assert [item["page"] for item in as_dicts(before_payload["items"])] == ["index.md"]

    source = root / "index.md"
    previous = source.stat()
    # 两个正文保持相同长度；只切换链接目标，预期事实直接由测试常量给出。
    new_body = b"# Index\n\n[A](pages/b.md)\n"
    assert len(new_body) == previous.st_size
    with source.open("r+b") as handle:
        handle.write(new_body)
        handle.flush()
    os.utime(source, ns=(previous.st_atime_ns, previous.st_mtime_ns))
    current = source.stat()
    assert (current.st_dev, current.st_ino, current.st_size, current.st_mtime_ns) == (
        previous.st_dev,
        previous.st_ino,
        previous.st_size,
        previous.st_mtime_ns,
    )

    code, old_target_payload = run_json(
        ["query", "backlinks", "--root", str(root), "pages/a.md", "--json"], capsys
    )
    assert code == 0
    assert old_target_payload["items"] == []
    assert _journal_payload(root)["link_index_revision"] == "2"

    code, new_target_payload = run_json(
        ["query", "backlinks", "--root", str(root), "pages/b.md", "--json"], capsys
    )
    assert code == 0
    assert [item["page"] for item in as_dicts(new_target_payload["items"])] == ["index.md"]


def test_check_reports_retired_provisional_entry_as_unexpected(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """provisional 协议已退役：残留 draft.provisional.json 是未登记内部条目。"""
    root = tmp_path / "candidate"
    build_valid_candidate(root)
    (root / ".draft" / "draft.provisional.json").write_text("{}", encoding="utf-8")

    code, payload = run_json(["check", "--root", str(root), "--json"], capsys)

    assert code == 1
    assert payload["ok"] is False
    assert [issue["code"] for issue in as_dicts(payload["errors"])] == [
        CheckCode.INTERNAL_UNEXPECTED_ENTRY.value
    ]


def test_check_reports_unexpected_internal_entry(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "candidate"
    build_valid_candidate(root)
    (root / ".draft" / "junk.json").write_text("x", encoding="utf-8")

    code, payload = run_json(["check", "--root", str(root), "--json"], capsys)

    assert code == 1
    assert payload["ok"] is False
    assert [issue["code"] for issue in as_dicts(payload["errors"])] == [
        CheckCode.INTERNAL_UNEXPECTED_ENTRY.value
    ]


def test_check_clean_and_errors(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = tmp_path / "topic"
    assert main(["init", str(root)]) == 0
    capsys.readouterr()

    code, payload = run_json(["check", "--root", str(root), "--json"], capsys)
    assert code == 0
    assert payload["ok"] is True
    assert payload["errors"] == []

    question = root / "pages/question.md"
    question.write_text(
        "# 问题\n\n> 状态：`已确认`\n\n无父主题声明。\n",
        encoding="utf-8",
    )
    code, payload = run_json(["check", "--root", str(root), "--json"], capsys)
    assert code == 1
    assert payload["ok"] is False
    error_dicts = as_dicts(payload["errors"])
    codes = {str(issue["code"]) for issue in error_dicts}
    assert CheckCode.PARENT_MISSING.value in codes
    first = error_dicts[0]
    assert "path" in first
    assert "line" in first
    assert "details" in first
    for issue in error_dicts:
        assert issue["severity"] == "error"
        assert set(issue) == {"code", "severity", "path", "line", "details"}


def test_check_human_clean_prints_one_nonempty_line(
    registered_draft: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["check", "--root", str(registered_draft)]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 1
    assert lines[0]


def test_check_human_maintains_index(
    registered_draft: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """check 人类输出入口也机会式维护索引（spec §14/§16）。"""
    assert main(["check", "--root", str(registered_draft)]) == 0
    assert (registered_draft / ".draft" / "link-index.json").is_file()


def test_check_human_reports_actionable_multiple_locations(
    registered_draft: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    missing_a = "pages/missing-a.md"
    missing_b = "pages/missing-b.md"
    (registered_draft / "pages/breaks.md").write_text(
        "# 断裂\n\n> 状态：`待讨论`\n>\n> 父主题：[根索引](../index.md)\n\n"
        f"[甲]({missing_a})\n[乙]({missing_b})\n",
        encoding="utf-8",
    )
    index = registered_draft / "index.md"
    index.write_text(
        index.read_text(encoding="utf-8") + "- [断裂](pages/breaks.md)\n",
        encoding="utf-8",
    )

    assert main(["check", "--root", str(registered_draft)]) == 1
    assert_human_output_facts(
        capsys.readouterr().out,
        (
            ("pages/breaks.md", 7, missing_a),
            ("pages/breaks.md", 8, missing_b),
            (2, 0),
        ),
    )


def test_check_plain_and_json_agree_on_exit_code_and_raw_details(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "topic"
    assert main(["init", str(root)]) == 0
    literal_target = "missing.md"
    normalized_target = "pages/missing.md"
    (root / "pages/question.md").write_text(
        "# 问题\n\n> 状态：`待讨论`\n>\n> 父主题：[根索引](../index.md)\n\n"
        f"见 [不存在]({literal_target})。\n",
        encoding="utf-8",
    )
    index = root / "index.md"
    index.write_text(
        index.read_text(encoding="utf-8") + "- [问题](pages/question.md)\n", encoding="utf-8"
    )
    capsys.readouterr()

    assert main(["check", "--root", str(root)]) == 1
    assert_human_output_facts(
        capsys.readouterr().out,
        (
            (literal_target, normalized_target),
            (),
        ),
    )

    code, payload = run_json(["check", "--root", str(root), "--json"], capsys)
    assert code == 1
    link_issues = [
        issue
        for issue in as_dicts(payload["errors"])
        if issue["code"] == CheckCode.LINK_MISSING.value
    ]
    assert link_issues
    assert link_issues[0]["details"] == [literal_target, normalized_target]
    assert link_issues[0]["severity"] == "error"


def test_json_flag_both_positions_identical(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "topic"
    assert main(["init", str(root)]) == 0
    capsys.readouterr()

    code_a, payload_a = run_json(["--json", "check", "--root", str(root)], capsys)
    code_b, payload_b = run_json(["check", "--root", str(root), "--json"], capsys)
    assert code_a == code_b == 0
    assert payload_a == payload_b


def test_check_rejects_unknown_code_before_scanning(tmp_path: Path) -> None:
    """未知检查码由生产 CheckCode choices 在扫描前以退出码 2 拒绝。"""
    root = tmp_path / "topic"
    assert main(["init", str(root)]) == 0

    with pytest.raises(SystemExit) as caught:
        main(["check", "--root", str(root), "--code", "no.such.code", "--json"])
    assert caught.value.code == 2


def test_check_code_filter_and_count_only(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "topic"
    assert main(["init", str(root)]) == 0
    (root / "pages/a.md").write_text("# A\n\n> 状态：`已确认`\n\nA。\n", encoding="utf-8")
    capsys.readouterr()

    code, payload = run_json(
        ["check", "--root", str(root), "--code", CheckCode.PARENT_MISSING.value, "--json"],
        capsys,
    )
    assert code == 1
    assert payload["ok"] is False
    assert payload["filtered_total"] == 1
    assert payload["returned_count"] == 1
    assert [issue["code"] for issue in as_dicts(payload["errors"])] == [
        CheckCode.PARENT_MISSING.value
    ]

    code, payload = run_json(["check", "--root", str(root), "--count-only", "--json"], capsys)
    assert code == 1
    assert payload["errors"] == []
    # count-only 保留全部计数与分页事实：未过滤完整扫描共 2 个错误。
    assert payload["filtered_total"] == 2
    assert payload["severity_counts"] == {"error": 2, "warning": 0, "info": 0, "review": 0}


def build_draft(root: Path) -> None:
    assert main(["init", str(root)]) == 0
    (root / "pages/a.md").write_text(
        "# A\n\n> 状态：`待讨论`\n>\n> 父主题：[根索引](../index.md)\n\nA。\n",
        encoding="utf-8",
    )
    index = root / "index.md"
    index.write_text(
        index.read_text(encoding="utf-8") + "- [A](pages/a.md)\n",
        encoding="utf-8",
    )


def test_move_success_and_escape_failure(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "topic"
    build_draft(root)
    capsys.readouterr()

    code, payload = run_json(
        ["move", "--root", str(root), "pages/a.md", "pages/renamed.md", "--json"], capsys
    )
    assert code == 0
    assert "ok" not in payload
    assert (root / "pages/renamed.md").is_file()

    code, payload = run_json(
        ["move", "--root", str(root), "pages/renamed.md", "../outside.md", "--json"], capsys
    )
    assert code == 2
    error = payload["error"]
    assert isinstance(error, dict)
    assert error["code"] == "path.escape"


def test_promote_success_and_missing_child(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "topic"
    build_draft(root)
    capsys.readouterr()

    code, payload = run_json(["promote", "--root", str(root), "pages/a.md", "--json"], capsys)
    assert code == 2
    error = payload["error"]
    assert isinstance(error, dict)
    assert error["code"] == "structure.missing_child"

    (root / "pages/child.md").write_text(
        "# 子\n\n> 状态：`待讨论`\n>\n> 父主题：[根索引](../index.md)\n\n子。\n",
        encoding="utf-8",
    )
    index = root / "index.md"
    index.write_text(
        index.read_text(encoding="utf-8") + "- [子](pages/child.md)\n",
        encoding="utf-8",
    )
    code, payload = run_json(
        ["promote", "--root", str(root), "pages/a.md", "pages/child.md", "--json"], capsys
    )
    assert code == 0
    assert (root / "pages/a/index.md").is_file()
    assert (root / "pages/a/child.md").is_file()


def test_collapse_success_and_not_hub(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = tmp_path / "topic"
    build_draft(root)
    (root / "pages/empty").mkdir()
    (root / "pages/empty/index.md").write_text(
        "# 空枢纽\n\n> 状态：`已关闭：纯导航页`\n>\n> 父主题：[根索引](../../index.md)\n",
        encoding="utf-8",
    )
    index = root / "index.md"
    index.write_text(
        index.read_text(encoding="utf-8") + "- [空枢纽](pages/empty/index.md)\n",
        encoding="utf-8",
    )
    capsys.readouterr()

    code, payload = run_json(
        ["collapse", "--root", str(root), "pages/empty/index.md", "--json"], capsys
    )
    assert code == 0
    assert (root / "pages/empty.md").is_file()

    code, payload = run_json(["collapse", "--root", str(root), "pages/a.md", "--json"], capsys)
    assert code == 2
    error = payload["error"]
    assert isinstance(error, dict)
    assert error["code"] == "structure.not_hub"


def test_trash_protected_failure_and_retained_success(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = tmp_path / "topic"
    build_draft(root)
    capsys.readouterr()

    code, payload = run_json(["trash", "--root", str(root), "index.md", "--json"], capsys)
    assert code == 2
    error = payload["error"]
    assert isinstance(error, dict)
    assert error["code"] == "trash.protected"

    code, payload = run_json(["trash", "--root", str(root), "pages/a.md", "--json"], capsys)
    assert code == 0
    assert "ok" not in payload
    assert payload["operation_id"]
    # 公开 JSON 只携带 operation_id、期限与公开变化路径，不暴露内部包。
    assert payload["restore_expires_at"] is not None
    assert "phase" not in payload
    assert "package" not in payload
    assert "pages/a.md" in cast("list[str]", payload["changed_paths"])
    outgoing = root / ".draft/trash/outgoing"
    assert len(list(outgoing.iterdir())) == 1
    assert not (root / ".draft/operation.lock").exists()


def _trash_journal_path(root: Path, operation_id: str) -> Path:
    return root / ".draft/operations" / operation_id / "journal.json"


def test_restore_cli_completed(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = tmp_path / "topic"
    build_draft(root)
    capsys.readouterr()
    _, trash_payload = run_json(["trash", "--root", str(root), "pages/a.md", "--json"], capsys)
    operation_id = trash_payload["operation_id"]
    assert isinstance(operation_id, str)

    code, payload = run_json(["restore", "--root", str(root), operation_id, "--json"], capsys)

    assert code == 0
    assert "ok" not in payload
    assert payload["result_type"] == "restore"
    # 恢复本身是一次新操作，携带自己的 operation_id，而非原 trash 的 id。
    assert isinstance(payload["operation_id"], str) and payload["operation_id"]
    assert "phase" not in payload
    assert (root / "pages/a.md").is_file()


def test_restore_cli_rolled_back_is_exit_three(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "topic"
    build_draft(root)
    capsys.readouterr()
    _, trash_payload = run_json(["trash", "--root", str(root), "pages/a.md", "--json"], capsys)
    operation_id = trash_payload["operation_id"]
    assert isinstance(operation_id, str)

    import draft.operations as operations_module
    from draft.models import OperationPhase

    original_write = operations_module.write_journal

    def inject_concurrent_page(journal: object) -> None:
        original_write(journal)  # type: ignore[arg-type]
        if getattr(journal, "phase", None) is OperationPhase.PREPARED:
            (root / "pages/a.md").write_text(
                "# A\n\n> 状态：`待讨论`\n>\n> 父主题：[根索引](../index.md)\n\nA。\n",
                encoding="utf-8",
            )

    monkeypatch.setattr("draft.operations.write_journal", inject_concurrent_page)
    code, payload = run_json(["restore", "--root", str(root), operation_id, "--json"], capsys)
    monkeypatch.undo()

    assert code == 3
    assert payload["ok"] is False
    assert payload["result_type"] == "restore"
    # 回滚路径同样携带本次恢复操作的 operation_id，不暴露内部 phase。
    assert isinstance(payload["operation_id"], str) and payload["operation_id"]
    assert "phase" not in payload
    assert (root / ".draft/trash/outgoing" / operation_id).is_dir()


def test_restore_cli_expired_is_exit_two(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "topic"
    build_draft(root)
    capsys.readouterr()
    _, trash_payload = run_json(["trash", "--root", str(root), "pages/a.md", "--json"], capsys)
    operation_id = trash_payload["operation_id"]
    assert isinstance(operation_id, str)
    # 模拟到期推进已把 T 转为 trash_handoff_pending，并保留完整失败记录。
    path = _trash_journal_path(root, operation_id)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["phase"] = "trash_handoff_pending"
    data["metadata"].update(
        {
            "handoff_error_type": "OSError",
            "handoff_error_message": "injected failure",
            "handoff_attempted_at": "2026-07-21T00:00:00Z",
        }
    )
    path.write_text(json.dumps(data), encoding="utf-8")

    code, payload = run_json(["restore", "--root", str(root), operation_id, "--json"], capsys)

    assert code == 2
    assert payload["ok"] is False
    assert payload["result_type"] == "error"
    error = payload["error"]
    assert isinstance(error, dict)
    assert error["code"] == "trash.restore_expired"
    assert (root / ".draft/trash/outgoing" / operation_id).is_dir()


def test_restore_cli_conflict_is_exit_two(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "topic"
    build_draft(root)
    capsys.readouterr()
    _, trash_payload = run_json(["trash", "--root", str(root), "pages/a.md", "--json"], capsys)
    operation_id = trash_payload["operation_id"]
    assert isinstance(operation_id, str)
    # 原路径已被外部重建：恢复在认领后发现冲突。
    (root / "pages/a.md").write_text("# 重建\n", encoding="utf-8")

    code, payload = run_json(["restore", "--root", str(root), operation_id, "--json"], capsys)

    assert code == 2
    assert payload["ok"] is False
    assert payload["result_type"] == "error"
    error = payload["error"]
    assert isinstance(error, dict)
    assert error["code"] == "trash.restore_conflict"
    assert (root / ".draft/trash/outgoing" / operation_id).is_dir()


def test_restore_cli_unknown_operation_is_exit_three(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "topic"
    build_draft(root)
    capsys.readouterr()

    code, payload = run_json(["restore", "--root", str(root), "f" * 32, "--json"], capsys)

    assert code == 3
    assert payload["ok"] is False
    assert payload["result_type"] == "error"
    error = payload["error"]
    assert isinstance(error, dict)
    assert error["code"] == CheckCode.OPERATION_JOURNAL_CORRUPT.value


def test_recover_nothing_to_do(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = tmp_path / "topic"
    assert main(["init", str(root)]) == 0
    capsys.readouterr()

    code, payload = run_json(["recover", "--root", str(root), "--json"], capsys)
    assert code == 0
    assert "ok" not in payload


def test_missing_root_is_exit_two(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from draft.diagnostic_codes import RootCode

    code, payload = run_json(["check", "--root", str(tmp_path / "nope"), "--json"], capsys)
    assert code == 2
    error = payload["error"]
    assert isinstance(error, dict)
    assert error["code"] == RootCode.NOT_FOUND.value
    assert error["details"] == ["cli"]


_UNRESOLVABLE_HOME_CODE = "root.missing"


def test_unresolvable_home_maps_to_root_missing_json(
    unresolvable_home: None, capsys: pytest.CaptureFixture[str]
) -> None:
    for args in (["check", "--root", "~/topic", "--json"], ["init", "~/topic", "--json"]):
        code, payload = run_json(args, capsys)
        assert code == 2
        assert payload["ok"] is False
        assert payload["result_type"] == "error"
        error = payload["error"]
        assert isinstance(error, dict)
        assert error["code"] == _UNRESOLVABLE_HOME_CODE
        assert error["paths"] == ["~/topic"]


def test_unresolvable_home_maps_to_root_missing_text(
    unresolvable_home: None, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["check", "--root", "~/topic"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert _UNRESOLVABLE_HOME_CODE in captured.err


def test_unresolvable_home_page_operand_maps_to_root_missing(
    unresolvable_home: None, capsys: pytest.CaptureFixture[str]
) -> None:
    # move/promote/collapse/trash resolve page operands against the raw root
    # before resolve_draft_root runs, so the page-operand expansion must also
    # normalize the failure instead of leaking a RuntimeError traceback.
    code, payload = run_json(["move", "--root", "~/topic", "a.md", "b.md", "--json"], capsys)
    assert code == 2
    error = payload["error"]
    assert isinstance(error, dict)
    assert error["code"] == _UNRESOLVABLE_HOME_CODE


def test_help_matrix_exits_zero() -> None:
    for args in (
        ["--help"],
        ["init", "--help"],
        ["adopt", "--help"],
        ["check", "--help"],
        ["move", "--help"],
        ["promote", "--help"],
        ["collapse", "--help"],
        ["trash", "--help"],
        ["restore", "--help"],
        ["recover", "--help"],
    ):
        with pytest.raises(SystemExit) as captured:
            main(args)
        assert captured.value.code == 0


def test_core_help_excludes_plugin_commands(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as caught:
        main(["--help"])
    assert caught.value.code == 0
    help_text = capsys.readouterr().out
    for token in ("bind", "unbind", "hook", "session-start", "plugin-context"):
        assert token not in help_text


@pytest.mark.parametrize("command", ["bind", "unbind", "hook", "_session-start"])
def test_removed_plugin_commands_are_usage_errors(command: str) -> None:
    with pytest.raises(SystemExit) as caught:
        main([command])
    assert caught.value.code == 2


def test_move_with_relative_root_from_cwd(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "topic"
    build_draft(root)
    monkeypatch.chdir(tmp_path)
    capsys.readouterr()

    code, payload = run_json(
        ["move", "--root", "topic", "pages/a.md", "pages/renamed.md", "--json"], capsys
    )

    assert code == 0
    assert "ok" not in payload
    assert (root / "pages/renamed.md").is_file()


# ---------------------------------------------------------------------------
# Task 9：move 命令面 SOURCE... TARGET 双类型形态与分派。
# ---------------------------------------------------------------------------


def test_move_shape_requires_source_and_target(
    draft_factory: DraftFactory, capsys: pytest.CaptureFixture[str]
) -> None:
    root = draft_factory({"index.md": PAGE_INDEX}, root_state=RootState.CANDIDATE)

    code, payload = run_json(["move", "pages/a.md", "--root", str(root), "--json"], capsys)

    assert code == 2
    error = payload["error"]
    assert isinstance(error, dict)
    assert error["code"] == "cli.move_operands_invalid"


def test_move_file_target_rejects_multiple_sources(
    draft_factory: DraftFactory, capsys: pytest.CaptureFixture[str]
) -> None:
    root = draft_factory({"index.md": PAGE_INDEX}, root_state=RootState.CANDIDATE)
    (root / "a.md").write_text("甲。\n", encoding="utf-8")
    (root / "b.md").write_text("乙。\n", encoding="utf-8")

    code, payload = run_json(
        ["move", "a.md", "b.md", "pages/c.md", "--root", str(root), "--json"], capsys
    )

    assert code == 2
    error = payload["error"]
    assert isinstance(error, dict)
    assert error["code"] == "cli.move_operands_invalid"


def test_move_file_target_rejects_directory_source(
    draft_factory: DraftFactory, capsys: pytest.CaptureFixture[str]
) -> None:
    root = draft_factory({"index.md": PAGE_INDEX}, root_state=RootState.CANDIDATE)
    legacy = root / "legacy"
    legacy.mkdir()
    (legacy / "index.md").write_text("旧稿。\n", encoding="utf-8")

    code, payload = run_json(
        ["move", "legacy", "pages/x.md", "--root", str(root), "--json"], capsys
    )

    assert code == 2
    error = payload["error"]
    assert isinstance(error, dict)
    assert error["code"] == "cli.move_operands_invalid"
    assert (legacy / "index.md").exists()  # 拒绝零写入
    assert not (root / "pages/x.md").exists()


def test_move_prefix_target_promotes_unmanaged_file(
    draft_factory: DraftFactory, capsys: pytest.CaptureFixture[str]
) -> None:
    root = draft_factory({"index.md": PAGE_INDEX}, root_state=RootState.CANDIDATE)
    (root / "stray.md").write_text("正文。\n", encoding="utf-8")

    code, payload = run_json(["move", "stray.md", "pages", "--root", str(root), "--json"], capsys)

    assert code == 0
    assert payload["result_type"] == "move"
    assert (root / "pages/stray.md").is_file()
    assert not (root / "stray.md").exists()


def test_move_dry_run_reports_effects_without_writing(
    draft_factory: DraftFactory, capsys: pytest.CaptureFixture[str]
) -> None:
    root = draft_factory({"index.md": PAGE_INDEX}, root_state=RootState.CANDIDATE)
    source = root / "stray.md"
    source.write_text("正文。\n", encoding="utf-8")
    before = snapshot_tree(root)
    move = ["move", "stray.md", "pages", "--root", str(root), "--json"]

    code, preview = run_json([*move, "--dry-run"], capsys)

    assert code == 0
    assert preview["result_type"] == "plan"
    assert preview["operation"] == "move"
    assert preview["effects"] == [{"action": "move", "from": "stray.md", "to": "pages/stray.md"}]
    assert "changed_paths" not in preview
    assert snapshot_tree(root) == before

    code, applied = run_json(move, capsys)

    assert code == 0
    assert applied["result_type"] == "move"
    assert set(cast("list[str]", applied["changed_paths"])) == {"stray.md", "pages/stray.md"}
    assert not source.exists()
    assert "正文。" in (root / "pages/stray.md").read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# Task 8：检查器四档严重级别、recover 批量信封、结构写前置推进信封。
# ---------------------------------------------------------------------------


def _trashable_cli_root(tmp_path: Path, *, root_state: RootState = RootState.REGISTERED) -> Path:
    root = tmp_path / "topic"
    init_args = ["init", str(root)]
    if root_state is RootState.CANDIDATE:
        init_args.insert(1, "--candidate")
    assert main(init_args) == 0
    (root / "pages/a.md").write_text(
        "# A\n\n> 状态：`已确认`\n>\n> 父主题：[根索引](../index.md)\n\nA。\n",
        encoding="utf-8",
    )
    (root / "pages/b.md").write_text(
        "# B\n\n> 状态：`待讨论`\n>\n> 父主题：[根索引](../index.md)\n\nB。\n",
        encoding="utf-8",
    )
    index = root / "index.md"
    index.write_text(
        index.read_text(encoding="utf-8")
        + "- [A](pages/a.md)\n- [B](pages/b.md)\n- [结论汇总](conclusions.md)\n",
        encoding="utf-8",
    )
    conclusions = root / "conclusions.md"
    conclusions.write_text(
        "# 结论汇总\n\n> 状态：`已确认`\n>\n> 父主题：[根索引](index.md)\n\n"
        "## 已确认结论\n\n- [A](pages/a.md)\n",
        encoding="utf-8",
    )
    # conclusions.md 是机器所有权下的固定产物：所有权状态必须为 generated（规格 §12.1）。
    (root / ".draft/draft.json").write_text(
        managed_marker_text(
            root_state=root_state,
            conclusions_state=ConclusionsState.GENERATED,
        ),
        encoding="utf-8",
    )
    return root


def test_check_json_separates_errors_warnings_infos_and_reviews(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _trashable_cli_root(tmp_path)
    capsys.readouterr()
    # 制造一个 info（trash_retained）与一个 error（a.md 缺少父主题声明）。
    run_json(["trash", "--root", str(root), "pages/b.md", "--json"], capsys)
    (root / "pages/a.md").write_text(
        "# A\n\n> 状态：`已确认`\n\nA。\n",
        encoding="utf-8",
    )
    capsys.readouterr()

    code, payload = run_json(["check", "--root", str(root), "--json"], capsys)

    assert code == 1
    assert payload["ok"] is False
    errors = payload["errors"]
    assert isinstance(errors, list) and errors
    assert isinstance(payload["warnings"], list)
    infos = payload["infos"]
    assert isinstance(infos, list) and infos
    assert isinstance(payload["reviews"], list)
    for severity, key in (
        ("error", "errors"),
        ("warning", "warnings"),
        ("info", "infos"),
        ("review", "reviews"),
    ):
        for issue in as_dicts(payload[key]):
            assert issue["severity"] == severity
            assert set(issue) == {"code", "severity", "path", "line", "details"}


def test_recover_reports_due_retained_claim_corruption_without_side_effects(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _trashable_cli_root(tmp_path)
    capsys.readouterr()
    # 造两个到期 retained 包：第二个破坏恢复认领字段，recover 保留现场并报告损坏。
    import json as json_module

    from draft.operations import TrashDeadlines
    from draft.trash import trash_page

    first = trash_page(root, Path("pages/b.md"), now=datetime(2026, 7, 21, tzinfo=UTC))
    # 重建 B 以便第二次回收。
    (root / "pages/b.md").write_text(
        "# B\n\n> 状态：`待讨论`\n>\n> 父主题：[根索引](../index.md)\n\nB。\n",
        encoding="utf-8",
    )
    index = root / "index.md"
    index.write_text(
        index.read_text(encoding="utf-8").replace(
            "- [结论汇总](conclusions.md)\n", "- [B](pages/b.md)\n- [结论汇总](conclusions.md)\n"
        ),
        encoding="utf-8",
    )
    second = trash_page(root, Path("pages/b.md"), now=datetime(2026, 7, 21, tzinfo=UTC))
    # 把两个包都改到已过期、清理期限之前，并破坏排序在后者的恢复认领字段。
    for op_id in (first.operation_id, second.operation_id):
        path = root / ".draft/operations" / op_id / "journal.json"
        data = json_module.loads(path.read_text(encoding="utf-8"))
        data["metadata"].update(
            TrashDeadlines.from_created_at(datetime(2026, 7, 10, tzinfo=UTC)).to_metadata()
        )
        path.write_text(json_module.dumps(data), encoding="utf-8")
    ordered = sorted([first.operation_id, second.operation_id])
    # 给排序后者加一个指向不存在 R 的恢复认领：到期推进时 require_no_restore_claim_for_expiry 失败。
    broken_path = root / ".draft/operations" / ordered[1] / "journal.json"
    broken_data = json_module.loads(broken_path.read_text(encoding="utf-8"))
    broken_data["metadata"]["restore_operation_id"] = "0" * 32
    broken_path.write_text(json_module.dumps(broken_data), encoding="utf-8")
    before = snapshot_tree(root)
    capsys.readouterr()

    code, payload = run_json(["recover", "--root", str(root), "--json"], capsys)

    assert code == 3
    assert payload["ok"] is False
    assert payload["result_type"] == "error"
    error = payload["error"]
    assert isinstance(error, dict)
    assert error["code"] == CheckCode.OPERATION_INCONSISTENT_STATE.value
    assert snapshot_tree(root) == before
    broken_after = json_module.loads(broken_path.read_text(encoding="utf-8"))
    assert broken_after["metadata"]["restore_operation_id"] == "0" * 32


def test_structure_preflight_corruption_never_starts_write(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _trashable_cli_root(tmp_path)
    capsys.readouterr()
    from draft.operations import TrashDeadlines
    from draft.trash import trash_page

    first = trash_page(root, Path("pages/b.md"), now=datetime(2026, 7, 21, tzinfo=UTC))
    (root / "pages/b.md").write_text(
        "# B\n\n> 状态：`待讨论`\n>\n> 父主题：[根索引](../index.md)\n\nB。\n",
        encoding="utf-8",
    )
    index = root / "index.md"
    index.write_text(
        index.read_text(encoding="utf-8").replace(
            "- [结论汇总](conclusions.md)\n", "- [B](pages/b.md)\n- [结论汇总](conclusions.md)\n"
        ),
        encoding="utf-8",
    )
    second = trash_page(root, Path("pages/b.md"), now=datetime(2026, 7, 21, tzinfo=UTC))
    import json as json_module

    for op_id in (first.operation_id, second.operation_id):
        path = root / ".draft/operations" / op_id / "journal.json"
        data = json_module.loads(path.read_text(encoding="utf-8"))
        data["metadata"].update(
            TrashDeadlines.from_created_at(datetime(2026, 7, 10, tzinfo=UTC)).to_metadata()
        )
        path.write_text(json_module.dumps(data), encoding="utf-8")
    ordered = sorted([first.operation_id, second.operation_id])
    broken_path = root / ".draft/operations" / ordered[1] / "journal.json"
    broken_data = json_module.loads(broken_path.read_text(encoding="utf-8"))
    broken_data["metadata"]["restore_operation_id"] = "0" * 32
    broken_path.write_text(json_module.dumps(broken_data), encoding="utf-8")

    accepted: list[str] = []

    def accept(path: str) -> None:
        accepted.append(path)

    monkeypatch.setattr("draft.trash_lifecycle._default_handoff", accept)
    before_a = (root / "pages/a.md").read_bytes()
    capsys.readouterr()

    code, payload = run_json(
        ["move", "--root", str(root), "pages/a.md", "pages/a2.md", "--json"], capsys
    )

    # 前置推进损坏：只返回标准错误信封，不暴露推进明细，退出码 3。
    assert code == 3
    assert payload["result_type"] == "error"
    assert payload["ok"] is False
    error = payload["error"]
    assert isinstance(error, dict)
    assert error["code"] == CheckCode.OPERATION_INCONSISTENT_STATE.value
    assert "lifecycle_results" not in payload
    assert "stopped_at_operation_id" not in payload
    # 结构写未开始：源页字节不变，目标不存在。
    assert (root / "pages/a.md").read_bytes() == before_a
    assert not (root / "pages/a2.md").exists()


# ---------------------------------------------------------------------------
# Task 4：统一静默前置推进——每个已登记命令恰好推进一次
# ---------------------------------------------------------------------------


def _due_package_root(tmp_path: Path) -> Path:
    root = _trashable_cli_root(tmp_path)
    import json as json_module

    from draft.operations import TrashDeadlines
    from draft.trash import trash_page

    pending = trash_page(root, Path("pages/b.md"), now=datetime(2026, 7, 21, tzinfo=UTC))
    path = root / ".draft/operations" / pending.operation_id / "journal.json"
    data = json_module.loads(path.read_text(encoding="utf-8"))
    data["metadata"].update(
        TrashDeadlines.from_created_at(datetime(2026, 7, 10, tzinfo=UTC)).to_metadata()
    )
    path.write_text(json_module.dumps(data), encoding="utf-8")
    return root


@pytest.mark.parametrize(
    ("page", "exit_code"),
    [("pages/a.md", 0), ("pages/missing.md", 2)],
)
def test_status_preview_never_hands_off_due_package(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    page: str,
    exit_code: int,
) -> None:
    from draft.trash import trash_page

    root = _trashable_cli_root(tmp_path)
    trash_page(root, Path("pages/b.md"), now=datetime.now(UTC) - timedelta(days=8))
    before = snapshot_tree(root)
    calls: list[str] = []
    monkeypatch.setattr("draft.trash_lifecycle._default_handoff", calls.append)
    capsys.readouterr()

    code, payload = run_json(
        ["status", "set", "--root", str(root), page, "proposed", "--dry-run", "--json"],
        capsys,
    )

    assert code == exit_code
    assert payload["result_type"] == ("plan" if exit_code == 0 else "error")
    assert calls == []
    assert snapshot_tree(root) == before


def test_query_still_hands_off_due_package(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from draft.trash import trash_page

    root = _trashable_cli_root(tmp_path)
    pending = trash_page(root, Path("pages/b.md"), now=datetime.now(UTC) - timedelta(days=8))
    calls: list[str] = []
    monkeypatch.setattr("draft.trash_lifecycle._default_handoff", calls.append)
    capsys.readouterr()

    index = root / "index.md"
    cat = shutil.which("cat")
    if cat is not None:
        shell_read = subprocess.run([cat, str(index)], check=True, capture_output=True)
        assert shell_read.stdout == index.read_bytes()
    else:
        assert index.read_bytes()
    assert calls == []
    assert (root / ".draft/trash/outgoing" / pending.operation_id).is_dir()

    code, payload = run_json(
        ["query", "backlinks", "--root", str(root), "index.md", "--json"], capsys
    )

    assert code == 0
    assert payload["result_type"] == "query.backlinks"
    assert calls == [str(root / ".draft/operations" / pending.operation_id / "attempt")]
    assert not (root / ".draft/trash/outgoing" / pending.operation_id).exists()


def test_check_does_not_advance_due_package(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """check 不推进回收生命周期：已到期包只作为持久化事实报告。"""
    root = _due_package_root(tmp_path)
    calls: list[str] = []
    monkeypatch.setattr("draft.trash_lifecycle._default_handoff", calls.append)
    capsys.readouterr()

    code, payload = run_json(["check", "--root", str(root), "--json"], capsys)

    assert calls == []
    assert code == 0
    assert payload["ok"] is True
    assert "lifecycle_results" not in payload


def test_move_advances_due_package_once(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _due_package_root(tmp_path)
    capsys.readouterr()
    calls: list[str] = []
    monkeypatch.setattr("draft.trash_lifecycle._default_handoff", calls.append)

    code, _payload = run_json(
        ["move", "--root", str(root), "pages/a.md", "pages/a2.md", "--json"], capsys
    )

    assert len(calls) == 1
    assert code == 0


def test_restore_advances_due_package_once(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from draft.operations import RESTORE_WINDOW
    from draft.trash import trash_page

    root = _trashable_cli_root(tmp_path)
    now = datetime.now(UTC)
    # 两个独立包分别位于恢复窗口之外和之内，不依赖测试执行日期。
    due = trash_page(root, Path("pages/b.md"), now=now - RESTORE_WINDOW - timedelta(days=1))
    retained = trash_page(root, Path("pages/a.md"), now=now - timedelta(hours=1))
    capsys.readouterr()
    calls: list[str] = []
    monkeypatch.setattr("draft.trash_lifecycle._default_handoff", calls.append)

    code, payload = run_json(
        ["restore", "--root", str(root), retained.operation_id, "--json"], capsys
    )

    assert code == 0
    assert payload["result_type"] == "restore"
    assert calls == [str(root / ".draft/operations" / due.operation_id / "attempt")]
    assert (root / "pages/a.md").is_file()
    assert not (root / "pages/b.md").exists()


def test_init_and_check_do_not_preflight(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    monkeypatch.setattr("draft.trash_lifecycle._default_handoff", calls.append)
    root = tmp_path / "candidate"
    build_valid_candidate(root)
    capsys.readouterr()

    code, _payload = run_json(["check", "--root", str(root), "--json"], capsys)

    assert code == 0
    assert calls == []


def test_check_reports_corrupted_restore_claim_without_lifecycle_preflight(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """check 不执行生命周期前置推进，但报告损坏的恢复关联。"""
    root = _trashable_cli_root(tmp_path)
    capsys.readouterr()
    import json as json_module

    from draft.operations import TrashDeadlines
    from draft.trash import trash_page

    pending = trash_page(root, Path("pages/b.md"), now=datetime(2026, 7, 21, tzinfo=UTC))
    path = root / ".draft/operations" / pending.operation_id / "journal.json"
    data = json_module.loads(path.read_text(encoding="utf-8"))
    data["metadata"].update(
        TrashDeadlines.from_created_at(datetime(2026, 7, 10, tzinfo=UTC)).to_metadata()
    )
    path.write_text(json_module.dumps(data), encoding="utf-8")
    broken = json_module.loads(path.read_text(encoding="utf-8"))
    broken["metadata"]["restore_operation_id"] = "0" * 32
    path.write_text(json_module.dumps(broken), encoding="utf-8")
    capsys.readouterr()

    code, payload = run_json(["check", "--root", str(root), "--json"], capsys)

    assert code == 1
    assert payload["ok"] is False
    errors = as_dicts(payload["errors"])
    assert any(issue["code"] == CheckCode.OPERATION_INCONSISTENT_STATE.value for issue in errors)
    assert "lifecycle_results" not in payload


# ---------------------------------------------------------------------------
# Task 6：dry-run 与公开 PlanEffect
# ---------------------------------------------------------------------------


def test_dry_run_move_does_not_write_and_matches_formal(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "topic"
    build_draft(root)
    capsys.readouterr()
    before = snapshot_tree(root)

    code, payload = run_json(
        ["move", "--root", str(root), "pages/a.md", "pages/renamed.md", "--dry-run", "--json"],
        capsys,
    )

    assert code == 0
    assert payload["result_type"] == "plan"
    assert payload["operation"] == "move"
    effects = cast("list[dict[str, object]]", payload["effects"])
    assert effects == [
        {"action": "modify", "path": "index.md"},
        {"action": "move", "from": "pages/a.md", "to": "pages/renamed.md"},
    ]
    assert "changed_paths" not in payload
    # 未执行写入：源页仍在，目标不存在。
    assert snapshot_tree(root) == before
    assert (root / "pages/a.md").is_file()
    assert not (root / "pages/renamed.md").exists()

    # 正式执行后 changed_paths 与预演效果一致。
    code, formal = run_json(
        ["move", "--root", str(root), "pages/a.md", "pages/renamed.md", "--json"], capsys
    )
    assert code == 0
    assert formal["result_type"] == "move"
    formal_paths = set(cast("list[str]", formal["changed_paths"]))
    assert formal_paths == {"index.md", "pages/a.md", "pages/renamed.md"}


def test_dry_run_count_only_hides_effects_keeps_metadata(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "topic"
    build_draft(root)
    capsys.readouterr()

    code, normal = run_json(
        ["move", "--root", str(root), "pages/a.md", "pages/b.md", "--dry-run", "--json"], capsys
    )
    assert code == 0
    _code, counted = run_json(
        [
            "move",
            "--root",
            str(root),
            "pages/a.md",
            "pages/b.md",
            "--dry-run",
            "--count-only",
            "--json",
        ],
        capsys,
    )

    assert counted["effects"] == []
    assert counted["total"] == normal["total"]
    assert counted["offset"] == normal["offset"]
    assert counted["limit"] == normal["limit"]
    assert counted["has_more"] == normal["has_more"]
    assert counted["next_offset"] == normal["next_offset"]


def test_formal_execution_rejects_pagination_options(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "topic"
    build_draft(root)
    capsys.readouterr()

    code, payload = run_json(
        ["move", "--root", str(root), "pages/a.md", "pages/b.md", "--limit", "10", "--json"], capsys
    )

    assert code == 2
    error = payload["error"]
    assert isinstance(error, dict)
    assert error["code"] == "cli.pagination_requires_dry_run"
    assert (root / "pages/a.md").is_file()
    assert not (root / "pages/b.md").exists()


def test_dry_run_trash_paths_never_include_dot_draft(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "topic"
    build_draft(root)
    capsys.readouterr()
    before = snapshot_tree(root)

    code, payload = run_json(
        ["trash", "--root", str(root), "pages/a.md", "--dry-run", "--json"], capsys
    )

    assert code == 0
    assert payload["operation"] == "trash"
    effects = cast("list[dict[str, object]]", payload["effects"])
    changed = {
        cast("str", p)
        for e in effects
        for p in (e.get("path"), e.get("from"), e.get("to"))
        if p is not None
    }
    assert changed == {"index.md", "pages/a.md"}
    assert snapshot_tree(root) == before
    # 正式回收也不暴露 .draft 路径。
    code, formal = run_json(["trash", "--root", str(root), "pages/a.md", "--json"], capsys)
    assert code == 0
    formal_changed = cast("list[str]", formal["changed_paths"])
    assert set(formal_changed) == {"index.md", "pages/a.md"}
    assert not (root / "pages/a.md").exists()


def test_dry_run_with_existing_lock_fails_recovery_required(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "topic"
    build_draft(root)
    from draft.operations import acquire_lock

    acquire_lock(root, "a" * 32)
    capsys.readouterr()

    code, payload = run_json(
        ["move", "--root", str(root), "pages/a.md", "pages/b.md", "--dry-run", "--json"], capsys
    )

    assert code == 3
    assert payload["result_type"] == "error"
    error = payload["error"]
    assert isinstance(error, dict)
    assert error["code"] == CheckCode.OPERATION_RECOVERY_REQUIRED.value
    # 未产生业务写入。
    assert (root / "pages/a.md").is_file()
    assert not (root / "pages/b.md").exists()


# ---------------------------------------------------------------------------
# notify files-changed：notification 结果矩阵（spec §13）
# ---------------------------------------------------------------------------


def _operation_dirs(root: Path) -> list[Path]:
    operations = root / ".draft" / "operations"
    if not operations.is_dir():
        return []
    return sorted(
        (operations / entry.name for entry in operations.iterdir()),
        key=lambda path: path.name,
    )


def _journal_payload(root: Path) -> dict[str, object]:
    """返回最新权威（数值最大 revision）operation 的 journal 负载。"""
    best: tuple[int, dict[str, object]] | None = None
    for directory in _operation_dirs(root):
        payload = json.loads((directory / "journal.json").read_text(encoding="utf-8"))
        revision = payload.get("link_index_revision")
        if revision is None:
            continue
        numeric = int(revision)
        if best is None or numeric > best[0]:
            best = (numeric, payload)
    assert best is not None, "no journal with a link_index_revision found"
    return best[1]


def _notify(root: Path, capsys: pytest.CaptureFixture[str]) -> tuple[int, dict[str, object]]:
    return run_json(["notify", "files-changed", "--root", str(root), "--json"], capsys)


_STATUS_BEFORE = """# B

> 状态：`待讨论`
>
> 父主题：[根索引](../index.md)

B。
""".encode()
_STATUS_AFTER = """# B

> 状态：`已确认`
>
> 父主题：[根索引](../index.md)

B。
""".encode()


@dataclass(frozen=True)
class _CliDurabilityCase:
    step: DurabilityStep
    occurrence: int
    setup: str
    fault_exit: int
    fault_phase: str
    fault_revision: str
    fault_result: str | None
    fault_artifact: str
    fault_flag: bool
    fault_lock: bool
    fault_warnings: tuple[str, ...]
    recover: bool
    final_revision: str
    final_flag: bool


_ARTIFACT_SHA256 = {
    "before": "f6841631f49ca2616b6619ef56a76e486e2b1978a38c2b66df0cfe2fa82ca1f4",
    "published": "85ed18354699e2c1df4b10e2d5794c7f488589798e2ca8fcbc4b952cfac9f09c",
    "fresh": "c2db7730dd33554a2a1735e9e0c78093634b742fb9cf9ed67849770c0571be58",
}


_EXPECTED_BACKLINKS_TO_INDEX = frozenset({"conclusions.md", "pages/a.md", "pages/b.md"})
_EXPECTED_PUBLIC_BACKLINKS_TO_INDEX = ("pages/a.md",)
_PUBLIC_ARTIFACT_SHA256 = "ae78dfe46895957e7bc24bd7a59aff7782bc809b838c96082c82243f393e894f"


_CLI_DURABILITY_CASES = (
    pytest.param(
        _CliDurabilityCase(
            DurabilityStep.STAGING_WRITE,
            1,
            "published",
            0,
            "completed",
            "2",
            "rebuild_required",
            "before",
            True,
            False,
            (LINK_INDEX_REBUILD_REQUIRED,),
            False,
            "3",
            False,
        ),
        id="staging-write",
    ),
    pytest.param(
        _CliDurabilityCase(
            DurabilityStep.STAGING_FSYNC,
            1,
            "published",
            0,
            "completed",
            "2",
            "rebuild_required",
            "before",
            True,
            False,
            (LINK_INDEX_REBUILD_REQUIRED,),
            False,
            "3",
            False,
        ),
        id="staging-fsync",
    ),
    pytest.param(
        _CliDurabilityCase(
            DurabilityStep.STAGING_DIRECTORY_FSYNC,
            1,
            "published",
            0,
            "completed",
            "2",
            "rebuild_required",
            "before",
            True,
            False,
            (LINK_INDEX_REBUILD_REQUIRED,),
            False,
            "3",
            False,
        ),
        id="staging-directory-fsync",
    ),
    pytest.param(
        _CliDurabilityCase(
            DurabilityStep.INDEX_REPLACE,
            1,
            "published",
            0,
            "completed",
            "2",
            "rebuild_required",
            "before",
            True,
            False,
            (LINK_INDEX_REBUILD_REQUIRED,),
            False,
            "3",
            False,
        ),
        id="index-replace",
    ),
    pytest.param(
        _CliDurabilityCase(
            DurabilityStep.INDEX_DIRECTORY_FSYNC,
            1,
            "published",
            0,
            "completed",
            "2",
            "rebuild_required",
            "published",
            True,
            False,
            (LINK_INDEX_REBUILD_REQUIRED,),
            False,
            "3",
            False,
        ),
        id="index-directory-fsync-draft",
    ),
    pytest.param(
        _CliDurabilityCase(
            DurabilityStep.INDEX_DIRECTORY_FSYNC,
            2,
            "published",
            0,
            "completed",
            "2",
            "rebuild_required",
            "published",
            True,
            False,
            (LINK_INDEX_REBUILD_REQUIRED,),
            False,
            "3",
            False,
        ),
        id="index-directory-fsync-operation",
    ),
    pytest.param(
        _CliDurabilityCase(
            DurabilityStep.JOURNAL_WRITE,
            7,
            "published",
            3,
            "link_index_updating",
            "2",
            None,
            "published",
            False,
            True,
            (),
            True,
            "3",
            False,
        ),
        id="journal-write",
    ),
    pytest.param(
        _CliDurabilityCase(
            DurabilityStep.JOURNAL_DIRECTORY_FSYNC,
            13,
            "published",
            3,
            "link_index_updating",
            "2",
            None,
            "before",
            False,
            True,
            (),
            True,
            "3",
            False,
        ),
        id="journal-directory-fsync",
    ),
    pytest.param(
        _CliDurabilityCase(
            DurabilityStep.FLAG_CREATE,
            1,
            "flag-create",
            0,
            "completed",
            "2",
            "rebuild_required",
            "before",
            False,
            False,
            (LINK_INDEX_REBUILD_REQUIRED, LINK_INDEX_REBUILD_FLAG_UPDATE_FAILED),
            False,
            "3",
            False,
        ),
        id="flag-create",
    ),
    pytest.param(
        _CliDurabilityCase(
            DurabilityStep.FLAG_DIRECTORY_FSYNC,
            1,
            "flag-create",
            0,
            "completed",
            "2",
            "rebuild_required",
            "before",
            True,
            False,
            (LINK_INDEX_REBUILD_REQUIRED, LINK_INDEX_REBUILD_FLAG_UPDATE_FAILED),
            False,
            "3",
            False,
        ),
        id="flag-directory-fsync-create",
    ),
    pytest.param(
        _CliDurabilityCase(
            DurabilityStep.FLAG_DELETE,
            1,
            "flag-delete",
            0,
            "completed",
            "2",
            "published",
            "published",
            True,
            False,
            (LINK_INDEX_REBUILD_FLAG_UPDATE_FAILED,),
            False,
            "2",
            True,
        ),
        id="flag-delete",
    ),
    pytest.param(
        _CliDurabilityCase(
            DurabilityStep.FLAG_DIRECTORY_FSYNC,
            1,
            "flag-delete",
            0,
            "completed",
            "2",
            "published",
            "published",
            False,
            False,
            (LINK_INDEX_REBUILD_FLAG_UPDATE_FAILED,),
            False,
            "2",
            False,
        ),
        id="flag-directory-fsync-delete",
    ),
)


_SCAN_MUTATIONS = ("add", "delete", "rename", "node-type")


def _mutate_scanned_root(root: Path, mutation: str) -> None:
    source = root / "pages/a.md"
    if mutation == "add":
        (root / "pages/added.md").write_bytes(source.read_bytes())
    elif mutation == "delete":
        source.unlink()
    elif mutation == "rename":
        source.rename(root / "pages/renamed.md")
    elif mutation == "node-type":
        source.unlink()
        source.mkdir()
    else:
        raise AssertionError(f"unknown scan mutation: {mutation}")


def _mutate_after_sentinel_read(
    monkeypatch: pytest.MonkeyPatch, root: Path, mutation: str
) -> dict[str, int]:
    import draft.link_index_maintenance as maintenance

    original = maintenance.read_file_no_follow
    state = {"sentinel_reads": 0, "mutations": 0}

    def read_with_mutation(path: Path, relative: Path) -> bytes:
        raw = original(path, relative)
        if relative == Path("pages/a.md") and state["mutations"] == 0:
            state["sentinel_reads"] += 1
            _mutate_scanned_root(root, mutation)
            state["mutations"] += 1
        return raw

    monkeypatch.setattr(maintenance, "read_file_no_follow", read_with_mutation)
    return state


def _sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


_STATUS_PAGE_EXPECTATIONS = {
    Path("pages/b.md"): {
        "before": (_STATUS_BEFORE, _sha256(_STATUS_BEFORE)),
        "after": (_STATUS_AFTER, _sha256(_STATUS_AFTER)),
    }
}


@pytest.mark.parametrize("case", _CLI_DURABILITY_CASES)
def test_status_set_durability_matrix_closes_public_recovery_loop(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    case: _CliDurabilityCase,
) -> None:
    root = _trashable_cli_root(
        tmp_path,
        root_state=RootState.CANDIDATE if case.setup == "flag-create" else RootState.REGISTERED,
    )
    capsys.readouterr()
    page = root / "pages/b.md"
    page_expected = _STATUS_PAGE_EXPECTATIONS[Path("pages/b.md")]
    before_bytes, before_sha256 = page_expected["before"]
    after_bytes, after_sha256 = page_expected["after"]
    assert page.read_bytes() == before_bytes
    assert _sha256(page.read_bytes()) == before_sha256

    invalid = root / "unmanaged.md"
    if case.setup == "flag-delete":
        invalid.write_bytes(b"\xff\xfe\x00\x01")
    code, _payload = _notify(root, capsys)
    assert code == 0
    first = _journal_payload(root)
    artifact = root / ".draft/link-index.json"
    initial_operation_count = len(_operation_dirs(root))
    assert initial_operation_count == 1
    if case.setup == "flag-delete":
        assert first["link_index_revision"] == "1"
        assert first["link_index_result"] == "rebuild_required"
        assert (root / ".draft/link-index-rebuild-required.flag").is_file()
        artifact_before: bytes | None = None
        assert not artifact.exists()
        invalid.unlink()
    else:
        assert first["link_index_revision"] == "1"
        assert first["link_index_result"] == "published"
        artifact_before = artifact.read_bytes()
        assert _sha256(artifact_before) == _ARTIFACT_SHA256["before"]

    if case.setup == "flag-create":
        invalid.write_bytes(b"\xff\xfe\x00\x01")

    fake = FailingDurability({case.step: case.occurrence})
    status_args = [
        "status",
        "set",
        "--root",
        str(root),
        "pages/b.md",
        "confirmed",
        "--json",
    ]
    with durability_observer_scope(fake):
        status_code, status_payload = run_json(status_args, capsys)
    assert page.read_bytes() == after_bytes
    assert _sha256(page.read_bytes()) == after_sha256
    assert fake.occurrences[case.step] >= case.occurrence

    if case.fault_exit == 3:
        assert status_code == case.fault_exit
        assert status_payload["result_type"] == "error"
        error = status_payload["error"]
        assert isinstance(error, dict)
        assert error["code"] == CheckCode.OPERATION_DURABILITY_FAILED.value
        assert status_payload.get("warnings") is None
    else:
        assert status_code == case.fault_exit
        assert status_payload["result_type"] == "status.set"
        warning_codes = tuple(
            str(item["code"]) for item in as_dicts(status_payload.get("warnings", []))
        )
        assert warning_codes == case.fault_warnings

    lock_owner = read_lock(root)
    assert (lock_owner is not None) is case.fault_lock
    if case.fault_lock:
        assert lock_owner is not None
        operation_id = lock_owner
        operation_dir = root / ".draft/operations" / operation_id
        journal = json.loads((operation_dir / "journal.json").read_text(encoding="utf-8"))
    else:
        journal = _journal_payload(root)
        operation_id = str(journal["operation_id"])
        operation_dir = root / ".draft/operations" / operation_id
    assert len(_operation_dirs(root)) == initial_operation_count + 1
    staging = operation_dir / "link-index.staged.json"
    pending = operation_dir / "link-index.staged.json.pending"

    assert journal["phase"] == case.fault_phase
    assert journal["link_index_revision"] == case.fault_revision
    if case.fault_result is None:
        assert "link_index_result" not in journal
        assert "link_index_sha256" not in journal
    else:
        assert journal["link_index_result"] == case.fault_result
        if case.fault_result == "published":
            assert journal["link_index_sha256"] == _ARTIFACT_SHA256["published"]
        else:
            assert "link_index_sha256" not in journal

    assert artifact.is_file()
    assert _sha256(artifact.read_bytes()) == _ARTIFACT_SHA256[case.fault_artifact]
    assert (root / ".draft/link-index-rebuild-required.flag").exists() is case.fault_flag
    assert not staging.exists()
    assert not pending.exists()
    assert not (operation_dir / "journal.json.pending").exists()

    if case.recover:
        authority_before_recover = _journal_payload(root)
        assert authority_before_recover["link_index_revision"] == case.fault_revision
        recover_code, recover_payload = run_json(["recover", "--root", str(root), "--json"], capsys)
        assert recover_code == 0
        assert recover_payload["result_type"] == "recover"
        authority_after_recover = _journal_payload(root)
        assert authority_after_recover["link_index_revision"] == case.fault_revision
        assert authority_after_recover["link_index_result"] == "rebuild_required"
        assert read_lock(root) is None
    else:
        assert read_lock(root) is None

    if case.setup == "flag-create":
        assert invalid.read_bytes() == b"\xff\xfe\x00\x01"
        invalid.unlink()

    query_code, query_payload = run_json(
        ["query", "backlinks", "--root", str(root), "index.md", "--json"], capsys
    )
    assert query_code == 0
    assert {
        str(item["page"]) for item in as_dicts(query_payload["items"])
    } == _EXPECTED_BACKLINKS_TO_INDEX
    final = _journal_payload(root)
    assert final["phase"] == "completed"
    assert final["link_index_revision"] == case.final_revision
    assert final["link_index_result"] == "published"
    assert artifact.is_file()
    final_artifact_sha = _ARTIFACT_SHA256["published" if case.final_revision == "2" else "fresh"]
    assert final["link_index_sha256"] == final_artifact_sha
    assert _sha256(artifact.read_bytes()) == final_artifact_sha
    assert (root / ".draft/link-index-rebuild-required.flag").exists() is case.final_flag
    assert len(_operation_dirs(root)) == initial_operation_count + (
        1 if case.final_revision == "2" else 2
    )
    for directory in _operation_dirs(root):
        assert not (directory / "link-index.staged.json").exists()
        assert not (directory / "link-index.staged.json.pending").exists()
    assert read_lock(root) is None
    assert "warnings" not in query_payload


def test_notify_registered_absent_delivers_and_publishes_first_index(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], draft_factory: DraftFactory
) -> None:
    root = draft_factory({"pages/a.md": "# A\n"})

    code, payload = _notify(root, capsys)

    assert code == 0
    assert payload == {"result_type": "files_changed_notification"}
    journal = _journal_payload(root)
    assert journal["phase"] == "completed"
    assert journal["link_index_revision"] == "1"
    assert journal["link_index_result"] == "published"
    assert journal["root_state"] == "registered"


def test_notify_candidate_delivers_and_records_candidate_root_state(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], draft_factory: DraftFactory
) -> None:
    root = draft_factory({"pages/a.md": "# A\n"}, root_state=RootState.CANDIDATE)

    code, payload = _notify(root, capsys)

    assert code == 0
    assert payload == {"result_type": "files_changed_notification"}
    journal = _journal_payload(root)
    assert journal["root_state"] == "candidate"
    assert journal["link_index_result"] == "published"


def test_notify_fresh_no_change_is_delivered_without_new_operation(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], draft_factory: DraftFactory
) -> None:
    root = draft_factory({"pages/a.md": "# A\n"})
    assert _notify(root, capsys)[0] == 0
    before = _operation_dirs(root)

    code, payload = _notify(root, capsys)

    assert code == 0
    assert payload == {"result_type": "files_changed_notification"}
    assert _operation_dirs(root) == before


def test_notify_stale_publishes_next_revision(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], draft_factory: DraftFactory
) -> None:
    root = draft_factory({"pages/a.md": "# A\n"})
    assert _notify(root, capsys)[0] == 0
    (root / "pages" / "a.md").write_text("# A changed\n", encoding="utf-8")

    code, payload = _notify(root, capsys)

    assert code == 0
    assert payload == {"result_type": "files_changed_notification"}
    assert _journal_payload(root)["link_index_revision"] == "2"


def test_notify_lock_held_is_delivered_without_maintenance(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], draft_factory: DraftFactory
) -> None:
    root = draft_factory({"pages/a.md": "# A\n"})
    lock = root / ".draft" / "operation.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text(json.dumps({"operation_id": "f" * 32}) + "\n", encoding="utf-8")

    code, payload = _notify(root, capsys)

    assert code == 0
    assert payload == {"result_type": "files_changed_notification"}
    assert _operation_dirs(root) == []


def test_notify_scan_failure_is_delivered_and_records_rebuild_required(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    draft_factory: DraftFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = draft_factory({"pages/a.md": "# A\n"})
    import draft.link_index_maintenance as maintenance

    def fail_scan(
        root: Path, baseline: object, *, known_documents: object = (), marker_state: object = None
    ) -> object:
        raise DraftError("operation.index_update_failed", root)

    monkeypatch.setattr(maintenance, "scan_link_index", fail_scan)

    code, payload = _notify(root, capsys)

    monkeypatch.undo()
    assert code == 0
    assert payload == {"result_type": "files_changed_notification"}
    assert _journal_payload(root)["link_index_result"] == "rebuild_required"


@pytest.mark.parametrize("mutation", _SCAN_MUTATIONS)
def test_notification_scanning_change_is_absorbed_by_fixed_envelope(
    capsys: pytest.CaptureFixture[str],
    draft_factory: DraftFactory,
    monkeypatch: pytest.MonkeyPatch,
    mutation: str,
) -> None:
    root = draft_factory(
        {
            "index.md": PAGE_INDEX + "\n- [A](pages/a.md)\n",
            "pages/a.md": "# A\n\n> 状态：`已确认`\n>\n> 父主题：[根索引](../index.md)\n\nA。\n",
        }
    )
    state = _mutate_after_sentinel_read(monkeypatch, root, mutation)

    code, payload = _notify(root, capsys)

    assert code == 0
    assert payload == {"result_type": "files_changed_notification"}
    assert state == {"sentinel_reads": 1, "mutations": 1}
    assert _journal_payload(root)["link_index_result"] == "rebuild_required"
    monkeypatch.undo()
    assert _notify(root, capsys)[0] == 0
    assert _journal_payload(root)["link_index_revision"] == "2"
    assert _journal_payload(root)["link_index_result"] == "published"


def test_notification_flag_durability_warning_is_absorbed(
    capsys: pytest.CaptureFixture[str],
    draft_factory: DraftFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = draft_factory({"pages/a.md": "# A\n"})
    import draft.link_index_maintenance as maintenance

    def fail_scan(
        _root: Path, _baseline: object, *, known_documents: object = (), marker_state: object = None
    ) -> object:
        del known_documents
        raise DraftError("operation.index_update_failed", root)

    monkeypatch.setattr(maintenance, "scan_link_index", fail_scan)
    with durability_observer_scope(FailingDurability({DurabilityStep.FLAG_CREATE: 1})):
        code, payload = _notify(root, capsys)

    assert code == 0
    assert payload == {"result_type": "files_changed_notification"}
    assert not (root / ".draft/link-index-rebuild-required.flag").exists()
    assert _journal_payload(root)["link_index_result"] == "rebuild_required"


@pytest.mark.parametrize("mutation", _SCAN_MUTATIONS)
def test_check_scanning_change_keeps_check_projection(
    capsys: pytest.CaptureFixture[str],
    draft_factory: DraftFactory,
    monkeypatch: pytest.MonkeyPatch,
    mutation: str,
) -> None:
    root = draft_factory(
        {
            "index.md": PAGE_INDEX + "\n- [A](pages/a.md)\n",
            "pages/a.md": "# A\n\n> 状态：`已确认`\n>\n> 父主题：[根索引](../index.md)\n\nA。\n",
        }
    )
    state = _mutate_after_sentinel_read(monkeypatch, root, mutation)

    code, payload = run_json(["check", "--root", str(root), "--json"], capsys)

    assert code == 0
    assert payload["result_type"] == "check"
    assert state == {"sentinel_reads": 1, "mutations": 1}
    assert _journal_payload(root)["link_index_result"] == "rebuild_required"
    assert "link_index.rebuild_required" in {
        str(issue["code"]) for issue in as_dicts(payload["warnings"])
    }
    monkeypatch.undo()
    run_json(["check", "--root", str(root), "--json"], capsys)
    assert _journal_payload(root)["link_index_result"] == "published"


@pytest.mark.parametrize("mutation", _SCAN_MUTATIONS)
def test_query_scanning_change_uses_current_full_facts(
    capsys: pytest.CaptureFixture[str],
    draft_factory: DraftFactory,
    monkeypatch: pytest.MonkeyPatch,
    mutation: str,
) -> None:
    root = draft_factory(
        {
            "index.md": PAGE_INDEX + "\n- [A](pages/a.md)\n",
            "pages/a.md": "# A\n\n> 状态：`已确认`\n>\n> 父主题：[根索引](../index.md)\n\nA。\n",
        },
        root_state=RootState.CANDIDATE,
    )
    state = _mutate_after_sentinel_read(monkeypatch, root, mutation)

    code, payload = run_json(
        ["query", "backlinks", "--root", str(root), "index.md", "--json"], capsys
    )

    assert code == 0
    assert state == {"sentinel_reads": 1, "mutations": 1}
    expected: set[str] = {
        "add": {"pages/a.md", "pages/added.md"},
        "delete": set[str](),
        "rename": {"pages/renamed.md"},
        "node-type": set[str](),
    }[mutation]
    assert {str(item["page"]) for item in as_dicts(payload["items"])} == expected
    assert [warning["code"] for warning in as_dicts(payload["warnings"])] == [
        "link_index.rebuild_required"
    ]
    assert _journal_payload(root)["link_index_result"] == "rebuild_required"
    monkeypatch.undo()
    assert _notify(root, capsys)[0] == 0
    code, payload = run_json(
        ["query", "backlinks", "--root", str(root), "index.md", "--json"], capsys
    )
    assert code == 0
    assert {str(item["page"]) for item in as_dicts(payload["items"])} == expected
    assert "warnings" not in payload


def _public_index_root(draft_factory: DraftFactory) -> Path:
    return draft_factory(
        {
            "index.md": PAGE_INDEX + "\n- [A](pages/a.md)\n",
            "pages/a.md": ("# A\n\n> 状态：`已确认`\n>\n> 父主题：[根索引](../index.md)\n\nA。\n"),
        }
    )


def _assert_rebuild_authority(root: Path, *, revision: str) -> None:
    journal = _journal_payload(root)
    assert journal["phase"] == "completed"
    assert journal["link_index_revision"] == revision
    assert journal["link_index_result"] == "rebuild_required"
    assert "link_index_sha256" not in journal
    assert (root / ".draft/link-index-rebuild-required.flag").is_file()
    assert read_lock(root) is None


def test_notification_non_utf8_unmanaged_markdown_records_rebuild_and_next_fresh(
    capsys: pytest.CaptureFixture[str], draft_factory: DraftFactory
) -> None:
    root = _public_index_root(draft_factory)
    assert _notify(root, capsys)[0] == 0
    (root / "notes.md").write_bytes(b"\xff\xfe\x00\x01")

    code, payload = _notify(root, capsys)

    assert code == 0
    assert payload == {"result_type": "files_changed_notification"}
    _assert_rebuild_authority(root, revision="2")
    (root / "notes.md").unlink()
    assert _notify(root, capsys)[0] == 0
    journal = _journal_payload(root)
    assert journal["link_index_revision"] == "3"
    assert journal["link_index_result"] == "published"


def test_notification_read_failure_at_public_scan_reader_records_rebuild(
    capsys: pytest.CaptureFixture[str],
    draft_factory: DraftFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = _public_index_root(draft_factory)
    assert _notify(root, capsys)[0] == 0
    import draft.link_index_maintenance as maintenance

    original = maintenance.read_file_no_follow
    state = {"reads": 0}

    def deny_once(path: Path, relative: Path) -> bytes:
        if relative == Path("pages/a.md") and state["reads"] == 0:
            state["reads"] += 1
            raise OSError(errno.EACCES, "permission denied")
        return original(path, relative)

    monkeypatch.setattr(maintenance, "read_file_no_follow", deny_once)
    code, payload = _notify(root, capsys)

    assert code == 0
    assert payload == {"result_type": "files_changed_notification"}
    assert state == {"reads": 1}
    _assert_rebuild_authority(root, revision="2")
    monkeypatch.undo()
    assert _notify(root, capsys)[0] == 0
    assert _journal_payload(root)["link_index_result"] == "published"


def test_notification_extract_failure_at_public_collaborator_records_rebuild(
    capsys: pytest.CaptureFixture[str],
    draft_factory: DraftFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = _public_index_root(draft_factory)
    assert _notify(root, capsys)[0] == 0
    import draft.link_index as link_index

    calls = {"count": 0}

    def fail_extract(text: str) -> tuple[object, ...]:
        del text
        calls["count"] += 1
        raise DraftError(CheckCode.PAGE_PARSE_ERROR.value, root)

    (root / "pages/a.md").write_bytes((root / "pages/a.md").read_bytes() + b"\n")
    monkeypatch.setattr(link_index, "extract_body_links", fail_extract)
    code, payload = _notify(root, capsys)

    assert code == 0
    assert payload == {"result_type": "files_changed_notification"}
    assert calls["count"] == 1
    _assert_rebuild_authority(root, revision="2")
    monkeypatch.undo()
    assert _notify(root, capsys)[0] == 0
    assert _journal_payload(root)["link_index_result"] == "published"


@pytest.mark.parametrize("node_type", ("directory", "symlink", "fifo"))
def test_notification_index_target_exception_is_absorbed_without_side_effect(
    capsys: pytest.CaptureFixture[str],
    draft_factory: DraftFactory,
    node_type: str,
) -> None:
    if node_type == "fifo" and not hasattr(os, "mkfifo"):
        pytest.skip("FIFO is unavailable on this platform")
    root = _public_index_root(draft_factory)
    assert _notify(root, capsys)[0] == 0
    artifact = root / ".draft/link-index.json"
    saved = artifact.read_bytes()
    saved_sha256 = _sha256(saved)
    initial_operations = _operation_dirs(root)
    assert len(initial_operations) == 1
    artifact.unlink()
    outside: Path | None = None
    if node_type == "directory":
        artifact.mkdir()
    elif node_type == "symlink":
        outside = root.parent / "outside-index.json"
        outside.write_bytes(b"outside-index-sentinel\n")
        artifact.symlink_to(outside)
    else:
        os.mkfifo(artifact)
    before = os.lstat(artifact)
    before_type = stat.S_IFMT(before.st_mode)
    before_identity = (before.st_dev, before.st_ino)
    before_target = os.readlink(artifact) if node_type == "symlink" else None
    outside_before = outside.read_bytes() if outside is not None else None

    code, payload = _notify(root, capsys)

    assert code == 0
    assert payload == {"result_type": "files_changed_notification"}
    journal = _journal_payload(root)
    assert journal["phase"] == "completed"
    assert journal["link_index_revision"] == "1"
    assert journal["link_index_result"] == "published"
    assert journal["link_index_sha256"] == saved_sha256
    assert _operation_dirs(root) == initial_operations
    assert read_lock(root) is None
    assert not (root / ".draft/link-index-rebuild-required.flag").exists()
    for operation_dir in initial_operations:
        assert not (operation_dir / "link-index.staged.json").exists()
        assert not (operation_dir / "link-index.staged.json.pending").exists()

    after = os.lstat(artifact)
    assert stat.S_IFMT(after.st_mode) == before_type
    assert (after.st_dev, after.st_ino) == before_identity
    if node_type == "symlink":
        assert before_target is not None
        assert os.readlink(artifact) == before_target
        assert outside is not None
        assert outside.read_bytes() == outside_before

    if artifact.is_dir() and not artifact.is_symlink():
        artifact.rmdir()
    else:
        artifact.unlink()
    artifact.write_bytes(saved)
    query_code, query_payload = run_json(
        ["query", "backlinks", "--root", str(root), "index.md", "--json"], capsys
    )
    assert query_code == 0
    assert query_payload["complete"] is True
    assert [str(item["page"]) for item in as_dicts(query_payload["items"])] == list(
        _EXPECTED_PUBLIC_BACKLINKS_TO_INDEX
    )
    assert "warnings" not in query_payload
    final = _journal_payload(root)
    assert final["phase"] == "completed"
    assert final["link_index_revision"] == "1"
    assert final["link_index_result"] == "published"
    assert final["link_index_sha256"] == saved_sha256
    assert artifact.read_bytes() == saved
    assert _operation_dirs(root) == initial_operations
    assert read_lock(root) is None


@pytest.mark.parametrize("node_type", ("directory", "symlink", "fifo"))
def test_notification_rebuild_flag_exception_recovers_after_node_removed(
    capsys: pytest.CaptureFixture[str],
    draft_factory: DraftFactory,
    node_type: str,
) -> None:
    if node_type == "fifo" and not hasattr(os, "mkfifo"):
        pytest.skip("FIFO is unavailable on this platform")
    root = _public_index_root(draft_factory)
    invalid = root / "notes.md"
    invalid.write_bytes(b"\xff\xfe\x00\x01")
    artifact = root / ".draft/link-index.json"
    flag = root / ".draft/link-index-rebuild-required.flag"
    outside: Path | None = None
    if node_type == "directory":
        flag.mkdir()
    elif node_type == "symlink":
        outside = root.parent / "outside-flag"
        outside.write_bytes(b"outside-flag-sentinel\n")
        flag.symlink_to(outside)
    else:
        os.mkfifo(flag)
    before = os.lstat(flag)
    before_type = stat.S_IFMT(before.st_mode)
    before_identity = (before.st_dev, before.st_ino)
    before_target = os.readlink(flag) if node_type == "symlink" else None
    outside_before = outside.read_bytes() if outside is not None else None

    code, payload = _notify(root, capsys)

    assert code == 0
    assert payload == {"result_type": "files_changed_notification"}
    operation_id = read_lock(root)
    assert operation_id is not None
    operation_dir = root / ".draft/operations" / operation_id
    journal = json.loads((operation_dir / "journal.json").read_text(encoding="utf-8"))
    assert journal["phase"] == "link_index_rebuild_required"
    assert journal["link_index_revision"] == "1"
    assert journal["link_index_result"] == "rebuild_required"
    assert "link_index_sha256" not in journal
    assert not artifact.exists()
    assert not (operation_dir / "link-index.staged.json").exists()
    assert not (operation_dir / "link-index.staged.json.pending").exists()
    after = os.lstat(flag)
    assert stat.S_IFMT(after.st_mode) == before_type
    assert (after.st_dev, after.st_ino) == before_identity
    if node_type == "symlink":
        assert before_target is not None
        assert os.readlink(flag) == before_target
        assert outside is not None
        assert outside.read_bytes() == outside_before

    authority_before_recover = _journal_payload(root)
    assert authority_before_recover["link_index_revision"] == "1"
    if flag.is_dir() and not flag.is_symlink():
        flag.rmdir()
    else:
        flag.unlink()
    recover_code, recover_payload = run_json(["recover", "--root", str(root), "--json"], capsys)
    assert recover_code == 0
    assert recover_payload["result_type"] == "recover"
    assert read_lock(root) is None
    authority_after_recover = _journal_payload(root)
    assert authority_after_recover["phase"] == "completed"
    assert authority_after_recover["link_index_revision"] == "1"
    assert authority_after_recover["link_index_result"] == "rebuild_required"
    assert "link_index_sha256" not in authority_after_recover
    assert not artifact.exists()
    assert flag.is_file()
    assert not flag.is_symlink()
    assert flag.read_bytes() == b""
    invalid.unlink()
    query_code, query_payload = run_json(
        ["query", "backlinks", "--root", str(root), "index.md", "--json"], capsys
    )
    assert query_code == 0
    assert query_payload["complete"] is True
    assert [str(item["page"]) for item in as_dicts(query_payload["items"])] == list(
        _EXPECTED_PUBLIC_BACKLINKS_TO_INDEX
    )
    assert "warnings" not in query_payload
    final = _journal_payload(root)
    assert final["phase"] == "completed"
    assert final["link_index_revision"] == "2"
    assert final["link_index_result"] == "published"
    assert final["link_index_sha256"] == _PUBLIC_ARTIFACT_SHA256
    assert artifact.is_file()
    assert _sha256(artifact.read_bytes()) == _PUBLIC_ARTIFACT_SHA256
    assert not (root / ".draft/link-index-rebuild-required.flag").exists()
    assert read_lock(root) is None
    final_operations = _operation_dirs(root)
    assert len(final_operations) == 2
    for final_operation in final_operations:
        assert not (final_operation / "link-index.staged.json").exists()
        assert not (final_operation / "link-index.staged.json.pending").exists()
        assert not (final_operation / "journal.json.pending").exists()


def test_notify_rebuild_required_state_rebuilds_and_delivers(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    draft_factory: DraftFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = draft_factory({"pages/a.md": "# A\n"})
    import draft.link_index_maintenance as maintenance

    def fail_scan(
        root: Path, baseline: object, *, known_documents: object = (), marker_state: object = None
    ) -> object:
        raise DraftError("operation.index_update_failed", root)

    monkeypatch.setattr(maintenance, "scan_link_index", fail_scan)
    assert _notify(root, capsys)[0] == 0
    monkeypatch.undo()
    assert _journal_payload(root)["link_index_result"] == "rebuild_required"

    code, payload = _notify(root, capsys)

    assert code == 0
    assert payload == {"result_type": "files_changed_notification"}
    assert _journal_payload(root)["link_index_result"] == "published"


def test_notify_rebuild_flag_failure_is_delivered_without_warning(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    draft_factory: DraftFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = draft_factory({"pages/a.md": "# A\n"})
    import draft.link_index_maintenance as maintenance

    def fail_scan(
        root: Path, baseline: object, *, known_documents: object = (), marker_state: object = None
    ) -> object:
        raise DraftError("operation.index_update_failed", root)

    monkeypatch.setattr(maintenance, "scan_link_index", fail_scan)

    def flag_failed(root: Path) -> ResultWarning:
        return ResultWarning("link_index.rebuild_flag_update_failed")

    monkeypatch.setattr(maintenance, "ensure_rebuild_flag", flag_failed)

    code, payload = _notify(root, capsys)

    monkeypatch.undo()
    assert code == 0
    assert payload == {"result_type": "files_changed_notification"}


def test_notify_artifact_inconsistency_is_delivered(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    draft_factory: DraftFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = draft_factory({"pages/a.md": "# A\n"})
    import draft.link_index_maintenance as maintenance

    def fail_baseline(root: Path) -> object:
        raise DraftError(CheckCode.OPERATION_INCONSISTENT_STATE.value, root)

    monkeypatch.setattr(maintenance, "load_link_index_baseline", fail_baseline)

    code, payload = _notify(root, capsys)

    monkeypatch.undo()
    assert code == 0
    assert payload == {"result_type": "files_changed_notification"}


def test_notify_journal_durability_failure_is_delivered(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    draft_factory: DraftFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = draft_factory({"pages/a.md": "# A\n"})
    import draft.link_index_maintenance as maintenance

    def fail_first_write(journal: object) -> None:
        raise DraftError(CheckCode.OPERATION_DURABILITY_FAILED.value, root / ".draft")

    monkeypatch.setattr(maintenance, "write_journal", fail_first_write)

    code, payload = _notify(root, capsys)

    monkeypatch.undo()
    assert code == 0
    assert payload == {"result_type": "files_changed_notification"}


def test_notify_program_contract_error_is_not_absorbed(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    draft_factory: DraftFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = draft_factory({"pages/a.md": "# A\n"})
    import draft.link_index_maintenance as maintenance

    def fail_prepare(
        root: Path, *, known_documents: object = (), marker_state: object = None
    ) -> object:
        raise DraftError(OPERATION_PLAN_INVALID, root)

    monkeypatch.setattr(maintenance, "prepare_link_index_update", fail_prepare)

    code, payload = _notify(root, capsys)

    monkeypatch.undo()
    assert code == 3  # operation.* 程序契约错误映射操作退出码，不被吸收。
    assert payload["ok"] is False
    error = payload["error"]
    assert isinstance(error, dict)
    assert error["code"] == OPERATION_PLAN_INVALID


def test_notify_missing_root_is_domain_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from draft.diagnostic_codes import RootCode

    code, payload = run_json(
        ["notify", "files-changed", "--root", str(tmp_path / "nope"), "--json"], capsys
    )
    assert code == 2
    assert payload["ok"] is False
    assert payload["result_type"] == "error"
    error = payload["error"]
    assert isinstance(error, dict)
    assert error["code"] == RootCode.NOT_FOUND.value


def test_notify_corrupt_marker_is_domain_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], draft_factory: DraftFactory
) -> None:
    root = draft_factory({})
    (root / ".draft" / "draft.json").write_text("{corrupt", encoding="utf-8")

    code, payload = run_json(["notify", "files-changed", "--root", str(root), "--json"], capsys)
    assert code == 2
    assert payload["ok"] is False
    assert payload["result_type"] == "error"
    error = payload["error"]
    assert isinstance(error, dict)
    assert error["code"] == CheckCode.FORMAT_INVALID.value
