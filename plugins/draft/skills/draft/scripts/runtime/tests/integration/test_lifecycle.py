import json
from pathlib import Path

import pytest

import draft.lifecycle as lifecycle_module
from draft.checker import check_draft
from draft.cli import main
from draft.diagnostic_codes import OPERATION_EXTERNAL_CHANGE, CheckCode
from draft.errors import DraftError
from draft.lifecycle import adopt, initialize
from draft.models import OperationPhase, RootState
from tests.integration.support import build_valid_candidate, managed_marker_text, snapshot_tree

FINAL_MARKER_BYTES = managed_marker_text().encode("utf-8")


class SimulatedCrash(BaseException):
    """进程级中断：不被普通 except Exception 吞掉。"""


def _crash_initialize_after_final_marker(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    original = lifecycle_module.durable_write

    def write_then_crash(root: Path, relative: Path, value: bytes) -> None:
        original(root, relative, value)
        if value == FINAL_MARKER_BYTES:
            raise SimulatedCrash

    monkeypatch.setattr(lifecycle_module, "durable_write", write_then_crash)
    with pytest.raises(SimulatedCrash):
        initialize(root)


def test_initialize_creates_a_clean_self_contained_draft(tmp_path: Path) -> None:
    root = tmp_path / "new-topic"

    initialize(root)

    assert (root / "index.md").is_file()
    assert not (root / "conclusions.md").exists()  # 结论页改为按需生成
    assert (root / "pages").is_dir()
    assert (root / ".draft/draft.json").read_bytes() == FINAL_MARKER_BYTES
    assert not (root / ".draft/operations").exists()
    assert not (root / ".draft/trash").exists()
    assert check_draft(root).errors == ()


def test_initialize_rejects_nonempty_directory(tmp_path: Path) -> None:
    root = tmp_path / "existing"
    root.mkdir()
    (root / "notes.md").write_text("keep", encoding="utf-8")

    with pytest.raises(DraftError, match="init.not_empty"):
        initialize(root)

    assert (root / "notes.md").read_text(encoding="utf-8") == "keep"


def test_initialize_rejects_file_target(tmp_path: Path) -> None:
    from draft.diagnostic_codes import RootCode

    root = tmp_path / "occupied"
    root.write_text("file", encoding="utf-8")

    with pytest.raises(DraftError, match=RootCode.INVALID.value):
        initialize(root)


def test_initialize_check_raise_removes_marker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """最终检查直接抛异常（而非返回错误报告）时 marker 也必须回滚（规格 §6）。"""

    def raising_check(root: Path) -> None:
        del root
        raise OSError("check failed")

    monkeypatch.setattr(lifecycle_module, "check_draft", raising_check)

    root = tmp_path / "new-topic"
    with pytest.raises(OSError, match="check failed"):
        initialize(root)

    assert not (root / ".draft/draft.json").exists()
    assert not (root / "index.md").exists()
    assert not (root / "pages").exists()
    assert not root.exists()


def test_initialize_marker_publish_failure_rolls_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """marker 耐久发布失败时，回滚协议不得留下看似成功的半初始化根。"""
    root = tmp_path / "new-topic"
    original = lifecycle_module.durable_write

    def fail_on_marker(root: Path, relative: Path, value: bytes) -> None:
        if relative.name == "draft.json":
            raise OSError("disk full")
        original(root, relative, value)

    monkeypatch.setattr(lifecycle_module, "durable_write", fail_on_marker)

    with pytest.raises(OSError, match="disk full"):
        initialize(root)

    assert not root.exists()


def test_initialize_check_failure_removes_marker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """最终检查失败（确定性失败）时 marker 必须回滚，不能留下半初始化根（规格 §6）。"""
    from draft.models import CheckIssue, CheckReport, IssueSeverity

    def failing_check(root: Path) -> CheckReport:
        del root
        return CheckReport(
            issues=(CheckIssue("test.injected", IssueSeverity.ERROR, Path("index.md"), None),)
        )

    monkeypatch.setattr(lifecycle_module, "check_draft", failing_check)

    root = tmp_path / "new-topic"
    with pytest.raises(DraftError, match="init.invalid_template"):
        initialize(root)

    assert not (root / ".draft/draft.json").exists()
    assert not (root / "index.md").exists()
    assert not (root / "pages").exists()
    assert not root.exists()


def test_initialize_finalize_crash_leaves_complete_registered_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """init 在「正式标记已写」后中断时，marker 是最后一项变更，根已是完整登记态。

    重跑 init 报告非空；不再存在临时标记清理路径（initialize 不经 provisional）。
    """
    root = tmp_path / "new-topic"
    _crash_initialize_after_final_marker(root, monkeypatch)
    monkeypatch.undo()

    final = root / ".draft/draft.json"
    assert final.read_bytes() == FINAL_MARKER_BYTES
    assert not (root / ".draft/draft.provisional.json").exists()

    # 中断现场：marker 已耐久发布 = 登记完成，普通命令可用且无恢复需求。
    assert check_draft(root).errors == ()

    # 重跑 init 撞到 init.not_empty。
    with pytest.raises(DraftError, match="init.not_empty"):
        initialize(root)


def test_initialize_accepts_empty_directory_and_keeps_it_on_later_use(
    tmp_path: Path,
) -> None:
    root = tmp_path / "empty"
    root.mkdir()

    initialize(root)

    index_text = (root / "index.md").read_text(encoding="utf-8")
    assert "# empty" in index_text
    assert "已关闭：纯导航页，不表达独立结论" in index_text
    assert "- [结论汇总](conclusions.md)" not in index_text
    assert not (root / "conclusions.md").exists()


def test_adopt_succeeds_on_fresh_init_candidate(tmp_path: Path) -> None:
    """真实 init --candidate 产物（无 .draft/operations、.draft/trash）上 adopt 必须成功。

    集成夹具 build_valid_candidate 预创建 operations/trash 目录，掩盖了
    首次创建 .draft/operations 改变 .draft 成员这一可解释变化。
    """
    from draft.lifecycle import adopt, initialize

    root = tmp_path / "candidate"
    initialize(root, root_state=RootState.CANDIDATE)

    adopt(root)

    assert (root / ".draft/draft.json").read_text(encoding="utf-8") == managed_marker_text(
        root_state=RootState.REGISTERED
    )
    assert not (root / ".draft/operation.lock").exists()


def test_adopt_registers_a_complete_candidate(tmp_path: Path) -> None:
    root = tmp_path / "candidate"
    build_valid_candidate(root)
    before = {
        path.relative_to(root): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file() and ".draft" not in path.parts
    }

    adopt(root)

    assert (root / ".draft/draft.json").read_bytes() == FINAL_MARKER_BYTES
    after = {
        path.relative_to(root): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file() and ".draft" not in path.parts
    }
    assert after == before
    assert check_draft(root).errors == ()


@pytest.mark.parametrize("adopt_first", [False, True])
def test_adopt_registered_root_succeeds_without_changes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], adopt_first: bool
) -> None:
    root = tmp_path / "registered"
    assert main(["init", *(["--candidate"] if adopt_first else []), str(root)]) == 0
    args = ["adopt", "--root", str(root), "--json"]
    if adopt_first:
        assert main(args) == 0
        assert json.loads(capsys.readouterr().out.splitlines()[-1]) == {
            "result_type": "adopt",
            "root": str(root),
        }
    # After registration, even unrelated broken Wiki content must not trigger a full check.
    (root / "pages/broken.md").write_text("# No managed metadata\n", encoding="utf-8")
    assert check_draft(root).errors
    before = snapshot_tree(root)
    paths = sorted(root.rglob("*"))
    capsys.readouterr()

    assert main(args) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload == {"result_type": "adopt", "root": str(root), "outcome": "no_change"}
    assert snapshot_tree(root) == before
    assert sorted(root.rglob("*")) == paths


