from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest
from pytest_mock import MockerFixture

import draft.link_index_maintenance as _maintenance
from draft.diagnostic_codes import (
    LINK_INDEX_REBUILD_FLAG_UPDATE_FAILED,
    LINK_INDEX_REBUILD_REQUIRED,
    OPERATION_EXTERNAL_CHANGE,
    OPERATION_INDEX_UPDATE_FAILED,
    CheckCode,
)
from draft.errors import DraftError
from draft.link_index import (
    IndexedFile,
    LinkIndex,
    LinkIndexContent,
    LinkIndexScan,
    LinkIndexScanStats,
)
from draft.link_index_maintenance import (
    INDEX_RELATIVE_PATH,
    LinkIndexAuthority,
    LinkIndexBaseline,
    LinkIndexMaintenanceResult,
    PreparedLinkIndexUpdate,
    commit_link_index_update,
    maintain_link_index,
    next_link_index_revision,
    prepare_link_index_update,
    select_link_index_authority,
)
from draft.models import (
    LinkIndexResult,
    OperationKind,
    OperationPhase,
    ResultWarning,
    RootState,
)
from draft.observations import EMPTY_OBSERVATIONS, ObservationManifest
from draft.operations import Journal, sha256_bytes


def _journal(
    *,
    revision: str | None,
    result: LinkIndexResult | None,
    sha256: str | None,
    phase: OperationPhase,
) -> Journal:
    return Journal(
        operation_id="a" * 32,
        kind=OperationKind.CREATE,
        phase=phase,
        root_state=RootState.REGISTERED,
        observations=EMPTY_OBSERVATIONS,
        mutations=(),
        remove_empty_directories=(),
        metadata={},
        directory=Path("/draft/.draft/operations/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"),
        link_index_revision=revision,
        link_index_result=result,
        link_index_sha256=sha256,
    )


def _published(revision: str) -> Journal:
    return _journal(
        revision=revision,
        result=LinkIndexResult.PUBLISHED,
        sha256="a" * 64,
        phase=OperationPhase.LINK_INDEX_PUBLISHED,
    )


def _rebuild(revision: str) -> Journal:
    return _journal(
        revision=revision,
        result=LinkIndexResult.REBUILD_REQUIRED,
        sha256=None,
        phase=OperationPhase.LINK_INDEX_REBUILD_REQUIRED,
    )


# ---------------------------------------------------------------------------
# select_link_index_authority：数值最大 revision 胜出（spec §3）
# ---------------------------------------------------------------------------


def test_selects_numeric_maximum_revision() -> None:
    authority = select_link_index_authority((_published("9"), _rebuild("10")))
    assert authority.revision == "10"
    assert authority.result is LinkIndexResult.REBUILD_REQUIRED
    assert authority.sha256 is None


def test_absent_when_no_link_index_results() -> None:
    authority = select_link_index_authority(
        (
            _journal(
                revision=None,
                result=None,
                sha256=None,
                phase=OperationPhase.COMPLETED,
            ),
            _journal(
                revision=None,
                result=None,
                sha256=None,
                phase=OperationPhase.PREPARED,
            ),
        )
    )
    assert authority == LinkIndexAuthority(None, None, None)


def test_compares_huge_revision_numerically_not_lexicographically() -> None:
    big = "1" + "0" * 99
    authority = select_link_index_authority((_published("99"), _published(big)))
    assert authority.revision == big


def test_duplicate_revision_identical_result_accepted() -> None:
    authority = select_link_index_authority(
        (
            _published("3"),
            _journal(
                revision="3",
                result=LinkIndexResult.PUBLISHED,
                sha256="a" * 64,
                phase=OperationPhase.COMPLETED,
            ),
        )
    )
    assert authority.revision == "3"
    assert authority.result is LinkIndexResult.PUBLISHED


def test_conflicting_result_same_revision_is_inconsistent_state() -> None:
    with pytest.raises(DraftError) as caught:
        select_link_index_authority((_published("3"), _rebuild("3")))
    assert caught.value.code == CheckCode.OPERATION_INCONSISTENT_STATE.value


