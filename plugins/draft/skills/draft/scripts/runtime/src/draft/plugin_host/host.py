"""授权范围内的读集与发布；普通插件不能直接取得本机路径。"""

from __future__ import annotations

import json
import os
import sqlite3
import stat
import time
import uuid
from pathlib import Path

from draft.errors import DraftError
from draft.graph import WikiPageProtocol, read_marker_snapshot
from draft.models import FileMutation, MutationKind, OperationKind, OperationPhase, OperationPlan
from draft.observations import (
    EntryKind,
    FilesystemObservationProbe,
    Observation,
    ObservationManifest,
    file_observation,
    markdown_tree_observation,
    marker_observation,
    verify_observations,
)
from draft.operations import execute_plan, sha256_bytes
from draft.plugin_host import registry
from draft.plugin_host.contracts import (
    MAX_BYTES,
    MAX_PAGES,
    Capability,
    EffectOutcome,
    EffectStatus,
    InstalledPlugin,
    InvocationRequest,
    MetadataEffectOutcome,
)
from draft.plugin_host.metadata import (
    MetadataAuthority,
    MetadataRead,
    commit_metadata_batch,
    parse_metadata_edits,
    read_metadata_view,
)
from draft.plugin_host.ownership import publication_bytes, require_publication_page
from draft.plugin_host.paths import checked_path, permits_read
from draft.wiki_move_fs import open_wiki_directory