@pytest.mark.parametrize("orphaned", [False, True])
def test_adopt_registered_root_does_not_mask_pending_recovery(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    orphaned: bool,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "root"
    if orphaned:
        initialize(root)
        (root / ".draft/operations" / ("f" * 32)).mkdir(parents=True)
    else:
        build_valid_candidate(root)
        _crash_during_adopt(root, monkeypatch, on_verify=False)
        assert (root / ".draft/draft.json").read_bytes() == FINAL_MARKER_BYTES
    before = snapshot_tree(root)
    paths = sorted(root.rglob("*"))
    capsys.readouterr()

    assert main(["adopt", "--root", str(root), "--json"]) == 3
    error = json.loads(capsys.readouterr().out)["error"]
    assert error["code"] == CheckCode.OPERATION_RECOVERY_REQUIRED.value
    assert snapshot_tree(root) == before
    assert sorted(root.rglob("*")) == paths


def test_adopt_registered_root_rejects_identity_change(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from draft import operations

    root = tmp_path / "root"
    other = tmp_path / "replacement"
    displaced = tmp_path / "displaced"
    initialize(root)
    initialize(other)
    observe = operations.require_settled_operation_state

    def observe_then_replace(path: Path) -> None:
        observe(path)
        root.rename(displaced)
        other.rename(root)

    monkeypatch.setattr(operations, "require_settled_operation_state", observe_then_replace)
    before = snapshot_tree(root)
    replacement = snapshot_tree(other)
    capsys.readouterr()

    assert main(["adopt", "--root", str(root), "--json"]) == 3
    error = json.loads(capsys.readouterr().out)["error"]
    assert error["code"] == OPERATION_EXTERNAL_CHANGE
    assert snapshot_tree(displaced) == before
    assert snapshot_tree(root) == replacement


def test_adopt_rejects_unmanaged_root(tmp_path: Path) -> None:
    """未受管目录（无 marker）不是候选：marker ENOENT 报 format.missing（round-15 H1）。

    adopt 不得把缺失改写为 adopt.invalid_candidate；不写任何内部状态。
    """
    root = tmp_path / "broken"
    root.mkdir()
    (root / "pages").mkdir()
    (root / "index.md").write_text("# 主题\n\n> 状态：`进行中`\n", encoding="utf-8")
    before = (root / "index.md").read_bytes()

    from draft.diagnostic_codes import CheckCode

    with pytest.raises(DraftError, match=CheckCode.FORMAT_MISSING.value):
        adopt(root)

    assert (root / "index.md").read_bytes() == before
    assert not (root / ".draft").exists()


def test_adopt_marker_identity_read_eio_is_stable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """adopt marker 身份读取 EIO：format.invalid @ marker，无锁、无 operation（round-15 H1）。

    修复前 final_marker.is_file()/read_bytes() 会原样泄漏 OSError；snapshot 读取器把
    EACCES/EIO 稳定映射 format.invalid，且不写任何内部状态。
    """
    import os

    root = tmp_path / "candidate"
    build_valid_candidate(root)
    marker = root / ".draft/draft.json"
    before = snapshot_tree(root)
    real_lstat = os.lstat

    def fail_marker_lstat(path: str | bytes | os.PathLike[str], *args: object) -> object:
        if os.fspath(path) == os.fspath(marker):
            raise OSError(5, "Input/output error")
        return real_lstat(path, *args)

    monkeypatch.setattr(os, "lstat", fail_marker_lstat)

    from draft.diagnostic_codes import CheckCode

    with pytest.raises(DraftError, match=CheckCode.FORMAT_INVALID.value):
        adopt(root)
    monkeypatch.undo()

    assert snapshot_tree(root) == before
    assert not (root / ".draft/operation.lock").exists()
    assert not (root / ".draft/operations").exists()


def test_adopt_marker_bytes_read_eio_is_stable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """adopt marker bytes 读取 EIO：format.invalid @ marker，无锁、无 operation（round-15 H1）。

    修复前 final_marker.read_bytes() 原样泄漏 OSError(5)；修复后普通 I/O 失败稳定失败。
    """
    root = tmp_path / "candidate"
    build_valid_candidate(root)
    marker = root / ".draft/draft.json"
    before = snapshot_tree(root)
    real_read_bytes = Path.read_bytes

    def fail_marker_read(self: Path) -> bytes:
        if self == marker:
            raise OSError(5, "Input/output error")
        return real_read_bytes(self)

    monkeypatch.setattr(Path, "read_bytes", fail_marker_read)

    from draft.diagnostic_codes import CheckCode

    with pytest.raises(DraftError, match=CheckCode.FORMAT_INVALID.value):
        adopt(root)
    monkeypatch.undo()

    assert snapshot_tree(root) == before
    assert not (root / ".draft/operation.lock").exists()
    assert not (root / ".draft/operations").exists()


def test_adopt_rejects_non_regular_marker_without_writes(
    tmp_path: Path,
) -> None:
    """marker 是目录：adopt 报 format.invalid，无锁、无 operation（round-15 H1）。"""
    from draft.diagnostic_codes import CheckCode

    root = tmp_path / "candidate"
    build_valid_candidate(root)
    marker = root / ".draft/draft.json"
    marker.unlink()
    marker.mkdir()
    before = snapshot_tree(root)

    with pytest.raises(DraftError, match=CheckCode.FORMAT_INVALID.value):
        adopt(root)

    assert snapshot_tree(root) == before
    assert not (root / ".draft/operation.lock").exists()
    assert not (root / ".draft/operations").exists()


def test_adopt_rejects_marker_symlink_without_writes(
    tmp_path: Path,
) -> None:
    """marker 是 symlink：adopt 报 path.symlink_escape，无锁、无 operation（round-15 H1）。"""
    from draft.diagnostic_codes import CheckCode

    root = tmp_path / "candidate"
    build_valid_candidate(root)
    marker = root / ".draft/draft.json"
    marker.rename(marker.with_suffix(".json.real"))
    marker.symlink_to(marker.with_suffix(".json.real"))
    before = snapshot_tree(root)

    with pytest.raises(DraftError, match=CheckCode.PATH_SYMLINK_ESCAPE.value):
        adopt(root)

    assert snapshot_tree(root) == before
    assert not (root / ".draft/operation.lock").exists()
    assert not (root / ".draft/operations").exists()


def test_adopt_rejects_unknown_marker_version_without_writes(
    tmp_path: Path,
) -> None:
    """marker 版本未知整数：adopt 报 format.unsupported，无锁、无 operation（round-15 H1）。"""
    import json

    from draft.diagnostic_codes import CheckCode

    root = tmp_path / "candidate"
    build_valid_candidate(root)
    marker = root / ".draft/draft.json"
    data = json.loads(marker.read_text(encoding="utf-8"))
    data["format_version"] = 2
    marker.write_text(json.dumps(data), encoding="utf-8")
    before = snapshot_tree(root)

    with pytest.raises(DraftError, match=CheckCode.FORMAT_UNSUPPORTED.value):
        adopt(root)

    assert snapshot_tree(root) == before
    assert not (root / ".draft/operation.lock").exists()
    assert not (root / ".draft/operations").exists()


def test_adopt_snapshot_switch_candidate_to_registered_rejects(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """adopt snapshot 后 live marker 切成 registered：锁内观察拒绝（round-15 H1）。

    通过真实 candidate 根 + 受接口约束的 draft.graph.read_marker_snapshot 替身注入
    snapshot 后切换；adopt 不得形成 before==after journal，marker 保持外部切换后的
    registered，本次准备日志按既有冲突协议终态化且锁释放。
    """
    import draft.graph as graph_module
    from draft.graph import MARKER_PATH, MarkerSnapshot

    root = tmp_path / "candidate"
    build_valid_candidate(root)
    registered_bytes = managed_marker_text(root_state=RootState.REGISTERED).encode("utf-8")

    real_snapshot = graph_module.read_marker_snapshot
    fired = False

    def snapshot_then_switch(path: Path) -> MarkerSnapshot:
        nonlocal fired
        snapshot = real_snapshot(path)
        if not fired:
            fired = True
            (path / MARKER_PATH).write_bytes(registered_bytes)
        return snapshot

    monkeypatch.setattr(graph_module, "read_marker_snapshot", snapshot_then_switch)

    with pytest.raises(DraftError, match="operation.external_change"):
        adopt(root)

    assert (root / ".draft/draft.json").read_bytes() == registered_bytes
    assert not (root / ".draft/operation.lock").exists()
    # 本次 adopt 准备日志按既有冲突协议安全终态化（rolled_back），无未终态活动操作。
    ops = root / ".draft/operations"
    if ops.exists():
        for journal_dir in ops.iterdir():
            raw = json.loads((journal_dir / "journal.json").read_text(encoding="utf-8"))
            assert raw["phase"] in ("rolled_back", "completed")


def test_adopt_rejects_malformed_candidate_without_writes(tmp_path: Path) -> None:
    root = tmp_path / "broken"
    build_valid_candidate(root)
    (root / "index.md").write_text("# 主题\n", encoding="utf-8")
    before = (root / "index.md").read_bytes()

    with pytest.raises(DraftError, match="adopt.invalid_candidate"):
        adopt(root)

    # 失败不改写 marker：根仍为候选，可修复后重试。
    assert (root / "index.md").read_bytes() == before
    assert (root / ".draft/draft.json").read_text(encoding="utf-8") == managed_marker_text(
        root_state=RootState.CANDIDATE
    )


def test_adopt_rejects_candidate_with_lock(tmp_path: Path) -> None:
    root = tmp_path / "locked"
    build_valid_candidate(root)
    (root / ".draft/operation.lock").write_text(
        '{"operation_id":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"}\n', encoding="utf-8"
    )

    with pytest.raises(DraftError, match="adopt.locked"):
        adopt(root)

    assert (root / ".draft/draft.json").is_file()


def test_adopt_rejects_concurrent_page_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """锁内观察复核发现页面并发变化时不应用 marker 变更，根保持候选。"""
    import draft.operations as ops_module

    root = tmp_path / "candidate"
    build_valid_candidate(root)
    from draft.operations import Journal

    original_verify = ops_module._verify_plan_observations  # pyright: ignore[reportPrivateUsage]

    def verify_then_edit(root_path: Path, journal: Journal) -> None:
        index = root / "index.md"
        index.write_text(index.read_text(encoding="utf-8") + "\n并发补充。\n", encoding="utf-8")
        original_verify(root_path, journal)

    monkeypatch.setattr(ops_module, "_verify_plan_observations", verify_then_edit)

    with pytest.raises(DraftError, match="operation.external_change"):
        adopt(root)

    assert (root / ".draft/draft.json").read_text(encoding="utf-8") == managed_marker_text(
        root_state=RootState.CANDIDATE
    )
    assert "并发补充" in (root / "index.md").read_text(encoding="utf-8")


def test_adopt_observations_cover_pre_existing_internal_protocol_files(
    tmp_path: Path,
) -> None:
    """adopt 观察清单必须纳入既有操作日志与权威删除包（规格 §12.1）。"""
    from draft.graph import load_graph_tolerant, read_marker_snapshot
    from draft.observations import graph_observations, internal_protocol_observations

    root = tmp_path / "candidate"
    build_valid_candidate(root)
    # 既有终态操作日志与权威删除包。
    journal_dir = root / ".draft/operations" / ("b" * 32)
    journal_dir.mkdir(parents=True)
    (journal_dir / "journal.json").write_text("{}", encoding="utf-8")
    package = root / ".draft/trash/outgoing" / ("c" * 32) / "package.json"
    package.parent.mkdir(parents=True)
    package.write_text('{"version":1}\n', encoding="utf-8")

    graph = load_graph_tolerant(root).graph
    manifest = internal_protocol_observations(graph)
    merged = graph_observations(graph, marker=read_marker_snapshot(root)).entries + manifest.entries

    assert Path(".draft/operations") / ("b" * 32) / "journal.json" in {
        entry.path for entry in merged
    }
    assert Path(".draft/trash/outgoing") / ("c" * 32) / "package.json" in {
        entry.path for entry in merged
    }
    # marker 由 graph_observations 的 snapshot 恰好提供一项，internal_protocol_observations
    # 已跳过 MARKER_PATH（round-15 H1）：合并后不得出现重复 marker 观察。
    marker_entries = [entry for entry in merged if entry.path == Path(".draft/draft.json")]
    assert len(marker_entries) == 1


def test_adopt_rejects_concurrent_internal_protocol_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """adopt 锁内复核发现内部协议文件并发变化时不应用 marker 变更（规格 §12.1）。"""
    from datetime import UTC, datetime

    import draft.operations as ops_module
    from draft.trash import trash_page
    from tests.integration.support import add_valid_child

    root = tmp_path / "candidate"
    build_valid_candidate(root)
    # 建立合法持有中的权威删除包：trash 一个候选页（orphan 包会被 check 拒绝）。
    add_valid_child(root, Path("pages/obsolete.md"))
    pending = trash_page(root, Path("pages/obsolete.md"), now=datetime(2026, 7, 21, 12, tzinfo=UTC))
    package = root / ".draft/trash/outgoing" / pending.operation_id / "package.json"
    assert package.is_file()

    from draft.operations import Journal

    original_verify = ops_module._verify_plan_observations  # pyright: ignore[reportPrivateUsage]

    def verify_then_edit(root_path: Path, journal: Journal) -> None:
        package.write_text(
            package.read_text(encoding="utf-8") + "\n// 外部修改\n", encoding="utf-8"
        )
        original_verify(root_path, journal)

    monkeypatch.setattr(ops_module, "_verify_plan_observations", verify_then_edit)

    with pytest.raises(DraftError, match="operation.external_change"):
        adopt(root)

    assert (root / ".draft/draft.json").read_text(encoding="utf-8") == managed_marker_text(
        root_state=RootState.CANDIDATE
    )


def _crash_during_adopt(root: Path, monkeypatch: pytest.MonkeyPatch, *, on_verify: bool) -> None:
    """在 adopt 执行期注入进程级中断：before marker 应用时或 marker 应用后。"""
    import draft.operations as ops_module

    if on_verify:

        def crash_before_apply(path: Path, target: Path, content: bytes, **kwargs: object) -> None:
            raise SimulatedCrash

        monkeypatch.setattr(ops_module, "_apply_write", crash_before_apply)
    else:

        def crash_before_finalize(*args: object, **kwargs: object) -> object:
            raise SimulatedCrash

        monkeypatch.setattr(ops_module, "_validate_and_complete", crash_before_finalize)
    with pytest.raises(SimulatedCrash):
        adopt(root)
    monkeypatch.undo()


def test_adopt_crash_before_marker_is_forwarded_by_recover(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """marker 仍是 before 时崩溃：recover 复核观察未变后前向完成登记。"""
    from draft.trash_lifecycle import recover_interrupted_operations

    root = tmp_path / "candidate"
    build_valid_candidate(root)
    _crash_during_adopt(root, monkeypatch, on_verify=True)

    # 锁、日志与 candidate marker 仍保留，普通命令要求恢复。
    from draft.operations import read_lock

    assert read_lock(root) is not None
    assert (root / ".draft/draft.json").read_text(encoding="utf-8") == managed_marker_text(
        root_state=RootState.CANDIDATE
    )

    recover_interrupted_operations(root)

    assert (root / ".draft/draft.json").read_bytes() == FINAL_MARKER_BYTES
    assert check_draft(root).errors == ()


def test_adopt_recover_with_observation_change_raises_external_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """adopt 在 marker 写入前崩溃、恢复时观察已变：安全回滚后必须抛 external_change，
    不能把"已放弃 adopt"报告为恢复成功（规格 §12.2 外部变化分区）。"""
    from draft.operations import operation_journal_path, read_journal, read_lock
    from draft.trash_lifecycle import recover_interrupted_operations

    root = tmp_path / "candidate"
    build_valid_candidate(root)
    _crash_during_adopt(root, monkeypatch, on_verify=True)
    adopt_id = read_lock(root)
    assert adopt_id is not None
    # 外部编辑一个被观察页面。
    index = root / "index.md"
    index.write_text(index.read_text(encoding="utf-8") + "\n并发修改。\n", encoding="utf-8")

    with pytest.raises(DraftError, match="operation.external_change"):
        recover_interrupted_operations(root)

    # 已安全放弃：marker 仍 candidate、外部修改保留、日志终态化、锁释放。
    assert (root / ".draft/draft.json").read_text(encoding="utf-8") == managed_marker_text(
        root_state=RootState.CANDIDATE
    )
    assert "并发修改" in (root / "index.md").read_text(encoding="utf-8")
    journal = read_journal(operation_journal_path(root, adopt_id))
    assert journal.phase is OperationPhase.ROLLED_BACK
    assert read_lock(root) is None


def test_adopt_recover_rejects_intruder_in_created_operations_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """adopt 首次创建 .draft/operations 后，目录内混入未指定条目时恢复必须失败关闭。

    回归 P1：计划期 .draft/operations 不存在、没有观察基线；若恢复不验证该新
    目录内部，外部文件会被静默吸收并前向完成登记（规格 §12.2 外部变化分区）。
    """
    from draft.operations import operation_journal_path, read_journal, read_lock
    from draft.trash_lifecycle import recover_interrupted_operations

    root = tmp_path / "candidate"
    # 默认最小根：.draft/operations 由本次 adopt 首次创建。
    build_valid_candidate(root)
    _crash_during_adopt(root, monkeypatch, on_verify=True)
    adopt_id = read_lock(root)
    assert adopt_id is not None
    assert (root / ".draft/operations").is_dir()

    # 外部向本操作新建的内部协议目录注入未指定文件。
    (root / ".draft/operations/intruder.json").write_text("x", encoding="utf-8")

    with pytest.raises(DraftError, match=CheckCode.OPERATION_INCONSISTENT_STATE.value):
        recover_interrupted_operations(root)

    # 分类失败关闭：外部文件、marker、journal 和锁全部保留。
    assert (root / ".draft/operations/intruder.json").is_file()
    assert (root / ".draft/draft.json").read_text(encoding="utf-8") == managed_marker_text(
        root_state=RootState.CANDIDATE
    )
    journal = read_journal(operation_journal_path(root, adopt_id))
    assert journal.phase is OperationPhase.APPLYING
    assert read_lock(root) == adopt_id


def test_adopt_crash_after_marker_never_rolls_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """marker 已是 after 时崩溃：recover 只完成提交与清理，绝不回滚根身份。"""
    from draft.trash_lifecycle import recover_interrupted_operations

    root = tmp_path / "candidate"
    build_valid_candidate(root)
    _crash_during_adopt(root, monkeypatch, on_verify=False)

    # marker 已登记，但日志提交未完成（锁仍在）。
    from draft.operations import read_lock

    assert read_lock(root) is not None
    assert (root / ".draft/draft.json").read_bytes() == FINAL_MARKER_BYTES

    recover_interrupted_operations(root)

    assert (root / ".draft/draft.json").read_bytes() == FINAL_MARKER_BYTES
    assert check_draft(root).errors == ()


def test_yaml_registration_requires_opt_in_after_reopening(tmp_path: Path) -> None:
    from draft.graph import WikiPageProtocol, marker_bytes, read_marker_snapshot

    root = tmp_path / "yaml"
    internal = root / ".draft"
    internal.mkdir(parents=True)
    encoded = marker_bytes(RootState.REGISTERED, protocol=WikiPageProtocol.YAML)
    path = internal / "draft.json"
    path.write_bytes(encoded)

    opted_in = read_marker_snapshot(root, allow_yaml=True)
    assert opted_in.state.page_protocol is WikiPageProtocol.YAML
    assert opted_in.raw_bytes == encoded

    with pytest.raises(DraftError) as error:
        read_marker_snapshot(root)
    assert error.value.code == CheckCode.FORMAT_UNSUPPORTED.value
    assert path.read_bytes() == encoded


@pytest.mark.parametrize("command", ["check", "recover"])
def test_existing_cli_does_not_treat_reserved_yaml_root_as_legacy(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], command: str
) -> None:
    from draft.graph import WikiPageProtocol, marker_bytes

    root = tmp_path / "yaml"
    internal = root / ".draft"
    internal.mkdir(parents=True)
    (internal / "draft.json").write_bytes(
        marker_bytes(RootState.REGISTERED, protocol=WikiPageProtocol.YAML)
    )
    (root / "index.md").write_text("---\nstatus: closed\n---\n# 标题\n", encoding="utf-8")
    before = snapshot_tree(root)

    assert main([command, "--root", str(root), "--json"]) != 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["error"]["code"] == CheckCode.FORMAT_UNSUPPORTED.value
    assert snapshot_tree(root) == before


def test_known_yaml_registration_cannot_fall_back_to_reading_legacy_pages(tmp_path: Path) -> None:
    from draft.graph import WikiPageProtocol, load_graph, marker_bytes, read_marker_snapshot

    root = tmp_path / "yaml"
    initialize(root)
    path = root / ".draft/draft.json"
    path.write_bytes(marker_bytes(RootState.REGISTERED, protocol=WikiPageProtocol.YAML))
    state = read_marker_snapshot(root, allow_yaml=True).state
    before = snapshot_tree(root)

    with pytest.raises(DraftError) as error:
        load_graph(root, marker_state=state)

    assert error.value.code == CheckCode.PAGE_FRONTMATTER_INVALID.value
    assert snapshot_tree(root) == before


def test_yaml_graph_uses_header_relations_without_treating_them_as_body_links(
    tmp_path: Path,
) -> None:
    from draft.graph import WikiPageProtocol, load_graph, marker_bytes, read_marker_snapshot
    from draft.query import load_registered_page
    from draft.vocabulary import RelationCode

    root = tmp_path / "yaml"
    initialize(root)
    (root / ".draft/draft.json").write_bytes(
        marker_bytes(RootState.REGISTERED, protocol=WikiPageProtocol.YAML)
    )
    (root / "index.md").write_text(
        "---\nstatus: closed\nnote: 仅用于导航\n---\n# 入口\n\n"
        "## 子主题\n\n- [甲](pages/a.md)\n- [乙](pages/b.md)\n",
        encoding="utf-8",
    )
    (root / "pages/a.md").write_text(
        "---\nstatus: proposed\nparent: index.md\n"
        'note: "[不进入正文](omitted.md)"\nrelations:\n'
        "  - type: depends_on\n    target: pages/b.md\n---\n# 甲\n",
        encoding="utf-8",
    )
    (root / "pages/b.md").write_text(
        "---\nstatus: proposed\nparent: index.md\n---\n# 乙\n", encoding="utf-8"
    )
    state = read_marker_snapshot(root, allow_yaml=True).state

    graph = load_graph(root, marker_state=state)

    assert graph.parents[Path("pages/a.md")] == Path("index.md")
    assert graph.children[Path("index.md")] == (Path("pages/a.md"), Path("pages/b.md"))
    assert graph.relations[RelationCode.DEPENDS_ON] == (
        (Path("pages/a.md"), Path("pages/b.md"), 6),
    )
    assert graph.body_resources[Path("pages/a.md")] == ()
    assert graph.inbound_links[Path("pages/b.md")][0][0] == Path("index.md")
    assert len(graph.inbound_links[Path("pages/b.md")]) == 1
    single = load_registered_page(root, Path("pages/a.md"), marker_state=state)
    assert single.document == graph.pages[Path("pages/a.md")]
    assert single.relations[RelationCode.DEPENDS_ON] == graph.relations[RelationCode.DEPENDS_ON]
    assert single.body_resources == graph.body_resources[Path("pages/a.md")]


def test_yaml_create_plan_writes_yaml_and_preserves_the_existing_parent_header(
    tmp_path: Path,
) -> None:
    from draft.graph import WikiPageProtocol, load_graph, marker_bytes, read_marker_snapshot
    from draft.observations import graph_observations
    from draft.operations import execute_plan
    from draft.page_create import plan_create_page
    from draft.vocabulary import StatusCode
    from draft.yaml_page_io import read_yaml_page

    root = tmp_path / "yaml"
    initialize(root)
    (root / ".draft/draft.json").write_bytes(
        marker_bytes(RootState.REGISTERED, protocol=WikiPageProtocol.YAML)
    )
    header = '---\nstatus: closed\nnote: "## 子主题"\n---\n'
    (root / "index.md").write_text(header + "# 入口\n\n## 子主题\n", encoding="utf-8")
    state = read_marker_snapshot(root, allow_yaml=True).state
    graph = load_graph(root, marker_state=state)
    path = Path("pages/new.md")
    title = "新页 <文字> &amp;"

    plan = plan_create_page(
        graph,
        path,
        title=title,
        status=StatusCode.PROPOSED,
        root_state=state.root_state,
        observations=graph_observations(graph, marker=read_marker_snapshot(root, allow_yaml=True)),
    )

    contents = {
        mutation.path: mutation.content.decode("utf-8")
        for mutation in plan.mutations
        if mutation.content is not None
    }
    child = read_yaml_page(path, contents[path])
    assert child.title == title
    assert child.metadata is not None and child.metadata.parent == Path("index.md")
    assert contents[Path("index.md")].startswith(header)
    parent = read_yaml_page(Path("index.md"), contents[Path("index.md")])
    assert [link.destination for link in parent.links] == ["pages/new.md"]
    assert not (root / path).exists()
    assert execute_plan(plan).phase is OperationPhase.COMPLETED
    assert (root / path).read_text() == contents[path]


@pytest.mark.parametrize(
    "kind, interrupted",
    [("challenges", False), ("supersedes", False), ("depends_on", False), ("challenges", True)],
)
def test_yaml_relation_plan_writes_and_removes_the_expected_pair(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str, interrupted: bool
) -> None:
    from draft import operation_facts
    from draft.graph import WikiPageProtocol, load_graph, marker_bytes, read_marker_snapshot
    from draft.observations import graph_observations
    from draft.operation_facts import OperationFacts
    from draft.operations import DurabilityStep, durability_observer_scope, execute_plan
    from draft.page_metadata import plan_add_relation, plan_remove_relation
    from draft.vocabulary import EditableRelationCode, RelationCode, StatusCode
    from draft.yaml_page_io import read_yaml_page

    root = tmp_path / "yaml"
    initialize(root)
    (root / ".draft/draft.json").write_bytes(
        marker_bytes(RootState.REGISTERED, protocol=WikiPageProtocol.YAML)
    )
    (root / "index.md").write_text(
        "---\nstatus: closed\nnote: 导航\n---\n# 入口\n\n## 子主题\n"
        "- [甲](pages/a.md)\n- [乙](pages/b.md)\n",
        encoding="utf-8",
    )
    source, target = Path("pages/a.md"), Path("pages/b.md")
    bodies = {source: "# 甲\n\n原始正文  \r\n", target: "# 乙\n\n另一个正文\n"}
    for path, body in bodies.items():
        (root / path).write_bytes(
            ("---\nstatus: confirmed\nparent: index.md\n---\n" + body).encode()
        )

    def facts(path: Path, **options: object) -> OperationFacts:
        assert path == root
        marker = read_marker_snapshot(root, allow_yaml=True)
        graph = load_graph(root, marker_state=marker.state)
        return OperationFacts(graph, marker, (), graph_observations(graph, marker=marker))

    monkeypatch.setattr(operation_facts, "load_operation_facts", facts)
    code = EditableRelationCode(kind)
    plan = plan_add_relation(root, source, code, target)
    assert {mutation.path for mutation in plan.mutations} == (
        {source} if kind == "depends_on" else {source, target}
    )
    for mutation in plan.mutations:
        assert mutation.content is not None
        proposed = read_yaml_page(mutation.path, mutation.content.decode())
        assert proposed.body == bodies[mutation.path]
        assert proposed.metadata is not None
        expected_id = (
            RelationCode(kind)
            if mutation.path == source
            else (
                RelationCode.CHALLENGED_BY if kind == "challenges" else RelationCode.SUPERSEDED_BY
            )
        )
        assert [(rel.code, rel.target) for rel in proposed.metadata.relations] == [
            (expected_id, target if mutation.path == source else source)
        ]
    if not interrupted:
        assert execute_plan(plan).phase is OperationPhase.COMPLETED
    else:
        import subprocess
        import sys

        expected_source = next(m.content for m in plan.mutations if m.path == source)
        target_before = (root / target).read_bytes()

        class AfterFirstPage:
            def checkpoint(self, step: DurabilityStep) -> None:
                if (
                    step is DurabilityStep.JOURNAL_WRITE
                    and (root / source).read_bytes() == expected_source
                ):
                    raise SimulatedCrash()

        with pytest.raises(SimulatedCrash), durability_observer_scope(AfterFirstPage()):
            execute_plan(plan)
        assert (root / source).read_bytes() == expected_source
        assert (root / target).read_bytes() == target_before
        recover_command = [
            sys.executable,
            "-c",
            "from pathlib import Path; import sys; "
            "from draft.trash_lifecycle import recover_interrupted_operations as recover; "
            "print(len(recover(Path(sys.argv[1]))))",
            str(root),
        ]
        registration = root / ".draft/draft.json"
        yaml_registration = registration.read_bytes()
        registration.write_bytes(marker_bytes(RootState.REGISTERED))
        denied = subprocess.run(
            recover_command, cwd=tmp_path, capture_output=True, text=True, timeout=20
        )
        assert denied.returncode != 0 and "operation.external_change" in denied.stderr
        assert (root / source).read_bytes() == expected_source
        assert (root / target).read_bytes() == target_before
        registration.write_bytes(yaml_registration)
        assert (
            subprocess.check_output(recover_command, cwd=tmp_path, text=True, timeout=20).strip()
            == "1"
        )
        assert (
            subprocess.check_output(recover_command, cwd=tmp_path, text=True, timeout=20).strip()
            == "0"
        )
    for mutation in plan.mutations:
        assert (root / mutation.path).read_bytes() == mutation.content
    assert not plan_add_relation(root, source, code, target).mutations
    if kind == "supersedes":
        assert facts(root).graph.pages[target].status.code is StatusCode.SUPERSEDED
    undo = plan_remove_relation(
        root,
        source,
        code,
        target,
        **({"restored_status": StatusCode.CONFIRMED} if kind == "supersedes" else {}),
    )
    assert {m.path for m in undo.mutations} == {m.path for m in plan.mutations}
    for mutation in undo.mutations:
        assert mutation.content is not None
        proposed = read_yaml_page(mutation.path, mutation.content.decode())
        assert proposed.body == bodies[mutation.path]
        assert proposed.metadata is not None and not proposed.metadata.relations
        assert proposed.metadata.status.code is StatusCode.CONFIRMED
    assert execute_plan(undo).phase is OperationPhase.COMPLETED
    for mutation in undo.mutations:
        assert (root / mutation.path).read_bytes() == mutation.content


def test_yaml_move_rewrites_parent_relations_and_body_links_together(tmp_path: Path) -> None:
    from draft.graph import WikiPageProtocol, load_graph, marker_bytes, read_marker_snapshot
    from draft.observations import graph_observations
    from draft.operations import execute_plan
    from draft.structure import plan_move
    from draft.vocabulary import RelationCode
    from draft.yaml_page_io import read_yaml_page

    root = tmp_path / "yaml"
    initialize(root)
    (root / ".draft/draft.json").write_bytes(
        marker_bytes(RootState.REGISTERED, protocol=WikiPageProtocol.YAML)
    )
    documents = {
        "index.md": (
            "---\nstatus: closed\nnote: 导航\n---\n# 入口\n\n## 子主题\n"
            "- [甲](pages/a.md)\n- [乙](pages/b.md)\n- [分区](pages/section/index.md)\n"
        ),
        "pages/a.md": "---\nstatus: confirmed\nparent: index.md\n---\n# 甲\n\n正文\n",
        "pages/b.md": (
            "---\nstatus: confirmed\nparent: index.md\nrelations:\n"
            "  - type: depends_on\n    target: pages/a.md\n"
            'note: "这里的 a.md 是原话"\n---\n# 乙\n\n[甲](a.md)\n'
        ),
        "pages/section/index.md": (
            "---\nstatus: closed\nparent: index.md\nnote: 导航\n---\n"
            "# 分区\n\n## 子主题\n- [原子页](child.md)\n"
        ),
        "pages/section/child.md": (
            "---\nstatus: confirmed\nparent: pages/section/index.md\n---\n# 原子页\n"
        ),
    }
    for path, text in documents.items():
        destination = root / path
        destination.parent.mkdir(exist_ok=True, parents=True)
        destination.write_bytes(text.encode())
    marker = read_marker_snapshot(root, allow_yaml=True)
    graph = load_graph(root, marker_state=marker.state)
    source, target = Path("pages/a.md"), Path("pages/section/a.md")
    b = Path("pages/b.md")
    plan = plan_move(
        graph,
        source,
        target,
        marker=marker,
        observations=graph_observations(graph, marker=marker),
    )
    assert {m.path for m in plan.mutations}.issuperset(
        {source, target, b, Path("index.md"), Path("pages/section/index.md")}
    )
    assert execute_plan(plan).phase is OperationPhase.COMPLETED
    assert not (root / source).exists()
    moved = read_yaml_page(target, (root / target).read_text())
    assert moved.metadata is not None and moved.metadata.parent == Path("pages/section/index.md")
    assert moved.body == "# 甲\n\n正文\n"
    related = read_yaml_page(b, (root / b).read_text())
    assert related.metadata is not None and related.metadata.note == "这里的 a.md 是原话"
    assert [(rel.code, rel.target) for rel in related.metadata.relations] == [
        (RelationCode.DEPENDS_ON, target)
    ]
    assert [link.destination for link in related.links] == ["section/a.md"]
    new = load_graph(root, marker_state=marker.state)
    assert target in new.children[Path("pages/section/index.md")]
    assert source not in new.children[Path("index.md")]


@pytest.mark.parametrize("collapsed, interrupted", [(False, False), (True, False), (True, True)])
def test_yaml_trash_restore_keeps_document_and_reverses_hub_remap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, collapsed: bool, interrupted: bool
) -> None:
    from draft import operation_facts
    from draft.graph import WikiPageProtocol, load_graph, marker_bytes, read_marker_snapshot
    from draft.observations import graph_observations
    from draft.operation_facts import OperationFacts
    from draft.operations import DurabilityStep, durability_observer_scope
    from draft.trash import restore_retained_trash, trash_page
    from draft.vocabulary import RelationCode

    root = tmp_path / "yaml"
    initialize(root)
    (root / ".draft/draft.json").write_bytes(
        marker_bytes(RootState.REGISTERED, protocol=WikiPageProtocol.YAML)
    )
    hub = Path("pages/group/index.md")
    leaf = Path("pages/group.md")
    page = Path("pages/group/a.md") if collapsed else Path("pages/a.md")
    parent = hub if collapsed else Path("index.md")
    ref = Path("pages/reference.md")
    item = "- [分区](pages/group/index.md)" if collapsed else "- [甲](pages/a.md)"
    documents = {
        Path("index.md"): (
            "---\nstatus: closed\nnote: 导航\n---\n# 入口\n\n## 子主题\n"
            f"{item}\n- [引用](pages/reference.md)\n"
        ),
        page: (
            f"---\r\nstatus: confirmed\r\nparent: {parent.as_posix()}\r\n---\r\n# 甲\r\n正文  \r\n"
        ),
        ref: (
            "---\nstatus: confirmed\nparent: index.md\n"
            + (
                "relations:\n  - type: depends_on\n    target: pages/group/index.md\n"
                if collapsed
                else ""
            )
            + "---\n# 引用\n"
            + ("[分区](group/index.md)\n" if collapsed else "正文\n")
        ),
    }
    if collapsed:
        documents[hub] = (
            "---\r\nstatus: confirmed\r\nparent: index.md\r\n---\r\n# 分区\r\n\r\n"
            "```markdown\r\n## 子主题\r\n```\r\n\r\n## 子主题\r\n- [甲](a.md)\r\n"
            "\r\n## 附录\r\n原正文。\r\n"
        )
    for path, text in documents.items():
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(text.encode())

    def read_facts(path: Path, **options: object) -> OperationFacts:
        assert path == root
        state = read_marker_snapshot(root, allow_yaml=True)
        view = load_graph(root, marker_state=state.state)
        return OperationFacts(view, state, (), graph_observations(view, marker=state))

    monkeypatch.setattr(operation_facts, "load_operation_facts", read_facts)
    gone = trash_page(root, page)
    assert gone.phase is OperationPhase.TRASH_RETAINED and not (root / page).exists()
    if collapsed:
        assert not (root / hub).exists() and (root / leaf).exists()
        assert read_facts(root).graph.relations[RelationCode.DEPENDS_ON][0][1] == leaf
        collapsed_bytes = (root / leaf).read_bytes()
        assert (
            collapsed_bytes == documents[hub].replace("## 子主题\r\n- [甲](a.md)\r\n", "").encode()
        )
    marker = read_facts(root).marker
    if interrupted:
        import subprocess
        import sys

        class PageRestored:
            def checkpoint(self, step: DurabilityStep) -> None:
                if step is DurabilityStep.JOURNAL_WRITE and (root / page).is_file():
                    raise SimulatedCrash()

        with pytest.raises(SimulatedCrash), durability_observer_scope(PageRestored()):
            restore_retained_trash(root, gone.operation_id, marker=marker)
        recover_command = [
            sys.executable,
            "-c",
            "from pathlib import Path; import sys; "
            "from draft.trash_lifecycle import recover_interrupted_operations as recover; "
            "print(len(recover(Path(sys.argv[1]))))",
            str(root),
        ]
        before = snapshot_tree(root)
        registration = root / ".draft/draft.json"
        registration.write_bytes(marker_bytes(RootState.REGISTERED))
        rejected = subprocess.run(
            recover_command, cwd=tmp_path, capture_output=True, text=True, timeout=20
        )
        assert rejected.returncode != 0 and "operation.external_change" in rejected.stderr
        registration.write_bytes(marker.raw_bytes)
        assert snapshot_tree(root) == before
        assert (
            subprocess.check_output(recover_command, cwd=tmp_path, text=True, timeout=20).strip()
            == "1"
        )
        assert (
            subprocess.check_output(recover_command, cwd=tmp_path, text=True, timeout=20).strip()
            == "0"
        )
    else:
        restored = restore_retained_trash(root, gone.operation_id, marker=marker)
        assert restored.phase is OperationPhase.COMPLETED
    assert (root / page).read_bytes() == documents[page].encode()
    graph = read_facts(root).graph
    assert graph.parents[page] == parent
    if collapsed:
        assert not (root / leaf).exists() and (root / hub).exists()
        assert graph.relations[RelationCode.DEPENDS_ON][0][1] == hub
        assert graph.body_resources[ref][0].link.destination == "group/index.md"
        recovered_hub = (root / hub).read_bytes()
        assert "```markdown\r\n## 子主题\r\n```".encode() in recovered_hub
        assert "## 附录\r\n原正文。\r\n".encode() in recovered_hub
        assert graph.children[hub] == (page,)


def test_yaml_conclusions_publish_repair_and_move_in_one_protocol(
    tmp_path: Path,
) -> None:
    from draft.checker import check_draft
    from draft.conclusions import plan_generation, render_yaml_conclusions
    from draft.graph import WikiPageProtocol, load_graph, marker_bytes, read_marker_snapshot
    from draft.observations import graph_observations
    from draft.operations import execute_plan
    from draft.structure import plan_move
    from draft.vocabulary import StatusCode
    from draft.yaml_page_io import read_yaml_page

    root = tmp_path / "yaml"
    initialize(root)
    (root / ".draft/draft.json").write_bytes(
        marker_bytes(RootState.REGISTERED, protocol=WikiPageProtocol.YAML)
    )
    (root / "index.md").write_text(
        "---\nstatus: closed\nnote: 导航\n---\n# 入口\n\n"
        "## 子主题\n"
        "- [先确认](pages/first.md)\n- [结论](pages/result.md)\n"
        "- [来源甲](pages/a.md)\n- [来源乙](pages/b.md)\n",
        encoding="utf-8",
    )
    docs = {
        "first": "status: confirmed\nparent: index.md\n---\n# 先确认\n",
        "result": (
            "status: confirmed\nparent: index.md\nrelations:\n"
            "  - type: challenged_by\n    target: pages/b.md\n"
            "  - type: challenged_by\n    target: pages/a.md\n---\n# 结论\n"
        ),
        "a": (
            "status: proposed\nparent: index.md\nrelations:\n"
            "  - type: challenges\n    target: pages/result.md\n---\n# 来源甲\n"
        ),
        "b": (
            "status: proposed\nparent: index.md\nrelations:\n"
            "  - type: challenges\n    target: pages/result.md\n---\n# 来源乙\n"
        ),
    }
    for name, text in docs.items():
        (root / "pages" / f"{name}.md").write_text("---\n" + text, encoding="utf-8")
    marker = read_marker_snapshot(root, allow_yaml=True)
    graph = load_graph(root, marker_state=marker.state)
    result = read_yaml_page(Path("conclusions.md"), render_yaml_conclusions(graph))

    assert result.metadata is not None and result.metadata.status.code is StatusCode.PROPOSED
    assert result.metadata.parent == Path("index.md") and not result.metadata.relations
    assert result.body is not None
    assert result.body.splitlines() == [
        "# 结论汇总",
        "",
        "## 已确认结论",
        "",
        "- [先确认](pages/first.md)",
        "- [结论](pages/result.md)",
        "",
        "## 受质疑结论",
        "",
        "- [结论](pages/result.md)",
        "  - [来源甲](pages/a.md)",
        "  - [来源乙](pages/b.md)",
    ]

    first = plan_generation(graph, marker=marker).operation
    assert first is not None
    assert execute_plan(first).phase is OperationPhase.COMPLETED
    marker = read_marker_snapshot(root, allow_yaml=True)
    graph = load_graph(root, marker_state=marker.state)
    product = root / "conclusions.md"
    published = product.read_bytes()
    assert published == render_yaml_conclusions(graph).encode()
    assert (root / "index.md").read_text().endswith("- [结论汇总](conclusions.md)\n")
    assert not check_draft(root, marker_state=marker.state).issues
    assert plan_generation(graph, marker=marker).operation is None

    # 损坏的旧制品不准参与结构写入，但拥有者仍能显式重建。
    corrupt = published.replace(b"pages/b.md)", b"pages/b.md#bad)")
    product.write_bytes(corrupt)
    index = root / "index.md"
    navigation = (
        index.read_text()
        .replace("## 子主题", "[正文仍可引用结论](conclusions.md)\n\n## 子主题")
        .replace(
            "- [结论汇总](conclusions.md)", "- [旧标签](./conclusions.md)\n- [重复](conclusions.md)"
        )
    )
    index.write_text(navigation)
    assert {CheckCode.CONCLUSIONS_SHAPE_INVALID.value, CheckCode.NAVIGATION_INVALID.value} <= {
        issue.code for issue in check_draft(root, marker_state=marker.state).issues
    }
    graph = load_graph(root, marker_state=marker.state)
    source = Path("pages/a.md")
    target = Path("pages/a-renamed.md")
    with pytest.raises(DraftError, match=CheckCode.CONCLUSIONS_SHAPE_INVALID.value):
        plan_move(
            graph,
            source,
            target,
            marker=marker,
            observations=graph_observations(graph, marker=marker),
        )
    assert product.read_bytes() == corrupt and (root / source).exists()
    repaired = plan_generation(graph, marker=marker).operation
    assert repaired is not None and execute_plan(repaired).phase is OperationPhase.COMPLETED
    assert product.read_bytes() == published
    assert "[正文仍可引用结论](conclusions.md)" in index.read_text()
    assert index.read_text().splitlines().count("- [结论汇总](conclusions.md)") == 1
    assert "- [旧标签]" not in index.read_text() and "- [重复]" not in index.read_text()

    graph = load_graph(root, marker_state=marker.state)
    moved = plan_move(
        graph,
        source,
        target,
        marker=marker,
        observations=graph_observations(graph, marker=marker),
    )
    assert execute_plan(moved).phase is OperationPhase.COMPLETED
    assert product.read_bytes() == published.replace(b"pages/a.md)", b"pages/a-renamed.md)")
    assert not check_draft(root, marker_state=marker.state).issues


@pytest.mark.parametrize("collision", ["file", "navigation", "none"])
def test_yaml_first_conclusion_generation_does_not_claim_existing_content(
    tmp_path: Path,
    collision: str,
) -> None:
    from draft.conclusions import GenerationReason, plan_generation
    from draft.graph import (
        WikiPageProtocol,
        load_graph_tolerant,
        marker_bytes,
        read_marker_snapshot,
    )

    root = tmp_path / "yaml"
    initialize(root)
    marker_path = root / ".draft/draft.json"
    marker_path.write_bytes(marker_bytes(RootState.REGISTERED, protocol=WikiPageProtocol.YAML))
    index_path = root / "index.md"
    index = "---\nstatus: closed\nnote: 导航\n---\n# 入口\n\n## 子主题\n"
    if collision == "navigation":
        index += "- [已有条目](conclusions.md)\n"
    index_path.write_text(index)
    product = root / "conclusions.md"
    if collision == "file":
        product.write_text("这是别人的页面。\n")

    marker = read_marker_snapshot(root, allow_yaml=True)
    graph = load_graph_tolerant(root, marker_state=marker.state).graph
    if collision == "none":
        result = plan_generation(graph, marker=marker)
        assert result.reason is GenerationReason.NO_CONFIRMED_PAGES and result.operation is None
    else:
        with pytest.raises(DraftError, match="conclusions.conflict"):
            plan_generation(graph, marker=marker)
    assert index_path.read_text() == index
    assert product.exists() == (collision == "file")
    if product.exists():
        assert product.read_text() == "这是别人的页面。\n"
    assert marker_path.read_bytes() == marker.raw_bytes


def test_yaml_move_does_not_mistake_a_prose_reference_for_parent_navigation(
    tmp_path: Path,
) -> None:
    from draft.graph import WikiPageProtocol, load_graph, marker_bytes, read_marker_snapshot
    from draft.observations import graph_observations
    from draft.operations import execute_plan
    from draft.structure import plan_move

    root = tmp_path / "yaml"
    initialize(root)
    (root / ".draft/draft.json").write_bytes(
        marker_bytes(RootState.REGISTERED, protocol=WikiPageProtocol.YAML)
    )
    docs = {
        "index.md": (
            "---\nstatus: closed\nnote: 导航\n---\n# 入口\n\n"
            "先看 [正文提到甲](pages/a.md)，再读其他说明。\n\n## 子主题\n"
            "- [乙](pages/b.md)\n- [**甲**](pages/a.md)\n- [分区](pages/section/index.md)\n"
        ),
        "pages/a.md": "---\nstatus: confirmed\nparent: index.md\n---\n# 甲\n",
        "pages/b.md": "---\nstatus: proposed\nparent: index.md\n---\n# 乙\n",
        "pages/section/index.md": (
            "---\nstatus: closed\nparent: index.md\nnote: 导航\n---\n# 分区\n\n"
            "见 [正文引用甲](../a.md)。\n\n## 子主题\n- [丙](child.md)\n"
        ),
        "pages/section/child.md": (
            "---\nstatus: proposed\nparent: pages/section/index.md\n---\n# 丙\n"
        ),
    }
    for path, text in docs.items():
        file = root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text, encoding="utf-8")
    marker = read_marker_snapshot(root, allow_yaml=True)
    graph = load_graph(root, marker_state=marker.state)
    assert graph.children[Path("index.md")] == (
        Path("pages/b.md"),
        Path("pages/a.md"),
        Path("pages/section/index.md"),
    )
    old, new = Path("pages/a.md"), Path("pages/section/a.md")
    plan = plan_move(
        graph, old, new, marker=marker, observations=graph_observations(graph, marker=marker)
    )
    assert execute_plan(plan).phase is OperationPhase.COMPLETED
    index = (root / "index.md").read_text()
    assert "先看 [正文提到甲](pages/section/a.md)，再读其他说明。" in index
    assert "- [**甲**]" not in index
    section = (root / "pages/section/index.md").read_text()
    assert "见 [正文引用甲](a.md)。" in section
    assert "- [甲](a.md)" in section

    from draft.checker import check_draft

    (root / "pages/section/index.md").write_text(section.replace("- [甲](a.md)\n", ""))
    assert (CheckCode.NAVIGATION_INVALID.value, ("child_missing",)) in {
        (issue.code, issue.details) for issue in check_draft(root, marker_state=marker.state).errors
    }


@pytest.mark.parametrize("generated", [False, True])
def test_yaml_create_inserts_into_the_real_subtopic_section_and_keeps_crlf(
    tmp_path: Path,
    generated: bool,
) -> None:
    from draft.conclusions import render_yaml_conclusions
    from draft.graph import (
        DraftGraph,
        WikiPageProtocol,
        load_graph,
        marker_bytes,
        read_marker_snapshot,
    )
    from draft.observations import graph_observations
    from draft.operations import execute_plan
    from draft.page_create import plan_create_page
    from draft.vocabulary import ConclusionsState, StatusCode

    root = tmp_path / "yaml"
    initialize(root)
    (root / ".draft/draft.json").write_bytes(
        marker_bytes(
            RootState.REGISTERED,
            ConclusionsState.GENERATED if generated else ConclusionsState.NOT_GENERATED,
            protocol=WikiPageProtocol.YAML,
        )
    )
    index = root / "index.md"
    before = (
        "---\r\nstatus: closed\r\nnote: 导航\r\n---\r\n# 入口\r\n\r\n"
        "```markdown\r\n## 子主题\r\n```\r\n\r\n## 子主题\r\n"
    ).encode()
    reserved = "- [结论汇总](conclusions.md)\r\n".encode() if generated else b""
    if generated:
        (root / "conclusions.md").write_text(
            render_yaml_conclusions(DraftGraph(root, {}, {}, {}, {}, {}))
        )
    index.write_bytes(before + reserved)
    marker = read_marker_snapshot(root, allow_yaml=True)
    graph = load_graph(root, marker_state=marker.state)
    path = Path("pages/a.md")
    plan = plan_create_page(
        graph,
        path,
        title="新页",
        status=StatusCode.PROPOSED,
        root_state=RootState.REGISTERED,
        observations=graph_observations(graph, marker=marker),
    )
    assert execute_plan(plan).phase is OperationPhase.COMPLETED
    assert index.read_bytes() == before + "- [新页](pages/a.md)\r\n".encode() + reserved
    children = load_graph(root, marker_state=marker.state).children[Path("index.md")]
    assert children == (path,)