def test_conflicting_sha256_same_revision_is_inconsistent_state() -> None:
    with pytest.raises(DraftError) as caught:
        select_link_index_authority(
            (
                _published("3"),
                _journal(
                    revision="3",
                    result=LinkIndexResult.PUBLISHED,
                    sha256="b" * 64,
                    phase=OperationPhase.LINK_INDEX_PUBLISHED,
                ),
            )
        )
    assert caught.value.code == CheckCode.OPERATION_INCONSISTENT_STATE.value


def test_non_result_terminal_journal_ignored() -> None:
    authority = select_link_index_authority(
        (
            _journal(
                revision=None,
                result=None,
                sha256=None,
                phase=OperationPhase.COMPLETED,
            ),
            _published("5"),
        )
    )
    assert authority.revision == "5"
    assert authority.result is LinkIndexResult.PUBLISHED


def test_illegal_revision_format_in_non_terminal_rejected() -> None:
    with pytest.raises(DraftError) as caught:
        select_link_index_authority(
            (
                _journal(
                    revision="01",
                    result=None,
                    sha256=None,
                    phase=OperationPhase.LINK_INDEX_UPDATING,
                ),
            )
        )
    assert caught.value.code == CheckCode.OPERATION_JOURNAL_CORRUPT.value


def test_rebuild_required_and_published_mixed_numeric_max_wins() -> None:
    authority = select_link_index_authority((_published("7"), _rebuild("8")))
    assert authority.revision == "8"
    assert authority.result is LinkIndexResult.REBUILD_REQUIRED


# ---------------------------------------------------------------------------
# next_link_index_revision：absent 返回 "1"，否则数值 +1（spec §3）
# ---------------------------------------------------------------------------


def test_next_revision_absent_returns_one() -> None:
    assert next_link_index_revision(LinkIndexAuthority(None, None, None)) == "1"


def test_next_revision_increments_numerically() -> None:
    assert next_link_index_revision(LinkIndexAuthority("9", None, None)) == "10"


def test_next_revision_increments_huge_decimal() -> None:
    assert next_link_index_revision(LinkIndexAuthority("9" * 100, None, None)) == ("1" + "0" * 100)


def _scan(changed: bool) -> LinkIndexScan:
    content = LinkIndexContent(files={}, backlinks={}, directories={})
    return LinkIndexScan(
        content=content,
        changed=changed,
        stats=LinkIndexScanStats(read_files=0, read_bytes=0, parsed_files=0),
    )


ROOT = Path("/draft")


@pytest.mark.parametrize(
    ("result", "changed"),
    [
        (None, True),
        (LinkIndexResult.PUBLISHED, False),
        (LinkIndexResult.PUBLISHED, True),
        (LinkIndexResult.REBUILD_REQUIRED, True),
    ],
    ids=["absent", "fresh", "stale", "rebuild"],
)
def test_prepare_uses_baseline_and_returns_only_changed_scan(
    mocker: MockerFixture, result: LinkIndexResult | None, changed: bool
) -> None:
    known = IndexedFile(Path("pages/a.md"), sha256_bytes(b"# A\n"), ())
    known_documents = (known,)
    index = (
        LinkIndex("5", {known.path: known}, {}, {}) if result is LinkIndexResult.PUBLISHED else None
    )
    revision = "5" if result is not None else None
    digest = sha256_bytes(index.to_json()) if index is not None else None
    authority = LinkIndexAuthority(revision, result, digest)
    baseline = LinkIndexBaseline(authority, index)
    expected_scan = LinkIndexScan(
        content=LinkIndexContent(files={known.path: known}, backlinks={}, directories={}),
        changed=changed,
        stats=LinkIndexScanStats(read_files=1, read_bytes=4, parsed_files=0),
    )
    read = mocker.patch.object(
        _maintenance, "read_link_index_authority", autospec=True, return_value=authority
    )
    load = mocker.patch.object(
        _maintenance, "load_link_index_baseline", autospec=True, return_value=baseline
    )
    scan = mocker.patch.object(
        _maintenance, "scan_link_index", autospec=True, return_value=expected_scan
    )

    prepared = prepare_link_index_update(ROOT, known_documents=known_documents)

    assert prepared == PreparedLinkIndexUpdate(revision, expected_scan if changed else None, False)
    read.assert_called_once_with(ROOT)
    load.assert_called_once_with(ROOT)
    scan.assert_called_once_with(ROOT, baseline, known_documents=known_documents, marker_state=None)


