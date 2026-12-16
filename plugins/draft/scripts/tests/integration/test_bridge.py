from __future__ import annotations

import hashlib
import json
import multiprocessing
import os
import shutil
import stat
import tempfile
from collections.abc import Callable
from multiprocessing.queues import Queue
from multiprocessing.synchronize import Barrier
from pathlib import Path
from typing import Any

import pytest

from adapter import bridge as bridge_mod
from adapter.bridge import (
    BridgePaths,
    PluginContext,
    bridge_paths,
    installation_key,
    load_context,
    per_user_runtime_dir,
    publish_context,
    reset_context,
)
from adapter.errors import EXIT_RUNTIME, AdapterError, error_payload, render_error


def make_paths(tmp_path: Path) -> tuple[Path, Path, Path]:
    entry = tmp_path / "skill" / "scripts" / "draft.py"
    entry.parent.mkdir(parents=True)
    entry.write_text("# launcher\n", encoding="utf-8")
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    runtime_dir = tmp_path / "runtime"
    runtime_dir.mkdir()
    return entry, data_dir, runtime_dir


def target_path(paths: Any, target: str) -> Path:
    return {
        "json": paths.json,
        "conflict": paths.conflict,
        "lock": paths.lock,
        "parent": paths.json.parent,
    }[target]


def write_bridge(path: Path, payload: object) -> None:
    path.write_text(json.dumps(payload), encoding="utf-8")


# 安装键、路径和模式


def test_installation_key_hashes_the_resolved_posix_entry(tmp_path: Path) -> None:
    entry = tmp_path / "skill/scripts/draft.py"
    entry.parent.mkdir(parents=True)
    entry.write_text("# launcher\n", encoding="utf-8")
    expected = hashlib.sha256(str(entry.resolve()).encode("utf-8")).hexdigest()
    assert installation_key(entry) == expected


def test_installation_key_uses_plugin_entry(tmp_path: Path) -> None:
    entry = tmp_path / "plugin/scripts/draft.py"
    entry.parent.mkdir(parents=True)
    entry.write_text("# plugin entry\n", encoding="utf-8")
    expected = hashlib.sha256(str(entry.resolve()).encode("utf-8")).hexdigest()
    assert installation_key(entry) == expected


def test_bridge_paths_live_under_runtime_dir(tmp_path: Path) -> None:
    entry, _, runtime_dir = make_paths(tmp_path)
    key = installation_key(entry)
    paths = bridge_paths(entry, runtime_dir)
    base = runtime_dir / "draft" / "bridges"
    assert paths == BridgePaths(
        json=base / f"{key}.json",
        conflict=base / f"{key}.conflict",
        lock=base / f"{key}.lock",
    )


def test_publish_writes_exact_two_field_schema(tmp_path: Path) -> None:
    entry, data_dir, runtime_dir = make_paths(tmp_path)
    publish_context(entry, data_dir, runtime_dir)
    paths = bridge_paths(entry, runtime_dir)
    payload = json.loads(paths.json.read_text(encoding="utf-8"))
    assert payload == {"schema_version": 1, "data_dir": str(data_dir.resolve())}


def test_publish_returns_context_with_canonical_data_dir(tmp_path: Path) -> None:
    entry, data_dir, runtime_dir = make_paths(tmp_path)
    context = publish_context(entry, data_dir, runtime_dir)
    assert context == PluginContext(data_dir=data_dir.resolve())


def test_load_returns_none_without_bridge(tmp_path: Path) -> None:
    entry, _, runtime_dir = make_paths(tmp_path)
    assert load_context(entry, runtime_dir) is None


def test_load_round_trips_published_context(tmp_path: Path) -> None:
    entry, data_dir, runtime_dir = make_paths(tmp_path)
    publish_context(entry, data_dir, runtime_dir)
    assert load_context(entry, runtime_dir) == PluginContext(data_dir=data_dir.resolve())


def test_load_resolves_noncanonical_data_dir_in_stored_context(tmp_path: Path) -> None:
    entry, data_dir, runtime_dir = make_paths(tmp_path)
    publish_context(entry, data_dir, runtime_dir)
    path = bridge_paths(entry, runtime_dir).json
    alias = data_dir / ".." / data_dir.name
    write_bridge(path, {"schema_version": 1, "data_dir": str(alias)})
    before = path.read_bytes()

    assert load_context(entry, runtime_dir) == PluginContext(data_dir=data_dir)
    assert path.read_bytes() == before


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param([], id="array"),
        pytest.param(42, id="integer"),
        pytest.param("text", id="string"),
        pytest.param(None, id="null"),
        pytest.param(True, id="boolean"),
        pytest.param(3.14, id="float"),
    ],
)
def test_load_rejects_non_object_payload(tmp_path: Path, payload: object) -> None:
    entry, data_dir, runtime_dir = make_paths(tmp_path)
    publish_context(entry, data_dir, runtime_dir)
    path = bridge_paths(entry, runtime_dir).json
    write_bridge(path, payload)

    _assert_invalid_payload_preserved(entry, runtime_dir, path)


@pytest.mark.parametrize(
    "fields",
    [
        pytest.param({}, id="empty"),
        pytest.param({"schema_version": 1}, id="missing-data-dir"),
        pytest.param({"data_dir": ""}, id="missing-version"),
        pytest.param({"schema_version": 1, "data_dir": "", "extra": 1}, id="unknown-field"),
    ],
)
def test_load_rejects_wrong_field_set(tmp_path: Path, fields: dict[str, object]) -> None:
    entry, data_dir, runtime_dir = make_paths(tmp_path)
    publish_context(entry, data_dir, runtime_dir)
    path = bridge_paths(entry, runtime_dir).json
    payload = dict(fields)
    if "data_dir" in payload:
        payload["data_dir"] = str(data_dir)
    write_bridge(path, payload)

    _assert_invalid_payload_preserved(entry, runtime_dir, path)


