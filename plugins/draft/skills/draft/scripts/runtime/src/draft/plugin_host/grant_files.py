"""维护按 Wiki 与插件身份隔离的本机授权文件。"""

from __future__ import annotations

import hashlib
import json
import os
import stat
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from draft.errors import DraftError
from draft.plugin_host.capability_declarations import parse_interface_argument
from draft.plugin_host.contracts import CapabilityInterface
from draft.plugin_host.paths import validate_relative

_MAX_BYTES = 1_048_576


@dataclass(frozen=True)
class Grants:
    reads: tuple[str, ...] = ()
    publishes: tuple[str, ...] = ()
    metadata_writes: tuple[str, ...] = ()
    settings_file: str | None = None
    uses: tuple[CapabilityInterface, ...] = ()
    provides: tuple[CapabilityInterface, ...] = ()
    handoffs: tuple[str, ...] = ()


def grant_path(directory: Path, wiki: str, plugin: str) -> Path:
    key = hashlib.sha256(plugin.encode()).hexdigest()
    return directory / "grants" / wiki / f"{key}.json"


def _unique(items: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("duplicate grant key")
    return result


def _strings(value: object) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise ValueError("grant list must contain strings")
    raw = cast(list[object], value)
    if not all(isinstance(item, str) for item in raw):
        raise ValueError("grant list must contain strings")
    items = cast(list[str], raw)
    if len(items) != len(set(items)):
        raise ValueError("duplicate grant")
    return tuple(items)


def _paths(value: object) -> tuple[str, ...]:
    items = _strings(value)
    for item in items:
        validate_relative(item)
    return items


def _check_path(path: Path) -> None:
    if any(part.is_symlink() for part in (path, *path.parents)):
        raise DraftError("plugin.state_invalid")


def read_grants(directory: Path, wiki: str, plugin: str) -> Grants:
    path = grant_path(directory, wiki, plugin)
    try:
        _check_path(path)
        if not stat.S_ISREG(path.lstat().st_mode):
            raise ValueError("grant configuration must be a regular file")
        with path.open("rb") as handle:
            payload = handle.read(_MAX_BYTES + 1)
        if len(payload) > _MAX_BYTES:
            raise ValueError("grant configuration too large")
        value = cast(object, json.loads(payload, object_pairs_hook=_unique))
        if not isinstance(value, dict):
            raise ValueError("grant configuration must be an object")
        record = cast(dict[str, object], value)
        if (
            set(record) - {"handoffs"}
            != {
                "version",
                "wiki",
                "plugin",
                "reads",
                "publishes",
                "metadata_writes",
                "settings_file",
                "uses",
                "provides",
            }
            or type(record["version"]) is not int
            or record["version"] != 1
            or record["wiki"] != wiki
            or record["plugin"] != plugin
        ):
            raise ValueError("grant configuration has wrong shape or identity")
        publishes = _paths(record["publishes"])
        if any(not target.endswith(".md") for target in publishes):
            raise ValueError("publication target must be Markdown")
        setting = record["settings_file"]
        if setting is not None:
            if not isinstance(setting, str):
                raise ValueError("settings binding must be a path")
            validate_relative(setting)
        return Grants(
            _paths(record["reads"]),
            publishes,
            _paths(record["metadata_writes"]),
            setting,
            tuple(parse_interface_argument(item) for item in _strings(record["uses"])),
            tuple(parse_interface_argument(item) for item in _strings(record["provides"])),
            _paths(record.get("handoffs", [])),
        )
    except FileNotFoundError:
        return Grants()
    except (DraftError, ValueError, OSError, RecursionError) as error:
        raise DraftError("plugin.state_invalid") from error


def save_grants(directory: Path, wiki: str, plugin: str, grants: Grants) -> None:
    """Publish a complete file after its contents have been flushed."""
    path = grant_path(directory, wiki, plugin)
    record = {
        "version": 1,
        "wiki": wiki,
        "plugin": plugin,
        "reads": grants.reads,
        "publishes": grants.publishes,
        "metadata_writes": grants.metadata_writes,
        "settings_file": grants.settings_file,
        "uses": [f"{item.name}@{item.major}" for item in grants.uses],
        "provides": [f"{item.name}@{item.major}" for item in grants.provides],
        "handoffs": grants.handoffs,
    }
    payload = (json.dumps(record, ensure_ascii=False, indent=2) + "\n").encode()
    if len(payload) > _MAX_BYTES:
        raise DraftError("plugin.resource_limit")
    pending: Path | None = None
    try:
        _check_path(path)
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".grants-", delete=False) as file:
            pending = Path(file.name)
            file.write(payload)
            file.flush()
            os.fsync(file.fileno())
        os.replace(pending, path)
        _sync_directory(path.parent)
    except OSError as error:
        raise DraftError("plugin.state_invalid") from error
    finally:
        if pending is not None:
            pending.unlink(missing_ok=True)


def remove_grants(directory: Path, wiki: str, plugin: str) -> None:
    """Remove an inactive installation's grant file under the registry writer."""
    path = grant_path(directory, wiki, plugin)
    _check_path(path)
    try:
        try:
            mode = path.lstat().st_mode
        except FileNotFoundError:
            pass
        else:
            if not stat.S_ISREG(mode):
                raise DraftError("plugin.state_invalid")
            path.unlink(missing_ok=True)
        # An earlier cleanup may have stopped immediately after unlinking.
        if path.parent.is_dir():
            _sync_directory(path.parent)
    except OSError as error:
        raise DraftError("plugin.state_invalid") from error


def _sync_directory(directory: Path) -> None:
    if os.name == "posix":
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
