"""Registered Wiki repair exercises the normal CLI and journal entry points."""

import json
from dataclasses import replace
from pathlib import Path

import pytest

from draft.checker import check_draft
from draft.cli import main
from draft.diagnostic_codes import CheckCode
from draft.errors import DraftError
from draft.operation_facts import load_operation_facts
from draft.operations import sha256_bytes
from draft.page_metadata import plan_remove_relation
from draft.relation_repair import validate_relation_repair
from draft.vocabulary import EditableRelationCode
from tests.integration.support import snapshot_tree


def make_root(root: Path) -> Path:
    assert main(["init", str(root)]) == 0
    for name in ("a", "c", "x", "y"):
        assert (
            main(
                [
                    "create",
                    "--root",
                    str(root),
                    f"pages/{name}.md",
                    "--title",
                    name,
                    "--status",
                    "proposed",
                ]
            )
            == 0
        )
    for source, target in (("a", "x"), ("c", "y")):
        assert (
            main(
                [
                    "relation",
                    "add",
                    "--root",
                    str(root),
                    f"pages/{source}.md",
                    "depends_on",
                    f"pages/{target}.md",
                ]
            )
            == 0
        )
    return root


def change_target(root: Path, source: str, old: str, new: str) -> None:
    document = root / f"pages/{source}.md"
    before = document.read_bytes()
    assert before.count(f"({old}.md)".encode()) == 1
    document.write_bytes(before.replace(f"({old}.md)".encode(), f"({new}.md)".encode()))


@pytest.mark.parametrize("target", ["missing-x", "a"])
def test_named_legacy_relation_is_repaired_without_touching_other_pages(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    target: str,
) -> None:
    root = make_root(tmp_path / "root")
    change_target(root, "a", "x", target)
    change_target(root, "c", "y", "missing-y")
    capsys.readouterr()
    args = [
        "relation",
        "remove",
        "--root",
        str(root),
        "pages/a.md",
        "depends_on",
        f"pages/{target}.md",
        "--json",
    ]
    before = snapshot_tree(root)
    assert main([*args, "--dry-run"]) == 0
    preview = json.loads(capsys.readouterr().out)
    assert [issue["path"] for issue in preview["remaining_errors"]] == ["pages/c.md"]
    assert snapshot_tree(root) == before

    assert main(args) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["changed_paths"] == ["pages/a.md"]
    assert result["remaining_errors"] == preview["remaining_errors"]
    after = snapshot_tree(root)
    assert after["pages/c.md"] == before["pages/c.md"]
    assert len(check_draft(root).errors) == 1
    assert (
        main(
            ["create", "--root", str(root), "pages/no.md", "--title", "no", "--status", "proposed"]
        )
        == 2
    )
    assert snapshot_tree(root) == after


def test_the_exception_cannot_delete_a_healthy_relation_to_fix_unrelated_error(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = make_root(tmp_path / "root")
    change_target(root, "c", "y", "missing-y")
    capsys.readouterr()
    before = snapshot_tree(root)
    args = [
        "relation",
        "remove",
        "--root",
        str(root),
        "pages/a.md",
        "depends_on",
        "pages/x.md",
        "--json",
    ]
    assert main([*args, "--dry-run"]) == 2
    assert main(args) == 2
    assert snapshot_tree(root) == before


@pytest.mark.parametrize("variant", ["replacement", "duplicate"])
def test_equal_count_new_violation_is_rejected_by_projected_check(
    tmp_path: Path,
    variant: str,
) -> None:
    root = make_root(tmp_path / "root")
    change_target(root, "a", "x", "missing-x")
    change_target(root, "c", "y", "missing-y")
    before = snapshot_tree(root)
    source = Path("pages/a.md")
    facts = load_operation_facts(root, relation_repair=True)
    plan = plan_remove_relation(
        root, source, EditableRelationCode.DEPENDS_ON, Path("pages/missing-x.md")
    )
    if variant == "replacement":
        mutation = plan.mutations[0]
        content = (root / source).read_bytes().replace(b"missing-x.md", b"missing-z.md")
        mutations = (replace(mutation, content=content, after_sha256=sha256_bytes(content)),)
    else:
        target = Path("pages/c.md")
        original = (root / target).read_bytes()
        line = next(line for line in original.splitlines(keepends=True) if b"missing-y.md" in line)
        duplicated = original.replace(line, line * 2)
        mutations = (
            *plan.mutations,
            replace(
                plan.mutations[0],
                path=target,
                content=duplicated,
                before_sha256=sha256_bytes(original),
                after_sha256=sha256_bytes(duplicated),
            ),
        )
    with pytest.raises(DraftError, match=CheckCode.LINK_MISSING.value):
        validate_relation_repair(replace(plan, mutations=mutations), facts)
    assert snapshot_tree(root) == before


@pytest.mark.parametrize("external_change", [False, True])
def test_recovery_revalidates_the_same_legacy_repair(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    external_change: bool,
) -> None:
    from draft import operations
    from draft.models import OperationKind, OperationPhase

    root = make_root(tmp_path / "root")
    change_target(root, "a", "x", "missing-x")
    change_target(root, "c", "y", "missing-y")
    original = (root / "pages/c.md").read_bytes()
    write_journal = operations.write_journal

    class TestInterruption(BaseException):
        pass

    def interrupt_after_journal_write(
        journal: operations.Journal, *, preflight: operations.RecoveryPreflight | None = None
    ) -> None:
        write_journal(journal, preflight=preflight)
        if (
            journal.kind is OperationKind.RELATION_REMOVE
            and journal.phase is OperationPhase.VALIDATING
        ):
            raise TestInterruption

    with monkeypatch.context() as boundary:
        boundary.setattr(operations, "write_journal", interrupt_after_journal_write)
        with pytest.raises(TestInterruption):
            main(
                [
                    "relation",
                    "remove",
                    "--root",
                    str(root),
                    "pages/a.md",
                    "depends_on",
                    "pages/missing-x.md",
                    "--json",
                ]
            )
    assert b"missing-x.md" not in (root / "pages/a.md").read_bytes()
    capsys.readouterr()
    if external_change:
        change_target(root, "c", "missing-y", "missing-z")
    result = main(["recover", "--root", str(root), "--json"])
    if external_change:
        assert result == 3
        assert b"missing-z.md" in (root / "pages/c.md").read_bytes()
        assert json.loads(capsys.readouterr().out)["error"]["code"] == "operation.external_change"
        return
    assert result == 0
    assert b"missing-x.md" not in (root / "pages/a.md").read_bytes()
    assert (root / "pages/c.md").read_bytes() == original
    assert [issue.path for issue in check_draft(root).errors] == [Path("pages/c.md")]


@pytest.mark.parametrize(("code", "label"), [("challenges", "质疑"), ("supersedes", "取代")])
def test_dangling_paired_relation_has_no_mirror_to_modify(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    code: str,
    label: str,
) -> None:
    root = make_root(tmp_path / "root")
    change_target(root, "c", "y", "missing-y")
    source = root / "pages/a.md"
    source.write_bytes(
        source.read_bytes().replace(
            "依赖：[依赖](x.md)".encode(), f"{label}：[x](missing-x.md)".encode()
        )
    )
    assert b"missing-x.md" in source.read_bytes()
    capsys.readouterr()
    assert (
        main(
            [
                "relation",
                "remove",
                "--root",
                str(root),
                "pages/a.md",
                code,
                "pages/missing-x.md",
                "--json",
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["changed_paths"] == ["pages/a.md"]
    assert [issue.path for issue in check_draft(root).errors] == [Path("pages/c.md")]
