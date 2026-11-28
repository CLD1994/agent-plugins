"""从公开接口验证 bridge 路径选择，不访问真实文件系统。"""

from __future__ import annotations

from pathlib import Path

from pytest_mock import MockerFixture

from adapter.bridge import BridgePaths, bridge_paths

# ---------------------------------------------------------------------------
# bridge_paths：显式 runtime_dir 分支（只替换 installation_key）
# ---------------------------------------------------------------------------


def test_bridge_paths_explicit_runtime_dir_uses_installation_key(mocker: MockerFixture) -> None:
    entry = Path("/entry/draft.py")
    runtime_dir = Path("/run")
    fixed_key = "a" * 64
    key_fn = mocker.patch("adapter.bridge.installation_key", autospec=True)
    key_fn.return_value = fixed_key
    paths = bridge_paths(entry, runtime_dir)
    base = runtime_dir / "draft" / "bridges"
    assert paths == BridgePaths(
        json=base / f"{fixed_key}.json",
        conflict=base / f"{fixed_key}.conflict",
        lock=base / f"{fixed_key}.lock",
    )
    key_fn.assert_called_once_with(entry)


def test_bridge_paths_explicit_runtime_dir_distinct_keys_distinct_files(
    mocker: MockerFixture,
) -> None:
    entry = Path("/entry/draft.py")
    runtime_dir = Path("/run")
    key_fn = mocker.patch("adapter.bridge.installation_key", autospec=True)
    other_entry = Path("/other/draft.py")
    keys = {entry: "a" * 64, other_entry: "b" * 64}
    key_fn.side_effect = keys.__getitem__
    first = bridge_paths(entry, runtime_dir)
    second = bridge_paths(other_entry, runtime_dir)
    assert first.json != second.json
    assert first.conflict != second.conflict
    assert first.lock != second.lock
    assert first.json.parent == second.json.parent


# ---------------------------------------------------------------------------
# bridge_paths：缺省 runtime_dir 分支（替换 installation_key 与 per_user_runtime_dir）
# ---------------------------------------------------------------------------


def test_bridge_paths_default_runtime_dir_uses_per_user_runtime_dir(
    mocker: MockerFixture,
) -> None:
    entry = Path("/entry/draft.py")
    fixed_runtime = Path("/per-user-run")
    fixed_key = "b" * 64
    key_fn = mocker.patch("adapter.bridge.installation_key", autospec=True)
    key_fn.return_value = fixed_key
    per_user = mocker.patch("adapter.bridge.per_user_runtime_dir", autospec=True)
    per_user.return_value = fixed_runtime
    paths = bridge_paths(entry)
    base = fixed_runtime / "draft" / "bridges"
    assert paths == BridgePaths(
        json=base / f"{fixed_key}.json",
        conflict=base / f"{fixed_key}.conflict",
        lock=base / f"{fixed_key}.lock",
    )
    key_fn.assert_called_once_with(entry)
    per_user.assert_called_once_with()
