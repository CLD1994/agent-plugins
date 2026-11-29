import errno
import json
import os
from collections.abc import Iterable, Mapping
from datetime import datetime
from pathlib import Path
from types import MappingProxyType
from typing import Protocol

import pytest

from draft.models import OperationKind, RootState
from draft.operations import JOURNAL_VERSION, DurabilityStep
from draft.trash import restore_retained_trash
from draft.vocabulary import ConclusionsState


class FailingDurability:
    """Integration-only durability observer with per-step failure occurrences."""

    def __init__(
        self,
        failures: Mapping[DurabilityStep, int | Iterable[int]],
    ) -> None:
        normalized: dict[DurabilityStep, frozenset[int]] = {}
        for step, values in failures.items():
            occurrences = (values,) if isinstance(values, int) else tuple(values)
            if not occurrences or any(value < 1 for value in occurrences):
                raise ValueError("durability failure occurrences must be positive")
            normalized[step] = frozenset(occurrences)
        self._failures = normalized
        self._occurrences: dict[DurabilityStep, int] = {}

    @property
    def occurrences(self) -> Mapping[DurabilityStep, int]:
        """Read-only occurrence counts for protocol assertions."""
        return MappingProxyType(dict(self._occurrences))

    def checkpoint(self, step: DurabilityStep) -> None:
        occurrence = self._occurrences.get(step, 0) + 1
        self._occurrences[step] = occurrence
        if occurrence in self._failures.get(step, frozenset()):
            raise OSError(errno.EIO, f"injected durability failure: {step.value}#{occurrence}")


def managed_marker_text(
    *,
    root_state: RootState = RootState.REGISTERED,
    conclusions_state: ConclusionsState = ConclusionsState.NOT_GENERATED,
) -> str:
    """共享正式 marker 构建器：集成夹具统一从权威类型取值，不复制协议字面量。"""
    return (
        json.dumps(
            {
                "format_version": 1,
                "root_state": root_state.value,
                "conclusions_state": conclusions_state.value,
            }
        )
        + "\n"
    )


class DraftFactory(Protocol):
    def __call__(
        self,
        files: dict[str, str],
        *,
        root_state: RootState | None = RootState.REGISTERED,
        precreate_internal: bool = False,
    ) -> Path:
        raise AssertionError("typing protocol method is not executed")


def write_raw_journal(
    root: Path,
    *,
    version: object | None = None,
    operation_id: str = "a" * 32,
    directory_id: str | None = None,
    kind: OperationKind = OperationKind.CREATE,
) -> Path:
    """写入原始操作日志：默认使用当前权威 JOURNAL_VERSION；调用方仍可显式覆盖版本。

    用于版本/身份拒绝测试时显式传 version；普通夹具不带版本避免复制版本号。
    """
    directory = root / ".draft" / "operations" / (directory_id or operation_id)
    directory.mkdir(parents=True, exist_ok=True)
    journal: dict[str, object] = {
        "journal_version": JOURNAL_VERSION if version is None else version,
        "operation_id": operation_id,
        "kind": kind.value,
        "phase": "completed",
        "root_state": "registered",
        "observations": [],
        "mutations": [],
        "remove_empty_directories": [],
        "metadata": {},
    }
    journal_path = directory / "journal.json"
    journal_path.write_text(json.dumps(journal), encoding="utf-8")
    return journal_path


def build_valid_candidate(root: Path, *, precreate_internal: bool = False) -> None:
    """构造合法的 candidate-marker 受管根：可被 adopt 接受的候选根。

    默认最小受管根（与真实 init 产物一致），内部按需目录（operations/trash）由
    操作按需创建；需要直接写入内部目录的测试显式传 ``precreate_internal=True``。
    """
    root.mkdir()
    (root / "pages").mkdir()
    # 规格 §12.2：候选目录不允许预先存在 conclusions.md（所有权为 not_generated）。
    (root / "index.md").write_text(
        "# 主题\n\n> 状态：`已关闭：纯导航页，不表达独立结论`\n",
        encoding="utf-8",
    )
    internal = root / ".draft"
    internal.mkdir()
    if precreate_internal:
        (internal / "operations").mkdir()
        (internal / "trash" / "outgoing").mkdir(parents=True)
    (internal / "draft.json").write_text(
        managed_marker_text(root_state=RootState.CANDIDATE),
        encoding="utf-8",
    )


def add_valid_child(root: Path, relative: Path) -> None:
    """Add a structurally valid child page plus its navigation link from the root."""
    page = root / relative
    page.parent.mkdir(parents=True, exist_ok=True)
    page.write_text(
        "# 新页面\n\n> 状态：`待讨论`\n>\n> 父主题：[根索引](../index.md)\n\n正文。\n",
        encoding="utf-8",
    )
    index = root / "index.md"
    index.write_text(
        index.read_text(encoding="utf-8") + f"- [新页面]({relative.as_posix()})\n",
        encoding="utf-8",
    )


def snapshot_tree(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }



def interrupt_restore_after_cleanup_evidence(
    root: Path, trash_id: str, *, now: datetime, monkeypatch: pytest.MonkeyPatch
) -> str:
    """中断真实恢复：已耐久发布清理证据，但未改动任何包载荷。"""
    package = root / ".draft/trash/outgoing" / trash_id
    journal = root / ".draft/operations" / trash_id / "journal.json"
    evidence = journal.with_name("cleanup-evidence.json")
    before = snapshot_tree(package)
    assert len(before) == 2
    assert not evidence.exists()
    leaf_parents = {(package / name).parent for name in before}
    parent_ids = {(stat.st_dev, stat.st_ino) for stat in map(Path.stat, leaf_parents)}
    real_link = os.link

    class InterruptedRestore(BaseException):
        pass

    def stop_before_package_name_change(
        src: str | bytes | os.PathLike[str] | os.PathLike[bytes],
        dst: str | bytes | os.PathLike[str] | os.PathLike[bytes],
        *,
        src_dir_fd: int | None = None,
        dst_dir_fd: int | None = None,
        follow_symlinks: bool = True,
    ) -> None:
        if dst_dir_fd is not None:
            inode = os.fstat(dst_dir_fd)
            if (inode.st_dev, inode.st_ino) in parent_ids:
                raise InterruptedRestore
        real_link(
            src,
            dst,
            src_dir_fd=src_dir_fd,
            dst_dir_fd=dst_dir_fd,
            follow_symlinks=follow_symlinks,
        )

    with monkeypatch.context() as patch, pytest.raises(InterruptedRestore):
        patch.setattr(os, "link", stop_before_package_name_change)
        restore_retained_trash(root, trash_id, now=now)

    state = json.loads(journal.read_bytes())
    restore_id: str = state["metadata"]["restore_operation_id"]
    restore_journal = journal.parent.parent / restore_id / "journal.json"
    assert state["phase"] == "rolled_back"
    assert json.loads(restore_journal.read_bytes())["phase"] == "completed"
    assert json.loads((root / ".draft/operation.lock").read_bytes()) == {
        "operation_id": restore_id
    }
    assert evidence.is_file()
    assert snapshot_tree(package) == before
    return restore_id