class HostSession:
    def __init__(
        self, wiki: Path, plugin: InstalledPlugin, request: InvocationRequest, deadline: float
    ):
        self.wiki = wiki.resolve()
        self.plugin = plugin
        self.request = request
        self.deadline = deadline
        self.observations: dict[Path, Observation] = {}
        self.queries: list[tuple[Path, ...]] = []
        self.effects: list[EffectOutcome | MetadataEffectOutcome] = []
        self.metadata_reads: dict[Path, MetadataRead] = {}
        self.metadata_marker = read_marker_snapshot(self.wiki)
        self.metadata_mode = self.metadata_marker.state.page_protocol is WikiPageProtocol.YAML
        self.query_items = 0
        self.settings_path: Path | None = None

    def check_budget(self) -> None:
        if time.monotonic() >= self.deadline:
            raise DraftError("plugin.timeout")

    def authorize(
        self, capability: Capability, *, db: sqlite3.Connection | None = None
    ) -> InstalledPlugin:
        self.check_budget()
        current = registry.select_plugin(self.wiki, self.plugin.plugin_id, db=db)
        registry.require_authorized(current)
        if current.digest != self.plugin.digest or capability not in current.runtime.capabilities:
            raise DraftError("plugin.permission_denied")
        return current

    def remember(self, entry: Observation) -> None:
        previous = self.observations.get(entry.path)
        if previous is not None and previous != entry:
            raise DraftError("plugin.sources_changed")
        if previous is None and len(self.observations) >= MAX_PAGES:
            raise DraftError("plugin.resource_limit")
        self.observations[entry.path] = entry

    def read_setting(self, name: str) -> bytes:
        from draft.plugin_host.settings import read_values

        current = self.authorize(Capability.SETTINGS)
        assert current.settings_file is not None
        relative = Path(current.settings_file)
        if self.settings_path is not None and self.settings_path != relative:
            raise DraftError("plugin.permission_denied")
        if name not in current.runtime.wiki_settings:
            raise DraftError("plugin.setting_unknown")
        values, observation = read_values(
            self.wiki, current.plugin_id, current.runtime.wiki_settings, current.settings_file
        )
        self.remember(observation)
        self.settings_path = relative
        return values[name].encode("utf-8")

    def query_pages(self, prefix: str, exclude: str) -> int:
        current = self.authorize(Capability.READ)
        relative = checked_path(self.wiki, prefix)
        if not permits_read(current.reads, relative):
            raise DraftError("plugin.permission_denied")
        excluded = checked_path(self.wiki, exclude)
        pages: list[Path] = []
        pending = [relative]
        while pending:
            self.check_budget()
            parent = pending.pop()
            kinds: list[tuple[str, str]] = []
            with (
                open_wiki_directory(self.wiki / parent) as descriptor,
                os.scandir(descriptor) as entries,
            ):
                for entry in entries:
                    self.query_items += 1
                    if self.query_items > MAX_PAGES:
                        raise DraftError("plugin.resource_limit")
                    child = parent / entry.name
                    if entry.is_symlink():
                        raise DraftError("plugin.path_invalid")
                    if entry.is_dir(follow_symlinks=False):
                        kinds.append((entry.name, "directory"))
                        pending.append(child)
                    elif entry.is_file(follow_symlinks=False):
                        kinds.append((entry.name, "file"))
                        if child.suffix == ".md" and child != excluded:
                            pages.append(child)
                    else:
                        raise DraftError("plugin.query_invalid")
            self.remember(markdown_tree_observation(parent, tuple(kinds)))
        self.queries.append(tuple(sorted(pages)))
        if len(self.queries) > MAX_PAGES:
            raise DraftError("plugin.resource_limit")
        return len(self.queries) - 1

    def query(self, handle: int) -> tuple[Path, ...]:
        current = self.authorize(Capability.READ)
        if handle < 0 or handle >= len(self.queries):
            raise DraftError("plugin.handle_invalid")
        if any(not permits_read(current.reads, path) for path in self.queries[handle]):
            raise DraftError("plugin.permission_denied")
        return self.queries[handle]

    def read_page(self, handle: int, index: int) -> bytes:
        entries = self.query(handle)
        if index < 0 or index >= len(entries):
            raise DraftError("plugin.handle_invalid")
        relative = checked_path(self.wiki, entries[index].as_posix())
        current = self.authorize(Capability.READ)
        if not permits_read(current.reads, relative):
            raise DraftError("plugin.permission_denied")
        with open_wiki_directory((self.wiki / relative).parent) as directory:
            descriptor = os.open(
                relative.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory
            )
            with os.fdopen(descriptor, "rb") as stream:
                if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                    raise DraftError("plugin.path_invalid")
                body = stream.read(MAX_BYTES + 1)
        if len(body) > MAX_BYTES:
            raise DraftError("plugin.resource_limit")
        try:
            body.decode("utf-8")
        except UnicodeDecodeError as error:
            raise DraftError("plugin.page_invalid_utf8") from error
        self.remember(file_observation(relative, body))
        return body

    def metadata_authority(self, capability: Capability) -> MetadataAuthority:
        """Validate a metadata request against the invocation's original grants."""
        self.check_budget()
        if capability not in self.plugin.runtime.capabilities:
            raise DraftError("plugin.permission_denied")
        return MetadataAuthority(
            self.plugin.plugin_id, self.plugin.reads, self.plugin.metadata_writes
        )

    def read_metadata(self, target: str, *, whole_page: bool) -> bytes:
        if not self.metadata_mode:
            raise DraftError("plugin.page_protocol_unsupported")
        authority = self.metadata_authority(Capability.READ)
        path = checked_path(self.wiki, target)
        if path not in self.metadata_reads and len(self.metadata_reads) >= MAX_PAGES:
            raise DraftError("plugin.resource_limit")
        previous = self.metadata_reads.get(path)
        witness, body = read_metadata_view(
            self.wiki,
            path,
            authority,
            whole_page=whole_page,
        )
        if previous is not None:
            from dataclasses import replace

            if replace(previous, whole_digest=None) != replace(witness, whole_digest=None):
                raise DraftError("plugin.sources_changed", path)
            if previous.whole_digest is not None:
                # 只读页头不能把之前读过整页的依赖缩窄。
                if (
                    witness.whole_digest is not None
                    and witness.whole_digest != previous.whole_digest
                ):
                    raise DraftError("plugin.sources_changed", path)
                witness = previous
        self.metadata_reads[path] = witness
        return body

    def update_metadata(self, body: bytes) -> int:
        if not self.metadata_mode:
            raise DraftError("plugin.page_protocol_unsupported")
        authority = self.metadata_authority(Capability.WRITE_METADATA)
        # 一次调用只送一笔批量写入，避免后写依赖于自己的旧读集。
        if self.effects:
            raise DraftError("plugin.metadata_batch_already_requested")
        edits = parse_metadata_edits(body)
        targets = tuple(edit.page.as_posix() for edit in edits)
        identity = registry.wiki_identity(self.wiki)
        operation_id = uuid.uuid4().hex
        key = (identity, self.request.invocation_id, 0)
        with registry.database(write=True) as db:
            assert db is not None
            db.execute(
                "INSERT INTO metadata_effects VALUES (?,?,?,?,?,?,NULL)",
                (*key, json.dumps(targets), operation_id, EffectStatus.UNCONFIRMED),
            )
        outcome = MetadataEffectOutcome(targets, operation_id, EffectStatus.UNCONFIRMED)
        self.effects.append(outcome)
        try:

            def verify_wiki() -> MetadataAuthority:
                self.check_budget()
                if read_marker_snapshot(self.wiki) != self.metadata_marker:
                    raise DraftError("plugin.sources_changed", self.wiki)
                return authority

            result = commit_metadata_batch(
                self.wiki,
                dict(self.metadata_reads),
                edits,
                verify_wiki,
                operation_id=operation_id,
                invocation_id=self.request.invocation_id,
            )
            if result.phase is not OperationPhase.COMPLETED:
                raise DraftError("plugin.metadata_unconfirmed")
            status = EffectStatus.UPDATED if result.changed_paths else EffectStatus.UNCHANGED
            with registry.database(write=True) as db:
                assert db is not None
                db.execute(
                    "UPDATE metadata_effects SET status=? "
                    "WHERE wiki=? AND invocation=? AND position=?",
                    (status, *key),
                )
            outcome = MetadataEffectOutcome(targets, operation_id, status)
        except DraftError as error:
            from draft.operations import operation_journal_path, read_settled_journal

            operation_directory = operation_journal_path(self.wiki, operation_id).parent
            rejected = not operation_directory.exists()
            if not rejected:
                try:
                    journal = read_settled_journal(self.wiki, operation_id)
                except (DraftError, OSError):
                    journal = None
                rejected = journal is not None and journal.phase is OperationPhase.ROLLED_BACK
            if rejected:
                outcome = MetadataEffectOutcome(
                    targets, operation_id, EffectStatus.REJECTED, error.code
                )
                with registry.database(write=True) as db:
                    assert db is not None
                    db.execute(
                        "UPDATE metadata_effects SET status=?, error=? "
                        "WHERE wiki=? AND invocation=? AND position=?",
                        (outcome.status, outcome.error, *key),
                    )
            raise
        finally:
            self.effects[0] = outcome
        return 0

    def reuse_publication(
        self,
        db: sqlite3.Connection,
        path: Path,
        operation_id: str,
        observations: ObservationManifest,
        content_hash: str,
    ) -> EffectOutcome | None:
        """只读核对既有完成记录和现状；不把相同字节当成新写入的确认。"""
        from draft.operations import (
            operation_journal_path,
            read_journal,
            require_settled_operation_state,
        )

        require_settled_operation_state(self.wiki)
        confirmed = db.execute(
            "SELECT 1 FROM effects WHERE wiki=? AND operation=? AND target=? AND status=?",
            (
                registry.wiki_identity(self.wiki),
                operation_id,
                path.as_posix(),
                EffectStatus.PUBLISHED,
            ),
        ).fetchone()
        journal = read_journal(operation_journal_path(self.wiki, operation_id))
        if (
            confirmed is None
            or journal.kind is not OperationKind.PLUGIN_PUBLISH
            or journal.phase is not OperationPhase.COMPLETED
            or journal.metadata.get("plugin_id") != self.plugin.plugin_id
        ):
            raise DraftError("plugin.publish_unconfirmed")
        if not any(m.path == path and m.after_sha256 == content_hash for m in journal.mutations):
            # 直接编辑可能碰巧写出本次候选；仍需走新发布的完整确认。
            return None
        changed = verify_observations(FilesystemObservationProbe(self.wiki), observations)
        if changed:
            raise DraftError("operation.external_change", self.wiki / changed[0])
        require_settled_operation_state(self.wiki)
        self.check_budget()
        return EffectOutcome(path.as_posix(), operation_id, EffectStatus.UNCHANGED)

    def publish(self, target: str, content: bytes) -> int:
        self.authorize(Capability.PUBLISH)
        if len(self.effects) >= 16:
            raise DraftError("plugin.resource_limit")
        path = checked_path(self.wiki, target)
        if path.suffix != ".md" or len(content) > MAX_BYTES:
            raise DraftError("plugin.path_invalid")
        identity = registry.wiki_identity(self.wiki)
        operation_id = uuid.uuid4().hex
        position = len(self.effects)
        # The committed intent identifies this single effect even if its final reply is lost.
        with registry.database(write=True) as db:
            assert db is not None
            db.execute(
                "INSERT INTO effects VALUES (?,?,?,?,?,?,NULL)",
                (
                    identity,
                    self.request.invocation_id,
                    position,
                    target,
                    operation_id,
                    EffectStatus.UNCONFIRMED,
                ),
            )
        outcome = EffectOutcome(target, operation_id, EffectStatus.UNCONFIRMED)
        self.effects.append(outcome)
        try:
            # Authorization changes serialize with the final permission check and write.
            with registry.database(write=True) as db:
                assert db is not None
                current = registry.select_plugin(self.wiki, self.plugin.plugin_id, db=db)
                registry.require_authorized(current)
                if current.digest != self.plugin.digest or target not in current.publishes:
                    raise DraftError("plugin.permission_denied")
                if self.settings_path is not None and (
                    current.settings_file is None
                    or self.settings_path != Path(current.settings_file)
                ):
                    raise DraftError("plugin.permission_denied")
                if any(
                    entry.path != self.settings_path and not permits_read(current.reads, entry.path)
                    for entry in self.observations.values()
                ):
                    raise DraftError("plugin.permission_denied")
                self.check_budget()
                owner = db.execute(
                    "SELECT plugin, operation FROM ownership WHERE wiki=? AND target=?",
                    (identity, target),
                ).fetchone()
                probe = FilesystemObservationProbe(self.wiki)
                before = probe.observe(path)
                if before.kind not in (EntryKind.MISSING, EntryKind.FILE):
                    raise DraftError("plugin.target_unowned")
                previous_id: str | None = None
                if before.kind is EntryKind.FILE:
                    if owner is None or owner["plugin"] != self.plugin.plugin_id:
                        raise DraftError("plugin.target_unowned")
                    previous_id = str(owner["operation"])
                    assert before.sha256 is not None
                    require_publication_page(self.wiki, path, before.sha256, previous_id)
                elif owner is not None:
                    # A previously registered path is not a claim on a replacement page.
                    raise DraftError("plugin.target_unowned")
                marker = read_marker_snapshot(self.wiki)
                observations = dict(self.observations)
                if path in observations:
                    raise DraftError("plugin.target_is_source")
                observations[path] = before
                observations[marker_observation(marker).path] = marker_observation(marker)
                if previous_id is not None and before.sha256 == sha256_bytes(
                    publication_bytes(content, previous_id)
                ):
                    assert before.sha256 is not None
                    previous = self.reuse_publication(
                        db,
                        path,
                        previous_id,
                        ObservationManifest(tuple(observations.values())),
                        before.sha256,
                    )
                    if previous is not None:
                        outcome = previous
                        db.execute(
                            "UPDATE effects SET operation=?, status=? "
                            "WHERE wiki=? AND invocation=? AND position=?",
                            (
                                outcome.operation_id,
                                outcome.status,
                                identity,
                                self.request.invocation_id,
                                position,
                            ),
                        )
                        return position
                content = publication_bytes(content, operation_id)
                mutations = (
                    FileMutation(
                        path, MutationKind.WRITE, before.sha256, sha256_bytes(content), content
                    ),
                )
                if before.kind is EntryKind.MISSING:
                    from draft.markdown import parse_page
                    from draft.models import StatusCode
                    from draft.observations import merge_observations
                    from draft.operation_facts import load_operation_facts
                    from draft.page_create import plan_create_page, resolve_new_leaf_operand

                    resolve_new_leaf_operand(self.wiki, target)
                    document = parse_page(path, content.decode("utf-8"))
                    facts = load_operation_facts(self.wiki)
                    creation = plan_create_page(
                        facts.graph,
                        path,
                        title=document.title or path.stem,
                        status=StatusCode.PENDING,
                        root_state=marker.state.root_state,
                        observations=facts.observations,
                    )
                    mutations = tuple(m for m in creation.mutations if m.path != path) + mutations
                    combined = merge_observations(
                        creation.observations, ObservationManifest(tuple(observations.values()))
                    )
                else:
                    combined = ObservationManifest(tuple(observations.values()))
                result = execute_plan(
                    OperationPlan(
                        kind=OperationKind.PLUGIN_PUBLISH,
                        root=self.wiki,
                        root_state=marker.state.root_state,
                        mutations=mutations,
                        observations=combined,
                        metadata={
                            "operation_id": operation_id,
                            "plugin_id": self.plugin.plugin_id,
                            "invocation_id": self.request.invocation_id,
                            **(
                                {"previous_publication": previous_id}
                                if previous_id is not None
                                else {}
                            ),
                        },
                    )
                )
                if result.phase is not OperationPhase.COMPLETED:
                    raise DraftError("plugin.publish_unconfirmed")
                db.execute(
                    "INSERT INTO ownership VALUES (?,?,?,?) ON CONFLICT(wiki,target) "
                    "DO UPDATE SET operation=excluded.operation",
                    (identity, target, self.plugin.plugin_id, operation_id),
                )
                db.execute(
                    "UPDATE effects SET status=? WHERE wiki=? AND invocation=? AND position=?",
                    (EffectStatus.PUBLISHED, identity, self.request.invocation_id, position),
                )
                outcome = EffectOutcome(target, operation_id, EffectStatus.PUBLISHED)
        except DraftError as error:
            # A durable operation journal, not the presence of target bytes, classifies failure.
            from draft.operations import operation_journal_path, read_journal

            journal_path = operation_journal_path(self.wiki, operation_id)
            rejected = not journal_path.exists()
            if not rejected:
                rejected = read_journal(journal_path).phase is OperationPhase.ROLLED_BACK
            status = EffectStatus.REJECTED if rejected else EffectStatus.UNCONFIRMED
            outcome = EffectOutcome(target, operation_id, status, error.code)
            with registry.database(write=True) as db:
                assert db is not None
                db.execute(
                    "UPDATE effects SET status=?, error=? "
                    "WHERE wiki=? AND invocation=? AND position=?",
                    (status, error.code, identity, self.request.invocation_id, position),
                )
            raise
        finally:
            self.effects[position] = outcome
        return position