@pytest.mark.parametrize("version", [True, 0, 2, -1], ids=["boolean", "zero", "future", "negative"])
def test_load_rejects_unsupported_schema_version(tmp_path: Path, version: object) -> None:
    entry, data_dir, runtime_dir = make_paths(tmp_path)
    publish_context(entry, data_dir, runtime_dir)
    path = bridge_paths(entry, runtime_dir).json
    write_bridge(path, {"schema_version": version, "data_dir": str(data_dir)})

    _assert_invalid_payload_preserved(entry, runtime_dir, path)


@pytest.mark.parametrize(
    "data_dir_value",
    [42, None, True, ["/data"], 3.14],
    ids=["integer", "null", "boolean", "array", "float"],
)
def test_load_rejects_non_string_data_dir(tmp_path: Path, data_dir_value: object) -> None:
    entry, data_dir, runtime_dir = make_paths(tmp_path)
    publish_context(entry, data_dir, runtime_dir)
    path = bridge_paths(entry, runtime_dir).json
    write_bridge(path, {"schema_version": 1, "data_dir": data_dir_value})

    _assert_invalid_payload_preserved(entry, runtime_dir, path)


def _assert_invalid_payload_preserved(entry: Path, runtime_dir: Path, path: Path) -> None:
    before = path.read_bytes()
    with pytest.raises(AdapterError) as caught:
        load_context(entry, runtime_dir)
    assert caught.value.code == "plugin.context_invalid"
    assert caught.value.exit_code == EXIT_RUNTIME
    assert caught.value.paths == (path,)
    assert path.read_bytes() == before
    assert not bridge_paths(entry, runtime_dir).conflict.exists()


def test_relative_data_dir_is_invalid(tmp_path: Path) -> None:
    entry, data_dir, runtime_dir = make_paths(tmp_path)
    publish_context(entry, data_dir, runtime_dir)
    path = bridge_paths(entry, runtime_dir).json
    write_bridge(path, {"schema_version": 1, "data_dir": "relative/data"})
    with pytest.raises(AdapterError, match="plugin.context_invalid"):
        load_context(entry, runtime_dir)


def test_missing_data_dir_target_is_invalid(tmp_path: Path) -> None:
    entry, data_dir, runtime_dir = make_paths(tmp_path)
    publish_context(entry, data_dir, runtime_dir)
    path = bridge_paths(entry, runtime_dir).json
    write_bridge(path, {"schema_version": 1, "data_dir": str(tmp_path / "gone")})
    with pytest.raises(AdapterError, match="plugin.context_invalid"):
        load_context(entry, runtime_dir)


def test_data_dir_target_that_is_a_file_is_invalid(tmp_path: Path) -> None:
    entry, data_dir, runtime_dir = make_paths(tmp_path)
    publish_context(entry, data_dir, runtime_dir)
    impostor = tmp_path / "impostor"
    impostor.write_text("x", encoding="utf-8")
    path = bridge_paths(entry, runtime_dir).json
    write_bridge(path, {"schema_version": 1, "data_dir": str(impostor)})
    with pytest.raises(AdapterError, match="plugin.context_invalid"):
        load_context(entry, runtime_dir)


def test_corrupt_json_is_invalid_on_load(tmp_path: Path) -> None:
    entry, data_dir, runtime_dir = make_paths(tmp_path)
    publish_context(entry, data_dir, runtime_dir)
    path = bridge_paths(entry, runtime_dir).json
    path.write_text("{ not json", encoding="utf-8")
    with pytest.raises(AdapterError, match="plugin.context_invalid"):
        load_context(entry, runtime_dir)


def test_publish_rejects_relative_data_dir(tmp_path: Path) -> None:
    entry, _, runtime_dir = make_paths(tmp_path)
    with pytest.raises(AdapterError, match="plugin.context_invalid"):
        publish_context(entry, Path("relative/data"), runtime_dir)


# 文件状态和冲突


def test_different_data_dirs_create_sticky_conflict(tmp_path: Path) -> None:
    entry, first, runtime_dir = make_paths(tmp_path)
    second = tmp_path / "data-two"
    second.mkdir()
    publish_context(entry, first, runtime_dir)

    with pytest.raises(AdapterError, match="plugin.context_conflict"):
        publish_context(entry, second, runtime_dir)

    paths = bridge_paths(entry, runtime_dir)
    assert paths.conflict.read_bytes() == b""
    with pytest.raises(AdapterError, match="plugin.context_conflict"):
        load_context(entry, runtime_dir)


def test_conflict_preserves_original_json(tmp_path: Path) -> None:
    entry, first, runtime_dir = make_paths(tmp_path)
    second = tmp_path / "data-two"
    second.mkdir()
    publish_context(entry, first, runtime_dir)
    with pytest.raises(AdapterError, match="plugin.context_conflict"):
        publish_context(entry, second, runtime_dir)
    paths = bridge_paths(entry, runtime_dir)
    payload = json.loads(paths.json.read_text(encoding="utf-8"))
    assert payload == {"schema_version": 1, "data_dir": str(first.resolve())}


