"""Journal 存储边界：真实文件通过 read_journal 校验，不调用私有解析器。"""

import json
from pathlib import Path

import pytest

from draft.diagnostic_codes import CheckCode
from draft.errors import DraftError
from draft.models import LinkIndexResult, OperationKind, OperationPhase, RootState
from draft.operations import JOURNAL_VERSION, Journal, read_journal


def _journal_payload(
    mutations: list[dict[str, object]],
    *,
    operation_id: str = "a" * 32,
    kind: str = OperationKind.CREATE.value,
    phase: str = OperationPhase.PREPARED.value,
    link_index_revision: str | None | object = ...,
    link_index_result: LinkIndexResult | None | object = ...,
    link_index_sha256: str | None | object = ...,
) -> dict[str, object]:
    """构造解析输入；mutation 缺省字段由各用例显式给出，不再复制默认值。

    ``...`` 表示索引键缺省（合法阶段必须缺失）；传入 ``None`` 表示显式 null
    （解析器必须拒绝）。索引阶段字段由 ``validate_journal_kind_phase`` 校验。
    """
    payload: dict[str, object] = {
        "journal_version": JOURNAL_VERSION,
        "operation_id": operation_id,
        "kind": kind,
        "phase": phase,
        "root_state": RootState.REGISTERED.value,
        "observations": [],
        "mutations": mutations,
        "remove_empty_directories": [],
        "metadata": {},
    }
    if link_index_revision is not ...:
        payload["link_index_revision"] = link_index_revision
    if link_index_result is not ...:
        payload["link_index_result"] = (
            link_index_result.value
            if isinstance(link_index_result, LinkIndexResult)
            else link_index_result
        )
    if link_index_sha256 is not ...:
        payload["link_index_sha256"] = link_index_sha256
    return payload


def _read_payload(root: Path, payload: dict[str, object]) -> Journal:
    path = root / ("a" * 32) / "journal.json"
    path.parent.mkdir()
    serialized = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    path.write_bytes(serialized)
    try:
        return read_journal(path)
    finally:
        assert path.read_bytes() == serialized
        assert set(path.parent.iterdir()) == {path}


def _write_mutation(
    index: int,
    *,
    path: str = "pages/a.md",
    before: str | None = None,
    staged: str | None | object = ...,
) -> dict[str, object]:
    return {
        "path": path,
        "kind": "write",
        "before_sha256": before,
        "after_sha256": "b" * 64,
        "original": f"originals/{index:04d}.bin" if before is not None else None,
        "staged": f"staged/{index:04d}.bin" if staged is ... else staged,
        "applied": False,
    }


def _delete_mutation(
    index: int,
    *,
    path: str = "pages/d.md",
    original: str | None | object = ...,
) -> dict[str, object]:
    return {
        "path": path,
        "kind": "delete",
        "before_sha256": "c" * 64,
        "after_sha256": None,
        "original": f"originals/{index:04d}.bin" if original is ... else original,
        "staged": None,
        "applied": False,
    }


def test_read_journal_valid_write_and_delete_yields_constrained_paths(tmp_path: Path) -> None:
    journal = _read_payload(
        tmp_path,
        _journal_payload(
            [
                _write_mutation(0, before="a" * 64),
                _delete_mutation(1),
            ]
        ),
    )
    write, delete = journal.mutations
    assert write.original == Path("originals/0000.bin")
    assert write.staged == Path("staged/0000.bin")
    assert delete.original == Path("originals/0001.bin")
    assert delete.staged is None


def test_read_journal_accepts_new_write_without_original(tmp_path: Path) -> None:
    journal = _read_payload(tmp_path, _journal_payload([_write_mutation(0)]))
    assert journal.mutations[0].original is None
    assert journal.mutations[0].staged == Path("staged/0000.bin")


@pytest.mark.parametrize(
    "field",
    ["/etc/passwd", "../escape.bin", "originals/../x.bin", "staged/0000.bin", "other/0000.bin"],
)
def test_read_journal_rejects_invalid_original_reference(tmp_path: Path, field: str) -> None:
    bad = _write_mutation(0, before="a" * 64)
    bad["original"] = field
    with pytest.raises(DraftError, match=CheckCode.OPERATION_JOURNAL_CORRUPT.value):
        _read_payload(tmp_path, _journal_payload([bad]))


def test_read_journal_rejects_wrong_original_index(tmp_path: Path) -> None:
    bad = _write_mutation(0, before="a" * 64)
    bad["original"] = "originals/0001.bin"
    with pytest.raises(DraftError, match=CheckCode.OPERATION_JOURNAL_CORRUPT.value):
        _read_payload(tmp_path, _journal_payload([bad]))


def test_read_journal_rejects_staged_on_delete(tmp_path: Path) -> None:
    bad = _delete_mutation(0)
    bad["staged"] = "staged/0000.bin"
    with pytest.raises(DraftError, match=CheckCode.OPERATION_JOURNAL_CORRUPT.value):
        _read_payload(tmp_path, _journal_payload([bad]))


def test_read_journal_rejects_staged_missing_on_write(tmp_path: Path) -> None:
    bad = _write_mutation(0)
    bad["staged"] = None
    with pytest.raises(DraftError, match=CheckCode.OPERATION_JOURNAL_CORRUPT.value):
        _read_payload(tmp_path, _journal_payload([bad]))


