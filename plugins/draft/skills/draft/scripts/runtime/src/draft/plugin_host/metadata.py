"""宿主观察页头，并在原有 Wiki 写锁内准备一次多页字段修改。"""

from __future__ import annotations

import json
import os
import stat
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from draft.errors import DraftError
from draft.frontmatter import parse_frontmatter, write_frontmatter_plugin_fields
from draft.graph import WikiPageProtocol, is_managed_markdown_path, read_marker_snapshot
from draft.models import FileMutation, MutationKind, OperationKind, OperationPlan, OperationResult
from draft.observations import (
    EMPTY_OBSERVATIONS,
    Observation,
    ObservationManifest,
    file_observation,
    marker_observation,
    merge_observations,
)
from draft.operations import execute_plan, operation_protocol_metadata, sha256_bytes
from draft.plan_effects import PlanAction, PlanEffect
from draft.plugin_field_values import PluginFieldValue, serialize_plugin_field_value
from draft.plugin_host.batch_config import DEFAULT_PAGES
from draft.plugin_host.contracts import MAX_BYTES
from draft.plugin_host.paths import checked_path, permits_read
from draft.wiki_move_fs import open_wiki_directory


@dataclass(frozen=True)
class MetadataAuthority:
    owner: str
    reads: tuple[str, ...]
    writes: tuple[str, ...]


@dataclass(frozen=True)
class MetadataRead:
    page: Path
    owner: str
    identity: tuple[int, int]
    header_digest: str
    whole_digest: str | None


@dataclass(frozen=True)
class MetadataEdit:
    page: Path
    updates: Mapping[str, object]


def _read_page(root: Path, page: Path) -> tuple[bytes, tuple[int, int]]:
    """通过固定的父目录描述符读取，不沿符号链接解析页。"""
    relative = checked_path(root, page.as_posix())
    try:
        with open_wiki_directory((root / relative).parent) as directory:
            fd = os.open(
                relative.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory
            )
            with os.fdopen(fd, "rb") as stream:
                before = os.fstat(stream.fileno())
                if not stat.S_ISREG(before.st_mode):
                    raise DraftError("plugin.path_invalid", relative)
                raw = stream.read(MAX_BYTES + 1)
                after = os.fstat(stream.fileno())
            current = os.stat(relative.name, dir_fd=directory, follow_symlinks=False)
    except OSError as error:
        raise DraftError("plugin.sources_changed", relative) from error
    if len(raw) > MAX_BYTES:
        raise DraftError("plugin.resource_limit", relative)
    if (
        not os.path.samestat(before, current)
        or (before.st_size, before.st_mtime_ns, before.st_ctime_ns)
        != (after.st_size, after.st_mtime_ns, after.st_ctime_ns)
        or (after.st_size, after.st_mtime_ns, after.st_ctime_ns)
        != (current.st_size, current.st_mtime_ns, current.st_ctime_ns)
    ):
        raise DraftError("plugin.sources_changed", relative)
    return raw, (before.st_dev, before.st_ino)


def _read_field_source(
    root: Path, page: Path, authority: MetadataAuthority, *, whole_page: bool = False
) -> tuple[bytes, MetadataRead, Mapping[str, PluginFieldValue]]:
    marker = read_marker_snapshot(root)
    if (
        marker.state.page_protocol is not WikiPageProtocol.YAML
        or not is_managed_markdown_path(page, marker.state.conclusions_state)
        or page == Path("conclusions.md")
    ):
        raise DraftError("plugin.page_protocol_unsupported", page)
    if not permits_read(authority.reads, page):
        raise DraftError("plugin.permission_denied", page)
    raw, identity = _read_page(root, page)
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as error:
        raise DraftError("plugin.page_invalid_utf8", page) from error
    parsed = parse_frontmatter(text, page)
    if parsed.metadata is None or parsed.body_start is None:
        raise DraftError("plugin.sources_changed", page)
    extension = parsed.metadata.plugin_fields
    empty: dict[str, PluginFieldValue] = {}
    fields = extension.owners.get(authority.owner, empty) if extension is not None else empty
    witness = MetadataRead(
        page,
        authority.owner,
        identity,
        sha256_bytes(text[: parsed.body_start].encode("utf-8")),
        sha256_bytes(raw) if whole_page else None,
    )
    return raw, witness, fields


def observe_owned_metadata(
    root: Path, page: Path, authority: MetadataAuthority, *, whole_page: bool = False
) -> tuple[MetadataRead, Mapping[str, PluginFieldValue]]:
    _, witness, fields = _read_field_source(root, page, authority, whole_page=whole_page)
    return witness, fields


def observe_query_dependency(
    root: Path, witness: MetadataRead, authority: MetadataAuthority
) -> Observation:
    raw, current, _ = _read_field_source(
        root, witness.page, authority, whole_page=witness.whole_digest is not None
    )
    if current != witness:
        raise DraftError("plugin.sources_changed", witness.page)
    return file_observation(witness.page, raw)


def read_metadata_view(
    root: Path, page: Path, authority: MetadataAuthority, *, whole_page: bool = False
) -> tuple[MetadataRead, bytes]:
    raw, witness, fields = _read_field_source(root, page, authority, whole_page=whole_page)
    if whole_page:
        return witness, raw
    return witness, json.dumps(
        {name: serialize_plugin_field_value(value) for name, value in fields.items()},
        ensure_ascii=True,
    ).encode()


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for name, value in pairs:
        if name in result:
            raise ValueError("duplicate member")
        result[name] = value
    return result