def test_existing_conflict_sentinel_blocks_republish(tmp_path: Path) -> None:
    entry, data_dir, runtime_dir = make_paths(tmp_path)
    publish_context(entry, data_dir, runtime_dir)
    bridge_paths(entry, runtime_dir).conflict.touch()
    with pytest.raises(AdapterError, match="plugin.context_conflict"):
        publish_context(entry, data_dir, runtime_dir)


def test_reset_removes_only_json_and_conflict(tmp_path: Path) -> None:
    entry, data_dir, runtime_dir = make_paths(tmp_path)
    publish_context(entry, data_dir, runtime_dir)
    paths = bridge_paths(entry, runtime_dir)
    paths.conflict.touch()
    reset_context(entry, runtime_dir)
    assert not paths.json.exists()
    assert not paths.conflict.exists()
    assert paths.lock.exists()


def test_reset_without_bridge_is_a_no_op(tmp_path: Path) -> None:
    entry, _, runtime_dir = make_paths(tmp_path)
    reset_context(entry, runtime_dir)
    assert load_context(entry, runtime_dir) is None


@pytest.mark.parametrize("target", ["json", "conflict", "lock", "parent"])
def test_load_rejects_symlink(tmp_path: Path, target: str) -> None:
    entry, data_dir, runtime_dir = make_paths(tmp_path)
    publish_context(entry, data_dir, runtime_dir)
    paths = bridge_paths(entry, runtime_dir)
    if target == "conflict":
        paths.conflict.touch()
    victim = target_path(paths, target)
    replacement = tmp_path / f"replacement-{target}"
    if target == "parent":
        replacement.mkdir()
        shutil.rmtree(victim)
    else:
        replacement.write_text("x", encoding="utf-8")
        victim.unlink()
    victim.symlink_to(replacement)
    with pytest.raises(AdapterError, match="plugin.context_invalid"):
        load_context(entry, runtime_dir)
    assert victim.is_symlink()


@pytest.mark.parametrize("target", ["json", "conflict", "lock", "parent"])
def test_load_rejects_non_regular_object(tmp_path: Path, target: str) -> None:
    entry, data_dir, runtime_dir = make_paths(tmp_path)
    publish_context(entry, data_dir, runtime_dir)
    paths = bridge_paths(entry, runtime_dir)
    if target == "conflict":
        paths.conflict.touch()
    victim = target_path(paths, target)
    if target == "parent":
        shutil.rmtree(victim)
        victim.write_text("x", encoding="utf-8")
    else:
        victim.unlink()
        victim.mkdir()
    with pytest.raises(AdapterError, match="plugin.context_invalid"):
        load_context(entry, runtime_dir)
    if target == "parent":
        assert victim.is_file() and not victim.is_symlink()
    else:
        assert victim.is_dir()


@pytest.mark.parametrize("target", ["json", "conflict", "lock", "parent"])
def test_load_rejects_wrong_owner(
    tmp_path: Path, target: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    entry, data_dir, runtime_dir = make_paths(tmp_path)
    publish_context(entry, data_dir, runtime_dir)
    paths = bridge_paths(entry, runtime_dir)
    if target == "conflict":
        paths.conflict.touch()
    victim = target_path(paths, target)
    actual = victim.lstat()
    identity = (actual.st_dev, actual.st_ino)
    real_lstat = Path.lstat
    real_fstat = os.fstat

    def foreign_owner_only_for_victim(status: os.stat_result) -> os.stat_result:
        if (status.st_dev, status.st_ino) != identity:
            return status
        fields = list(status)
        fields[stat.ST_UID] = actual.st_uid + 1
        return os.stat_result(fields)

    def selective_lstat(path: Path) -> os.stat_result:
        return foreign_owner_only_for_victim(real_lstat(path))

    def selective_fstat(descriptor: int) -> os.stat_result:
        return foreign_owner_only_for_victim(real_fstat(descriptor))

    # Directories/records use lstat, while the opened lock is verified via fstat.
    with monkeypatch.context() as patch:
        patch.setattr(Path, "lstat", selective_lstat)
        patch.setattr(os, "fstat", selective_fstat)
        with pytest.raises(AdapterError, match="plugin.context_invalid") as caught:
            load_context(entry, runtime_dir)

    assert caught.value.paths == (victim,)
    assert victim.lstat().st_uid == actual.st_uid


@pytest.mark.parametrize("target", ["json", "conflict", "lock", "parent"])
def test_load_rejects_group_writable(tmp_path: Path, target: str) -> None:
    entry, data_dir, runtime_dir = make_paths(tmp_path)
    publish_context(entry, data_dir, runtime_dir)
    paths = bridge_paths(entry, runtime_dir)
    if target == "conflict":
        paths.conflict.touch()
    victim = target_path(paths, target)
    victim.chmod(victim.lstat().st_mode | 0o020)
    with pytest.raises(AdapterError, match="plugin.context_invalid"):
        load_context(entry, runtime_dir)
    assert victim.lstat().st_mode & 0o020


def test_publish_never_follows_or_repairs_symlink(tmp_path: Path) -> None:
    entry, data_dir, runtime_dir = make_paths(tmp_path)
    publish_context(entry, data_dir, runtime_dir)
    paths = bridge_paths(entry, runtime_dir)
    paths.json.unlink()
    paths.json.symlink_to(tmp_path / "attacker")
    with pytest.raises(AdapterError, match="plugin.context_invalid"):
        publish_context(entry, data_dir, runtime_dir)
    assert paths.json.is_symlink()


def test_reset_never_deletes_symlink(tmp_path: Path) -> None:
    entry, data_dir, runtime_dir = make_paths(tmp_path)
    publish_context(entry, data_dir, runtime_dir)
    paths = bridge_paths(entry, runtime_dir)
    paths.json.unlink()
    paths.json.symlink_to(tmp_path / "attacker")
    with pytest.raises(AdapterError, match="plugin.context_invalid"):
        reset_context(entry, runtime_dir)
    assert paths.json.is_symlink()


# 运行目录选择


def test_per_user_runtime_dir_accepts_secure_xdg(tmp_path: Path) -> None:
    xdg = tmp_path / "xdg"
    xdg.mkdir()
    xdg.chmod(0o700)
    assert per_user_runtime_dir({"XDG_RUNTIME_DIR": str(xdg)}) == xdg


def test_per_user_runtime_dir_rejects_loose_xdg(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    xdg = tmp_path / "xdg"
    xdg.mkdir()
    xdg.chmod(0o755)
    temp = tmp_path / "tmp"
    temp.mkdir()
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(temp))
    result = per_user_runtime_dir({"XDG_RUNTIME_DIR": str(xdg)})
    assert result == temp / f"draft-runtime-{os.getuid()}"
    assert stat.S_IMODE(result.lstat().st_mode) == 0o700


def test_per_user_runtime_dir_rejects_xdg_symlink(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = tmp_path / "real"
    real.mkdir()
    real.chmod(0o700)
    link = tmp_path / "link"
    link.symlink_to(real)
    temp = tmp_path / "tmp"
    temp.mkdir()
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(temp))
    result = per_user_runtime_dir({"XDG_RUNTIME_DIR": str(link)})
    assert result == temp / f"draft-runtime-{os.getuid()}"


def test_per_user_runtime_dir_falls_back_without_xdg(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    temp = tmp_path / "tmp"
    temp.mkdir()
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(temp))
    result = per_user_runtime_dir({})
    assert result == temp / f"draft-runtime-{os.getuid()}"
    assert stat.S_IMODE(result.lstat().st_mode) == 0o700


def test_per_user_runtime_dir_rejects_insecure_existing_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    temp = tmp_path / "tmp"
    temp.mkdir()
    fallback = temp / f"draft-runtime-{os.getuid()}"
    fallback.mkdir()
    fallback.chmod(0o755)
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(temp))
    with pytest.raises(AdapterError, match="plugin.context_invalid"):
        per_user_runtime_dir({})


