"""插件自有字段使用 JSON 值；只有显式标记的对象表达页面引用。"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import cast

PLUGIN_PAGE_KEY = "$page"


@dataclass(frozen=True)
class PluginPageReference:
    path: PurePosixPath


type PluginFieldValue = (
    None
    | bool
    | int
    | float
    | str
    | PluginPageReference
    | tuple[PluginFieldValue, ...]
    | dict[str, PluginFieldValue]
)


def parse_plugin_field_value(value: object) -> PluginFieldValue:
    """认证值的结构和引用路径；不认定目标存在，也不授予读取权限。"""
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float) and math.isfinite(value):
        return value
    if isinstance(value, list):
        return tuple(parse_plugin_field_value(item) for item in cast(list[object], value))
    if isinstance(value, dict):
        record = cast(dict[object, object], value)
        if PLUGIN_PAGE_KEY in record:
            target = record[PLUGIN_PAGE_KEY]
            if len(record) != 1 or not isinstance(target, str):
                raise ValueError("invalid marked page reference")
            if (
                not target
                or "\\" in target
                or target.startswith("/")
                or any(not part or part in (".", "..") for part in target.split("/"))
                or any(ord(character) < 32 or ord(character) == 127 for character in target)
            ):
                raise ValueError("invalid marked page path")
            path = PurePosixPath(target)
            if path != PurePosixPath("index.md") and (
                len(path.parts) < 2
                or path.parts[0] != "pages"
                or path == PurePosixPath("pages/index.md")
                or path.suffix != ".md"
            ):
                raise ValueError("marked reference must be a managed page path")
            return PluginPageReference(path)
        parsed: dict[str, PluginFieldValue] = {}
        for key, item in record.items():
            if not isinstance(key, str):
                raise ValueError("plugin field member names must be strings")
            parsed[key] = parse_plugin_field_value(item)
        return parsed
    raise ValueError("plugin field values must be JSON values")


def serialize_plugin_field_value(value: PluginFieldValue) -> object:
    """投影到 JSON 兼容的数据；保留页面引用和普通文本的区别。"""
    if isinstance(value, PluginPageReference):
        return {PLUGIN_PAGE_KEY: value.path.as_posix()}
    if isinstance(value, tuple):
        return [serialize_plugin_field_value(item) for item in value]
    if isinstance(value, dict):
        return {name: serialize_plugin_field_value(item) for name, item in value.items()}
    return value


def remap_plugin_field_value(
    value: PluginFieldValue, mapping: Mapping[PurePosixPath, PurePosixPath]
) -> PluginFieldValue:
    """按结构计划提供的路径映射改写引用；普通值不参与改写。"""
    if isinstance(value, PluginPageReference):
        destination = mapping.get(value.path)
        return PluginPageReference(destination) if destination is not None else value
    if isinstance(value, tuple):
        return tuple(remap_plugin_field_value(item, mapping) for item in value)
    if isinstance(value, dict):
        return {name: remap_plugin_field_value(item, mapping) for name, item in value.items()}
    return value