@pytest.mark.parametrize("code", [OPERATION_INDEX_UPDATE_FAILED, OPERATION_EXTERNAL_CHANGE])
def test_prepare_scan_failure_degrades_to_rebuild_required(
    mocker: MockerFixture, code: str
) -> None:
    index = LinkIndex("5", {}, {}, {})
    authority = LinkIndexAuthority("5", LinkIndexResult.PUBLISHED, sha256_bytes(index.to_json()))
    baseline = LinkIndexBaseline(authority, index)
    mocker.patch.object(
        _maintenance, "read_link_index_authority", autospec=True, return_value=authority
    )
    mocker.patch.object(
        _maintenance, "load_link_index_baseline", autospec=True, return_value=baseline
    )
    scan = mocker.patch.object(
        _maintenance, "scan_link_index", autospec=True, side_effect=DraftError(code, ROOT)
    )

    assert prepare_link_index_update(ROOT) == PreparedLinkIndexUpdate("5", None, True)
    scan.assert_called_once_with(ROOT, baseline, known_documents=(), marker_state=None)


def test_prepare_journal_artifact_contradiction_propagates(mocker: MockerFixture) -> None:
    path = ROOT / INDEX_RELATIVE_PATH
    error = DraftError(CheckCode.OPERATION_INCONSISTENT_STATE.value, path)
    authority = LinkIndexAuthority("5", LinkIndexResult.PUBLISHED, "a" * 64)
    read = mocker.patch.object(
        _maintenance, "read_link_index_authority", autospec=True, return_value=authority
    )
    load = mocker.patch.object(
        _maintenance, "load_link_index_baseline", autospec=True, side_effect=error
    )
    scan = mocker.patch.object(_maintenance, "scan_link_index", autospec=True)

    with pytest.raises(DraftError) as caught:
        prepare_link_index_update(ROOT)

    assert caught.value.code == CheckCode.OPERATION_INCONSISTENT_STATE.value
    assert caught.value.paths == (path,)
    read.assert_called_once_with(ROOT)
    load.assert_called_once_with(ROOT)
    scan.assert_not_called()


# ---------------------------------------------------------------------------
# commit_link_index_update：并发令牌与发布/降级（spec §15/§10/§11）
# ---------------------------------------------------------------------------


def _allocating_journal() -> Journal:
    return Journal(
        operation_id="a" * 32,
        kind=OperationKind.LINK_INDEX_UPDATE,
        phase=OperationPhase.ALLOCATING,
        root_state=RootState.REGISTERED,
        observations=EMPTY_OBSERVATIONS,
        mutations=(),
        remove_empty_directories=(),
        metadata={},
        directory=Path("/draft/.draft/operations/" + "a" * 32),
        link_index_revision=None,
        link_index_result=None,
        link_index_sha256=None,
    )


def _commit_stubs(
    mocked: MockerFixture,
    *,
    authority: LinkIndexAuthority,
) -> Mock:
    trace = mocked.Mock()

    def allocate(
        root: Path,
        *,
        kind: OperationKind,
        operation_id: str,
        root_state: RootState,
        observations: ObservationManifest,
        metadata: dict[str, str],
    ) -> Journal:
        return replace(
            _allocating_journal(),
            operation_id=operation_id,
            kind=kind,
            root_state=root_state,
            observations=observations,
            metadata=metadata,
            directory=root / ".draft/operations" / operation_id,
        )

    def stage(journal: Journal, index: LinkIndex) -> str:
        return sha256_bytes(index.to_json())

    effects = {
        "preallocate_journal": allocate,
        "stage_link_index": stage,
    }
    returned = {
        "read_link_index_authority": authority,
        "remove_rebuild_flag": None,
        "ensure_rebuild_flag": None,
    }
    for name in (
        "acquire_lock",
        "release_lock",
        "read_link_index_authority",
        "preallocate_journal",
        "write_journal",
        "stage_link_index",
        "publish_staged_link_index",
        "remove_rebuild_flag",
        "ensure_rebuild_flag",
        "cleanup_link_index_staging",
    ):
        dependency = mocked.patch.object(
            _maintenance,
            name,
            autospec=True,
            side_effect=effects.get(name),
            return_value=returned.get(name),
        )
        trace.attach_mock(dependency, name)
    return trace


