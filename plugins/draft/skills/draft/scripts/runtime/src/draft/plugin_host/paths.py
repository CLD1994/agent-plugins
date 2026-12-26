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