def test_per_user_runtime_dir_surfaces_mkdir_oserror(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    temp = tmp_path / "tmp"
    temp.mkdir()
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(temp))

    def denied(path: object, mode: int = 0o777) -> None:
        raise PermissionError("read-only filesystem")

    monkeypatch.setattr(os, "mkdir", denied)
    with pytest.raises(AdapterError, match="plugin.context_invalid"):
        per_user_runtime_dir({})


# 并发发布串行化


def _publish_worker(
    entry: str,
    data_dir: str,
    runtime_dir: str,
    barrier: Barrier,
    queue: Queue[tuple[str, str]],
) -> None:
    barrier.wait(timeout=15)
    try:
        publish_context(Path(entry), Path(data_dir), Path(runtime_dir))
    except AdapterError as exc:
        queue.put((exc.code, data_dir))
    else:
        queue.put(("ok", data_dir))


def run_concurrent_publish(
    entry: Path, first: Path, second: Path, runtime_dir: Path
) -> list[tuple[str, str]]:
    # spawn 与 Windows 进程模型一致：worker 必须是顶层函数，子进程内重新导入 adapter.bridge
    context = multiprocessing.get_context("spawn")
    barrier = context.Barrier(2)
    queue: Queue[tuple[str, str]] = context.Queue()
    workers = [
        context.Process(
            target=_publish_worker,
            args=(str(entry), str(data_dir), str(runtime_dir), barrier, queue),
        )
        for data_dir in (first, second)
    ]
    started_count = 0
    try:
        for worker in workers:
            worker.start()
            started_count += 1
        for worker in workers[:started_count]:
            worker.join(timeout=30)
            assert not worker.is_alive(), "concurrent publish timed out"
            assert worker.exitcode == 0, f"publisher exited with {worker.exitcode}"
        return sorted(queue.get(timeout=10) for _ in workers)
    finally:
        for worker in workers[:started_count]:
            if worker.is_alive():
                worker.terminate()
                worker.join(timeout=5)
            if worker.is_alive():
                worker.kill()
                worker.join()
            worker.close()
        queue.close()
        queue.join_thread()


def test_concurrent_publish_same_data_dir(tmp_path: Path) -> None:
    entry, data_dir, runtime_dir = make_paths(tmp_path)
    results = run_concurrent_publish(entry, data_dir, data_dir, runtime_dir)
    assert results == [("ok", str(data_dir)), ("ok", str(data_dir))]
    assert load_context(entry, runtime_dir) == PluginContext(data_dir=data_dir.resolve())


def test_concurrent_publish_different_data_dirs_conflict(tmp_path: Path) -> None:
    entry, first, runtime_dir = make_paths(tmp_path)
    second = tmp_path / "data-two"
    second.mkdir()

    results = run_concurrent_publish(entry, first, second, runtime_dir)

    assert [code for code, _ in results] == ["ok", "plugin.context_conflict"]
    winner, rejected = [Path(data_dir) for _, data_dir in results]
    assert {winner, rejected} == {first, second}
    paths = bridge_paths(entry, runtime_dir)
    assert json.loads(paths.json.read_bytes()) == {
        "schema_version": 1,
        "data_dir": str(winner.resolve()),
    }
    assert paths.conflict.read_bytes() == b""
    with pytest.raises(AdapterError, match="plugin.context_conflict") as caught:
        load_context(entry, runtime_dir)
    assert caught.value.paths == (paths.conflict,)


