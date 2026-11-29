import errno
import json
import os
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from draft.checker import check_draft
from draft.cli import main
from draft.diagnostic_codes import CheckCode
from draft.errors import DraftError
from draft.models import OperationKind, OperationPhase, RootState
from draft.operations import (
    JOURNAL_VERSION,
    Journal,
    RecoveryPreflight,
    operation_journal_path,
    read_journal,
    release_lock,
)
from draft.trash import restore_retained_trash, trash_page
from draft.trash_lifecycle import recover_interrupted_operations
from draft.trash_package import VerifiedTrashPackage
from tests.integration.support import DraftFactory, snapshot_tree

TRASH_INDEX = """# Topic

> 状态：`已关闭：纯导航页，不表达独立结论`

## 子主题

- [旧页](pages/obsolete.md)
- [其他](pages/other.md)
- [结论汇总](conclusions.md)
"""

TRASH_CONCLUSIONS = """# 结论汇总

> 状态：`已确认`
>
> 父主题：[根索引](index.md)

## 已确认结论
"""

OBSOLETE = """# 旧页

> 状态：`待讨论`
>
> 父主题：[根索引](../index.md)

旧页的正文。
"""

OTHER = """# 其他

> 状态：`待讨论`
>
> 父主题：[根索引](../index.md)

其他的正文。
"""


def build_trashable_draft(draft_factory: DraftFactory) -> Path:
    return draft_factory(
        {
            "index.md": TRASH_INDEX,
            "conclusions.md": TRASH_CONCLUSIONS,
            "pages/obsolete.md": OBSOLETE,
            "pages/other.md": OTHER,
        }
    )


def build_solo_trash_draft(draft_factory: DraftFactory) -> Path:
    return draft_factory(
        {
            "index.md": TRASH_INDEX.replace(
                "- [旧页](pages/obsolete.md)\n- [其他](pages/other.md)",
                "- [单人枢纽](pages/solo/index.md)",
            ),
            "conclusions.md": TRASH_CONCLUSIONS,
            "pages/solo/index.md": (
                "# 单人枢纽\n\n> 状态：`已关闭：纯导航页`\n>\n"
                "> 父主题：[根索引](../../index.md)\n\n- [唯一](only.md)\n"
            ),
            "pages/solo/only.md": (
                "# 唯一\n\n> 状态：`待讨论`\n>\n> 父主题：[单人枢纽](index.md)\n\n唯一的正文。\n"
            ),
        }
    )


def build_collapsed_rebase_draft(draft_factory: DraftFactory) -> Path:
    """单人枢纽（唯一子页）+ 另一个正文链接到该枢纽的页：折叠时其他页被重定向。"""
    return draft_factory(
        {
            "index.md": (
                "# Topic\n\n> 状态：`已关闭：纯导航页，不表达独立结论`\n\n## 子主题\n\n"
                "- [单人枢纽](pages/solo/index.md)\n"
                "- [其他](pages/other.md)\n"
                "- [结论汇总](conclusions.md)\n"
            ),
            "conclusions.md": TRASH_CONCLUSIONS,
            "pages/solo/index.md": (
                "# 单人枢纽\n\n> 状态：`已关闭：纯导航页`\n>\n"
                "> 父主题：[根索引](../../index.md)\n\n- [唯一](only.md)\n"
            ),
            "pages/solo/only.md": (
                "# 唯一\n\n> 状态：`待讨论`\n>\n> 父主题：[单人枢纽](index.md)\n\n唯一的正文。\n"
            ),
            "pages/other.md": (
                "# 其他\n\n> 状态：`待讨论`\n>\n> 父主题：[根索引](../index.md)\n\n"
                "提到 [单人枢纽](solo/index.md)。\n"
            ),
        }
    )


def test_trash_retains_authoritative_package_without_handoff(
    draft_factory: DraftFactory,
) -> None:
    root = build_trashable_draft(draft_factory)
    now = datetime(2026, 7, 21, tzinfo=UTC)

    result = trash_page(root, Path("pages/obsolete.md"), now=now)

    assert result.phase is OperationPhase.TRASH_RETAINED
    assert result.package.is_dir()
    assert result.restore_expires_at == now + timedelta(days=7)
    assert result.purge_eligible_at == now + timedelta(days=37)
    assert (result.package / "package.json").is_file()
    assert (result.package / "payload/pages/obsolete.md").is_file()
    assert not (root / "pages/obsolete.md").exists()
    assert not (root / ".draft/operation.lock").exists()
    assert check_draft(root).errors == ()


def test_protected_pages_cannot_be_trashed(draft_factory: DraftFactory) -> None:
    root = build_trashable_draft(draft_factory)

    with pytest.raises(DraftError, match="trash.protected"):
        trash_page(root, Path("index.md"), now=datetime(2026, 7, 21, tzinfo=UTC))
    with pytest.raises(DraftError, match="trash.protected"):
        trash_page(root, Path("conclusions.md"), now=datetime(2026, 7, 21, tzinfo=UTC))

    # 受保护页拒绝时不创建任何回收目录。
    assert not (root / ".draft/trash").exists()


def test_page_with_children_cannot_be_trashed(draft_factory: DraftFactory) -> None:
    root = build_solo_trash_draft(draft_factory)

    with pytest.raises(DraftError, match="trash.has_children"):
        trash_page(root, Path("pages/solo/index.md"), now=datetime(2026, 7, 21, tzinfo=UTC))


def test_inbound_references_block_trash(draft_factory: DraftFactory) -> None:
    root = build_trashable_draft(draft_factory)
    (root / "pages/other.md").write_text(OTHER + "\n提到 [旧页](obsolete.md)。\n", encoding="utf-8")
    (root / "pages/blocker.md").write_text(
        "# 阻碍\n\n> 状态：`待讨论`\n>\n> 父主题：[根索引](../index.md)\n>\n"
        "> 依赖：[旧页](obsolete.md)\n\n阻碍的正文。\n",
        encoding="utf-8",
    )
    (root / "index.md").write_text(
        TRASH_INDEX.replace(
            "- [结论汇总](conclusions.md)\n",
            "- [阻碍](pages/blocker.md)\n- [结论汇总](conclusions.md)\n",
        ),
        encoding="utf-8",
    )

    with pytest.raises(DraftError, match="trash.inbound_reference") as captured:
        trash_page(root, Path("pages/obsolete.md"), now=datetime(2026, 7, 21, tzinfo=UTC))

    details = " ".join(captured.value.details)
    assert "pages/blocker.md" in details
    assert "pages/other.md" in details
    assert (root / "pages/obsolete.md").exists()


def test_trash_last_child_collapses_hub_in_same_operation(
    draft_factory: DraftFactory,
) -> None:
    root = build_solo_trash_draft(draft_factory)

    result = trash_page(root, Path("pages/solo/only.md"), now=datetime(2026, 7, 21, tzinfo=UTC))

    assert result.phase is OperationPhase.TRASH_RETAINED
    assert (root / "pages/solo.md").is_file()
    assert not (root / "pages/solo").exists()
    assert "- [单人枢纽](pages/solo.md)" in (root / "index.md").read_text(encoding="utf-8")
    assert check_draft(root).errors == ()