def test_commit_no_change_does_not_allocate_operation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    prepared = PreparedLinkIndexUpdate(observed_revision="5", scan=None, requires_rebuild=False)
    called: dict[str, bool] = {"acquire": False, "preallocate": False}

    def acquire(root: Path, operation_id: str) -> None:
        called["acquire"] = True

    def preallocate(root: Path, **kwargs: object) -> Journal:
        called["preallocate"] = True
        return _allocating_journal()

    monkeypatch.setattr(_maintenance, "acquire_lock", acquire)
    monkeypatch.setattr(_maintenance, "preallocate_journal", preallocate)

    result = commit_link_index_update(Path("/draft"), prepared)

    assert result == LinkIndexMaintenanceResult(index=None, warnings=(), published=False)
    assert not called["acquire"]
    assert not called["preallocate"]


@pytest.mark.parametrize(("previous", "next_revision"), [(None, "1"), ("5", "6")])
def test_commit_publishes_prepared_index_and_durably_advances(
    mocker: MockerFixture, previous: str | None, next_revision: str
) -> None:
    prepared = PreparedLinkIndexUpdate(previous, _scan(changed=True), False)
    authority = (
        LinkIndexAuthority(previous, LinkIndexResult.PUBLISHED, "a" * 64)
        if previous is not None
        else LinkIndexAuthority(None, None, None)
    )
    trace = _commit_stubs(mocker, authority=authority)

    result = commit_link_index_update(ROOT, prepared, root_state=RootState.CANDIDATE)

    assert result.published is True
    assert result.index is not None
    assert result.index.revision == next_revision
    assert result.warnings == ()
    assert [call[0] for call in trace.mock_calls] == [
        "acquire_lock",
        "read_link_index_authority",
        "preallocate_journal",
        "write_journal",
        "stage_link_index",
        "publish_staged_link_index",
        "write_journal",
        "remove_rebuild_flag",
        "write_journal",
        "release_lock",
    ]
    operation_id = trace.acquire_lock.call_args.args[1]
    trace.acquire_lock.assert_called_once_with(ROOT, operation_id)
    trace.release_lock.assert_called_once_with(ROOT, operation_id)
    trace.preallocate_journal.assert_called_once_with(
        ROOT,
        kind=OperationKind.LINK_INDEX_UPDATE,
        root_state=RootState.CANDIDATE,
        operation_id=operation_id,
        observations=EMPTY_OBSERVATIONS,
        metadata={},
    )
    updates = [call.args[0] for call in trace.write_journal.call_args_list]
    updating, published, completed = updates
    assert [journal.phase for journal in updates] == [
        OperationPhase.LINK_INDEX_UPDATING,
        OperationPhase.LINK_INDEX_PUBLISHED,
        OperationPhase.COMPLETED,
    ]
    assert all(journal.operation_id == operation_id for journal in updates)
    digest = sha256_bytes(result.index.to_json())
    trace.stage_link_index.assert_called_once_with(updating, result.index)
    trace.publish_staged_link_index.assert_called_once_with(ROOT, updating, digest)
    assert published.link_index_result is LinkIndexResult.PUBLISHED
    assert (completed.link_index_revision, completed.link_index_sha256) == (next_revision, digest)


