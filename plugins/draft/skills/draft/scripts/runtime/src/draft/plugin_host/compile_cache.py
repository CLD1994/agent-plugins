"""保存本机编译缓存；只有核对归属和摘要后才加载或删除。"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import tempfile
from collections.abc import Generator
from contextlib import ExitStack, contextmanager, suppress
from pathlib import Path
from typing import TYPE_CHECKING, cast

from draft.errors import DraftError
from draft.plugin_host import registry
from draft.plugin_host.call_record_files import read_record, replace_record
from draft.plugin_host.running import claim_plugin

if TYPE_CHECKING:
    from draft.plugin_host.host import HostSession

_ENTRY = re.compile(
    r"modules/wasmtime-[a-zA-Z0-9-]+/[a-zA-Z0-9_-]{43}(?:\.stats)?|\.cleanup\.wip-[0-9]+"
)
_MAX_FILE = 32 * 1024 * 1024
_MAX_ENTRIES = 128


def _safe(path: Path) -> Path:
    if any(p.is_symlink() for p in (path, *path.parents)):
        raise ValueError("cache path must not contain symlinks")
    return path


def _location(identity: str, plugin: str) -> Path:
    key = hashlib.sha256(f"{identity}\0{plugin}".encode()).hexdigest()
    return _safe(registry.state_directory() / "compile-cache" / key)


def _digest(path: Path) -> str:
    _safe(path)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as file:
        info = os.fstat(file.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > _MAX_FILE:
            raise ValueError("invalid cache file")
        body = file.read(_MAX_FILE + 1)
        if len(body) > _MAX_FILE:
            raise ValueError("invalid cache file")
        return hashlib.sha256(body).hexdigest()


def _read(location: Path) -> dict[str, str]:
    entries = read_record(_safe(location / "owned.json"), max_bytes=32768)
    if entries is None:
        return {}
    if len(entries) > _MAX_ENTRIES or any(
        not _ENTRY.fullmatch(key)
        or not isinstance(value, str)
        or re.fullmatch("[a-f0-9]{64}", value) is None
        for key, value in entries.items()
    ):
        raise ValueError("invalid cache inventory")
    return cast(dict[str, str], entries)


def _snapshot(directory: Path) -> dict[str, str]:
    if not directory.exists():
        return {}
    entries: dict[str, str] = {}
    total = 0
    for i, path in enumerate(directory.rglob("*")):
        if i >= _MAX_ENTRIES:
            raise ValueError("cache inventory limit")
        relative = path.relative_to(directory).as_posix()
        mode = _safe(path).lstat()
        if stat.S_ISDIR(mode.st_mode) and (
            relative == "modules" or re.fullmatch(r"modules/wasmtime-[a-zA-Z0-9-]+", relative)
        ):
            continue
        total += mode.st_size
        if not _ENTRY.fullmatch(relative) or total > _MAX_FILE:
            raise ValueError("foreign cache file")
        entries[relative] = _digest(path)
    return entries


@contextmanager
def compilation_config(host: HostSession) -> Generator[Path | None, None, None]:
    if host.query_scope is not None or os.name != "posix":
        yield None
        return
    try:
        path = _location(registry.wiki_identity(host.wiki), host.plugin.plugin_id)
        artifacts = _safe(path / "artifacts")
        ready = _snapshot(artifacts) == _read(path)
        if ready:
            artifacts.mkdir(parents=True, exist_ok=True, mode=0o700)
    except (DraftError, OSError, ValueError):
        yield None
        return
    if not ready:
        yield None
        return
    # Wasmtime only loads native artefacts produced by this local, verified cache.
    with ExitStack() as stack:
        try:
            config_file = stack.enter_context(tempfile.NamedTemporaryFile(dir=path, suffix=".toml"))
            config_file.write(
                (
                    "[cache]\n"
                    f"directory = {json.dumps(str(artifacts), ensure_ascii=False)}\n"
                    'cleanup-interval = "365d"\nfiles-total-size-soft-limit = "32Mi"\n'
                ).encode()
            )
            config_file.flush()
        except OSError:
            yield None
            return
        try:
            yield Path(config_file.name)
        finally:
            with suppress(DraftError, OSError, ValueError):
                snapshot = _snapshot(artifacts)
                replace_record(
                    registry.state_directory(), _safe(path / "owned.json"), dict(snapshot)
                )


def cleanup(wiki: Path, plugin: str) -> str:
    identity = registry.wiki_identity(wiki)
    try:
        with claim_plugin(identity, plugin) as acquired:
            if not acquired:
                return "deferred"
            path = _location(identity, plugin)
            owned = _read(path)
            for relative, digest in tuple(owned.items()):
                leaf = path / "artifacts" / relative
                try:
                    if _digest(leaf) != digest:
                        continue
                    leaf.unlink()
                except FileNotFoundError:
                    pass
                except (ValueError, OSError):
                    continue
                del owned[relative]
            if (path / "owned.json").exists():
                replace_record(registry.state_directory(), _safe(path / "owned.json"), dict(owned))
    except (DraftError, OSError, ValueError):
        return "deferred"
    return "preserved_unverified" if owned else "complete"