def test_read_journal_rejects_original_missing_when_before_present(tmp_path: Path) -> None:
    bad = _write_mutation(0, before="a" * 64)
    bad["original"] = None
    with pytest.raises(DraftError, match=CheckCode.OPERATION_JOURNAL_CORRUPT.value):
        _read_payload(tmp_path, _journal_payload([bad]))


def test_read_journal_rejects_original_present_on_new_write(tmp_path: Path) -> None:
    bad = _write_mutation(0)
    bad["original"] = "originals/0000.bin"
    with pytest.raises(DraftError, match=CheckCode.OPERATION_JOURNAL_CORRUPT.value):
        _read_payload(tmp_path, _journal_payload([bad]))


@pytest.mark.parametrize("hash_field", ["before_sha256", "after_sha256"])
def test_read_journal_rejects_non_64hex_hash(tmp_path: Path, hash_field: str) -> None:
    bad = _write_mutation(0)
    bad[hash_field] = "deadbeef"
    with pytest.raises(DraftError, match=CheckCode.OPERATION_JOURNAL_CORRUPT.value):
        _read_payload(tmp_path, _journal_payload([bad]))


def test_read_journal_rejects_delete_without_before(tmp_path: Path) -> None:
    bad = _delete_mutation(0)
    bad["before_sha256"] = None
    with pytest.raises(DraftError, match=CheckCode.OPERATION_JOURNAL_CORRUPT.value):
        _read_payload(tmp_path, _journal_payload([bad]))


def test_read_journal_rejects_delete_with_after(tmp_path: Path) -> None:
    bad = _delete_mutation(0)
    bad["after_sha256"] = "b" * 64
    with pytest.raises(DraftError, match=CheckCode.OPERATION_JOURNAL_CORRUPT.value):
        _read_payload(tmp_path, _journal_payload([bad]))


def test_read_journal_rejects_write_without_after(tmp_path: Path) -> None:
    bad = _write_mutation(0)
    bad["after_sha256"] = None
    with pytest.raises(DraftError, match=CheckCode.OPERATION_JOURNAL_CORRUPT.value):
        _read_payload(tmp_path, _journal_payload([bad]))


def test_read_journal_rejects_duplicate_target_path(tmp_path: Path) -> None:
    mutations = [
        _write_mutation(0, path="pages/a.md"),
        _write_mutation(1, path="pages/a.md", before="a" * 64),
    ]
    with pytest.raises(DraftError, match=CheckCode.OPERATION_JOURNAL_CORRUPT.value):
        _read_payload(tmp_path, _journal_payload(mutations))


def test_read_journal_rejects_duplicate_original_path(tmp_path: Path) -> None:
    first = _write_mutation(0, before="a" * 64)
    second = _write_mutation(1, path="pages/b.md", before="b" * 64)
    second["original"] = "originals/0000.bin"
    with pytest.raises(DraftError, match=CheckCode.OPERATION_JOURNAL_CORRUPT.value):
        _read_payload(tmp_path, _journal_payload([first, second]))


def test_read_journal_rejects_duplicate_staged_path(tmp_path: Path) -> None:
    first = _write_mutation(0)
    second = _write_mutation(1, path="pages/b.md")
    second["staged"] = "staged/0000.bin"
    with pytest.raises(DraftError, match=CheckCode.OPERATION_JOURNAL_CORRUPT.value):
        _read_payload(tmp_path, _journal_payload([first, second]))


@pytest.mark.parametrize("path", ["", ".", "./", "pages/."])
def test_read_journal_rejects_empty_or_dot_mutation_path(tmp_path: Path, path: str) -> None:
    with pytest.raises(DraftError, match=CheckCode.OPERATION_JOURNAL_CORRUPT.value):
        _read_payload(tmp_path, _journal_payload([_write_mutation(0, path=path)]))


@pytest.mark.parametrize(
    "field",
    ["link_index_revision", "link_index_result", "link_index_sha256"],
)
def test_read_journal_rejects_explicit_null_index_field(tmp_path: Path, field: str) -> None:
    payload = _journal_payload([])
    payload[field] = None
    with pytest.raises(DraftError, match=CheckCode.OPERATION_JOURNAL_CORRUPT.value):
        _read_payload(tmp_path, payload)


def test_read_journal_rejects_phase_not_owned_by_kind(tmp_path: Path) -> None:
    """磁盘读取必须拒绝该 kind 不拥有的 phase（回归 M1：parser 也验证 kind-phase）。"""
    payload = _journal_payload([_write_mutation(0)], phase="trash_retained")
    with pytest.raises(DraftError, match=CheckCode.OPERATION_JOURNAL_CORRUPT.value):
        _read_payload(tmp_path, payload)


def test_read_journal_rejects_recover_kind(tmp_path: Path) -> None:
    """RECOVER 不得形成持久 journal：解析即拒绝。"""
    payload = _journal_payload([_write_mutation(0)], kind="recover")
    with pytest.raises(DraftError, match=CheckCode.OPERATION_JOURNAL_CORRUPT.value):
        _read_payload(tmp_path, payload)