@pytest.mark.parametrize("linked", [False, True], ids=["unlinked", "linked-from-hub"])
def test_trash_and_restore_last_child_preserves_attachment(
    draft_factory: DraftFactory, capsys: pytest.CaptureFixture[str], linked: bool
) -> None:
    root = build_solo_trash_draft(draft_factory)
    child = root / "pages/solo/only.md"
    child_bytes = child.read_bytes()
    attachment = child.with_name("evidence.bin")
    attachment_bytes = b"evidence\x00\xff"
    attachment.write_bytes(attachment_bytes)
    hub = child.with_name("index.md")
    if linked:
        with hub.open("a", encoding="utf-8") as stream:
            stream.write("\n来源见 [附件](evidence.bin)。\n")
    collapsed_page = root / "pages/solo.md"

    assert main(["trash", "--root", str(root), "--json", "pages/solo/only.md"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert not child.exists()
    assert collapsed_page.is_file()
    if linked:
        assert "[附件](solo/evidence.bin)" in collapsed_page.read_text(encoding="utf-8")
    assert not (root / ".draft/operation.lock").exists()
    assert attachment.read_bytes() == attachment_bytes
    assert check_draft(root).errors == ()

    operation_id = result["operation_id"]
    assert main(["restore", "--root", str(root), operation_id]) == 0
    assert child.read_bytes() == child_bytes
    assert hub.is_file()
    if linked:
        assert "[附件](evidence.bin)" in hub.read_text(encoding="utf-8")
    assert not collapsed_page.exists()
    assert not (root / ".draft/operation.lock").exists()
    assert attachment.read_bytes() == attachment_bytes
    assert check_draft(root).errors == ()


# ---------------------------------------------------------------------------
# 恢复认领协议（设计 §13.3）：一次耐久认领、一把锁、同一终态解决器。
# ---------------------------------------------------------------------------

NOW = datetime(2026, 7, 21, 12, 0, tzinfo=UTC)


def _journal_path(root: Path, operation_id: str) -> Path:
    return root / ".draft/operations" / operation_id / "journal.json"


def _read_journal(root: Path, operation_id: str):
    import json

    return json.loads(_journal_path(root, operation_id).read_text(encoding="utf-8"))


def _write_journal(root: Path, operation_id: str, data: dict[str, object]) -> None:
    import json

    path = _journal_path(root, operation_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def _rewrite_phase(root: Path, operation_id: str, phase: str) -> None:
    data = _read_journal(root, operation_id)
    data["phase"] = phase
    _write_journal(root, operation_id, data)


def _package_snapshot(root: Path, operation_id: str) -> dict[str, bytes]:
    package = root / ".draft/trash/outgoing" / operation_id
    if not package.is_dir():
        return {}
    return {
        path.relative_to(package).as_posix(): path.read_bytes()
        for path in sorted(package.rglob("*"))
        if path.is_file() and not path.is_symlink()
    }


def _other_operation_dirs(root: Path, *exclude: str) -> list[Path]:
    operations = root / ".draft/operations"
    return [
        entry
        for entry in sorted(operations.iterdir())
        if entry.is_dir() and entry.name not in exclude
    ]


def _node_snapshot(directory: Path) -> dict[str, tuple[str, bytes | str | None]]:
    """Capture a real tree without following injected symlinks."""
    snapshot: dict[str, tuple[str, bytes | str | None]] = {}
    for path in sorted(directory.rglob("*")):
        relative = path.relative_to(directory).as_posix()
        if path.is_symlink():
            snapshot[relative] = ("symlink", path.readlink().as_posix())
        elif path.is_dir():
            snapshot[relative] = ("directory", None)
        elif path.is_file():
            snapshot[relative] = ("file", path.read_bytes())
        else:
            snapshot[relative] = ("other", None)
    return snapshot


def test_candidate_trash_then_restore_roundtrips(draft_factory: DraftFactory) -> None:
    """候选根复用 trash/restore 生命周期（计划 Task 11）：恢复按当前根状态执行。"""
    root = draft_factory(
        {
            "index.md": TRASH_INDEX,
            "conclusions.md": TRASH_CONCLUSIONS,
            "pages/obsolete.md": OBSOLETE,
            "pages/other.md": OTHER,
        },
        root_state=RootState.CANDIDATE,
    )
    pending = trash_page(root, Path("pages/obsolete.md"), now=NOW)

    result = restore_retained_trash(root, pending.operation_id, now=NOW)

    assert result.phase is OperationPhase.COMPLETED
    assert (root / "pages/obsolete.md").read_text(encoding="utf-8") == OBSOLETE
    assert not (root / ".draft/operation.lock").exists()
    # 恢复日志保留创建时的根状态作为审计事实：按 result.operation_id 精确定位，
    # 不依赖 iterdir 顺序（存在先创建的 trash 日志）。
    restore_journal = read_journal(operation_journal_path(root, result.operation_id))
    assert restore_journal.kind is OperationKind.RESTORE
    assert restore_journal.root_state is RootState.CANDIDATE


def test_restore_rejects_concurrent_package_edit(
    draft_factory: DraftFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """restore 读集观察必须覆盖权威包：并发的 package.json 改动使恢复失败而非静默删除。"""
    import draft.operations as ops_module
    from draft.operations import Journal

    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=NOW)
    package = root / ".draft/trash/outgoing" / pending.operation_id

    original_verify = ops_module._verify_plan_observations  # pyright: ignore[reportPrivateUsage]

    def verify_then_edit(root_path: Path, journal: Journal) -> None:
        package_file = package / "package.json"
        package_file.write_text(
            package_file.read_text(encoding="utf-8") + "\n// 外部修改\n", encoding="utf-8"
        )
        original_verify(root_path, journal)

    monkeypatch.setattr(ops_module, "_verify_plan_observations", verify_then_edit)

    # 读集变化使恢复按领域错误中止，而不是静默完成。
    with pytest.raises(DraftError, match="trash.restore_conflict"):
        restore_retained_trash(root, pending.operation_id, now=NOW)

    # 唯一权威包未被静默删除。
    assert package.exists()
    assert (package / "package.json").is_file()


def _add_package_file(package: Path) -> None:
    (package / "sneaky.txt").write_text("x", encoding="utf-8")


def _add_package_empty_dir(package: Path) -> None:
    (package / "empty").mkdir()


def _add_package_symlink(package: Path) -> None:
    (package / "link").symlink_to("package.json", target_is_directory=False)


@pytest.mark.parametrize(
    "mutate_package",
    [_add_package_file, _add_package_empty_dir, _add_package_symlink],
    ids=["file", "empty-dir", "symlink"],
)
def test_restore_rejects_concurrent_package_addition(
    draft_factory: DraftFactory,
    monkeypatch: pytest.MonkeyPatch,
    mutate_package: Callable[[Path], None],
) -> None:
    """restore 观察权威包整棵目录树：计划后新增文件/空目录/符号链接使恢复按冲突中止。"""
    import draft.operations as ops_module
    from draft.operations import Journal

    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=NOW)
    package = root / ".draft/trash/outgoing" / pending.operation_id

    original_verify = ops_module._verify_plan_observations  # pyright: ignore[reportPrivateUsage]

    def verify_then_add(root_path: Path, journal: Journal) -> None:
        mutate_package(package)
        original_verify(root_path, journal)

    monkeypatch.setattr(ops_module, "_verify_plan_observations", verify_then_add)

    with pytest.raises(DraftError, match="trash.restore_conflict"):
        restore_retained_trash(root, pending.operation_id, now=NOW)

    # 页面未恢复，权威包与并发新增内容保留，锁释放。
    assert not (root / "pages/obsolete.md").exists()
    assert package.exists()
    assert (package / "package.json").is_file()
    assert not (root / ".draft/operation.lock").exists()


def test_restore_rejects_file_sneaked_between_verify_and_observe(
    draft_factory: DraftFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """包验证与观察捕获之间加入的未知文件不得被吸收为合法包内容并被删除。

    回归 P1：_restore_observations 若重新扫描磁盘，会把该窗口的新文件记入观察
    基线，执行复核通过后整包被递归删除（外部内容丢失）。
    """
    import draft.trash as trash_module

    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=NOW)
    package = root / ".draft/trash/outgoing" / pending.operation_id
    original_load = trash_module.load_verified_package

    def load_and_sneak(root_path: Path, journal: Journal) -> VerifiedTrashPackage:
        verified = original_load(root_path, journal)
        (package / "sneaky.md").write_text("# 潜入\n", encoding="utf-8")
        return verified

    monkeypatch.setattr(trash_module, "load_verified_package", load_and_sneak)
    with pytest.raises(DraftError, match="trash.restore_conflict"):
        restore_retained_trash(root, pending.operation_id, now=NOW)
    monkeypatch.undo()

    # 外部内容与权威包都保留，页面未恢复，锁释放（可恢复现场）。
    assert (package / "sneaky.md").is_file()
    assert (package / "package.json").is_file()
    assert not (root / "pages/obsolete.md").exists()
    assert not (root / ".draft/operation.lock").exists()


@pytest.mark.parametrize("entry_type", ["file", "empty_dir", "symlink"])
def test_restore_preserves_unknown_entry_sneaked_before_package_cleanup(
    draft_factory: DraftFactory,
    monkeypatch: pytest.MonkeyPatch,
    entry_type: str,
) -> None:
    """执行复核之后、包清理之前加入的未知条目不得被无条件递归删除。

    回归 H1：清理原语必须拒绝而不是无条件递归删除未知内容。
    """
    import draft.trash as trash_module

    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=NOW)
    package = root / ".draft/trash/outgoing" / pending.operation_id
    original_verify = trash_module.verify_restore_after_state

    def verify_then_sneak(
        root_path: Path,
        trash_journal: Journal,
        restore_journal: Journal,
        verified: VerifiedTrashPackage,
    ) -> None:
        original_verify(root_path, trash_journal, restore_journal, verified)
        if entry_type == "file":
            (package / "late.md").write_text("# 迟来\n", encoding="utf-8")
        elif entry_type == "empty_dir":
            (package / "extra").mkdir()
        elif entry_type == "symlink":
            external = package.parent / "external.txt"
            external.write_text("x", encoding="utf-8")
            (package / "evil-link").symlink_to(external)

    monkeypatch.setattr(trash_module, "verify_restore_after_state", verify_then_sneak)
    with pytest.raises(DraftError, match=CheckCode.TRASH_PACKAGE_CORRUPT.value):
        restore_retained_trash(root, pending.operation_id, now=NOW)
    monkeypatch.undo()

    # 未知条目绝不被删除（回归 H1）：入侵条目保留、锁保留；操作不报告 completed。
    if entry_type == "file":
        assert (package / "late.md").is_file()
    elif entry_type == "empty_dir":
        assert (package / "extra").is_dir()
    else:
        assert (package / "evil-link").is_symlink()
    assert (root / ".draft/operation.lock").exists()


def test_restore_planning_deleted_parent_maps_to_restore_conflict(
    draft_factory: DraftFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """规划期父页读取失败（删除/目录化/非 UTF-8）：必须转稳定恢复冲突而非原始异常。

    回归 M1：规划前外部变化可安全回滚，应进入统一 restore resolver；原始
    FileNotFoundError 泄漏会保留 R 锁与 T→R 关联。
    """
    import draft.trash as trash_module

    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=NOW)
    original_read = trash_module._read_managed_text  # pyright: ignore[reportPrivateUsage]

    def fail_parent_planning_read(root_path: Path, relative: Path) -> str:
        if relative == Path("index.md"):
            raise FileNotFoundError(relative)
        return original_read(root_path, relative)

    monkeypatch.setattr(trash_module, "_read_managed_text", fail_parent_planning_read)
    with pytest.raises(DraftError, match="trash.restore_conflict"):
        restore_retained_trash(root, pending.operation_id, now=NOW)
    monkeypatch.undo()

    # T 已解关联、锁释放、权威包保留、页面未恢复。
    assert not (root / ".draft/operation.lock").exists()
    assert not (root / "pages/obsolete.md").exists()
    assert (root / ".draft/trash/outgoing" / pending.operation_id / "package.json").is_file()


def test_completed_restore_deleted_parent_is_inconsistent_state(
    draft_factory: DraftFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R completed 后证明阶段父页读取失败：必须报告状态不一致并保留现场。

    回归 M1：提交后证明失败必须保留 completed R、关联与锁，不得误映射为普通冲突。
    """
    import draft.trash as trash_module
    from draft.operations import read_lock

    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=NOW)
    original_read = trash_module._read_managed_text  # pyright: ignore[reportPrivateUsage]
    reads: list[int] = []

    def fail_proof_parent_read(root_path: Path, relative: Path) -> str:
        if relative == Path("index.md"):
            reads.append(len(reads) + 1)
            if len(reads) == 2:  # 第 1 次规划读取成功，第 2 次证明读取失败。
                raise FileNotFoundError(relative)
        return original_read(root_path, relative)

    monkeypatch.setattr(trash_module, "_read_managed_text", fail_proof_parent_read)
    with pytest.raises(DraftError, match=CheckCode.OPERATION_INCONSISTENT_STATE.value):
        restore_retained_trash(root, pending.operation_id, now=NOW)
    monkeypatch.undo()

    # 现场保留：锁、completed R 与权威包都在。
    assert read_lock(root) is not None
    assert (root / ".draft/trash/outgoing" / pending.operation_id / "package.json").is_file()


def test_trash_restore_crlf_page_is_byte_identical(
    draft_factory: DraftFactory,
) -> None:
    """CRLF 页面 trash 后 restore 必须逐字节还原（权威包保存实际字节）。"""
    root = build_trashable_draft(draft_factory)
    page = root / "pages/obsolete.md"
    crlf = page.read_text(encoding="utf-8").replace("\n", "\r\n")
    page.write_bytes(crlf.encode("utf-8"))
    crlf_before = page.read_bytes()

    pending = trash_page(root, Path("pages/obsolete.md"), now=NOW)
    result = restore_retained_trash(root, pending.operation_id, now=NOW)

    assert result.phase is OperationPhase.COMPLETED
    assert (root / "pages/obsolete.md").read_bytes() == crlf_before
    assert check_draft(root).errors == ()


def _to_crlf(path: Path) -> Path:
    """把受管理页面改写为 CRLF 换行，返回其字节快照前的路径。"""
    text = path.read_text(encoding="utf-8")
    path.write_bytes(text.replace("\n", "\r\n").encode("utf-8"))
    return path


def test_restore_crlf_parent_preserves_unmodified_bytes(
    draft_factory: DraftFactory,
) -> None:
    """CRLF 父页 restore 只改写导航跨度，既有字节（含 CRLF）不得整页规范化为 LF。

    回归 P1：规划通过 read_text() 读父页会触发通用换行规范化，把整页改写为 LF，
    且后置证明因摘要与 CRLF parent_sha256 不一致报 operation.inconsistent_state。
    """
    root = build_trashable_draft(draft_factory)
    _to_crlf(root / "index.md")
    crlf_before = (root / "index.md").read_bytes()

    pending = trash_page(root, Path("pages/obsolete.md"), now=NOW)
    after_trash = (root / "index.md").read_bytes()
    # 回收只移除导航行：CRLF 计数恰少一行（导航行是 CRLF 行）。
    assert after_trash.count(b"\r\n") == crlf_before.count(b"\r\n") - 1

    result = restore_retained_trash(root, pending.operation_id, now=NOW)

    assert result.phase is OperationPhase.COMPLETED
    restored = (root / "index.md").read_bytes()
    # 未修改内容字节保持 CRLF（新增导航行不引入额外 CRLF），证明必须通过。
    assert restored.count(b"\r\n") == after_trash.count(b"\r\n")
    assert b"pages/obsolete.md" in restored
    assert not (root / ".draft/operation.lock").exists()
    assert not (root / ".draft/trash/outgoing" / pending.operation_id).exists()
    assert check_draft(root).errors == ()


def test_collapsed_restore_crlf_leaf_preserves_bytes(
    draft_factory: DraftFactory,
) -> None:
    """折叠恢复：CRLF 叶页内容被 rebase 进枢纽、CRLF 入站引用页被重定向后字节保持。"""
    root = build_collapsed_rebase_draft(draft_factory)
    _to_crlf(root / "pages/solo/index.md")
    # 入站引用页（折叠时被重定向到叶页，恢复时重定向回枢纽）也保持 CRLF。
    _to_crlf(root / "pages/other.md")

    pending = trash_page(root, Path("pages/solo/only.md"), now=NOW)
    assert (root / "pages/solo.md").is_file()
    collapsed = (root / "pages/solo.md").read_bytes()
    assert collapsed.count(b"\r\n") > 0
    other_crlf = (root / "pages/other.md").read_bytes()
    assert other_crlf.count(b"\r\n") > 0

    result = restore_retained_trash(root, pending.operation_id, now=NOW)

    assert result.phase is OperationPhase.COMPLETED
    restored_hub = (root / "pages/solo/index.md").read_bytes()
    assert restored_hub.count(b"\r\n") == collapsed.count(b"\r\n")
    # 入站引用页只改写链接跨度：CRLF 计数保持。
    restored_other = (root / "pages/other.md").read_bytes()
    assert restored_other.count(b"\r\n") == other_crlf.count(b"\r\n")
    assert check_draft(root).errors == ()


def test_restore_mixed_newline_parent_only_rewrites_nav_span(
    draft_factory: DraftFactory,
) -> None:
    """混合换行父页：只有导航跨度被改写，其余既有行（CRLF 或 LF）逐字节保留。"""
    root = build_trashable_draft(draft_factory)
    index = root / "index.md"
    text = index.read_text(encoding="utf-8")
    # 前两行 CRLF、其余行 LF 的混合页。
    lines = text.split("\n")
    mixed = "\r\n".join(lines[:2]) + "\n" + "\n".join(lines[2:])
    index.write_bytes(mixed.encode("utf-8"))
    mixed_before = index.read_bytes()

    pending = trash_page(root, Path("pages/obsolete.md"), now=NOW)
    after_trash = (root / "index.md").read_bytes()

    result = restore_retained_trash(root, pending.operation_id, now=NOW)

    assert result.phase is OperationPhase.COMPLETED
    restored = (root / "index.md").read_bytes()
    # 移除新增的整行导航后，其余字节必须与 trash 后内容逐字节一致（混合换行不被规范化）。
    nav_line = "- [旧页](pages/obsolete.md)".encode() + b"\n"
    stripped_nav = restored.replace(nav_line, b"")
    assert stripped_nav == after_trash
    assert mixed_before != after_trash
    assert check_draft(root).errors == ()


def test_restore_completes_within_window(draft_factory: DraftFactory) -> None:
    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=NOW)

    result = restore_retained_trash(root, pending.operation_id, now=NOW)

    assert result.phase is OperationPhase.COMPLETED
    assert (root / "pages/obsolete.md").read_text(encoding="utf-8") == OBSOLETE
    assert "- [旧页](pages/obsolete.md)" in (root / "index.md").read_text(encoding="utf-8")
    assert not (root / ".draft/operation.lock").exists()
    assert not (root / ".draft/trash/outgoing" / pending.operation_id).exists()
    assert check_draft(root).errors == ()


def test_restore_loses_to_expiry_transition_before_claim(
    draft_factory: DraftFactory,
) -> None:
    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=NOW)
    # 模拟到期推进已把 T 耐久转为 trash_handoff_pending（锁已释放）。
    _rewrite_phase(root, pending.operation_id, "trash_handoff_pending")
    before_package = _package_snapshot(root, pending.operation_id)

    with pytest.raises(DraftError, match="trash.restore_expired"):
        restore_retained_trash(root, pending.operation_id, now=NOW)

    # T 未被改写，权威包原样保留，锁已释放。
    assert _read_journal(root, pending.operation_id)["phase"] == "trash_handoff_pending"
    assert _package_snapshot(root, pending.operation_id) == before_package
    assert not (root / ".draft/operation.lock").exists()
    # 本次未关联的 R 已放弃为 rolled_back。
    r_dirs = _other_operation_dirs(root, pending.operation_id)
    assert len(r_dirs) == 1
    assert _read_journal(root, r_dirs[0].name)["phase"] == "rolled_back"


def test_restore_rolled_back_clears_claim_and_preserves_package(
    draft_factory: DraftFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=NOW)

    import draft.operations as operations_module

    original_write = operations_module.write_journal

    def inject_concurrent_page(journal: object) -> None:
        original_write(journal)  # type: ignore[arg-type]
        if getattr(journal, "phase", None) is OperationPhase.PREPARED:
            # 并发方把恢复目标页写成了计划后状态（可识别、可回滚）。
            (root / "pages/obsolete.md").write_text(OBSOLETE, encoding="utf-8")

    monkeypatch.setattr("draft.operations.write_journal", inject_concurrent_page)
    result = restore_retained_trash(root, pending.operation_id, now=NOW)
    monkeypatch.undo()

    assert result.phase is OperationPhase.ROLLED_BACK
    t_journal = _read_journal(root, pending.operation_id)
    assert t_journal["phase"] == "trash_retained"
    assert "restore_operation_id" not in t_journal["metadata"]
    assert _package_snapshot(root, pending.operation_id)  # 权威包仍保留
    assert not (root / "pages/obsolete.md").exists()
    assert not (root / ".draft/operation.lock").exists()


def test_restore_conflict_when_page_already_exists(
    draft_factory: DraftFactory,
) -> None:
    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=NOW)
    # 原路径已被外部重建：恢复计划在认领后构建时发现冲突。
    (root / "pages/obsolete.md").write_text("# 重建\n", encoding="utf-8")

    with pytest.raises(DraftError, match="trash.restore_conflict"):
        restore_retained_trash(root, pending.operation_id, now=NOW)

    t_journal = _read_journal(root, pending.operation_id)
    assert t_journal["phase"] == "trash_retained"
    assert "restore_operation_id" not in t_journal["metadata"]
    assert _package_snapshot(root, pending.operation_id)
    assert not (root / ".draft/operation.lock").exists()


def test_second_restore_lock_loser_abandons_its_unlinked_journal(
    draft_factory: DraftFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=NOW)

    # R1 认领 T 后、执行前崩溃：T -> R1 已耐久，R1 持锁。
    def crash_execute(plan: object, **kwargs: object) -> object:
        raise RuntimeError("injected crash before executing restore plan")

    monkeypatch.setattr("draft.trash.execute_preallocated_plan", crash_execute)
    with pytest.raises(RuntimeError, match="injected crash"):
        restore_retained_trash(root, pending.operation_id, now=NOW)
    monkeypatch.undo()

    r1_dirs = _other_operation_dirs(root, pending.operation_id)
    assert len(r1_dirs) == 1
    r1_id = r1_dirs[0].name
    assert (
        _read_journal(root, pending.operation_id)["metadata"].get("restore_operation_id") == r1_id
    )
    before_t = _read_journal(root, pending.operation_id)
    before_package = _package_snapshot(root, pending.operation_id)

    # R2 启动：写锁仍被 R1 持有，R2 必须放弃自己并报告 recovery_required。
    with pytest.raises(DraftError, match=CheckCode.OPERATION_RECOVERY_REQUIRED.value):
        restore_retained_trash(root, pending.operation_id, now=NOW)

    r2_dirs = [d for d in _other_operation_dirs(root, pending.operation_id, r1_id)]
    assert len(r2_dirs) == 1
    r2 = _read_journal(root, r2_dirs[0].name)
    assert r2["phase"] == "rolled_back"
    # T -> R1 与权威包字节不变。
    assert _read_journal(root, pending.operation_id) == before_t
    assert _package_snapshot(root, pending.operation_id) == before_package


def test_foreign_restore_claim_seen_after_lock_is_recovery_required(
    draft_factory: DraftFactory,
) -> None:
    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=NOW)

    # 构造合法的 T <-> R1 关联（R1 已回滚，锁已释放），T 仍为 trash_retained。
    r1_id = "2" * 32
    _write_journal(
        root,
        r1_id,
        {
            "journal_version": JOURNAL_VERSION,
            "operation_id": r1_id,
            "kind": "restore",
            "phase": "rolled_back",
            "root_state": "registered",
            "observations": [],
            "mutations": [],
            "remove_empty_directories": [],
            "metadata": {"restores_trash_operation": pending.operation_id},
        },
    )
    t_data = _read_journal(root, pending.operation_id)
    t_data["metadata"]["restore_operation_id"] = r1_id
    _write_journal(root, pending.operation_id, t_data)
    before_package = _package_snapshot(root, pending.operation_id)

    # R2 取得锁后发现 T 指向 R1：合法可恢复关联 -> recovery_required，不覆盖 T。
    with pytest.raises(DraftError, match=CheckCode.OPERATION_RECOVERY_REQUIRED.value):
        restore_retained_trash(root, pending.operation_id, now=NOW)

    assert (
        _read_journal(root, pending.operation_id)["metadata"].get("restore_operation_id") == r1_id
    )
    assert _package_snapshot(root, pending.operation_id) == before_package
    r2_dirs = [d for d in _other_operation_dirs(root, pending.operation_id, r1_id)]
    assert _read_journal(root, r2_dirs[0].name)["phase"] == "rolled_back"


def test_foreign_restore_claim_with_broken_link_is_inconsistent(
    draft_factory: DraftFactory,
) -> None:
    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=NOW)

    # R1 反向关联错配：T -> R1，但 R1 指向另一个回收操作。
    r1_id = "2" * 32
    _write_journal(
        root,
        r1_id,
        {
            "journal_version": JOURNAL_VERSION,
            "operation_id": r1_id,
            "kind": "restore",
            "phase": "rolled_back",
            "root_state": "registered",
            "observations": [],
            "mutations": [],
            "remove_empty_directories": [],
            "metadata": {"restores_trash_operation": "3" * 32},
        },
    )
    t_data = _read_journal(root, pending.operation_id)
    t_data["metadata"]["restore_operation_id"] = r1_id
    _write_journal(root, pending.operation_id, t_data)

    with pytest.raises(DraftError, match=CheckCode.OPERATION_INCONSISTENT_STATE.value):
        restore_retained_trash(root, pending.operation_id, now=NOW)


def test_package_evidence_mismatch_is_not_restore_conflict(
    draft_factory: DraftFactory,
) -> None:
    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=NOW)
    # 破坏权威包证据：在认领前就让包无法由 T 锚定验证。
    package_json = root / ".draft/trash/outgoing" / pending.operation_id / "package.json"
    package_json.write_text("corrupt\n", encoding="utf-8")

    with pytest.raises(DraftError, match=CheckCode.TRASH_PACKAGE_CORRUPT.value):
        restore_retained_trash(root, pending.operation_id, now=NOW)

    # T 未被改写，包证据原样保留（损坏现场），锁已释放。
    assert _read_journal(root, pending.operation_id)["phase"] == "trash_retained"
    assert package_json.read_bytes() == b"corrupt\n"
    assert not (root / ".draft/operation.lock").exists()


class _RestoreMaterialFailure:
    """Fail an applying journal publish after corrupting its real recovery material."""

    def __init__(self, root: Path, trash_id: str, target: str, tamper: str) -> None:
        self.root = root
        self.trash_id = trash_id
        self.target = target
        self.tamper = tamper
        self.fired = False
        self.restore_current: bytes | None = None
        self.restore_pending: bytes | None = None
        self.trash_current: bytes | None = None
        self.trash_pending: bytes | None = None
        self.restore_directory: Path | None = None
        self.restore_tree: dict[str, tuple[str, bytes | str | None]] | None = None
        self.package_tree: dict[str, tuple[str, bytes | str | None]] | None = None

    def checkpoint(self, step: object) -> None:
        from draft.operations import DurabilityStep

        if self.fired or step is not DurabilityStep.JOURNAL_DIRECTORY_FSYNC:
            return
        operations = self.root / ".draft/operations"
        candidates = [
            entry
            for entry in sorted(operations.iterdir())
            if entry.is_dir() and entry.name != self.trash_id
        ]
        if not candidates:
            return
        restore_directory = candidates[0]
        material = restore_directory / self.target
        if not material.is_dir():
            return
        members = [entry for entry in sorted(material.iterdir()) if entry.is_file()]
        pending_path = restore_directory / "journal.json.pending"
        if not members or not pending_path.is_file():
            return

        restore_path = restore_directory / "journal.json"
        trash_path = operations / self.trash_id / "journal.json"
        trash_pending_path = trash_path.with_name("journal.json.pending")
        self.restore_directory = restore_directory
        self.restore_current = restore_path.read_bytes()
        self.restore_pending = pending_path.read_bytes()
        self.trash_current = trash_path.read_bytes()
        trash_pending = self.trash_current + b"\n"
        trash_pending_path.write_bytes(trash_pending)
        self.trash_pending = trash_pending

        material_path = members[0]
        if self.tamper == "unknown":
            (material / "unexpected.bin").write_bytes(b"unexpected")
        elif self.tamper == "symlink":
            material_path.unlink()
            external = self.root / "restore-material-external.bin"
            external.write_bytes(b"outside")
            material_path.symlink_to(external)
        elif self.tamper == "directory":
            material_path.unlink()
            material_path.mkdir()
        elif self.tamper == "digest":
            material_path.write_bytes(b"wrong digest")
        else:  # pragma: no cover
            raise AssertionError(self.tamper)
        self.restore_tree = _node_snapshot(restore_directory)
        self.package_tree = _node_snapshot(
            self.root / ".draft/trash/outgoing" / self.trash_id
        )
        self.fired = True
        raise OSError(errno.EIO, "injected recovery material failure")


@pytest.mark.parametrize("target", ["originals", "staged"])
@pytest.mark.parametrize("tamper", ["unknown", "symlink", "directory", "digest"])
def test_restore_execution_error_validates_r_and_t_before_pending_publish(
    draft_factory: DraftFactory,
    target: str,
    tamper: str,
) -> None:
    """R/T pending and recovery material stay unchanged when preflight rejects unsafe bytes."""
    from draft.operations import durability_observer_scope

    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=NOW)
    observer = _RestoreMaterialFailure(root, pending.operation_id, target, tamper)

    with (
        durability_observer_scope(observer),
        pytest.raises(DraftError) as caught,
    ):
        restore_retained_trash(root, pending.operation_id, now=NOW)

    assert observer.fired, (caught.value, caught.value.__cause__)
    assert observer.restore_directory is not None
    assert observer.restore_current is not None
    assert observer.restore_pending is not None
    assert observer.trash_current is not None
    assert observer.trash_pending is not None
    assert observer.restore_tree is not None
    assert observer.package_tree is not None
    expected_code = (
        CheckCode.PATH_SYMLINK_ESCAPE.value
        if tamper == "symlink"
        else CheckCode.OPERATION_INCONSISTENT_STATE.value
    )
    assert caught.value.code == expected_code
    restore_directory = observer.restore_directory
    assert (restore_directory / "journal.json").read_bytes() == observer.restore_current
    assert (
        restore_directory / "journal.json.pending"
    ).read_bytes() == observer.restore_pending
    assert (
        root / ".draft/operations" / pending.operation_id / "journal.json"
    ).read_bytes() == observer.trash_current
    assert (
        root / ".draft/operations" / pending.operation_id / "journal.json.pending"
    ).read_bytes() == observer.trash_pending
    assert _node_snapshot(restore_directory) == observer.restore_tree
    assert (
        _node_snapshot(root / ".draft/trash/outgoing" / pending.operation_id)
        == observer.package_tree
    )
    assert (root / ".draft/operation.lock").read_text(encoding="utf-8").find(
        restore_directory.name
    ) >= 0


def test_crash_between_r_completed_and_t_rolled_back_recovers(
    draft_factory: DraftFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=NOW)

    # 在 R=completed 证明后、T 解关联前崩溃：保留 R 锁与权威包。
    def crash_verify(*args: object, **kwargs: object) -> None:
        raise RuntimeError("injected crash after R completed before T resolved")

    monkeypatch.setattr("draft.trash.verify_restore_after_state", crash_verify)
    with pytest.raises(RuntimeError, match="injected crash"):
        restore_retained_trash(root, pending.operation_id, now=NOW)
    monkeypatch.undo()

    # 崩溃现场：R=completed 持锁，T 仍 trash_retained 带认领，权威包仍在。
    r_dirs = _other_operation_dirs(root, pending.operation_id)
    r_id = r_dirs[0].name
    assert _read_journal(root, r_id)["phase"] == "completed"
    assert (root / ".draft/operation.lock").exists()
    assert _read_journal(root, pending.operation_id)["phase"] == "trash_retained"
    assert _package_snapshot(root, pending.operation_id)

    # 恢复器用同一终态解决器解释现场：证明证据、转 T、清理包、释放锁。
    report = recover_interrupted_operations(root)
    assert any(result.phase is OperationPhase.COMPLETED for result in report)
    assert _read_journal(root, pending.operation_id)["phase"] == "rolled_back"
    assert not (root / ".draft/trash/outgoing" / pending.operation_id).exists()
    assert not (root / ".draft/operation.lock").exists()
    assert (root / "pages/obsolete.md").read_text(encoding="utf-8") == OBSOLETE


def _complete_restore_then_crash(
    root: Path,
    operation_id: str,
    monkeypatch: pytest.MonkeyPatch,
    *,
    crash_after_t_commit: bool = False,
    crash_before_first_leaf: bool = False,
    crash_after_first_leaf: bool = False,
    crash_before_evidence_clear: bool = False,
    crash_before_release: bool = False,
) -> str:
    """完成 restore（R=completed、T=rolled_back）后在指定清理点崩溃，返回 R operation_id。"""
    if crash_after_t_commit:

        def crash_clean(*args: object, **kwargs: object) -> None:
            raise RuntimeError("injected crash at clean")

        monkeypatch.setattr("draft.trash.clean_authoritative_package", crash_clean)
    elif crash_before_first_leaf or crash_after_first_leaf:
        import draft.trash_package as tp_module

        real_remove = tp_module._remove_verified_leaf  # pyright: ignore[reportPrivateUsage]
        calls = {"n": 0}

        def crash_leaf(
            root: Path,
            relative: Path,
            expected_digest: str,
            code_path: Path,
        ) -> None:
            calls["n"] += 1
            if crash_before_first_leaf and calls["n"] == 1:
                raise RuntimeError("injected crash before first leaf")
            if crash_after_first_leaf and calls["n"] == 2:
                raise RuntimeError("injected crash after first leaf")
            real_remove(root, relative, expected_digest, code_path)

        monkeypatch.setattr(
            "draft.trash_package._remove_verified_leaf",
            crash_leaf,  # pyright: ignore[reportPrivateUsage]
        )
    elif crash_before_evidence_clear:

        def crash_clear(*args: object, **kwargs: object) -> None:
            raise RuntimeError("injected crash before evidence clear")

        monkeypatch.setattr("draft.trash_package.converge_cleanup_evidence", crash_clear)
    elif crash_before_release:

        def crash_release(*args: object, **kwargs: object) -> None:
            raise RuntimeError("injected crash before release")

        monkeypatch.setattr("draft.trash.release_lock", crash_release)

    with pytest.raises(RuntimeError, match="injected crash"):
        restore_retained_trash(root, operation_id, now=NOW)
    monkeypatch.undo()
    return _other_operation_dirs(root, operation_id)[0].name


@pytest.mark.parametrize(
    ("crash_point",),
    [
        ("crash_after_t_commit",),
        ("crash_before_first_leaf",),
        ("crash_after_first_leaf",),
        ("crash_before_evidence_clear",),
        ("crash_before_release",),
    ],
)
def test_committed_cleanup_recovers_from_crash_point(
    draft_factory: DraftFactory,
    monkeypatch: pytest.MonkeyPatch,
    crash_point: str,
) -> None:
    """R=completed、T=rolled_back 后任意清理点崩溃：recover 凭提交状态收敛，不要求完整包。

    已提交清理现场包可能 exact/partial/missing，恢复不得因缺失 package.json 报
    trash.package_corrupt，也不得重新验证完整包（第十轮 H2）。公开 recovery 必须
    幂等收敛。
    """
    from draft.trash_lifecycle import recover_interrupted_operations

    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=NOW)
    _complete_restore_then_crash(
        root,
        pending.operation_id,
        monkeypatch,
        **{crash_point: True},
    )
    assert _read_journal(root, pending.operation_id)["phase"] == "rolled_back"
    assert (root / ".draft/operation.lock").exists()

    report = recover_interrupted_operations(root)
    assert any(result.phase is OperationPhase.COMPLETED for result in report)
    assert not (root / ".draft/trash/outgoing" / pending.operation_id).exists()
    assert not (root / ".draft/operation.lock").exists()
    assert (root / "pages/obsolete.md").read_text(encoding="utf-8") == OBSOLETE

    # 首次恢复已清理全部现场，第二次公开 recovery 无事可做但绝不因缺失 package.json
    # 报损坏。
    report2 = recover_interrupted_operations(root)
    assert report2 == ()
    assert not (root / ".draft/operation.lock").exists()


def test_unlocked_committed_restore_cleanup_retries_for_remaining_package(
    draft_factory: DraftFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R/T 目录仅剩 journal 时，残留权威包仍是已提交清理授权。"""
    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=NOW)
    restore_id = _complete_restore_then_crash(
        root,
        pending.operation_id,
        monkeypatch,
        crash_after_t_commit=True,
    )

    # 模拟生命周期释放遗留锁后再进入未持锁恢复；包仍完整，不能被终态审计分支跳过。
    release_lock(root, restore_id)
    package = root / ".draft/trash/outgoing" / pending.operation_id
    assert package.is_dir()
    report = recover_interrupted_operations(root, now=NOW)

    assert any(result.operation_id == restore_id for result in report)
    assert not package.exists()
    assert not (root / ".draft/operation.lock").exists()


# ---------------------------------------------------------------------------
# 第十一轮 H1/Q1：restore 中段相位（applying/validating/rolling_back）的真实崩溃恢复。
# 故障注入在真实 writer 写出相位的 I/O 接缝，不手工构造最终 JSON。
# ---------------------------------------------------------------------------


class SimulatedProcessExit(BaseException):
    """模拟进程在相位已耐久后退出：不得被生产 except DraftError 捕获。"""


def crash_after_restore_phase(
    monkeypatch: pytest.MonkeyPatch,
    phase: OperationPhase,
) -> None:
    """真实 writer 先耐久写入目标 phase 再抛进程退出；只命中 RESTORE 日志首次进入。"""
    import draft.operations as operations_module

    real_write = operations_module.write_journal
    fired = False

    def write_then_crash(
        journal: Journal, *, preflight: RecoveryPreflight | None = None
    ) -> None:
        nonlocal fired
        real_write(journal, preflight=preflight)
        if not fired and journal.kind is OperationKind.RESTORE and journal.phase is phase:
            fired = True
            raise SimulatedProcessExit

    monkeypatch.setattr(operations_module, "write_journal", write_then_crash)


def _force_restore_rollback_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    """registered 根的 post-apply 完整检查固定失败，使 _validate_and_complete 进入回滚。"""
    import draft.operations as operations_module

    def fail_check(root: Path) -> None:
        raise DraftError("operation.validation_failed", root)

    monkeypatch.setattr(operations_module, "_check", fail_check)


def _apply_restore_mid_phase_crash(
    draft_factory: DraftFactory,
    monkeypatch: pytest.MonkeyPatch,
    phase: OperationPhase,
) -> tuple[Path, str, str]:
    """建立 R 耐久停在中段 phase 的真实现场，返回 (root, restore_id, trash_id)。"""
    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=NOW)
    if phase in (OperationPhase.ROLLING_BACK, OperationPhase.ROLLED_BACK):
        _force_restore_rollback_validation(monkeypatch)
    crash_after_restore_phase(monkeypatch, phase)
    with pytest.raises(SimulatedProcessExit):
        restore_retained_trash(root, pending.operation_id, now=NOW)
    monkeypatch.undo()
    restore_id = _read_journal(root, pending.operation_id)["metadata"]["restore_operation_id"]
    assert _read_journal(root, restore_id)["phase"] == phase.value
    assert (root / ".draft/operation.lock").exists()
    return root, restore_id, pending.operation_id