# OSError 收口：bridge 文件/锁操作失败一律转换为 plugin.context_invalid（退出 4），
# 不泄漏原始 OSError 与 traceback；清理失败不得覆盖主错误。


def patch_close_failure(
    monkeypatch: pytest.MonkeyPatch, matches: Callable[[Path], bool]
) -> list[Path]:
    """只对指定路径报告 close 失败，但由替身实际释放测试描述符。"""
    real_open = os.open
    real_close = os.close
    selected: dict[int, Path] = {}
    reported: list[Path] = []

    def recording_open(
        path: Any, flags: int, mode: int = 0o777, *, dir_fd: int | None = None
    ) -> int:
        descriptor = real_open(path, flags, mode, dir_fd=dir_fd)
        target = Path(os.fsdecode(path))
        if matches(target):
            selected[descriptor] = target
        return descriptor

    def selective_close(descriptor: int) -> None:
        target = selected.pop(descriptor, None)
        real_close(descriptor)
        if target is not None:
            reported.append(target)
            raise OSError("close failed")

    monkeypatch.setattr(os, "open", recording_open)
    monkeypatch.setattr(os, "close", selective_close)
    return reported


def test_installation_key_resolution_failure_is_invalid(tmp_path: Path) -> None:
    missing = tmp_path / "missing" / "scripts" / "draft.py"
    with pytest.raises(AdapterError, match="plugin.context_invalid"):
        installation_key(missing)


def test_installation_key_lone_surrogate_entry_is_context_invalid(tmp_path: Path) -> None:
    # 含孤立代理的 entry_path（surrogateescape 来源的非 UTF-8 安装路径字节）
    # 不得让 UnicodeEncodeError 逃逸：归一为 plugin.context_invalid
    entry = tmp_path / "skill\ud800" / "scripts" / "draft.py"
    with pytest.raises(AdapterError, match="plugin.context_invalid"):
        installation_key(entry)


