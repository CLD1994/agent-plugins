from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from draft.diagnostic_codes import OPERATION_PLAN_INVALID
from draft.errors import DraftError
from draft.graph import MARKER_PATH, MarkerSnapshot, MarkerState
from draft.models import RootState
from draft.observations import (
    EMPTY_OBSERVATIONS,
    EntryKind,
    Observation,
    ObservationManifest,
    directory_observation,
    file_observation,
    markdown_tree_observation,
    marker_observation,
    merge_observations,
    missing_observation,
    observation_shape_error,
    verify_observations,
)
from draft.operations import sha256_bytes
from draft.vocabulary import ConclusionsState

PAGES = Path("pages")


class FakeProbe:
    """受真实签名约束的观察探针：当前事实由测试显式提供。"""

    def __init__(self, states: dict[Path, Observation]) -> None:
        self.states = states
        self.read_paths: list[Path] = []

    def observe(self, path: Path) -> Observation:
        self.read_paths.append(path)
        return self.states[path]


def _file(path: str, data: str) -> Observation:
    return file_observation(Path(path), data.encode("utf-8"))


def test_verify_accepts_unchanged_observations() -> None:
    manifest = ObservationManifest(
        entries=(_file("pages/a.md", "甲"), directory_observation(PAGES, ("a.md",)))
    )
    probe = FakeProbe(
        {
            Path("pages/a.md"): _file("pages/a.md", "甲"),
            PAGES: directory_observation(PAGES, ("a.md",)),
        }
    )
    assert verify_observations(probe, manifest) == ()


def test_verify_rejects_digest_change() -> None:
    manifest = ObservationManifest(entries=(_file("pages/a.md", "甲"),))
    probe = FakeProbe({Path("pages/a.md"): _file("pages/a.md", "乙")})
    assert verify_observations(probe, manifest) == (Path("pages/a.md"),)


def test_verify_rejects_type_change() -> None:
    manifest = ObservationManifest(entries=(_file("pages/a.md", "甲"),))
    probe = FakeProbe({Path("pages/a.md"): missing_observation(Path("pages/a.md"))})
    assert verify_observations(probe, manifest) == (Path("pages/a.md"),)


def test_verify_rejects_new_member_in_globally_observed_pages_tree() -> None:
    manifest = ObservationManifest(entries=(directory_observation(Path("pages"), ("a.md",)),))
    probe = FakeProbe({Path("pages"): directory_observation(Path("pages"), ("a.md", "hidden.md"))})
    assert verify_observations(probe, manifest) == (Path("pages"),)


def test_markdown_search_and_full_directory_have_distinct_observations() -> None:
    old = (("a.md", "file"), ("folder", "directory"))
    new = (*old, ("diagram.svg", "file"))
    full = directory_observation(PAGES, tuple(name for name, _ in old), old)
    current = directory_observation(PAGES, tuple(name for name, _ in new), new)
    search = markdown_tree_observation(PAGES, old)
    probe = FakeProbe({PAGES: current})

    assert verify_observations(probe, ObservationManifest((search,))) == ()
    assert verify_observations(probe, ObservationManifest((full,))) == (PAGES,)
    assert merge_observations(ObservationManifest((search,)), ObservationManifest((current,))) == (
        ObservationManifest((current,))
    )


def test_verify_ignores_unobserved_file_change() -> None:
    manifest = ObservationManifest(entries=(_file("pages/a.md", "甲"),))
    probe = FakeProbe(
        {
            Path("pages/a.md"): _file("pages/a.md", "甲"),
            Path("pages/unobserved.md"): _file("pages/unobserved.md", "变了"),
        }
    )
    assert verify_observations(probe, manifest) == ()
    assert probe.read_paths == [Path("pages/a.md")]


def test_verify_excludes_explained_mutation_paths() -> None:
    manifest = ObservationManifest(entries=(_file("pages/a.md", "甲"),))
    probe = FakeProbe({Path("pages/a.md"): _file("pages/a.md", "乙")})
    from draft.models import FileMutation, MutationKind

    mutation = FileMutation(
        Path("pages/a.md"),
        MutationKind.WRITE,
        sha256_bytes("甲".encode()),
        sha256_bytes("乙".encode()),
        "乙".encode(),
    )
    assert verify_observations(probe, manifest, explained_mutations=(mutation,)) == ()
    assert probe.read_paths == []


def test_verify_returns_sorted_changed_paths() -> None:
    manifest = ObservationManifest(entries=(_file("pages/z.md", "1"), _file("pages/a.md", "1")))
    probe = FakeProbe(
        {Path("pages/z.md"): _file("pages/z.md", "2"), Path("pages/a.md"): _file("pages/a.md", "2")}
    )
    assert verify_observations(probe, manifest) == (Path("pages/a.md"), Path("pages/z.md"))