def parse_metadata_edits(body: bytes, page_limit: int = DEFAULT_PAGES) -> tuple[MetadataEdit, ...]:
    from draft.plugin_host.paths import validate_relative

    try:
        parsed = cast(object, json.loads(body.decode("utf-8"), object_pairs_hook=_unique_object))
        if not isinstance(parsed, list) or not parsed:
            raise ValueError("invalid edits")
        items = cast(list[object], parsed)
        if len(items) > page_limit:
            raise DraftError(
                "plugin.metadata_limit_exceeded",
                details=(f"requested_pages={len(items)}", f"effective_limit={page_limit}"),
            )
        edits: list[MetadataEdit] = []
        for item in items:
            if not isinstance(item, dict):
                raise ValueError("invalid edit")
            record = cast(dict[str, object], item)
            if set(record) != {"page", "fields"}:
                raise ValueError("unknown edit member")
            page, fields = record["page"], record["fields"]
            if not isinstance(page, str) or not isinstance(fields, dict) or not fields:
                raise ValueError("missing page or fields")
            edits.append(MetadataEdit(validate_relative(page), cast(dict[str, object], fields)))
        if len({edit.page for edit in edits}) != len(edits):
            raise ValueError("repeated page")
        return tuple(edits)
    except (ValueError, RecursionError) as error:
        raise DraftError("plugin.metadata_invalid") from error


def commit_metadata_batch(
    root: Path,
    reads: Mapping[Path, MetadataRead],
    edits: tuple[MetadataEdit, ...],
    authorize: Callable[[], MetadataAuthority],
    *,
    operation_id: str | None = None,
    invocation_id: str | None = None,
    before_write: Callable[[], None] | None = None,
    source_observations: Callable[[], tuple[Observation, ...]] | None = None,
) -> OperationResult:
    """在同一把 Wiki 写锁内重验授权和观察，再形成一笔可恢复操作。

    宿主负责按本次调用的授权验证输入；核心完成锁内复核后，通知宿主保存
    即将进入写入的记录。记录未能耐久保存时，不向核心交付写入计划。
    """
    if (invocation_id is None) != (before_write is None):
        raise DraftError("plugin.state_invalid")
    root = root.resolve()
    initial = authorize()
    marker = read_marker_snapshot(root)
    if marker.state.page_protocol is not WikiPageProtocol.YAML:
        raise DraftError("plugin.page_protocol_unsupported", root)
    if not edits or len({edit.page for edit in edits}) != len(edits):
        raise DraftError("plugin.metadata_targets_invalid", root)
    if any(edit.page not in reads for edit in edits):
        raise DraftError("plugin.sources_changed", root)
    metadata = {
        "operation_id": operation_id or uuid.uuid4().hex,
        "metadata_targets": json.dumps([edit.page.as_posix() for edit in edits]),
        "plugin_id": initial.owner,
        **operation_protocol_metadata(marker.state.page_protocol),
    }
    if invocation_id is not None:
        metadata["invocation_id"] = invocation_id
    admission = OperationPlan(
        kind=OperationKind.PLUGIN_METADATA,
        root=root,
        root_state=marker.state.root_state,
        mutations=(),
        observations=EMPTY_OBSERVATIONS,
        metadata=metadata,
    )

    def prepare_locked() -> OperationPlan:
        current = authorize()
        if current.owner != initial.owner or any(
            not permits_read(current.writes, edit.page) for edit in edits
        ):
            raise DraftError("plugin.permission_denied", root)
        if read_marker_snapshot(root) != marker:
            raise DraftError("plugin.sources_changed", root)
        recorded: dict[Path, bytes] = {}
        for page, observed in reads.items():
            raw, witness, _ = _read_field_source(
                root, page, current, whole_page=observed.whole_digest is not None
            )
            if observed != witness:
                raise DraftError("plugin.sources_changed", page)
            recorded[page] = raw

        mutations: list[FileMutation] = []
        effects: list[PlanEffect] = []
        for edit in edits:
            raw = recorded[edit.page]
            try:
                after = write_frontmatter_plugin_fields(
                    raw.decode("utf-8"), edit.page, current.owner, edit.updates
                ).encode("utf-8")
            except (ValueError, RecursionError) as error:
                raise DraftError("plugin.metadata_invalid", edit.page) from error
            if after == raw:
                continue
            mutations.append(
                FileMutation(
                    edit.page, MutationKind.WRITE, sha256_bytes(raw), sha256_bytes(after), after
                )
            )
            effects.append(PlanEffect(action=PlanAction.MODIFY, path=edit.page))
        observed_sources = ObservationManifest(
            (
                marker_observation(marker),
                *(file_observation(page, raw) for page, raw in recorded.items()),
            )
        )
        if source_observations is not None:
            observed_sources = merge_observations(
                observed_sources, ObservationManifest(source_observations())
            )
        if before_write is not None:
            before_write()
        return OperationPlan(
            kind=admission.kind,
            root=admission.root,
            root_state=admission.root_state,
            mutations=tuple(mutations),
            metadata=metadata,
            observations=observed_sources,
            effects=tuple(effects),
        )

    return execute_plan(admission, refresh_metadata=prepare_locked)