def test_lock_open_failure_is_invalid(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    entry, data_dir, runtime_dir = make_paths(tmp_path)
    publish_context(entry, data_dir, runtime_dir)
    real_open = os.open

    def denied(path: Any, flags: int, mode: int = 0o777) -> int:
        if str(path).endswith(".lock"):
            raise PermissionError("denied")
        return real_open(path, flags, mode)

    monkeypatch.setattr(os, "open", denied)
    with pytest.raises(AdapterError, match="plugin.context_invalid"):
        load_context(entry, runtime_dir)


def test_lock_fstat_failure_is_invalid(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    entry, data_dir, runtime_dir = make_paths(tmp_path)
    publish_context(entry, data_dir, runtime_dir)

    def denied(descriptor: int) -> os.stat_result:
        raise OSError("fstat failed")

    monkeypatch.setattr(os, "fstat", denied)
    with pytest.raises(AdapterError, match="plugin.context_invalid") as caught:
        load_context(entry, runtime_dir)
    assert isinstance(caught.value.__cause__, OSError)


def test_lock_acquire_failure_is_invalid(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    entry, data_dir, runtime_dir = make_paths(tmp_path)
    publish_context(entry, data_dir, runtime_dir)

    def denied(descriptor: int) -> None:
        raise OSError("lock failed")

    monkeypatch.setattr(bridge_mod, "_lock_os", denied)
    with pytest.raises(AdapterError, match="plugin.context_invalid") as caught:
        load_context(entry, runtime_dir)
    assert isinstance(caught.value.__cause__, OSError)


def test_lock_release_failure_is_invalid(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    entry, data_dir, runtime_dir = make_paths(tmp_path)
    publish_context(entry, data_dir, runtime_dir)

    def denied(descriptor: int) -> None:
        raise OSError("unlock failed")

    monkeypatch.setattr(bridge_mod, "_unlock_os", denied)
    with pytest.raises(AdapterError, match="plugin.context_invalid") as caught:
        load_context(entry, runtime_dir)
    assert isinstance(caught.value.__cause__, OSError)


def test_lock_close_failure_is_invalid(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    entry, data_dir, runtime_dir = make_paths(tmp_path)
    publish_context(entry, data_dir, runtime_dir)
    patch_close_failure(monkeypatch, lambda path: path == bridge_paths(entry, runtime_dir).lock)
    with pytest.raises(AdapterError, match="plugin.context_invalid") as caught:
        load_context(entry, runtime_dir)
    assert isinstance(caught.value.__cause__, OSError)


def test_lock_release_failure_preserves_primary_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    entry, data_dir, runtime_dir = make_paths(tmp_path)
    publish_context(entry, data_dir, runtime_dir)
    paths = bridge_paths(entry, runtime_dir)
    paths.json.write_text("{ not json", encoding="utf-8")

    def denied(descriptor: int) -> None:
        raise OSError("unlock failed")

    monkeypatch.setattr(bridge_mod, "_unlock_os", denied)
    with pytest.raises(AdapterError, match="plugin.context_invalid") as caught:
        load_context(entry, runtime_dir)
    assert caught.value.paths == (paths.json,)
    assert any("unlock" in note for note in caught.value.__notes__)


def test_lock_close_failure_preserves_primary_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    entry, data_dir, runtime_dir = make_paths(tmp_path)
    publish_context(entry, data_dir, runtime_dir)
    paths = bridge_paths(entry, runtime_dir)
    paths.json.write_text("{ not json", encoding="utf-8")
    patch_close_failure(monkeypatch, lambda path: path == bridge_paths(entry, runtime_dir).lock)
    with pytest.raises(AdapterError, match="plugin.context_invalid") as caught:
        load_context(entry, runtime_dir)
    assert caught.value.paths == (paths.json,)
    assert any("close" in note for note in caught.value.__notes__)


def test_atomic_write_tempfile_failure_is_invalid(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    entry, data_dir, runtime_dir = make_paths(tmp_path)

    def denied(*args: object, **kwargs: object) -> tuple[int, str]:
        raise OSError("mkstemp failed")

    monkeypatch.setattr(tempfile, "mkstemp", denied)
    with pytest.raises(AdapterError, match="plugin.context_invalid") as caught:
        publish_context(entry, data_dir, runtime_dir)
    assert isinstance(caught.value.__cause__, OSError)


def test_atomic_write_fdopen_failure_is_invalid_and_cleans_temp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    entry, data_dir, runtime_dir = make_paths(tmp_path)

    def denied(descriptor: int, mode: str = "r") -> object:
        raise OSError("fdopen failed")

    monkeypatch.setattr(os, "fdopen", denied)
    with pytest.raises(AdapterError, match="plugin.context_invalid") as caught:
        publish_context(entry, data_dir, runtime_dir)
    assert isinstance(caught.value.__cause__, OSError)
    paths = bridge_paths(entry, runtime_dir)
    leftovers = [
        path for path in paths.json.parent.iterdir() if path.name.startswith(f".{paths.json.name}.")
    ]
    assert leftovers == []


def test_atomic_write_fsync_failure_is_invalid_and_cleans_temp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    entry, data_dir, runtime_dir = make_paths(tmp_path)

    def denied(descriptor: int) -> None:
        raise OSError("fsync failed")

    monkeypatch.setattr(os, "fsync", denied)
    with pytest.raises(AdapterError, match="plugin.context_invalid") as caught:
        publish_context(entry, data_dir, runtime_dir)
    assert isinstance(caught.value.__cause__, OSError)
    paths = bridge_paths(entry, runtime_dir)
    leftovers = [
        path for path in paths.json.parent.iterdir() if path.name.startswith(f".{paths.json.name}.")
    ]
    assert leftovers == []


def test_atomic_write_replace_failure_is_invalid_and_cleans_temp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    entry, data_dir, runtime_dir = make_paths(tmp_path)

    def denied(source: object, target: object) -> None:
        raise OSError("replace failed")

    monkeypatch.setattr(os, "replace", denied)
    with pytest.raises(AdapterError, match="plugin.context_invalid") as caught:
        publish_context(entry, data_dir, runtime_dir)
    assert isinstance(caught.value.__cause__, OSError)
    paths = bridge_paths(entry, runtime_dir)
    leftovers = [
        path for path in paths.json.parent.iterdir() if path.name.startswith(f".{paths.json.name}.")
    ]
    assert leftovers == []


def test_sentinel_open_failure_is_invalid(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    entry, first, runtime_dir = make_paths(tmp_path)
    second = tmp_path / "data-two"
    second.mkdir()
    publish_context(entry, first, runtime_dir)
    real_open = os.open

    def denied(path: Any, flags: int, mode: int = 0o777) -> int:
        if str(path).endswith(".conflict"):
            raise PermissionError("denied")
        return real_open(path, flags, mode)

    monkeypatch.setattr(os, "open", denied)
    with pytest.raises(AdapterError, match="plugin.context_invalid"):
        publish_context(entry, second, runtime_dir)


def test_sentinel_close_failure_is_invalid(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    entry, first, runtime_dir = make_paths(tmp_path)
    second = tmp_path / "data-two"
    second.mkdir()
    publish_context(entry, first, runtime_dir)
    patch_close_failure(monkeypatch, lambda path: path == bridge_paths(entry, runtime_dir).conflict)
    with pytest.raises(AdapterError, match="plugin.context_invalid") as caught:
        publish_context(entry, second, runtime_dir)
    assert isinstance(caught.value.__cause__, OSError)


def test_reset_unlink_failure_is_invalid(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    entry, data_dir, runtime_dir = make_paths(tmp_path)
    publish_context(entry, data_dir, runtime_dir)

    def denied(self: Path, missing_ok: bool = False) -> None:
        raise PermissionError("denied")

    monkeypatch.setattr(Path, "unlink", denied)
    with pytest.raises(AdapterError, match="plugin.context_invalid") as caught:
        reset_context(entry, runtime_dir)
    assert isinstance(caught.value.__cause__, OSError)


def test_publish_succeeds_when_closing_fsynced_directory_reports_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    entry, data_dir, runtime_dir = make_paths(tmp_path)
    directory = bridge_paths(entry, runtime_dir).json.parent
    with monkeypatch.context() as patch:
        reported = patch_close_failure(patch, lambda path: path == directory)
        published = publish_context(entry, data_dir, runtime_dir)

    assert reported == [directory]
    assert published == PluginContext(data_dir.resolve())
    assert load_context(entry, runtime_dir) == published


# 错误载荷与退出码


# 持久文件解码归一化（Task 8 契约 A）：无效 UTF-8 与 JSON 损坏同等归一，
# 孤立代理码位字段按持久载荷无效处理；转换只发生在读取/字段验证边界。


def test_load_invalid_utf8_bridge_is_context_invalid(tmp_path: Path) -> None:
    entry, data_dir, runtime_dir = make_paths(tmp_path)
    publish_context(entry, data_dir, runtime_dir)
    path = bridge_paths(entry, runtime_dir).json
    path.write_bytes(b"\xff\xfe{ invalid utf-8")
    with pytest.raises(AdapterError, match="plugin.context_invalid") as caught:
        load_context(entry, runtime_dir)
    assert isinstance(caught.value.__cause__, UnicodeDecodeError)
    assert caught.value.exit_code == 4


def test_publish_rewrites_invalid_utf8_regular_file(tmp_path: Path) -> None:
    """普通 bridge 文件含无效 UTF-8：与 JSON 损坏同等，允许原子重写、不报冲突。"""
    entry, data_dir, runtime_dir = make_paths(tmp_path)
    publish_context(entry, data_dir, runtime_dir)
    paths = bridge_paths(entry, runtime_dir)
    paths.json.write_bytes(b"\xff\xfe{ invalid utf-8")
    context = publish_context(entry, data_dir, runtime_dir)
    assert context == PluginContext(data_dir=data_dir.resolve())
    payload = json.loads(paths.json.read_text(encoding="utf-8"))
    assert payload == {"schema_version": 1, "data_dir": str(data_dir.resolve())}
    assert not paths.conflict.exists()


def test_load_data_dir_with_lone_surrogate_is_context_invalid(tmp_path: Path) -> None:
    entry, data_dir, runtime_dir = make_paths(tmp_path)
    publish_context(entry, data_dir, runtime_dir)
    path = bridge_paths(entry, runtime_dir).json
    write_bridge(path, {"schema_version": 1, "data_dir": str(data_dir) + "/\ud800"})
    with pytest.raises(AdapterError, match="plugin.context_invalid"):
        load_context(entry, runtime_dir)


def test_publish_existing_bridge_with_surrogate_data_dir_is_invalid_not_conflict(
    tmp_path: Path,
) -> None:
    entry, data_dir, runtime_dir = make_paths(tmp_path)
    publish_context(entry, data_dir, runtime_dir)
    path = bridge_paths(entry, runtime_dir).json
    write_bridge(path, {"schema_version": 1, "data_dir": str(data_dir) + "/\ud800"})
    with pytest.raises(AdapterError, match="plugin.context_invalid"):
        publish_context(entry, data_dir, runtime_dir)
    assert not bridge_paths(entry, runtime_dir).conflict.exists()


def test_publish_data_dir_argument_with_lone_surrogate_is_context_invalid(
    tmp_path: Path,
) -> None:
    entry, data_dir, runtime_dir = make_paths(tmp_path)
    with pytest.raises(AdapterError, match="plugin.context_invalid"):
        publish_context(entry, data_dir / "\ud800", runtime_dir)


# 清理明细码（Task 8 契约 D）：主错误在途时清理失败追加稳定明细码，
# 顺序与执行顺序一致；主错误码、路径、退出码、异常链不变。


def patch_unlink_failure(monkeypatch: pytest.MonkeyPatch, marker: str) -> None:
    """让 os.unlink 只对路径包含 marker 的目标失败，其余正常删除。"""
    real_unlink = os.unlink

    def selective_unlink(path: Any) -> None:
        if marker in str(path):
            raise OSError("unlink failed")
        real_unlink(path)

    monkeypatch.setattr(os, "unlink", selective_unlink)


def test_lock_cleanup_failures_append_details_in_execution_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    entry, data_dir, runtime_dir = make_paths(tmp_path)
    publish_context(entry, data_dir, runtime_dir)
    paths = bridge_paths(entry, runtime_dir)
    paths.json.write_text("{ not json", encoding="utf-8")

    def denied_unlock(descriptor: int) -> None:
        raise OSError("unlock failed")

    monkeypatch.setattr(bridge_mod, "_unlock_os", denied_unlock)
    patch_close_failure(monkeypatch, lambda path: path == bridge_paths(entry, runtime_dir).lock)
    with pytest.raises(AdapterError, match="plugin.context_invalid") as caught:
        load_context(entry, runtime_dir)
    error = caught.value
    assert error.details == ("cleanup.unlock_failed", "cleanup.close_failed")
    assert error.paths == (paths.json,)
    assert error.exit_code == 4
    assert isinstance(error.__cause__, json.JSONDecodeError)
    assert any("unlock" in note for note in error.__notes__)
    assert any("close" in note for note in error.__notes__)
    assert render_error(error) == (
        f"错误 plugin.context_invalid {paths.json} cleanup.unlock_failed cleanup.close_failed"
    )
    assert error_payload(error) == {
        "ok": False,
        "result_type": "error",
        "error": {
            "code": "plugin.context_invalid",
            "severity": "error",
            "paths": [paths.json.as_posix()],
            "details": ["cleanup.unlock_failed", "cleanup.close_failed"],
        },
    }


def test_atomic_write_close_and_unlink_cleanup_details_in_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """fdopen 失败（描述符未托管）后 close 与 unlink 均失败：两个明细按执行顺序保留。"""
    entry, data_dir, runtime_dir = make_paths(tmp_path)
    paths = bridge_paths(entry, runtime_dir)

    def denied_fdopen(descriptor: int, mode: str = "r") -> object:
        raise OSError("fdopen failed")

    monkeypatch.setattr(os, "fdopen", denied_fdopen)
    # 仅临时文件的描述符 close 失败（marker 命中 mkstemp 前缀）；锁描述符正常关闭
    patch_close_failure(
        monkeypatch,
        lambda path: (
            path.parent == paths.json.parent and path.name.startswith(f".{paths.json.name}.")
        ),
    )
    patch_unlink_failure(monkeypatch, f".{paths.json.name}.")
    with pytest.raises(AdapterError, match="plugin.context_invalid") as caught:
        publish_context(entry, data_dir, runtime_dir)
    assert caught.value.details == ("cleanup.close_failed", "cleanup.unlink_failed")
    assert isinstance(caught.value.__cause__, OSError)


def test_atomic_write_unlink_cleanup_detail_without_spurious_close(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """fdopen 成功后描述符已由文件对象关闭：清理明细只有 unlink_failed，无虚假 close_failed。"""
    entry, data_dir, runtime_dir = make_paths(tmp_path)
    paths = bridge_paths(entry, runtime_dir)

    def denied_fsync(descriptor: int) -> None:
        raise OSError("fsync failed")

    monkeypatch.setattr(os, "fsync", denied_fsync)
    patch_unlink_failure(monkeypatch, f".{paths.json.name}.")
    with pytest.raises(AdapterError, match="plugin.context_invalid") as caught:
        publish_context(entry, data_dir, runtime_dir)
    assert caught.value.details == ("cleanup.unlink_failed",)


def test_atomic_write_non_oserror_primary_keeps_cleanup_note(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """非 OSError 主错误（无 AdapterError 渲染面）：清理失败保留 add_note。"""
    entry, data_dir, runtime_dir = make_paths(tmp_path)
    paths = bridge_paths(entry, runtime_dir)

    def denied_replace(source: object, target: object) -> None:
        raise MemoryError("replace failed unexpectedly")

    monkeypatch.setattr(os, "replace", denied_replace)
    patch_unlink_failure(monkeypatch, f".{paths.json.name}.")
    with pytest.raises(MemoryError) as caught:
        publish_context(entry, data_dir, runtime_dir)
    assert caught.value.__notes__ is not None
    assert any("unlink" in note for note in caught.value.__notes__)


def test_lock_cleanup_failure_on_non_adapter_primary_keeps_note(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    entry, data_dir, runtime_dir = make_paths(tmp_path)
    publish_context(entry, data_dir, runtime_dir)

    def bad_loads(*args: object, **kwargs: object) -> object:
        raise ValueError("not an AdapterError")

    def denied_unlock(descriptor: int) -> None:
        raise OSError("unlock failed")

    monkeypatch.setattr(json, "loads", bad_loads)
    monkeypatch.setattr(bridge_mod, "_unlock_os", denied_unlock)
    with pytest.raises(ValueError) as caught:
        load_context(entry, runtime_dir)
    assert caught.value.__notes__ is not None
    assert any("unlock" in note for note in caught.value.__notes__)


def test_cleanup_details_render_as_whitelisted_secondary_codes() -> None:
    """Hook 渲染显示主错误码与白名单 cleanup.* 次要诊断码（按执行顺序）。

    路径、非白名单 detail、note 文本与临时路径不得进入模型可见诊断。
    """
    from adapter.session_hook import render_diagnostic

    error = AdapterError("plugin.context_invalid", Path("/secret/path.json"))
    error.add_detail("cleanup.unlock_failed")
    error.add_detail("cleanup.close_failed")
    error.add_detail("cleanup.unlink_failed")
    # 非白名单 detail 不得可见
    error.add_detail("internal.not_whitelisted")
    # note 含临时路径与底层错误文本，不得可见
    error.add_note("cleanup unlink failed for /tmp/.secret.json: boom")
    text = render_diagnostic(error)
    # 主错误码可见
    assert "plugin.context_invalid" in text
    assert text.count("Draft 插件诊断") == 1
    # 三种白名单清理码按执行顺序可见
    assert "cleanup.unlock_failed" in text
    assert "cleanup.close_failed" in text
    assert "cleanup.unlink_failed" in text
    unlock = text.index("cleanup.unlock_failed")
    close = text.index("cleanup.close_failed")
    unlink = text.index("cleanup.unlink_failed")
    assert unlock < close < unlink
    # 路径、非白名单 detail、note 文本与临时路径不得可见
    assert "/secret/path.json" not in text
    assert "internal.not_whitelisted" not in text
    assert "boom" not in text
    assert "/tmp/.secret.json" not in text


def test_hook_diagnostic_without_cleanup_details_has_no_secondary_line() -> None:
    """无白名单 cleanup.* 明细时，诊断只含主错误码，不出现次要诊断码行。"""
    from adapter.session_hook import render_diagnostic

    error = AdapterError("hook.invalid_arguments", exit_code=4)
    text = render_diagnostic(error)
    assert "hook.invalid_arguments" in text
    assert "次要诊断码" not in text
    assert text.count("Draft 插件诊断") == 1


def test_hook_diagnostic_drops_non_whitelisted_details_only() -> None:
    """仅有非白名单 detail 时，次要诊断码行不出现，主错误码仍可见。"""
    from adapter.session_hook import render_diagnostic

    error = AdapterError("binding.root_missing", exit_code=4)
    error.add_detail("internal.debug")
    error.add_detail("cleanup.unknown_future_code")
    text = render_diagnostic(error)
    assert "binding.root_missing" in text
    assert "次要诊断码" not in text
    assert "internal.debug" not in text
    assert "cleanup.unknown_future_code" not in text