def _recover_through_public_entry(root: Path) -> None:
    """经唯一公开恢复边界收敛中断现场，保持 T 仍处于恢复窗口内。"""
    recover_interrupted_operations(root, now=NOW)


@pytest.mark.parametrize("phase", [OperationPhase.APPLYING, OperationPhase.VALIDATING])
def test_restore_forward_mid_phase_crash_recovers_through_public_entry(
    draft_factory: DraftFactory,
    monkeypatch: pytest.MonkeyPatch,
    phase: OperationPhase,
) -> None:
    """真实 restore 在 R 耐久进入 applying/validating 后中断：公开 recovery 前向收敛。

    正向恢复最终 R=completed、T=rolled_back、包按 cleanup evidence 安全清理、锁释放
    （第十一轮 H1/Q1：生产者写出相位，消费者经公开入口恢复）。
    """
    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=NOW)
    crash_after_restore_phase(monkeypatch, phase)
    with pytest.raises(SimulatedProcessExit):
        restore_retained_trash(root, pending.operation_id, now=NOW)
    monkeypatch.undo()

    restore_id = _read_journal(root, pending.operation_id)["metadata"]["restore_operation_id"]
    assert _read_journal(root, restore_id)["phase"] == phase.value
    assert _read_journal(root, pending.operation_id)["phase"] == "trash_retained"

    _recover_through_public_entry(root)

    assert _read_journal(root, restore_id)["phase"] == "completed"
    assert _read_journal(root, pending.operation_id)["phase"] == "rolled_back"
    assert (root / "pages/obsolete.md").read_text(encoding="utf-8") == OBSOLETE
    assert not (root / ".draft/operation.lock").exists()


