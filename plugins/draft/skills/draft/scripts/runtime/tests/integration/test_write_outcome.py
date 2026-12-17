"""Public CLI outcome, with faults injected only at the journal boundary."""

import json
from pathlib import Path

import pytest

from draft import operations
from draft.cli import main
from draft.models import OperationKind, OperationPhase


def create_fixture(root: Path) -> list[str]:
    assert main(["init", str(root)]) == 0
    base = ["--root", str(root), "--json"]
    for name in ("a", "b"):
        assert (
            main(["create", *base, f"pages/{name}.md", "--title", name, "--status", "proposed"])
            == 0
        )
    return base


@pytest.mark.parametrize(
    ("args", "kind"),
    [
        (["status", "set", "pages/a.md", "confirmed"], OperationKind.STATUS_SET),
        (
            ["create", "pages/new.md", "--title", "new", "--status", "proposed"],
            OperationKind.CREATE,
        ),
        (["relation", "add", "pages/a.md", "depends_on", "pages/b.md"], OperationKind.RELATION_ADD),
        (
            ["relation", "remove", "pages/a.md", "depends_on", "pages/b.md"],
            OperationKind.RELATION_REMOVE,
        ),
    ],
)
@pytest.mark.parametrize(
    ("phase", "certainty"),
    [
        (OperationPhase.ALLOCATING, "not_written"),
        (OperationPhase.APPLYING, "not_written"),
        (OperationPhase.VALIDATING, "unconfirmed"),
    ],
)
def test_same_io_fault_reports_actual_write_boundary(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    args: list[str],
    kind: OperationKind,
    phase: OperationPhase,
    certainty: str,
) -> None:
    root = tmp_path / "wiki"
    base = create_fixture(root)
    if kind is OperationKind.RELATION_REMOVE:
        assert main(["relation", "add", *base, "pages/a.md", "depends_on", "pages/b.md"]) == 0
    capsys.readouterr()
    page = root / ("pages/new.md" if kind is OperationKind.CREATE else "pages/a.md")
    initial = page.read_bytes() if page.exists() else None
    write = operations.write_journal

    def fail(
        journal: operations.Journal, *, preflight: operations.RecoveryPreflight | None = None
    ) -> None:
        if journal.kind is kind and journal.phase is phase:
            if phase is OperationPhase.VALIDATING:
                write(journal, preflight=preflight)
            raise OSError("journal I/O failure")
        write(journal, preflight=preflight)

    with monkeypatch.context() as fault:
        fault.setattr(operations, "write_journal", fail)
        assert main([*args, *base]) == 4
    payload = json.loads(capsys.readouterr().out)
    assert payload["error"]["code"] == "runtime.os_error"
    assert payload["write_outcome"] == certainty
    current = page.read_bytes() if page.exists() else None
    if certainty == "unconfirmed":
        assert payload["next_step"] == "verify_or_recover"
        assert current != initial
        assert main(["recover", *base]) == 0
        assert page.read_bytes() == current
    else:
        assert "next_step" not in payload
        assert current == initial


def test_classification_is_scoped_and_preserves_success(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    base = create_fixture(tmp_path / "wiki")
    capsys.readouterr()
    for mode in ([], ["--dry-run"]):
        assert main(["status", "set", *base, "pages/absent.md", "confirmed", *mode]) == 2
        assert json.loads(capsys.readouterr().out)["write_outcome"] == "not_written"
    assert main(["query", "page", *base, "pages/absent.md"]) == 2
    assert "write_outcome" not in json.loads(capsys.readouterr().out)
    assert main(["status", "set", *base, "pages/a.md", "confirmed"]) == 0
    assert "write_outcome" not in json.loads(capsys.readouterr().out)


def test_failure_after_first_visible_change_is_unconfirmed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "wiki"
    base = create_fixture(root)
    index = root / "index.md"
    new = root / "pages/new.md"
    previous_index = index.read_bytes()
    capsys.readouterr()
    write = operations.write_journal

    def fail_after_one_change(
        journal: operations.Journal, *, preflight: operations.RecoveryPreflight | None = None
    ) -> None:
        write(journal, preflight=preflight)
        if (
            journal.kind is OperationKind.CREATE
            and journal.phase is OperationPhase.APPLYING
            and sum(mutation.applied for mutation in journal.mutations) == 1
        ):
            raise OSError("journal I/O failure")

    with monkeypatch.context() as fault:
        fault.setattr(operations, "write_journal", fail_after_one_change)
        assert (
            main(["create", *base, "pages/new.md", "--title", "new", "--status", "proposed"]) == 4
        )
    outcome = json.loads(capsys.readouterr().out)
    assert outcome["write_outcome"] == "unconfirmed"
    assert (index.read_bytes() != previous_index) != new.exists()
    assert main(["recover", *base]) == 0
    assert new.is_file()
    assert b"pages/new.md" in index.read_bytes()

    capsys.readouterr()
    assert main(["status", "set", *base, "pages/absent.md", "confirmed"]) == 2
    assert json.loads(capsys.readouterr().out)["write_outcome"] == "not_written"
