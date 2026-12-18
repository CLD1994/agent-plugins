"""两页插件字段从核心提交边界写入；尚不依赖 Wasm 命令接线。"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from draft.cli import main
from draft.errors import DraftError
from draft.models import OperationPhase
from draft.operations import read_lock
from draft.plugin_host.metadata import (
    MetadataAuthority,
    MetadataEdit,
    MetadataRead,
    commit_metadata_batch,
    observe_owned_metadata,
)

_OWNER = "ed25519:" + "a" * 64 + "/relations"
_OTHER = "ed25519:" + "b" * 64 + "/notes"
_A = Path("pages/a.md")
_B = Path("pages/b.md")


@pytest.fixture
def wiki(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> Path:
    root = tmp_path / "wiki"
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    assert main(["init", str(root), "--experimental-yaml", "--json"]) == 0
    for page in (_A, _B):
        assert (
            main(
                [
                    "create",
                    page.as_posix(),
                    "--title",
                    page.stem,
                    "--status",
                    "proposed",
                    "--root",
                    str(root),
                    "--json",
                ]
            )
            == 0
        )
    capsys.readouterr()
    return root


def _scope(writes: tuple[str, ...] = ("pages",)) -> MetadataAuthority:
    return MetadataAuthority(_OWNER, ("pages",), writes)


def _reads(wiki: Path, *, whole_page: bool = False) -> dict[Path, MetadataRead]:
    return {
        page: observe_owned_metadata(wiki, page, _scope(), whole_page=whole_page)[0]
        for page in (_A, _B)
    }


def _edits() -> tuple[MetadataEdit, ...]:
    return (
        MetadataEdit(_A, {"challenges": [{"$page": _B.as_posix()}]}),
        MetadataEdit(_B, {"challenged-by": [{"$page": _A.as_posix()}]}),
    )


def test_metadata_commit_reads_latest_unrelated_body_under_the_write_lock(wiki: Path) -> None:
    b = wiki / _B
    old = b.read_bytes()
    b.write_bytes(
        old.replace(
            b"---\n# b", (f'plugins:\n  "{_OTHER}": {{note: "保留"}}\n---\n# b').encode(), 1
        )
    )
    read_set = _reads(wiki)

    def permissions() -> MetadataAuthority:
        # An editor changes the body after the read phase; the refresh runs after lock acquisition.
        if read_lock(wiki) is not None:
            with b.open("ab") as stream:
                stream.write("\n新的正文。\n".encode())
        return _scope()

    result = commit_metadata_batch(wiki, read_set, _edits(), permissions)
    assert result.phase is OperationPhase.COMPLETED
    assert set(result.changed_paths) == {_A, _B}
    assert b.read_bytes().endswith("新的正文。\n".encode())
    assert f'"{_OTHER}": {{note: "保留"}}'.encode() in b.read_bytes()
    assert b'"$page": "pages/b.md"' in (wiki / _A).read_bytes()
    assert b'"$page": "pages/a.md"' in b.read_bytes()


@pytest.mark.parametrize(
    ("changed", "error"),
    [
        ("header", "plugin.sources_changed"),
        ("whole-body", "plugin.sources_changed"),
        ("replacement", "plugin.sources_changed"),
        ("revoked", "plugin.permission_denied"),
    ],
)
def test_metadata_conflict_or_revocation_refuses_both_pages(
    wiki: Path, changed: str, error: str
) -> None:
    reads = _reads(wiki, whole_page=changed == "whole-body")
    path = wiki / _B
    if changed == "header":
        path.write_bytes(path.read_bytes().replace(b"status: proposed", b"status: confirmed"))
    if changed == "whole-body":
        with path.open("ab") as stream:
            stream.write(b"other body")
    if changed == "replacement":
        replacement = path.with_suffix(".tmp")
        replacement.write_bytes(path.read_bytes())
        replacement.replace(path)
    before = ((wiki / _A).read_bytes(), path.read_bytes())

    def permissions() -> MetadataAuthority:
        if changed == "revoked" and read_lock(wiki) is not None:
            return _scope((_A.as_posix(),))
        return _scope()

    with pytest.raises(DraftError, match=error):
        commit_metadata_batch(wiki, reads, _edits(), permissions)
    assert ((wiki / _A).read_bytes(), path.read_bytes()) == before
    assert read_lock(wiki) is None


_CRASH = """
import os,sys
from pathlib import Path
from draft.operations import DurabilityStep, durability_observer_scope
from draft.plugin_host.metadata import (
    MetadataAuthority, MetadataEdit, commit_metadata_batch, observe_owned_metadata,
)
root = Path(sys.argv[1])
a,b = Path("pages/a.md"),Path("pages/b.md")
authority = MetadataAuthority(sys.argv[2],("pages",),("pages",))
reads = {p: observe_owned_metadata(root,p,authority)[0] for p in (a,b)}
class Stop:
    def checkpoint(self, step):
        if step is DurabilityStep.JOURNAL_WRITE:
            first = b'"$page": "pages/b.md"' in (root/a).read_bytes()
            second = b'"$page": "pages/a.md"' in (root/b).read_bytes()
            if first != second:
                os._exit(87)
with durability_observer_scope(Stop()):
    commit_metadata_batch(root, reads, (
        MetadataEdit(a, {"challenges": {"$page": "pages/b.md"}}),
        MetadataEdit(b, {"challenged-by": {"$page": "pages/a.md"}}),
    ), lambda: authority)
"""


def test_metadata_batch_recovers_in_an_independent_cli_process(wiki: Path) -> None:
    def run(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, *args],
            cwd=wiki.parent,
            env=os.environ.copy(),
            capture_output=True,
            text=True,
            timeout=25,
        )

    crashed = run("-c", _CRASH, str(wiki), _OWNER)
    assert crashed.returncode == 87, crashed.stderr
    assert (b"$page" in (wiki / _A).read_bytes()) != (b"$page" in (wiki / _B).read_bytes())
    recovered = run("-m", "draft", "recover", "--root", str(wiki), "--json")
    assert recovered.returncode == 0, recovered.stdout + recovered.stderr
    assert json.loads(recovered.stdout)["fixed_count"] == 1
    assert b'"$page": "pages/b.md"' in (wiki / _A).read_bytes()
    assert b'"$page": "pages/a.md"' in (wiki / _B).read_bytes()
    repeated = run("-m", "draft", "recover", "--root", str(wiki), "--json")
    assert repeated.returncode == 0 and json.loads(repeated.stdout)["fixed_count"] == 0


def test_edit_after_refresh_rolls_back_allocation_without_writing_a_page(
    wiki: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from draft.observations import FilesystemObservationProbe

    reads = _reads(wiki)
    before = (wiki / _A).read_bytes()
    original_observe = FilesystemObservationProbe.observe
    injected = False

    def external_edit(probe: FilesystemObservationProbe, path: Path):
        nonlocal injected
        if path == _B and not injected:
            injected = True
            with (wiki / _B).open("ab") as stream:
                stream.write(b"external body")
        return original_observe(probe, path)

    monkeypatch.setattr(FilesystemObservationProbe, "observe", external_edit)
    with pytest.raises(DraftError, match="operation.external_change"):
        commit_metadata_batch(wiki, reads, _edits(), _scope)
    assert injected
    assert (wiki / _A).read_bytes() == before
    assert (wiki / _B).read_bytes().endswith(b"external body")
    assert b"$page" not in (wiki / _B).read_bytes()
    assert read_lock(wiki) is None