def test_trash_link_index_phase_crash_recovers_to_retained_with_index_result(
    draft_factory: DraftFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """trash 在索引 phase 中断：索引结果先于 trash_retained 耐久（spec §5/§12）。

    真实 trash 在 R 耐久进入 link_index_updating 后中断；公开入口先收敛索引结果，
    再进入 trash_retained（而不是释放锁后停在索引 phase）。
    """
    root = build_trashable_draft(draft_factory)
    import draft.operations as operations_module

    real_write = operations_module.write_journal
    fired = False

    def write_then_crash(
        journal: Journal, *, preflight: RecoveryPreflight | None = None
    ) -> None:
        nonlocal fired
        real_write(journal, preflight=preflight)
        if (
            not fired
            and journal.kind is OperationKind.TRASH
            and journal.phase is OperationPhase.LINK_INDEX_UPDATING
        ):
            fired = True
            raise SimulatedProcessExit

    monkeypatch.setattr(operations_module, "write_journal", write_then_crash)
    with pytest.raises(SimulatedProcessExit):
        trash_page(root, Path("pages/obsolete.md"), now=NOW)
    monkeypatch.undo()

    from draft.operations import read_lock

    trash_id = read_lock(root)
    assert trash_id is not None
    journal = _read_journal(root, trash_id)
    assert journal["phase"] == "link_index_updating"
    assert journal["link_index_revision"] == "1"

    _recover_through_public_entry(root)

    journal = _read_journal(root, trash_id)
    assert journal["phase"] == "trash_retained"
    assert journal["link_index_result"] == "rebuild_required"
    assert journal["link_index_revision"] == "1"
    assert not (root / ".draft/operation.lock").exists()
    assert not (root / "pages/obsolete.md").exists()  # 页面已在索引阶段前回收。


def test_trash_applying_phase_crash_recovers_mutation_through_public_entry(
    draft_factory: DraftFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """trash 在 applying phase 中断：公开 recovery 必须按 mutation journal 收敛。"""
    root = build_trashable_draft(draft_factory)
    import draft.operations as operations_module

    real_write = operations_module.write_journal
    fired = False

    def write_then_crash(
        journal: Journal, *, preflight: RecoveryPreflight | None = None
    ) -> None:
        nonlocal fired
        real_write(journal, preflight=preflight)
        if (
            not fired
            and journal.kind is OperationKind.TRASH
            and journal.phase is OperationPhase.APPLYING
        ):
            fired = True
            raise SimulatedProcessExit

    monkeypatch.setattr(operations_module, "write_journal", write_then_crash)
    with pytest.raises(SimulatedProcessExit):
        trash_page(root, Path("pages/obsolete.md"), now=NOW)
    monkeypatch.undo()

    from draft.operations import read_journal, read_lock
    from draft.trash_lifecycle import recover_interrupted_operations

    trash_id = read_lock(root)
    assert trash_id is not None
    assert read_journal(_journal_path(root, trash_id)).phase is OperationPhase.APPLYING

    report = recover_interrupted_operations(root, now=NOW)

    assert len(report) == 1
    assert report[0].phase is OperationPhase.TRASH_RETAINED
    assert read_journal(_journal_path(root, trash_id)).phase is OperationPhase.TRASH_RETAINED
    assert not (root / ".draft/operation.lock").exists()
    assert not (root / "pages/obsolete.md").exists()
    assert _package_snapshot(root, trash_id)


def test_restore_link_index_phase_crash_recovers_through_public_entry(
    draft_factory: DraftFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """restore 在索引 phase 中断：R 先收敛 completed（索引结果耐久、锁保留），再解关联 T。

    恢复不产生独立 revision：R 保持崩溃时已分配的 revision（spec §5/§12）。
    """
    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=NOW)
    crash_after_restore_phase(monkeypatch, OperationPhase.LINK_INDEX_UPDATING)
    with pytest.raises(SimulatedProcessExit):
        restore_retained_trash(root, pending.operation_id, now=NOW)
    monkeypatch.undo()

    restore_id = _read_journal(root, pending.operation_id)["metadata"]["restore_operation_id"]
    assert _read_journal(root, restore_id)["phase"] == "link_index_updating"
    assert _read_journal(root, restore_id)["link_index_revision"] == "2"

    _recover_through_public_entry(root)

    assert _read_journal(root, restore_id)["phase"] == "completed"
    assert _read_journal(root, restore_id)["link_index_result"] == "rebuild_required"
    assert _read_journal(root, restore_id)["link_index_revision"] == "2"
    t = _read_journal(root, pending.operation_id)
    assert t["phase"] == "rolled_back"
    # 提交路径（VERIFY_AND_COMMIT）保留 claim 作为审计痕迹；T 已 rolled_back，claim 惰性。
    assert t["metadata"].get("restore_operation_id") == restore_id
    assert not (root / ".draft/operation.lock").exists()
    assert (root / "pages/obsolete.md").read_text(encoding="utf-8") == OBSOLETE


def test_restore_link_index_phase_recovery_retains_lock_and_materials(
    draft_factory: DraftFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """retain_terminal_lock=True：索引终态已耐久，但锁和材料仍由双 journal 协调层拥有。"""
    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=NOW)
    crash_after_restore_phase(monkeypatch, OperationPhase.LINK_INDEX_UPDATING)
    with pytest.raises(SimulatedProcessExit):
        restore_retained_trash(root, pending.operation_id, now=NOW)
    monkeypatch.undo()
    restore_id = _read_journal(root, pending.operation_id)["metadata"]["restore_operation_id"]
    r_dir = root / ".draft/operations" / restore_id
    assert (r_dir / "originals/0000.bin").exists()

    from draft.operations import read_lock, recover_locked_operation

    result = recover_locked_operation(root, restore_id, retain_terminal_lock=True)

    # 索引终态已耐久，但锁与恢复材料仍由协调层保留，供 VERIFY_AND_COMMIT 继续。
    assert result.phase is OperationPhase.COMPLETED
    journal = _read_journal(root, restore_id)
    assert journal["phase"] == "completed"
    assert journal["link_index_result"] == "rebuild_required"
    assert journal["link_index_revision"] == "2"
    assert read_lock(root) == restore_id
    assert (r_dir / "originals/0000.bin").exists()

    # 公开恢复入口接手协调：验证、解关联、清材料、释放锁。
    _recover_through_public_entry(root)
    assert _read_journal(root, pending.operation_id)["phase"] == "rolled_back"
    assert not (root / ".draft/operation.lock").exists()


def test_restore_rollback_mid_phase_crash_recovers_through_public_entry(
    draft_factory: DraftFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """真实 restore 在 R 耐久进入 rolling_back 后中断：回滚收敛为 rolled_back + 解关联。

    回滚恢复最终 R=rolled_back、T=trash_retained 无 claim、权威包保留、锁释放；
    页面与父导航回到 restore 开始前（即 trash 后）的摘要（第十一轮 H1）。
    """
    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=NOW)
    _force_restore_rollback_validation(monkeypatch)
    crash_after_restore_phase(monkeypatch, OperationPhase.ROLLING_BACK)
    with pytest.raises(SimulatedProcessExit):
        restore_retained_trash(root, pending.operation_id, now=NOW)
    monkeypatch.undo()

    restore_id = _read_journal(root, pending.operation_id)["metadata"]["restore_operation_id"]
    assert _read_journal(root, restore_id)["phase"] == "rolling_back"

    _recover_through_public_entry(root)

    assert _read_journal(root, restore_id)["phase"] == "rolled_back"
    t = _read_journal(root, pending.operation_id)
    assert t["phase"] == "trash_retained"
    assert "restore_operation_id" not in t["metadata"]
    assert (root / ".draft/trash/outgoing" / pending.operation_id).is_dir()
    assert not (root / "pages/obsolete.md").exists()
    assert not (root / ".draft/operation.lock").exists()


def test_restore_mid_phase_broken_link_preserves_scene(
    draft_factory: DraftFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R=applying 且 T claim 缺失：按关联状态表归为 INCONSISTENT，保留现场（round-12 H1）。

    第十二轮把关联提升为三值：unclaimed 只对 ``rolled_back × trash_retained`` 合法；
    R=applying 的 unclaimed 现场无法由任何已批准顺序产生，报
    ``operation.inconsistent_state``（零写入），不再被 plan_invalid 误解释为"实现没接上"。
    """
    root, restore_id, trash_id = _apply_restore_mid_phase_crash(
        draft_factory, monkeypatch, OperationPhase.APPLYING
    )
    t_data = _read_journal(root, trash_id)
    del t_data["metadata"]["restore_operation_id"]
    _write_journal(root, trash_id, t_data)
    before_package = _package_snapshot(root, trash_id)

    with pytest.raises(DraftError, match=CheckCode.OPERATION_INCONSISTENT_STATE.value):
        recover_interrupted_operations(root)

    assert (root / ".draft/operation.lock").exists()
    assert _read_journal(root, restore_id)["phase"] == "applying"
    assert _package_snapshot(root, trash_id) == before_package


def test_restore_mid_phase_external_change_preserves_scene(
    draft_factory: DraftFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """目标页被改成 before/after 都无法识别的状态：恢复保留现场报 external_change。"""
    root, restore_id, trash_id = _apply_restore_mid_phase_crash(
        draft_factory, monkeypatch, OperationPhase.APPLYING
    )
    (root / "pages/obsolete.md").write_text("不可识别的并发垃圾内容\n", encoding="utf-8")
    before_package = _package_snapshot(root, trash_id)

    with pytest.raises(DraftError, match="operation.external_change"):
        recover_interrupted_operations(root)

    assert (root / ".draft/operation.lock").exists()
    assert _read_journal(root, restore_id)["phase"] == "applying"
    assert _read_journal(root, trash_id)["phase"] == "trash_retained"
    assert _package_snapshot(root, trash_id) == before_package


def test_restore_rolling_back_corrupt_original_preserves_scene(
    draft_factory: DraftFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """回滚现场 original 摘要被破坏：恢复保留现场报 operation.journal_corrupt。"""
    root, restore_id, trash_id = _apply_restore_mid_phase_crash(
        draft_factory, monkeypatch, OperationPhase.ROLLING_BACK
    )
    original = root / ".draft/operations" / restore_id / "originals" / "0000.bin"
    original.write_bytes(b"corrupted original bytes")
    before_package = _package_snapshot(root, trash_id)

    with pytest.raises(DraftError, match=CheckCode.OPERATION_JOURNAL_CORRUPT.value):
        recover_interrupted_operations(root)

    assert (root / ".draft/operation.lock").exists()
    assert _read_journal(root, restore_id)["phase"] == "rolling_back"
    assert _package_snapshot(root, trash_id) == before_package


def test_restore_mid_phase_observed_unrelated_change_preserves_scene(
    draft_factory: DraftFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """观察清单外的无关页面变化：恢复保留现场报 external_change（不静默提交）。"""
    root, restore_id, trash_id = _apply_restore_mid_phase_crash(
        draft_factory, monkeypatch, OperationPhase.APPLYING
    )
    (root / "pages/other.md").write_text(
        (root / "pages/other.md").read_text(encoding="utf-8") + "\n并发编辑。\n",
        encoding="utf-8",
    )
    before_package = _package_snapshot(root, trash_id)

    with pytest.raises(DraftError, match="operation.external_change"):
        recover_interrupted_operations(root)

    assert (root / ".draft/operation.lock").exists()
    assert _read_journal(root, restore_id)["phase"] == "applying"
    assert _package_snapshot(root, trash_id) == before_package


# ---------------------------------------------------------------------------
# 第十二轮 H1/H2：ABANDON 的 T 解关联耐久中间状态与 R 终态文件证明。
# 崩溃点由真实 producer 写出 T claim 删除后注入；正例不得手改最终 journal JSON。
# ---------------------------------------------------------------------------


def crash_after_restore_unclaim(monkeypatch: pytest.MonkeyPatch) -> None:
    """真实 writer 先耐久写入 T 的 restore_operation_id 删除再抛进程退出。

    只命中 ABANDON 执行路径中"删除 T claim"的那次 TRASH 日志写入；R=rolled_back 等
    RESTORE 写入不会被命中（H1 的 T 解关联耐久写点）。
    """
    # ABANDON 的 T 解关联写入发生在 trash.py::resolve_restore_execution，其命名空间
    # 绑定了 from draft.operations import write_journal 的函数对象，因此必须 patch
    # draft.trash.write_journal 才能拦截该写点（patch draft.operations.write_journal
    # 只影响 operations 模块自身调用）。
    import draft.trash as trash_module

    real_write = trash_module.write_journal
    fired = False

    def write_then_crash(
        journal: Journal, *, preflight: RecoveryPreflight | None = None
    ) -> None:
        nonlocal fired
        real_write(journal, preflight=preflight)
        if (
            not fired
            and journal.kind is OperationKind.TRASH
            and ("restore_operation_id" not in journal.metadata)
        ):
            fired = True
            raise SimulatedProcessExit

    monkeypatch.setattr(trash_module, "write_journal", write_then_crash)


def _converge_restore_to_rolled_back(root: Path, restore_id: str) -> None:
    """通过通用锁内恢复把 R 收敛为 rolled_back，保留锁与 T claim（H2 现场）。"""
    from draft.operations import recover_locked_operation

    recover_locked_operation(root, restore_id, retain_terminal_lock=True)


def _abandon_unclaimed_crash_scene(
    draft_factory: DraftFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[Path, str, str]:
    """真实 producer 现场：ABANDON 已耐久删除 T claim，尚未清理 R 材料/释放锁。

    返回 (root, restore_id, trash_id)：R=rolled_back、T=trash_retained 无 claim、
    锁仍属 R、R 恢复副本仍存在。
    """
    root, restore_id, trash_id = _apply_restore_mid_phase_crash(
        draft_factory, monkeypatch, OperationPhase.ROLLING_BACK
    )
    crash_after_restore_unclaim(monkeypatch)
    with pytest.raises(SimulatedProcessExit):
        _recover_through_public_entry(root)
    monkeypatch.undo()
    assert _read_journal(root, restore_id)["phase"] == "rolled_back"
    t = _read_journal(root, trash_id)
    assert t["phase"] == "trash_retained"
    assert "restore_operation_id" not in t["metadata"]
    assert (root / ".draft/operation.lock").exists()
    return root, restore_id, trash_id


@pytest.mark.parametrize("cleanup_state", ["intact", "partial", "complete"])
def test_abandon_unclaimed_intermediate_state_converges(
    draft_factory: DraftFactory,
    monkeypatch: pytest.MonkeyPatch,
    cleanup_state: str,
) -> None:
    """ABANDON 已耐久删除 T claim 后在不同清理进度中断：公开恢复入口幂等收敛（H1）。

    恢复完成：锁释放、T 保持 trash_retained 无 claim、权威包保留、R 终态 rolled_back、
    R 恢复副本清空。重复调用仍稳定，不删除 T 包。``partial``/``complete`` 通过删除
    崩溃现场遗留的副本叶/目录模拟清理中途/完成后中断的耐久状态，不手改 journal。
    """
    import shutil

    from draft.operations import read_lock

    root, restore_id, trash_id = _abandon_unclaimed_crash_scene(draft_factory, monkeypatch)
    r_dir = root / ".draft/operations" / restore_id
    staged = r_dir / "staged"
    if cleanup_state == "partial":
        # 清理中途：staged 叶已删除、目录残留（_clean_recovery_copies 幂等容忍缺失叶）。
        for leaf in staged.iterdir():
            leaf.unlink()
    elif cleanup_state == "complete" and staged.exists():
        # 清理已完成但锁未释放：目录整体已删除。
        shutil.rmtree(staged)

    _recover_through_public_entry(root)

    assert read_lock(root) is None
    assert _read_journal(root, restore_id)["phase"] == "rolled_back"
    t = _read_journal(root, trash_id)
    assert t["phase"] == "trash_retained"
    assert "restore_operation_id" not in t["metadata"]
    assert not (r_dir / "originals").exists()
    assert not (r_dir / "staged").exists()
    assert (root / ".draft/trash/outgoing" / trash_id).is_dir()

    # 重复调用仍幂等：不重写 T、不删除权威包、锁保持释放。
    _recover_through_public_entry(root)
    assert read_lock(root) is None
    assert (root / ".draft/trash/outgoing" / trash_id).is_dir()
    t_after = _read_journal(root, trash_id)
    assert t_after["phase"] == "trash_retained"
    assert "restore_operation_id" not in t_after["metadata"]


def _rollback_converged_scene(
    draft_factory: DraftFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[Path, str, str]:
    """真实 producer 现场：R 收敛为 rolled_back、T=trash_retained matched、锁属 R（H2）。"""
    root, restore_id, trash_id = _apply_restore_mid_phase_crash(
        draft_factory, monkeypatch, OperationPhase.ROLLING_BACK
    )
    _converge_restore_to_rolled_back(root, restore_id)
    assert _read_journal(root, restore_id)["phase"] == "rolled_back"
    t = _read_journal(root, trash_id)
    assert t["phase"] == "trash_retained"
    assert "restore_operation_id" in t["metadata"]
    assert (root / ".draft/operation.lock").exists()
    return root, restore_id, trash_id


@pytest.mark.parametrize(
    ("target_setup", "expected_code"),
    [
        ("before", None),
        ("after", "operation.external_change"),
        ("wrong_bytes", "operation.external_change"),
        ("directory", "operation.external_change"),
        ("symlink", CheckCode.PATH_SYMLINK_ESCAPE.value),
    ],
)
def test_abandon_requires_terminal_target_proof(
    draft_factory: DraftFactory,
    monkeypatch: pytest.MonkeyPatch,
    target_setup: str,
    expected_code: str | None,
) -> None:
    """R=rolled_back 消费 ABANDON 前必须证明 target 仍为 before（H2）。

    before 分区完成放弃；after/wrong bytes 报 external_change；目录化目标报
    external_change（不可读取目标不是 before）；链接目标报更精确的
    path.symlink_escape。非 before 分区必须保留 T journal bytes、锁与权威包。
    公开恢复入口必须覆盖该状态分区。
    """
    from draft.operations import read_lock

    root, restore_id, trash_id = _rollback_converged_scene(draft_factory, monkeypatch)
    target = root / "pages/obsolete.md"
    before_t = _journal_path(root, trash_id).read_bytes()
    before_lock = (root / ".draft/operation.lock").read_bytes()
    before_package = _package_snapshot(root, trash_id)

    if target_setup == "after":
        target.write_text(OBSOLETE, encoding="utf-8")
    elif target_setup == "wrong_bytes":
        target.write_text("无法识别的并发垃圾内容\n", encoding="utf-8")
    elif target_setup == "directory":
        target.mkdir(parents=True)
    elif target_setup == "symlink":
        target.symlink_to(root / "pages" / "other.md")

    if expected_code is None:
        _recover_through_public_entry(root)
        assert read_lock(root) is None
        t = _read_journal(root, trash_id)
        assert t["phase"] == "trash_retained"
        assert "restore_operation_id" not in t["metadata"]
        assert (root / ".draft/trash/outgoing" / trash_id).is_dir()
        return

    with pytest.raises(DraftError) as caught:
        _recover_through_public_entry(root)
    assert caught.value.code == expected_code
    # 验证失败不得先写 T、清副本或解锁：场景必须原样保留。
    assert _journal_path(root, trash_id).read_bytes() == before_t
    assert (root / ".draft/operation.lock").read_bytes() == before_lock
    assert _package_snapshot(root, trash_id) == before_package
    assert _read_journal(root, restore_id)["phase"] == "rolled_back"


@pytest.mark.parametrize(
    ("target_setup", "expected_code"),
    [
        ("after", "operation.external_change"),
        ("directory", "operation.external_change"),
    ],
)
def test_abandon_unclaimed_finish_requires_terminal_target_proof(
    draft_factory: DraftFactory,
    monkeypatch: pytest.MonkeyPatch,
    target_setup: str,
    expected_code: str,
) -> None:
    """FINISH_ABANDON_CLEANUP 同样不得因 T 已解关联就跳过 R 终态证明（H2）。

    公开恢复入口必须覆盖该状态分区。
    """
    root, restore_id, trash_id = _abandon_unclaimed_crash_scene(draft_factory, monkeypatch)
    target = root / "pages/obsolete.md"
    before_t = _journal_path(root, trash_id).read_bytes()

    if target_setup == "after":
        target.write_text(OBSOLETE, encoding="utf-8")
    elif target_setup == "directory":
        target.mkdir(parents=True)

    with pytest.raises(DraftError) as caught:
        _recover_through_public_entry(root)
    assert caught.value.code == expected_code
    assert _journal_path(root, trash_id).read_bytes() == before_t
    assert (root / ".draft/operation.lock").exists()
    assert _read_journal(root, restore_id)["phase"] == "rolled_back"


# ---------------------------------------------------------------------------
# 第十三轮 H1：restore 在 T 认领之前的合法崩溃窗口。同值 TRASH_UNCLAIMED 在
# "认领尚未发生"（R=allocating bootstrap）与"ABANDON 已删除 claim"（R=rolled_back）
# 是两个不同恢复阶段：前者由新动作 ABANDON_UNCLAIMED_BOOTSTRAP 收敛，后者由既有
# FINISH_ABANDON_CLEANUP 收敛。正例场景必须来自真实 restore_retained_trash 写点。
# ---------------------------------------------------------------------------


def _restore_preclaim_crash_scene(
    draft_factory: DraftFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[Path, str, str]:
    """真实 producer 现场：R 已取得锁并预分配，T claim 尚未耐久写入。

    崩溃注入在真实 writer 写出 T 的 ``restore_operation_id`` 之前，不手改最终
    journal。返回 (root, restore_id, trash_id)：R=allocating（严格 pre-claim
    bootstrap）、T=trash_retained 无 claim、锁属 R、权威包完整。
    """
    import draft.trash as trash_module

    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=NOW)
    real_write = trash_module.write_journal
    fired = False

    def write_then_crash(
        journal: Journal, *, preflight: RecoveryPreflight | None = None
    ) -> None:
        nonlocal fired
        if (
            not fired
            and journal.kind is OperationKind.TRASH
            and "restore_operation_id" in journal.metadata
        ):
            fired = True
            raise SimulatedProcessExit
        real_write(journal, preflight=preflight)

    monkeypatch.setattr(trash_module, "write_journal", write_then_crash)
    with pytest.raises(SimulatedProcessExit):
        restore_retained_trash(root, pending.operation_id, now=NOW)
    monkeypatch.undo()

    from draft.operations import read_lock

    restore_id = read_lock(root)
    assert restore_id is not None
    r = _read_journal(root, restore_id)
    assert r["phase"] == "allocating"
    assert r["mutations"] == []
    assert r["observations"] == []
    assert r["remove_empty_directories"] == []
    assert r["metadata"] == {"restores_trash_operation": pending.operation_id}
    t = _read_journal(root, pending.operation_id)
    assert t["phase"] == "trash_retained"
    assert "restore_operation_id" not in t["metadata"]
    return root, restore_id, pending.operation_id


def crash_after_restore_rolled_back(monkeypatch: pytest.MonkeyPatch) -> None:
    """真实 writer 先耐久写入 R=rolled_back 再抛进程退出（新动作的耐久写点）。

    只命中 ABANDON_UNCLAIMED_BOOTSTRAP 把 R 转为 rolled_back 的那次 RESTORE 写入。
    """
    import draft.trash as trash_module

    real_write = trash_module.write_journal
    fired = False

    def write_then_crash(
        journal: Journal, *, preflight: RecoveryPreflight | None = None
    ) -> None:
        nonlocal fired
        real_write(journal, preflight=preflight)
        if (
            not fired
            and journal.kind is OperationKind.RESTORE
            and journal.phase is OperationPhase.ROLLED_BACK
        ):
            fired = True
            raise SimulatedProcessExit

    monkeypatch.setattr(trash_module, "write_journal", write_then_crash)


def test_restore_preclaim_crash_converges(
    draft_factory: DraftFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """真实 producer 在写 T claim 前中断：公开 recovery 幂等收敛（round-13 H1）。

    收敛：R 耐久转为 rolled_back、R 登记材料清理、锁释放；T journal bytes 与权威包
    字节完全不变、T 无 claim。重复调用无副作用。修复前公开入口报
    operation.inconsistent_state，锁永久保留（红灯）。
    """
    from draft.operations import read_lock

    root, restore_id, trash_id = _restore_preclaim_crash_scene(draft_factory, monkeypatch)
    before_t = _journal_path(root, trash_id).read_bytes()
    before_package = _package_snapshot(root, trash_id)

    _recover_through_public_entry(root)

    assert read_lock(root) is None
    assert _read_journal(root, restore_id)["phase"] == "rolled_back"
    assert _journal_path(root, trash_id).read_bytes() == before_t
    assert _package_snapshot(root, trash_id) == before_package
    r_dir = root / ".draft/operations" / restore_id
    assert not (r_dir / "originals").exists()
    assert not (r_dir / "staged").exists()
    t = _read_journal(root, trash_id)
    assert t["phase"] == "trash_retained"
    assert "restore_operation_id" not in t["metadata"]

    _recover_through_public_entry(root)
    assert read_lock(root) is None
    assert _journal_path(root, trash_id).read_bytes() == before_t
    assert _package_snapshot(root, trash_id) == before_package


def test_restore_preclaim_rolled_back_second_crash_converges_via_finish(
    draft_factory: DraftFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """新动作把 R=rolled_back 耐久后再次中断：下一次 recover 走既有 FINISH（H1）。

    验证要求：第二次中断后 R=rolled_back、T=trash_retained 无 claim；恢复后 T bytes
    与包不变、R 材料清空、锁释放；重复 recover 无副作用。不得新增第三套后半段清理器。
    """
    from draft.operations import read_lock

    root, restore_id, trash_id = _restore_preclaim_crash_scene(draft_factory, monkeypatch)
    crash_after_restore_rolled_back(monkeypatch)
    with pytest.raises(SimulatedProcessExit):
        _recover_through_public_entry(root)
    monkeypatch.undo()
    assert _read_journal(root, restore_id)["phase"] == "rolled_back"
    t = _read_journal(root, trash_id)
    assert t["phase"] == "trash_retained"
    assert "restore_operation_id" not in t["metadata"]

    before_t = _journal_path(root, trash_id).read_bytes()
    before_package = _package_snapshot(root, trash_id)
    _recover_through_public_entry(root)
    assert read_lock(root) is None
    assert _journal_path(root, trash_id).read_bytes() == before_t
    assert _package_snapshot(root, trash_id) == before_package
    r_dir = root / ".draft/operations" / restore_id
    assert not (r_dir / "originals").exists()
    assert not (r_dir / "staged").exists()
    assert _read_journal(root, restore_id)["phase"] == "rolled_back"

    _recover_through_public_entry(root)
    assert read_lock(root) is None
    assert _journal_path(root, trash_id).read_bytes() == before_t


_NON_BOOTSTRAP_DEVIATIONS = ("observation", "mutation", "remove_dir", "extra_metadata")


@pytest.mark.parametrize("deviation", _NON_BOOTSTRAP_DEVIATIONS)
def test_restore_preclaim_non_bootstrap_is_inconsistent(
    draft_factory: DraftFactory,
    monkeypatch: pytest.MonkeyPatch,
    deviation: str,
) -> None:
    """allocating+unclaimed 但任一维度偏离 bootstrap：零写入保留现场（round-13 H1）。

    非法状态可以手工构造，但每个只改变一个维度：observation/mutation/remove_dir/
    额外 metadata。公开 recovery 必须拒绝，不得把无法证明 bootstrap 的状态
    解释为放弃、成功或无关。
    """
    import json

    from draft.operations import read_lock

    root, restore_id, trash_id = _restore_preclaim_crash_scene(draft_factory, monkeypatch)
    journal_path = _journal_path(root, restore_id)
    data = json.loads(journal_path.read_text(encoding="utf-8"))
    if deviation == "observation":
        data["observations"] = [
            {
                "path": "pages/obsolete.md",
                "kind": "file",
                "sha256": "f" * 64,
                "members": [],
            }
        ]
    elif deviation == "mutation":
        data["mutations"] = [
            {
                "path": "pages/obsolete.md",
                "kind": "write",
                "before_sha256": None,
                "after_sha256": "f" * 64,
                "original": None,
                "staged": "staged/0000.bin",
                "applied": False,
            }
        ]
    elif deviation == "remove_dir":
        data["remove_empty_directories"] = ["pages/empty"]
    elif deviation == "extra_metadata":
        data["metadata"]["extra"] = "x"
    journal_path.write_text(json.dumps(data), encoding="utf-8")
    before = snapshot_tree(root)

    with pytest.raises(DraftError) as caught:
        _recover_through_public_entry(root)
    assert caught.value.code == CheckCode.OPERATION_INCONSISTENT_STATE.value
    assert snapshot_tree(root) == before
    assert read_lock(root) == restore_id
    r_after = _read_journal(root, restore_id)
    assert r_after["phase"] == "allocating"
    assert r_after["metadata"]["restores_trash_operation"] == trash_id


# ---------------------------------------------------------------------------
# 第十二轮 M1：unapplied proof 只允许在决策需要时（ALLOCATING/PREPARED）采集。
# 中段/终态相位不得读取恢复目标，否则会引入本不存在的失败路径并绕过通用恢复器。
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "phase",
    [
        OperationPhase.APPLYING,
        OperationPhase.VALIDATING,
        OperationPhase.COMPLETED,
        OperationPhase.ROLLING_BACK,
        OperationPhase.ROLLED_BACK,
    ],
)
def test_restore_non_allocating_phases_do_not_collect_unapplied_proof(
    draft_factory: DraftFactory,
    monkeypatch: pytest.MonkeyPatch,
    phase: OperationPhase,
) -> None:
    """非 allocating/prepared 相位不得采集 unapplied proof（spy 一旦被调用即失败）。

    _proven_unapplied_restore 只对 ALLOCATING/PREPARED 有意义；其他相位读取目标会
    引入本来不存在的失败路径并绕过通用恢复器（round-12 M1）。公开恢复入口共享同一
    _recover_locked_restore，故以公开入口恢复真实现场并断言收敛。
    """
    root, restore_id, trash_id = _apply_restore_mid_phase_crash(draft_factory, monkeypatch, phase)
    import draft.trash as trash_module

    def forbidden(*args: object, **kwargs: object) -> bool:
        raise AssertionError(
            f"unapplied proof collected for non-allocating/prepared phase {phase.value}"
        )

    monkeypatch.setattr(trash_module, "_proven_unapplied_restore", forbidden)

    _recover_through_public_entry(root)

    from draft.operations import read_lock

    assert read_lock(root) is None
    if phase is OperationPhase.ROLLING_BACK or phase is OperationPhase.ROLLED_BACK:
        assert _read_journal(root, restore_id)["phase"] == "rolled_back"
        t = _read_journal(root, trash_id)
        assert t["phase"] == "trash_retained"
        assert "restore_operation_id" not in t["metadata"]
    else:
        assert _read_journal(root, restore_id)["phase"] == "completed"
        assert _read_journal(root, trash_id)["phase"] == "rolled_back"


def test_restore_prepared_rejects_stale_unapplied_proof_between_reads(
    draft_factory: DraftFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R=PREPARED：刷新后未能再次证明未应用时失败关闭并保留现场。"""
    root, restore_id, trash_id = _apply_restore_mid_phase_crash(
        draft_factory, monkeypatch, OperationPhase.PREPARED
    )
    import draft.trash as trash_module

    calls: list[object] = []

    def changing_proof(*args: object, **kwargs: object) -> bool:
        calls.append(1)
        return len(calls) == 1

    monkeypatch.setattr(trash_module, "_proven_unapplied_restore", changing_proof)

    with pytest.raises(DraftError) as caught:
        _recover_through_public_entry(root)

    assert caught.value.code == CheckCode.OPERATION_INCONSISTENT_STATE.value
    assert len(calls) >= 2
    from draft.operations import read_lock

    assert read_lock(root) == restore_id
    assert _read_journal(root, restore_id)["phase"] == "prepared"
    t = _read_journal(root, trash_id)
    assert t["phase"] == "trash_retained"
    assert t["metadata"]["restore_operation_id"] == restore_id


def test_restore_applying_directory_target_stable_error(
    draft_factory: DraftFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R=applying 且目标被目录化：进入通用恢复器返回 external_change，不泄漏 OSError（M1）。

    修复前 _proven_unapplied_restore 在进入通用恢复器之前对目录目标泄漏
    IsADirectoryError；修复后该 phase 不采集 proof，目录目标由通用恢复器的 artifact
    边界稳定判为 external_change，锁与 R/T 保留。
    """
    root, restore_id, trash_id = _apply_restore_mid_phase_crash(
        draft_factory, monkeypatch, OperationPhase.APPLYING
    )
    (root / "pages/obsolete.md").mkdir(parents=True)
    before_package = _package_snapshot(root, trash_id)

    with pytest.raises(DraftError) as caught:
        _recover_through_public_entry(root)
    assert caught.value.code == "operation.external_change"
    assert (root / ".draft/operation.lock").exists()
    assert _read_journal(root, restore_id)["phase"] == "applying"
    assert _read_journal(root, trash_id)["phase"] == "trash_retained"
    assert _package_snapshot(root, trash_id) == before_package


def test_restore_applying_symlink_target_stable_error(
    draft_factory: DraftFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R=applying 且目标被替换为链接：稳定领域错误，不泄漏 OSError（M1）。"""
    root, restore_id, trash_id = _apply_restore_mid_phase_crash(
        draft_factory, monkeypatch, OperationPhase.APPLYING
    )
    (root / "pages/obsolete.md").symlink_to(root / "pages" / "other.md")
    before_package = _package_snapshot(root, trash_id)

    with pytest.raises(DraftError) as caught:
        _recover_through_public_entry(root)
    assert caught.value.code in (
        "operation.external_change",
        CheckCode.PATH_SYMLINK_ESCAPE.value,
    )
    assert (root / ".draft/operation.lock").exists()
    assert _read_journal(root, restore_id)["phase"] == "applying"
    assert _package_snapshot(root, trash_id) == before_package


def test_restore_prepared_unreadable_target_not_abandoned(
    draft_factory: DraftFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R=PREPARED 且目标不可读（目录化）：proof 无法证明，不得进入 ABANDON（M1）。

    _proven_unapplied_restore 对不可读取目标安全返回"无法证明"，纯表得 INCONSISTENT，
    保留 R/T、锁与材料；不泄漏 IsADirectoryError，也不因无法证明而猜成放弃。
    """
    root, restore_id, trash_id = _apply_restore_mid_phase_crash(
        draft_factory, monkeypatch, OperationPhase.PREPARED
    )
    (root / "pages/obsolete.md").mkdir(parents=True)
    before_lock = (root / ".draft/operation.lock").read_bytes()
    before_package = _package_snapshot(root, trash_id)

    with pytest.raises(DraftError) as caught:
        recover_interrupted_operations(root, now=NOW)
    assert caught.value.code == CheckCode.OPERATION_INCONSISTENT_STATE.value
    assert (root / ".draft/operation.lock").read_bytes() == before_lock
    assert _read_journal(root, restore_id)["phase"] == "prepared"
    assert _read_journal(root, trash_id)["phase"] == "trash_retained"
    assert _package_snapshot(root, trash_id) == before_package


# ---------------------------------------------------------------------------
# 第十二轮 H4：inode 身份读取失败不能折叠成幂等缺失，避免错误成功。
# ---------------------------------------------------------------------------


def _committed_cleanup_scene(
    draft_factory: DraftFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[Path, str, str]:
    """真实 restore 已提交清理现场：evidence 已发布、包叶未删、锁属 R。

    返回 (root, restore_id, trash_id)：R=completed、T=rolled_back、T 目录含
    cleanup-evidence.json、权威包完整保留。evidence 由真实 producer 耐久写出。
    """
    import draft.trash_package as tp_module
    from draft.trash_package import PackageAuthorization

    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=NOW)
    real_write_evidence = tp_module._write_cleanup_evidence  # pyright: ignore[reportPrivateUsage]
    fired = False

    def write_then_crash(
        journal: Journal,
        auth: PackageAuthorization,
        leaves_bytes: dict[Path, bytes],
        *,
        preflight: RecoveryPreflight | None = None,
    ) -> None:
        nonlocal fired
        real_write_evidence(journal, auth, leaves_bytes, preflight=preflight)
        if not fired:
            fired = True
            raise SimulatedProcessExit

    monkeypatch.setattr(tp_module, "_write_cleanup_evidence", write_then_crash)
    with pytest.raises(SimulatedProcessExit):
        restore_retained_trash(root, pending.operation_id, now=NOW)
    monkeypatch.undo()

    trash_id = pending.operation_id
    restore_id = _read_journal(root, trash_id)["metadata"]["restore_operation_id"]
    assert _read_journal(root, trash_id)["phase"] == "rolled_back"
    assert (root / ".draft/operation.lock").exists()
    return root, restore_id, trash_id


def _inject_evidence_consume_stat_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    """只在 evidence 消费前身份捕获（_name_node 的 os.stat）注入 PermissionError。

    classify 用 os.lstat、_name_node 用 os.stat，因此 deny os.stat 只命中身份捕获，
    不干扰证据分类（H4：只测身份读取失败，不是分类失败）。
    """
    import draft.operations as ops_module
    import draft.trash_package as tp_module

    real_consume = tp_module._consume_cleanup_evidence_name  # pyright: ignore[reportPrivateUsage]
    state = {"in_consume": False}

    def enter_consume(journal: Journal, relative: Path) -> None:
        state["in_consume"] = True
        real_consume(journal, relative)

    monkeypatch.setattr(tp_module, "_consume_cleanup_evidence_name", enter_consume)
    real_stat = ops_module.os.stat

    def deny_evidence_identity_stat(
        name: str | bytes | os.PathLike[str],
        *,
        dir_fd: int | None = None,
        follow_symlinks: bool = True,
    ) -> os.stat_result:
        if state["in_consume"] and dir_fd is not None:
            fspath = ops_module.os.fspath(name)
            text = fspath if isinstance(fspath, str) else fspath.decode(errors="surrogateescape")
            if "cleanup-evidence.json" in text:
                raise PermissionError(13, "Permission denied")
        return real_stat(name, dir_fd=dir_fd, follow_symlinks=follow_symlinks)

    monkeypatch.setattr(ops_module.os, "stat", deny_evidence_identity_stat)


def test_evidence_consume_identity_stat_failure_preserves_scene(
    draft_factory: DraftFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """evidence 消费前身份复核 EACCES：recover 报 trash.package_corrupt，不错误完成（H4）。

    修复前 _name_node 把 EACCES 折叠为 None，消费点当作"evidence 已消失、幂等"，
    旧恢复路径返回 completed 并释放锁，但 evidence 仍残留（错误成功）。修复后身份
    读取失败按 evidence code/path 抛稳定错误，锁与包/材料保留；移除故障后收敛。
    """
    from draft.operations import read_lock

    root, restore_id, trash_id = _committed_cleanup_scene(draft_factory, monkeypatch)
    t_dir = root / ".draft/operations" / trash_id
    before_t = _journal_path(root, trash_id).read_bytes()
    _inject_evidence_consume_stat_failure(monkeypatch)

    # 注入点位于 evidence 消费前：此刻授权包叶已按清理流程合法删除，失败不得再错误
    # 完成/解锁；evidence 与锁必须保留，T journal 字节不变。
    with pytest.raises(DraftError) as caught:
        recover_interrupted_operations(root, now=NOW)
    assert caught.value.code == CheckCode.TRASH_PACKAGE_CORRUPT.value
    assert read_lock(root) == restore_id  # 锁仍属 R，未错误完成/解锁。
    assert _journal_path(root, trash_id).read_bytes() == before_t
    assert (t_dir / "cleanup-evidence.json").exists()

    # 移除故障后再次 recover 收敛：包叶删除、evidence 消费、锁释放。
    monkeypatch.undo()
    recover_interrupted_operations(root, now=NOW)
    assert read_lock(root) is None
    assert not (t_dir / "cleanup-evidence.json").exists()
    assert _read_journal(root, restore_id)["phase"] == "completed"


def _craft_restore_pair_scene(
    root: Path,
    trash_id: str,
    restore_phase: OperationPhase,
    trash_phase: OperationPhase,
) -> str:
    """手写不可能的 R/T 双日志组合（parser/非法状态测试，不是生产者证据）。"""
    import json as json_module

    restore_id = "c" * 32
    t_data = _read_journal(root, trash_id)
    t_data["phase"] = trash_phase.value
    # rollback 路径禁止链接索引字段（journal v4 字段矩阵）：手写 rolled_back 现场
    # 必须是合法 journal，否则用例只测到解析拒绝而非恢复决策。
    if trash_phase in (OperationPhase.ROLLING_BACK, OperationPhase.ROLLED_BACK):
        for key in ("link_index_revision", "link_index_result", "link_index_sha256"):
            t_data.pop(key, None)
    t_data["metadata"]["restore_operation_id"] = restore_id
    r_data: dict[str, object] = {
        "journal_version": JOURNAL_VERSION,
        "operation_id": restore_id,
        "kind": "restore",
        "phase": restore_phase.value,
        "root_state": "registered",
        "observations": [],
        "mutations": [],
        "remove_empty_directories": [],
        "metadata": {"restores_trash_operation": trash_id},
    }
    _write_journal(root, restore_id, r_data)
    _write_journal(root, trash_id, t_data)
    lock = root / ".draft/operation.lock"
    lock.write_text(json_module.dumps({"operation_id": restore_id}), encoding="utf-8")
    return restore_id


@pytest.mark.parametrize(
    ("restore_phase", "trash_phase"),
    [
        (OperationPhase.ROLLED_BACK, OperationPhase.ROLLED_BACK),
        (OperationPhase.PREPARED, OperationPhase.ROLLED_BACK),
    ],
)
def test_restore_impossible_pair_reports_inconsistent_without_writes(
    draft_factory: DraftFactory,
    restore_phase: OperationPhase,
    trash_phase: OperationPhase,
) -> None:
    """不可能 R/T 组合在任何 journal 写入前报 inconsistent，保留现场（第十一轮 M1）。"""
    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=NOW)
    restore_id = _craft_restore_pair_scene(root, pending.operation_id, restore_phase, trash_phase)
    before_r = _read_journal(root, restore_id)
    before_t = _read_journal(root, pending.operation_id)
    before_package = _package_snapshot(root, pending.operation_id)

    with pytest.raises(DraftError, match=CheckCode.OPERATION_INCONSISTENT_STATE.value):
        recover_interrupted_operations(root)

    assert _read_journal(root, restore_id) == before_r
    assert _read_journal(root, pending.operation_id) == before_t
    assert _package_snapshot(root, pending.operation_id) == before_package
    assert (root / ".draft/operation.lock").exists()


def test_verify_commit_branch_still_requires_complete_package(
    draft_factory: DraftFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R=completed、T=trash_retained（提交前）时包损坏仍是硬要求：recover 必须拒绝。

    延迟加载不能放宽提交前证明：完整包是 restore 内容与提交的信任根（第十轮 H2）。
    """
    from draft.trash_lifecycle import recover_interrupted_operations

    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=NOW)

    # R=completed 后、T 翻转前崩溃：保留 R 锁、T=trash_retained、权威包。
    def crash_verify(*args: object, **kwargs: object) -> None:
        raise RuntimeError("injected crash after R completed")

    monkeypatch.setattr("draft.trash.verify_restore_after_state", crash_verify)
    with pytest.raises(RuntimeError, match="injected crash"):
        restore_retained_trash(root, pending.operation_id, now=NOW)
    monkeypatch.undo()
    assert _read_journal(root, pending.operation_id)["phase"] == "trash_retained"
    assert (root / ".draft/operation.lock").exists()

    # 提交前破坏权威包。
    manifest = root / ".draft/trash/outgoing" / pending.operation_id / "package.json"
    manifest.write_text("{corrupted", encoding="utf-8")

    with pytest.raises(DraftError, match=CheckCode.TRASH_PACKAGE_CORRUPT.value):
        recover_interrupted_operations(root)
    with pytest.raises(DraftError, match=CheckCode.TRASH_PACKAGE_CORRUPT.value):
        recover_interrupted_operations(root)
    # 保留 R/T 关联、锁与包现场，等待人工处理。
    assert (root / ".draft/operation.lock").exists()
    assert _read_journal(root, pending.operation_id)["phase"] == "trash_retained"


def test_completed_restore_with_extra_mutation_is_rejected(
    draft_factory: DraftFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R=completed 夹带额外变更（超出 T 结构变更集合）时，终态证明必须拒绝并保留权威包。"""
    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=NOW)

    # 先让正常恢复完成 R=completed，但在 T 解关联前崩溃以保留现场。
    def crash_verify(*args: object, **kwargs: object) -> None:
        raise RuntimeError("injected crash after R completed")

    monkeypatch.setattr("draft.trash.verify_restore_after_state", crash_verify)
    with pytest.raises(RuntimeError, match="injected crash"):
        restore_retained_trash(root, pending.operation_id, now=NOW)
    monkeypatch.undo()

    r_id = _other_operation_dirs(root, pending.operation_id)[0].name
    # 伪造：在合法 R completed 的变更集合里夹带一个额外删除变更。
    r_data = _read_journal(root, r_id)
    r_data["mutations"].append(
        {
            "path": "pages/other.md",
            "kind": "delete",
            "before_sha256": "f" * 64,
            "after_sha256": None,
            "original": f"originals/{len(r_data['mutations']):04d}.bin",
            "staged": None,
            "applied": True,
        }
    )
    _write_journal(root, r_id, r_data)
    before_package = _package_snapshot(root, pending.operation_id)

    with pytest.raises(DraftError, match=CheckCode.OPERATION_INCONSISTENT_STATE.value):
        recover_interrupted_operations(root)

    # 权威包、锁、T 全部保留：绝不因伪造 completed 删除权威包。
    assert _package_snapshot(root, pending.operation_id) == before_package
    assert (root / ".draft/operation.lock").exists()
    assert _read_journal(root, pending.operation_id)["phase"] == "trash_retained"


def test_completed_restore_with_wrong_parent_content_is_rejected(
    draft_factory: DraftFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R 伪造父页 after（自报哈希与活文件一致但内容多了额外字节）时，独立证明必须拒绝。"""
    import hashlib

    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=NOW)

    def crash_verify(*args: object, **kwargs: object) -> None:
        raise RuntimeError("injected crash after R completed")

    monkeypatch.setattr("draft.trash.verify_restore_after_state", crash_verify)
    with pytest.raises(RuntimeError, match="injected crash"):
        restore_retained_trash(root, pending.operation_id, now=NOW)
    monkeypatch.undo()

    r_id = _other_operation_dirs(root, pending.operation_id)[0].name
    # 伪造：活父页在正确还原基础上追加额外内容，并把 R 的父页 after 改成其哈希，
    # 使“活文件 == R 自报 after”这一自证成立，但父页已不再是回收后内容 + 页面导航。
    parent = root / "index.md"
    forged_parent = parent.read_bytes() + "\n伪造的额外内容。\n".encode()
    parent.write_bytes(forged_parent)
    forged_after = hashlib.sha256(forged_parent).hexdigest()
    r_data = _read_journal(root, r_id)
    for mutation in r_data["mutations"]:
        if mutation["path"] == "index.md" and mutation["kind"] == "write":
            mutation["after_sha256"] = forged_after
    _write_journal(root, r_id, r_data)
    before_package = _package_snapshot(root, pending.operation_id)

    with pytest.raises(DraftError, match=CheckCode.OPERATION_INCONSISTENT_STATE.value):
        recover_interrupted_operations(root)

    assert _package_snapshot(root, pending.operation_id) == before_package
    assert (root / ".draft/operation.lock").exists()
    assert _read_journal(root, pending.operation_id)["phase"] == "trash_retained"


def test_completed_restore_with_forged_extra_empty_section_is_rejected(
    draft_factory: DraftFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """父页被追加一个与本次导航无关的空 ``## 子主题`` 小节时，独立证明必须拒绝。

    回归 P1：旧实现会清洗全页所有空 ``## 子主题`` 小节，把这个伪造小节一并抹掉，
    使证明哈希仍然吻合；新实现只移除规范导航所在的那一个小节，伪造小节必须留痕。
    """
    import hashlib

    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=NOW)

    def crash_verify(*args: object, **kwargs: object) -> None:
        raise RuntimeError("injected crash after R completed")

    monkeypatch.setattr("draft.trash.verify_restore_after_state", crash_verify)
    with pytest.raises(RuntimeError, match="injected crash"):
        restore_retained_trash(root, pending.operation_id, now=NOW)
    monkeypatch.undo()

    r_id = _other_operation_dirs(root, pending.operation_id)[0].name
    # 伪造：在正确还原的父页末尾追加一个额外的空「## 子主题」小节（不含规范导航），
    # 并把 R 的父页 after 改成其哈希，使逐变更校验成立，只有独立证明能识破。
    parent = root / "index.md"
    forged_parent = parent.read_bytes() + "\n## 子主题\n".encode()
    parent.write_bytes(forged_parent)
    forged_after = hashlib.sha256(forged_parent).hexdigest()
    r_data = _read_journal(root, r_id)
    for mutation in r_data["mutations"]:
        if mutation["path"] == "index.md" and mutation["kind"] == "write":
            mutation["after_sha256"] = forged_after
    _write_journal(root, r_id, r_data)
    before_package = _package_snapshot(root, pending.operation_id)

    with pytest.raises(DraftError, match=CheckCode.OPERATION_INCONSISTENT_STATE.value):
        recover_interrupted_operations(root)

    assert _package_snapshot(root, pending.operation_id) == before_package
    assert (root / ".draft/operation.lock").exists()
    assert _read_journal(root, pending.operation_id)["phase"] == "trash_retained"


def build_sole_item_section_draft(draft_factory: DraftFactory) -> Path:
    """父页有已存在的 ``## 子主题`` 小节、且规范导航是小节内唯一一项。"""
    return draft_factory(
        {
            "index.md": (
                "# Topic\n\n> 状态：`已关闭：纯导航页，不表达独立结论`\n\n"
                "## 子主题\n\n- [唯一](pages/only.md)\n"
            ),
            "pages/only.md": (
                "# 唯一\n\n> 状态：`待讨论`\n>\n> 父主题：[根索引](../index.md)\n\n唯一的正文。\n"
            ),
        }
    )


def build_bare_list_parent_draft(draft_factory: DraftFactory) -> Path:
    """父页没有 ``## 子主题`` 小节，规范导航是直接列表项（恢复时 append 新建小节）。"""
    return draft_factory(
        {
            "index.md": (
                "# Topic\n\n> 状态：`已关闭：纯导航页，不表达独立结论`\n\n- [唯一](pages/only.md)\n"
            ),
            "pages/only.md": (
                "# 唯一\n\n> 状态：`待讨论`\n>\n> 父主题：[根索引](../index.md)\n\n唯一的正文。\n"
            ),
        }
    )


def test_restore_with_preexisting_sole_item_section_completes(
    draft_factory: DraftFactory,
) -> None:
    """小节原已存在（回收后留空小节头）：只去导航即可回到 parent_sha256，恢复必须完成。"""
    root = build_sole_item_section_draft(draft_factory)
    pending = trash_page(root, Path("pages/only.md"), now=NOW)
    # 回收后父页保留空的「## 子主题」小节头。
    assert "## 子主题" in (root / "index.md").read_text(encoding="utf-8")

    result = restore_retained_trash(root, pending.operation_id, now=NOW)

    assert result.phase is OperationPhase.COMPLETED
    assert (root / "pages/only.md").is_file()
    assert check_draft(root).errors == ()


def test_restore_with_append_created_section_completes(
    draft_factory: DraftFactory,
) -> None:
    """父页原本没有小节（append 新建）：连新建空小节一并去掉才回到 parent_sha256。"""
    root = build_bare_list_parent_draft(draft_factory)
    pending = trash_page(root, Path("pages/only.md"), now=NOW)
    assert "## 子主题" not in (root / "index.md").read_text(encoding="utf-8")

    result = restore_retained_trash(root, pending.operation_id, now=NOW)

    assert result.phase is OperationPhase.COMPLETED
    restored = (root / "index.md").read_text(encoding="utf-8")
    assert "## 子主题" in restored
    assert "- [唯一](pages/only.md)" in restored
    assert check_draft(root).errors == ()


def test_completed_restore_with_trailing_content_on_nav_line_is_rejected(
    draft_factory: DraftFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """规范导航行尾部被追加内容时，独立证明必须拒绝。

    回归 P1：旧实现把导航行整体排除在「小节是否有其他内容」判定之外，同行追加的
    字节会被连同小节一起抹掉；新实现先对导航行应用移除编辑再检查剩余字节。
    """
    import hashlib

    root = build_sole_item_section_draft(draft_factory)
    pending = trash_page(root, Path("pages/only.md"), now=NOW)

    def crash_verify(*args: object, **kwargs: object) -> None:
        raise RuntimeError("injected crash after R completed")

    monkeypatch.setattr("draft.trash.verify_restore_after_state", crash_verify)
    with pytest.raises(RuntimeError, match="injected crash"):
        restore_retained_trash(root, pending.operation_id, now=NOW)
    monkeypatch.undo()

    r_id = _other_operation_dirs(root, pending.operation_id)[0].name
    # 伪造：在规范导航行尾部追加内容（行不再是纯导航），并把 R 的父页 after 改成其哈希。
    parent = root / "index.md"
    forged_parent = parent.read_bytes().replace(
        b"- [\xe5\x94\xaf\xe4\xb8\x80](pages/only.md)",
        b"- [\xe5\x94\xaf\xe4\xb8\x80](pages/only.md) \xe9\x99\x84\xe6\xb3\xa8",
    )
    assert forged_parent != parent.read_bytes()
    parent.write_bytes(forged_parent)
    forged_after = hashlib.sha256(forged_parent).hexdigest()
    r_data = _read_journal(root, r_id)
    for mutation in r_data["mutations"]:
        if mutation["path"] == "index.md" and mutation["kind"] == "write":
            mutation["after_sha256"] = forged_after
    _write_journal(root, r_id, r_data)
    before_package = _package_snapshot(root, pending.operation_id)

    with pytest.raises(DraftError, match=CheckCode.OPERATION_INCONSISTENT_STATE.value):
        recover_interrupted_operations(root)

    assert _package_snapshot(root, pending.operation_id) == before_package
    assert (root / ".draft/operation.lock").exists()
    assert _read_journal(root, pending.operation_id)["phase"] == "trash_retained"


def test_collapsed_restore_restores_retargeted_links(
    draft_factory: DraftFactory,
) -> None:
    """折叠枢纽恢复：被重定向到其他页的链接也随枢纽一起还原，且独立证明通过。"""
    root = build_collapsed_rebase_draft(draft_factory)

    pending = trash_page(root, Path("pages/solo/only.md"), now=NOW)
    # 折叠后：枢纽降级为叶页，其他页链接被重定向到叶页。
    assert (root / "pages/solo.md").is_file()
    assert not (root / "pages/solo").exists()
    assert "(solo.md)" in (root / "pages/other.md").read_text(encoding="utf-8")

    result = restore_retained_trash(root, pending.operation_id, now=NOW)

    assert result.phase is OperationPhase.COMPLETED
    # 枢纽与子页恢复，其他页链接被重定向回枢纽。
    assert (root / "pages/solo/index.md").is_file()
    assert (root / "pages/solo/only.md").is_file()
    other_text = (root / "pages/other.md").read_text(encoding="utf-8")
    assert "[单人枢纽](solo/index.md)" in other_text
    assert not (root / ".draft/trash/outgoing" / pending.operation_id).exists()
    assert check_draft(root).errors == ()


def test_collapsed_restore_forged_rebase_page_is_rejected(
    draft_factory: DraftFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """折叠恢复中被重定向的其他页内容被篡改（自报 after 一致）时，逆变换证明必须拒绝。"""
    import hashlib

    root = build_collapsed_rebase_draft(draft_factory)
    pending = trash_page(root, Path("pages/solo/only.md"), now=NOW)

    def crash_verify(*args: object, **kwargs: object) -> None:
        raise RuntimeError("injected crash after R completed")

    monkeypatch.setattr("draft.trash.verify_restore_after_state", crash_verify)
    with pytest.raises(RuntimeError, match="injected crash"):
        restore_retained_trash(root, pending.operation_id, now=NOW)
    monkeypatch.undo()

    r_id = _other_operation_dirs(root, pending.operation_id)[0].name
    # 伪造：other.md 追加额外内容（仍保留枢纽链接），并把 R 对 other.md 的 after 改成其哈希。
    other = root / "pages/other.md"
    forged_other = other.read_bytes() + "\n伪造的额外内容。\n".encode()
    other.write_bytes(forged_other)
    forged_after = hashlib.sha256(forged_other).hexdigest()
    r_data = _read_journal(root, r_id)
    for mutation in r_data["mutations"]:
        if mutation["path"] == "pages/other.md" and mutation["kind"] == "write":
            mutation["after_sha256"] = forged_after
    _write_journal(root, r_id, r_data)
    before_package = _package_snapshot(root, pending.operation_id)

    with pytest.raises(DraftError, match=CheckCode.OPERATION_INCONSISTENT_STATE.value):
        recover_interrupted_operations(root)

    assert _package_snapshot(root, pending.operation_id) == before_package
    assert (root / ".draft/operation.lock").exists()
    assert _read_journal(root, pending.operation_id)["phase"] == "trash_retained"


def _acquire_restore_lock(root: Path, restore_id: str) -> None:
    from draft.operations import acquire_lock

    acquire_lock(root, restore_id)


def test_completed_restore_without_matching_mutations_preserves_package(
    draft_factory: DraftFactory,
) -> None:
    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=NOW)

    # 构造 R=completed 但 mutation 证据无法证明页面/父 after 态。
    r_id = "5" * 32
    _write_journal(
        root,
        r_id,
        {
            "journal_version": JOURNAL_VERSION,
            "operation_id": r_id,
            "kind": "restore",
            "phase": "completed",
            "root_state": "registered",
            "observations": [],
            "mutations": [],
            "remove_empty_directories": [],
            "metadata": {"restores_trash_operation": pending.operation_id},
        },
    )
    t_data = _read_journal(root, pending.operation_id)
    t_data["metadata"]["restore_operation_id"] = r_id
    _write_journal(root, pending.operation_id, t_data)
    _acquire_restore_lock(root, r_id)
    before_package = _package_snapshot(root, pending.operation_id)

    with pytest.raises(DraftError, match=CheckCode.OPERATION_INCONSISTENT_STATE.value):
        recover_interrupted_operations(root)

    # 认领、锁、权威包全部保留。
    assert (root / ".draft/operation.lock").exists()
    assert _package_snapshot(root, pending.operation_id) == before_package
    assert _read_journal(root, pending.operation_id)["phase"] == "trash_retained"


def test_completed_restore_with_mismatched_journal_identity_preserves_package(
    draft_factory: DraftFactory,
) -> None:
    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=NOW)

    r_id = "6" * 32
    _write_journal(
        root,
        r_id,
        {
            "journal_version": JOURNAL_VERSION,
            "operation_id": "7" * 32,  # 与目录名不一致
            "kind": "restore",
            "phase": "completed",
            "root_state": "registered",
            "observations": [],
            "mutations": [],
            "remove_empty_directories": [],
            "metadata": {"restores_trash_operation": pending.operation_id},
        },
    )
    t_data = _read_journal(root, pending.operation_id)
    t_data["metadata"]["restore_operation_id"] = r_id
    _write_journal(root, pending.operation_id, t_data)
    _acquire_restore_lock(root, r_id)
    before_package = _package_snapshot(root, pending.operation_id)

    with pytest.raises(DraftError, match=CheckCode.OPERATION_JOURNAL_CORRUPT.value):
        recover_interrupted_operations(root)

    assert (root / ".draft/operation.lock").exists()
    assert _package_snapshot(root, pending.operation_id) == before_package


def test_proven_unapplied_external_change_maps_restore_conflict(
    draft_factory: DraftFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=NOW)

    import draft.trash as trash_module

    original_execute = trash_module.execute_preallocated_plan

    def change_parent_then_execute(plan: object, **kwargs: object) -> object:
        # 在 build_restore_plan 校验父摘要之后、prepare 之前改写父文件：external_change。
        (root / "index.md").write_text(
            (root / "index.md").read_text(encoding="utf-8") + "\n并发编辑。\n",
            encoding="utf-8",
        )
        return original_execute(plan, **kwargs)  # type: ignore[arg-type,call-arg]

    monkeypatch.setattr("draft.trash.execute_preallocated_plan", change_parent_then_execute)
    with pytest.raises(DraftError, match="trash.restore_conflict"):
        restore_retained_trash(root, pending.operation_id, now=NOW)
    monkeypatch.undo()

    t_journal = _read_journal(root, pending.operation_id)
    assert t_journal["phase"] == "trash_retained"
    assert "restore_operation_id" not in t_journal["metadata"]
    assert _package_snapshot(root, pending.operation_id)
    assert not (root / ".draft/operation.lock").exists()


def test_unexplained_external_change_preserves_claim_lock_and_package(
    draft_factory: DraftFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = build_trashable_draft(draft_factory)
    pending = trash_page(root, Path("pages/obsolete.md"), now=NOW)

    import draft.operations as operations_module

    original_write = operations_module.write_journal

    def inject_unrecognizable_page(
        journal: object, *, preflight: RecoveryPreflight | None = None
    ) -> None:
        original_write(journal, preflight=preflight)  # type: ignore[arg-type]
        if getattr(journal, "phase", None) is OperationPhase.VALIDATING:
            # 已应用页面被改成 before/after 都无法识别的状态：回滚无法分类。
            (root / "pages/obsolete.md").write_text("不可识别的并发垃圾内容\n", encoding="utf-8")

    monkeypatch.setattr("draft.operations.write_journal", inject_unrecognizable_page)
    with pytest.raises(DraftError, match="operation.external_change"):
        restore_retained_trash(root, pending.operation_id, now=NOW)
    monkeypatch.undo()

    # 无法证明安全：保留认领、锁、权威包，交给 recover。
    assert (root / ".draft/operation.lock").exists()
    assert _package_snapshot(root, pending.operation_id)
    t_journal = _read_journal(root, pending.operation_id)
    assert t_journal["phase"] == "trash_retained"
    assert "restore_operation_id" in t_journal["metadata"]