def test_commit_revision_advanced_abandons_candidate(mocker: MockerFixture) -> None:
    prepared = PreparedLinkIndexUpdate("5", _scan(changed=True), False)
    trace = _commit_stubs(
        mocker, authority=LinkIndexAuthority("6", LinkIndexResult.PUBLISHED, "b" * 64)
    )

    result = commit_link_index_update(ROOT, prepared)

    assert result == LinkIndexMaintenanceResult(index=None, warnings=(), published=False)
    assert [call[0] for call in trace.mock_calls] == [
        "acquire_lock",
        "read_link_index_authority",
        "release_lock",
    ]
    trace.read_link_index_authority.assert_called_once_with(ROOT)
    trace.release_lock.assert_called_once_with(ROOT, trace.acquire_lock.call_args.args[1])


def test_commit_rebuild_required_records_degradation_warning(
    mocker: MockerFixture,
) -> None:
    prepared = PreparedLinkIndexUpdate(observed_revision="5", scan=None, requires_rebuild=True)
    trace = _commit_stubs(
        mocker, authority=LinkIndexAuthority("5", LinkIndexResult.PUBLISHED, "a" * 64)
    )

    result = commit_link_index_update(ROOT, prepared)

    assert result == LinkIndexMaintenanceResult(
        index=None, warnings=(ResultWarning(LINK_INDEX_REBUILD_REQUIRED),), published=False
    )
    trace.stage_link_index.assert_not_called()
    trace.publish_staged_link_index.assert_not_called()
    updates = [call.args[0] for call in trace.write_journal.call_args_list]
    assert [journal.phase for journal in updates] == [
        OperationPhase.LINK_INDEX_UPDATING,
        OperationPhase.LINK_INDEX_REBUILD_REQUIRED,
        OperationPhase.COMPLETED,
    ]
    assert updates[-1].link_index_result is LinkIndexResult.REBUILD_REQUIRED
    trace.ensure_rebuild_flag.assert_called_once_with(ROOT)
    trace.cleanup_link_index_staging.assert_called_once_with(updates[0])


def test_commit_rebuild_required_flag_failure_warning_order(
    mocker: MockerFixture,
) -> None:
    prepared = PreparedLinkIndexUpdate(observed_revision="5", scan=None, requires_rebuild=True)
    trace = _commit_stubs(
        mocker,
        authority=LinkIndexAuthority("5", LinkIndexResult.PUBLISHED, "a" * 64),
    )

    trace.ensure_rebuild_flag.return_value = ResultWarning(LINK_INDEX_REBUILD_FLAG_UPDATE_FAILED)

    result = commit_link_index_update(Path("/draft"), prepared)

    assert result.published is False
    assert result.warnings == (
        ResultWarning(LINK_INDEX_REBUILD_REQUIRED),
        ResultWarning(LINK_INDEX_REBUILD_FLAG_UPDATE_FAILED),
    )


def test_commit_lock_held_keeps_in_process_index(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    prepared = PreparedLinkIndexUpdate(
        observed_revision=None, scan=_scan(changed=True), requires_rebuild=False
    )

    def acquire_locked(root: Path, operation_id: str) -> None:
        raise DraftError(CheckCode.OPERATION_RECOVERY_REQUIRED.value, root)

    monkeypatch.setattr(_maintenance, "acquire_lock", acquire_locked)

    result = commit_link_index_update(Path("/draft"), prepared)

    assert result.published is False
    assert result.index is not None
    assert result.index.revision == "1"
    assert result.warnings == ()


# ---------------------------------------------------------------------------
# maintain_link_index：扫描前读锁（spec §13/§14）
# ---------------------------------------------------------------------------


def test_maintain_lock_held_returns_unpublished_without_scan(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def read_lock_held(root: Path) -> str | None:
        return "f" * 32

    monkeypatch.setattr(_maintenance, "read_lock", read_lock_held)
    scanned: dict[str, bool] = {"called": False}

    def scan_spy(
        root: Path,
        baseline: LinkIndexBaseline | None,
        known_documents: tuple[IndexedFile, ...] = (),
    ) -> LinkIndexScan:
        scanned["called"] = True
        return _scan(changed=True)

    monkeypatch.setattr(_maintenance, "scan_link_index", scan_spy)

    result = maintain_link_index(Path("/draft"))

    assert result == LinkIndexMaintenanceResult(index=None, warnings=(), published=False)
    assert not scanned["called"]
