"""只读 Agent 指定的普通内容设置；不接管目录，也不导出本机配置。"""

from __future__ import annotations

import json
import os
import re
import stat
from pathlib import Path, PureWindowsPath
from typing import cast

from draft.errors import DraftError
from draft.observations import Observation, file_observation
from draft.plugin_host.contracts import SettingKind
from draft.plugin_host.paths import checked_path, validate_relative
from draft.wiki_move_fs import open_wiki_directory

MAX_SETTINGS = 64 * 1024


def parse_declarations(raw: object) -> dict[str, SettingKind]:
    if not isinstance(raw, dict):
        raise DraftError("plugin.settings_declaration_invalid")
    fields = cast(dict[str, object], raw)
    if len(fields) > 32:
        raise DraftError("plugin.settings_declaration_invalid")
    declarations: dict[str, SettingKind] = {}
    for name, kind in fields.items():
        if re.fullmatch(r"[a-z][a-z0-9-]{0,63}", name) is None:
            raise DraftError("plugin.settings_declaration_invalid")
        try:
            declarations[name] = SettingKind(kind)
        except (ValueError, TypeError) as error:
            raise DraftError("plugin.settings_declaration_invalid") from error
    return declarations


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    values: dict[str, object] = {}
    for name, value in pairs:
        if name in values:
            raise ValueError("duplicate field")
        values[name] = value
    return values


def validate_portable_path(value: str) -> Path:
    # 在 Linux 验收也拒绝 Windows 的盘符、UNC 和盘符相对路径。
    if PureWindowsPath(value).drive:
        raise DraftError("plugin.settings_invalid")
    return validate_relative(value)


def read_values(
    wiki: Path, plugin_id: str, declarations: dict[str, SettingKind], settings_file: str
) -> tuple[dict[str, str], Observation]:
    """整份设置作为本次输入；文件内容、身份和全部字段均通过后才交付值。"""
    try:
        relative = validate_portable_path(settings_file)
        if relative.suffix != ".json":
            raise DraftError("plugin.settings_invalid")
        checked_path(wiki, settings_file)
        with open_wiki_directory((wiki / relative).parent) as directory:
            descriptor = os.open(
                relative.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory
            )
            try:
                if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                    raise DraftError("plugin.settings_invalid")
                with os.fdopen(descriptor, "rb", closefd=False) as stream:
                    body = stream.read(MAX_SETTINGS + 1)
            finally:
                os.close(descriptor)
    except FileNotFoundError as error:
        raise DraftError("plugin.settings_missing") from error
    except DraftError as error:
        # 文件的私有路径和不可信值不进入插件结果。
        raise DraftError("plugin.settings_invalid") from error
    if len(body) > MAX_SETTINGS:
        raise DraftError("plugin.settings_invalid")
    try:
        document: object = json.loads(body.decode("utf-8"), object_pairs_hook=_unique_object)
        if not isinstance(document, dict):
            raise ValueError("settings object required")
        data = cast(dict[str, object], document)
        if (
            set(data) != {"version", "plugin_id", "values"}
            or type(data["version"]) is not int
            or data["version"] != 1
            or data["plugin_id"] != plugin_id
            or not isinstance(data["values"], dict)
        ):
            raise ValueError("settings identity or shape invalid")
        values = cast(dict[str, object], data["values"])
        if set(values) != set(declarations):
            raise ValueError("settings fields invalid")
        result: dict[str, str] = {}
        for name, kind in declarations.items():
            value = values[name]
            if not isinstance(value, str):
                raise ValueError("relative Wiki path required")
            path = validate_portable_path(value)
            if kind is SettingKind.PAGE_PATH and path.suffix != ".md":
                raise ValueError("page path required")
            result[name] = value
    except (ValueError, RecursionError, DraftError) as error:
        raise DraftError("plugin.settings_invalid") from error
    return result, file_observation(relative, body)