def test_file_observation_computes_digest_from_provided_bytes() -> None:
    data = "正文".encode()
    observation = file_observation(Path("pages/a.md"), data)
    assert observation == Observation(
        path=Path("pages/a.md"), kind=EntryKind.FILE, sha256=hashlib.sha256(data).hexdigest()
    )


def test_manifest_for_path_returns_matching_entry() -> None:
    manifest = ObservationManifest(
        entries=(_file("pages/a.md", "甲"), directory_observation(PAGES, ("a.md",)))
    )
    assert manifest.for_path(Path("pages/a.md")) == _file("pages/a.md", "甲")
    assert manifest.for_path(Path("pages/missing.md")) is None


def test_marker_observation_uses_snapshot() -> None:
    """marker 观察摘要直接来自 snapshot 的 raw_bytes（round-15 H1），不访问文件系统。"""
    raw = b'{"format_version":1,"root_state":"candidate","conclusions_state":"not_generated"}'
    snapshot = MarkerSnapshot(
        state=MarkerState(
            version=1,
            root_state=RootState.CANDIDATE,
            conclusions_state=ConclusionsState.NOT_GENERATED,
        ),
        raw_bytes=raw,
    )

    observation = marker_observation(snapshot)

    assert observation.path == MARKER_PATH
    assert observation.kind is EntryKind.FILE
    assert observation.sha256 == hashlib.sha256(raw).hexdigest()


def test_verify_empty_manifest_does_not_probe() -> None:
    probe = FakeProbe({})

    assert verify_observations(probe, EMPTY_OBSERVATIONS) == ()
    assert probe.read_paths == []


@pytest.mark.parametrize("track_types", [False, True], ids=["legacy-members", "typed-members"])
def test_verify_directory_member_type_change_depends_on_recorded_facts(track_types: bool) -> None:
    before = directory_observation(
        PAGES, ("a.md",), (("a.md", EntryKind.FILE.value),) if track_types else ()
    )
    after = directory_observation(PAGES, ("a.md",), (("a.md", EntryKind.DIRECTORY.value),))
    probe = FakeProbe({PAGES: after})

    expected = (PAGES,) if track_types else ()
    assert verify_observations(probe, ObservationManifest(entries=(before,))) == expected
    assert probe.read_paths == [PAGES]


@pytest.mark.parametrize("typed_first", [False, True], ids=["typed-second", "typed-first"])
def test_merge_observations_keeps_typed_directory_fact(typed_first: bool) -> None:
    legacy = directory_observation(PAGES, ("a.md",))
    typed = directory_observation(PAGES, ("a.md",), (("a.md", EntryKind.FILE.value),))
    page = _file("pages/a.md", "正文")
    observations = (
        ObservationManifest(entries=(page, legacy)),
        ObservationManifest(entries=(typed,)),
    )
    if typed_first:
        observations = observations[::-1]

    assert merge_observations(*observations).entries == (typed, page)


def test_merge_observations_rejects_two_different_facts_for_same_file() -> None:
    first = ObservationManifest(entries=(_file("pages/a.md", "原稿"),))
    second = ObservationManifest(entries=(_file("pages/a.md", "另一稿"),))

    with pytest.raises(DraftError) as caught:
        merge_observations(first, second)

    assert caught.value.code == OPERATION_PLAN_INVALID
    assert caught.value.paths == (Path("pages/a.md"),)


def test_observation_shape_error_accepts_canonical_shapes() -> None:
    """合法组合：FILE 带摘要无成员；DIRECTORY 无摘要（成员可为空）；其余无摘要无成员。"""
    assert observation_shape_error(_file("pages/a.md", "甲")) is None
    assert observation_shape_error(directory_observation(PAGES, ())) is None
    assert observation_shape_error(directory_observation(PAGES, ("a.md",))) is None
    assert observation_shape_error(missing_observation(Path("pages/a.md"))) is None


def test_observation_shape_error_rejects_illegal_combinations() -> None:
    """非法组合：FILE 缺摘要/带成员、DIRECTORY 带摘要、MISSING/SYMLINK 带摘要或成员。"""
    path = Path("pages/a.md")
    assert observation_shape_error(Observation(path, EntryKind.FILE, sha256=None)) is not None
    assert (
        observation_shape_error(Observation(path, EntryKind.FILE, sha256="x", members=("a.md",)))
        is not None
    )
    assert observation_shape_error(Observation(path, EntryKind.DIRECTORY, sha256="x")) is not None
    assert observation_shape_error(Observation(path, EntryKind.MISSING, sha256="x")) is not None
    assert (
        observation_shape_error(Observation(path, EntryKind.SYMLINK, members=("a.md",))) is not None
    )
