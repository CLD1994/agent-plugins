"""读取插件声明，不装载插件或验证发布者。"""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import cast

from draft.errors import DraftError

_MAX_MANIFEST_BYTES = 64 * 1024
_INTERFACE_MAJOR = 1
_IDENTIFIER = re.compile(r"[a-z][a-z0-9-]{0,63}")
_INTERFACE = re.compile(r"(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})")


class ManifestCode(StrEnum):
    INVALID = "plugin.manifest_invalid"
    INCOMPATIBLE = "plugin.interface_incompatible"


@dataclass(frozen=True)
class CommandArgument:
    name: str
    type: str
    required: bool


@dataclass(frozen=True)
class CommandDeclaration:
    name: str
    summary: str
    arguments: tuple[CommandArgument, ...]
    effects: tuple[str, ...]


@dataclass(frozen=True)
class PluginManifest:
    interface: str
    name: str
    version: str
    commands: tuple[CommandDeclaration, ...]


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"清单字段重复：{key!r}")
        result[key] = value
    return result


def _reject_non_json_constant(value: str) -> object:
    raise ValueError(f"JSON 不支持 {value}")


def _require_record(value: object, field: str) -> dict[str, object]:
    if not isinstance(value, dict):
        raise ValueError(f"{field} 必须是对象")
    # JSON 解码器产生的对象键均为字符串。
    return cast(dict[str, object], value)


def _require_list(value: object, field: str) -> list[object]:
    if not isinstance(value, list):
        raise ValueError(f"{field} 必须是数组")
    return cast(list[object], value)


def _require_text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} 必须是非空文本")
    if any(unicodedata.category(char) in {"Cc", "Cf", "Cs"} for char in value):
        raise ValueError(f"{field} 不得包含控制字符")
    return value


def _require_identifier(value: object, field: str) -> str:
    text = _require_text(value, field)
    if not _IDENTIFIER.fullmatch(text):
        raise ValueError(f"{field} 必须使用小写字母、数字或短横线，并以字母开头")
    return text


def _read_command(value: object) -> CommandDeclaration:
    data = _require_record(value, "命令")
    name = _require_identifier(data.get("name"), "命令名")
    summary = _require_text(data.get("summary"), "命令说明")
    arguments: list[CommandArgument] = []
    names: set[str] = set()
    for item in _require_list(data.get("arguments"), "命令参数"):
        data_arg = _require_record(item, "参数")
        arg_name = _require_identifier(data_arg.get("name"), "参数名")
        if arg_name in names:
            raise ValueError(f"命令 {name} 内参数名重复：{arg_name}")
        kind = _require_identifier(data_arg.get("type"), "参数类型")
        required = data_arg.get("required")
        if not isinstance(required, bool):
            raise ValueError("参数的 required 必须是布尔值")
        arguments.append(CommandArgument(arg_name, kind, required))
        names.add(arg_name)
    effects = tuple(
        _require_text(effect, "效果说明")
        for effect in _require_list(data.get("effects"), "命令效果")
    )
    return CommandDeclaration(name, summary, tuple(arguments), effects)


def read_manifest(path: Path) -> PluginManifest:
    """只读显式指定的 JSON 文件；清单的名字不是可信插件身份。"""
    with path.open("rb") as stream:
        body = stream.read(_MAX_MANIFEST_BYTES + 1)
    return parse_manifest(body)


def parse_manifest(body: bytes) -> PluginManifest:
    """解析同一份已读取字节，供安装时校验签名和清单。"""
    try:
        if len(body) > _MAX_MANIFEST_BYTES:
            raise ValueError("清单超过 64 KiB")
        decoded: object = json.loads(
            body.decode("utf-8"),
            object_pairs_hook=_unique_object,
            parse_constant=_reject_non_json_constant,
        )
        data = _require_record(decoded, "清单")
        interface = _require_text(data.get("interface"), "接口版本")
        match = _INTERFACE.fullmatch(interface)
        if match is None:
            raise ValueError("接口版本必须采用「主版本.次版本」格式")
        if int(match[1]) != _INTERFACE_MAJOR:
            raise DraftError(
                ManifestCode.INCOMPATIBLE,
                details=(f"当前 Draft 支持插件接口 {_INTERFACE_MAJOR}.x，清单声明 {interface}",),
            )
        name = _require_identifier(data.get("name"), "插件名")
        version = _require_text(data.get("version"), "插件发行版本")
        commands = tuple(
            _read_command(item) for item in _require_list(data.get("commands"), "命令列表")
        )
        if len({command.name for command in commands}) != len(commands):
            raise ValueError("命令名重复")
    except (ValueError, RecursionError) as error:
        raise DraftError(ManifestCode.INVALID, details=(str(error),)) from error
    return PluginManifest(interface, name, version, commands)
