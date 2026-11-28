"""公开会话标识、绑定选址与持久化编排的单元测试。"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from unittest.mock import MagicMock

import pytest
from pytest_mock import MockerFixture

from adapter.bindings import (
    Binding,
    bind,
    binding_key,
    binding_path,
    session_id_is_valid,
)
from adapter.errors import EXIT_USAGE, AdapterError

# ---------------------------------------------------------------------------
# 会话标识验证：合法、空值、控制字符、孤立代理码位、长度边界
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("session_id", "expected"),
    [
        ("", True),
        ("ordinary", True),
        ("会话-１２３", True),
        ("😀🚀", True),
        ("é", True),
        ("e\u0301", True),
        ("\x00\x01\x02", True),
        ("\ud800", False),
        ("abc\udc00", False),
        ("\ud800\udc00", False),
    ],
)
def test_session_id_is_valid_matrix(session_id: str, expected: bool) -> None:
    assert session_id_is_valid(session_id) is expected


def test_session_id_is_valid_accepts_long_string() -> None:
    assert session_id_is_valid("x" * 100_000) is True


# ---------------------------------------------------------------------------
# binding_key / binding_path：不透明哈希与词法路径
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("session", ["", "/", "\\", "..", "   ", "会话-１２３", "😀🚀"])
def test_binding_key_is_sha256_hex_of_utf8_session(session: str) -> None:
    assert binding_key(session) == hashlib.sha256(session.encode("utf-8")).hexdigest()


def test_binding_key_is_constant_length_64() -> None:
    assert len(binding_key("")) == 64
    assert len(binding_key("x" * 10_000)) == 64
    assert all(c in "0123456789abcdef" for c in binding_key("s"))


def test_binding_key_never_uses_session_as_a_path() -> None:
    session_id = "../斜线/和\\unicode"
    data_dir = Path("/data")
    assert binding_path(data_dir, session_id) == (
        data_dir / "bindings" / f"{hashlib.sha256(session_id.encode('utf-8')).hexdigest()}.json"
    )


def test_binding_path_distinct_for_distinct_codepoint_sequences() -> None:
    precomposed = "é"
    decomposed = "e\u0301"
    data_dir = Path("/data")
    assert binding_key(precomposed) != binding_key(decomposed)
    assert binding_path(data_dir, precomposed) != binding_path(data_dir, decomposed)


def test_binding_path_locates_under_bindings_dir() -> None:
    data_dir = Path("/var/draft")
    target = binding_path(data_dir, "s")
    assert target == data_dir / "bindings" / f"{binding_key('s')}.json"
    assert target.name.endswith(".json")


# ---------------------------------------------------------------------------
# bind 编排：受接口约束的替身替换 FS 协作者
# ---------------------------------------------------------------------------


@dataclass
class _BindDoubles:
    require_data_dir: MagicMock
    canonical_root: MagicMock
    require_hint_current: MagicMock
    ensure_container: MagicMock
    require_safe_target: MagicMock
    write_atomic: MagicMock


@pytest.fixture
def bind_doubles(mocker: MockerFixture) -> Iterator[_BindDoubles]:
    """用替身隔离绑定写入需要的文件系统操作。"""
    yield _BindDoubles(
        require_data_dir=mocker.patch("adapter.bindings._require_data_dir", autospec=True),
        canonical_root=mocker.patch("adapter.bindings._canonical_root", autospec=True),
        require_hint_current=mocker.patch("adapter.bindings._require_hint_current", autospec=True),
        ensure_container=mocker.patch("adapter.bindings._ensure_container", autospec=True),
        require_safe_target=mocker.patch(
            "adapter.bindings._require_safe_target_for_overwrite", autospec=True
        ),
        write_atomic=mocker.patch("adapter.bindings._write_binding_atomic", autospec=True),
    )


def test_bind_orchestration_with_hint_writes_payload_once_and_returns_canonical(
    bind_doubles: _BindDoubles,
) -> None:
    canonical_data_dir = Path("/data")
    canonical_root = Path("/canonical-root")
    root = Path("/root")

    bind_doubles.require_data_dir.return_value = canonical_data_dir
    bind_doubles.canonical_root.return_value = canonical_root
    written: list[tuple[Path, bytes]] = []

    def record_write(path: Path, payload: bytes) -> None:
        written.append((path, payload))

    bind_doubles.write_atomic.side_effect = record_write

    result = bind(canonical_data_dir, Binding("s", root, Path("pages/a.md")))

    assert result == Binding("s", canonical_root, Path("pages/a.md"))
    # 恰好一次耐久写：重复写是可见副作用
    assert len(written) == 1
    target, payload = written[0]
    assert target == binding_path(canonical_data_dir, "s")
    assert json.loads(payload) == {
        "session_id": "s",
        "root": "/canonical-root",
        "last_page_hint": "pages/a.md",
    }
    assert payload.endswith(b"\n")
    bind_doubles.require_data_dir.assert_called_once_with(canonical_data_dir)
    bind_doubles.canonical_root.assert_called_once_with(root)
    bind_doubles.require_hint_current.assert_called_once_with(
        PurePosixPath("pages/a.md"), canonical_root
    )
    bind_doubles.ensure_container.assert_called_once_with(canonical_data_dir / "bindings")
    bind_doubles.require_safe_target.assert_called_once_with(target)


def test_bind_orchestration_without_hint_skips_hint_current(
    bind_doubles: _BindDoubles,
) -> None:
    canonical_data_dir = Path("/data")
    canonical_root = Path("/canonical-root")

    bind_doubles.require_data_dir.return_value = canonical_data_dir
    bind_doubles.canonical_root.return_value = canonical_root
    written: list[tuple[Path, bytes]] = []

    def record_write(path: Path, payload: bytes) -> None:
        written.append((path, payload))

    bind_doubles.write_atomic.side_effect = record_write

    result = bind(Path("/data"), Binding("s", Path("/root"), None))

    assert result == Binding("s", canonical_root, None)
    assert len(written) == 1
    _target, payload = written[0]
    assert json.loads(payload)["last_page_hint"] is None
    bind_doubles.require_hint_current.assert_not_called()


def test_bind_rejects_invalid_session_before_any_filesystem_side_effect(
    bind_doubles: _BindDoubles,
) -> None:
    with pytest.raises(AdapterError, match="binding.invalid_session") as caught:
        bind(Path("/data"), Binding("\ud800", Path("/root"), None))
    assert caught.value.exit_code == EXIT_USAGE
    # 会话验证是入口第一步：早于任何路径计算与 bindings/ 目录创建
    bind_doubles.require_data_dir.assert_not_called()
    bind_doubles.canonical_root.assert_not_called()
    bind_doubles.ensure_container.assert_not_called()
    bind_doubles.write_atomic.assert_not_called()


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "\t\n",
        "/outside.md",
        r"C:\x.md",
        r"D:\folder\x.md",
        "../outside.md",
        "pages/../../x.md",
        r"a\..\b.md",
        "pages/a.txt",
        "noext",
        "pages/a.md.bak",
    ],
)
def test_bind_rejects_lexically_invalid_hint_before_container_and_write(
    bind_doubles: _BindDoubles,
    raw: str,
) -> None:
    data_dir = Path("/data")
    bind_doubles.require_data_dir.return_value = data_dir
    bind_doubles.canonical_root.return_value = Path("/canonical-root")
    hint = Path(raw)

    with pytest.raises(AdapterError) as caught:
        bind(data_dir, Binding("s", Path("/root"), hint))

    assert caught.value.code == "binding.invalid_hint"
    assert caught.value.exit_code == EXIT_USAGE
    assert caught.value.paths == (hint,)
    bind_doubles.require_hint_current.assert_not_called()
    bind_doubles.ensure_container.assert_not_called()
    bind_doubles.require_safe_target.assert_not_called()
    bind_doubles.write_atomic.assert_not_called()


def test_bind_propagates_data_dir_failure_without_writing(
    bind_doubles: _BindDoubles,
) -> None:
    canonical_root = Path("/canonical-root")

    bind_doubles.require_data_dir.side_effect = AdapterError(
        "binding.data_dir_unavailable", Path("/data"), exit_code=4
    )
    bind_doubles.canonical_root.return_value = canonical_root
    with pytest.raises(AdapterError, match="binding.data_dir_unavailable"):
        bind(Path("/data"), Binding("s", Path("/root"), None))

    bind_doubles.canonical_root.assert_not_called()
    bind_doubles.write_atomic.assert_not_called()
