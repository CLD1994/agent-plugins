"""维护单个 Wiki 的字段批量页数上限，不改变插件权限。"""

from __future__ import annotations

from pathlib import Path

from draft.errors import DraftError
from draft.plugin_host.call_record_files import read_record, record_path, replace_record

DEFAULT_PAGES = 16
MAX_CONFIGURED_PAGES = 128


def _path(directory: Path, identity: str) -> Path:
    return record_path(directory, identity, "metadata-config", "0" * 32)


def read_limit(directory: Path, identity: str) -> int:
    value = read_record(_path(directory, identity), max_bytes=4096)
    if value is None:
        return DEFAULT_PAGES
    pages = value.get("pages")
    if (
        set(value) != {"version", "wiki", "pages"}
        or type(value["version"]) is not int
        or value["version"] != 1
        or value["wiki"] != identity
        or type(pages) is not int
        or not 1 <= pages <= MAX_CONFIGURED_PAGES
    ):
        raise DraftError("plugin.state_invalid")
    return pages


def save_limit(directory: Path, identity: str, pages: int) -> None:
    if not 1 <= pages <= MAX_CONFIGURED_PAGES:
        raise DraftError("plugin.metadata_limit_invalid", details=("minimum=1", "maximum=128"))
    replace_record(
        directory, _path(directory, identity), {"version": 1, "wiki": identity, "pages": pages}
    )
