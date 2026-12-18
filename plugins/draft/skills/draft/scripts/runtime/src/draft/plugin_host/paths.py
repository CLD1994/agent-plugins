"""插件路径只解释为当前 Wiki 内的规范相对路径。"""

import unicodedata
from pathlib import Path

from draft.errors import DraftError
from draft.operations import reject_symlink_components


def validate_relative(value: str) -> Path:
    parts = value.split("/")
    if (
        not value
        or any(part in ("", ".", "..") or part.startswith(".") for part in parts)
        or "\\" in value
        or any(unicodedata.category(char).startswith("C") for char in value)
    ):
        raise DraftError("plugin.path_invalid")
    return Path(*parts)


def checked_path(wiki: Path, value: str) -> Path:
    relative = validate_relative(value)
    reject_symlink_components(wiki, relative)
    return relative


def permits_read(scopes: tuple[str, ...], relative: Path) -> bool:
    return any(relative == Path(scope) or relative.is_relative_to(Path(scope)) for scope in scopes)


def intersect_read_scopes(left: tuple[str, ...], right: tuple[str, ...]) -> tuple[str, ...]:
    """求路径前缀集合的交集；较窄的授权不能扩张到同级页面。"""
    overlap: set[str] = set()
    for first in left:
        for second in right:
            if permits_read((first,), Path(second)):
                overlap.add(second)
            elif permits_read((second,), Path(first)):
                overlap.add(first)
    return tuple(
        scope
        for scope in sorted(overlap)
        if not any(other != scope and permits_read((other,), Path(scope)) for other in overlap)
    )
