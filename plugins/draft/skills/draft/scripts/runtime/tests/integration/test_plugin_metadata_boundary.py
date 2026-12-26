"""以旧关系 CLI 核验多页恢复接缝；尚不代表 Wasm 可以更新插件字段。"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

from draft.confirmed_changes import ChangeKind
from draft.diagnostic_codes import OPERATION_EXTERNAL_CHANGE
from draft.models import OperationKind, OperationPhase
from draft.operations import (
    DurabilityStep,
    durability_observer_scope,
    operation_journal_path,
    read_journal,
    read_lock,
)
from tests.integration.plugin_support import cli, delivered, install_recorder, manage, result
from tests.integration.support import snapshot_tree

PAIR = ("relation", "add", "pages/a.md", "challenges", "pages/b.md")
BODY = "原始正文，保留空格。  \r\n\r\n备注里的 pages/b.md 不表示关系。\r\n".encode()


@pytest.fixture
def wiki(tmp_path: Path) -> Path:
    root = tmp_path / "wiki"
    result(tmp_path, "init", str(root))
    for name in ("a", "b"):
        result(
            tmp_path,
            "create",
            f"pages/{name}.md",
            "--title",
            name,
            "--status",
            "pending",
            "--root",
            str(root),
        )
        page = root / f"pages/{name}.md"
        page.write_bytes(page.read_bytes().replace("正文。\n".encode(), BODY))
    plugin_id = install_recorder(tmp_path, root)
    # 先生成通知页，使后续发布仅更新已存在的派生页。
    manage(
        tmp_path,
        root,
        "invoke",
        plugin_id,
        "refresh",
        "--arguments",
        '{"topic":"pages","target":"pages/notices.md"}',
        "--invocation-id",
        uuid.uuid4().hex,
    )
    return root


def expected_pair(root: Path) -> dict[str, bytes]:
    return {
        name: (root / name)
        .read_bytes()
        .replace(b"\n\n" + BODY, f"\n> {label}：[{label}]({target})\n\n".encode() + BODY)
        for name, label, target in (
            ("pages/a.md", "质疑", "b.md"),
            ("pages/b.md", "被质疑", "a.md"),
        )
    }


def test_legacy_pair_confirms_both_pages_before_one_wasm_notification(
    tmp_path: Path, wiki: Path
) -> None:
    expected = expected_pair(wiki)
    parent = (wiki / "index.md").read_bytes()
    response = result(tmp_path, *PAIR, "--root", str(wiki))
    assert response["changed_paths"] == ["pages/a.md", "pages/b.md"]
    notices = delivered(wiki, response)
    assert {(item["kind"], item["path"]) for item in notices} == {
        (kind.value, path) for kind in (ChangeKind.UPDATED, ChangeKind.LINKS) for path in expected
    }
    journal = read_journal(operation_journal_path(wiki, notices[0]["operation_id"]))
    assert journal.kind is OperationKind.RELATION_ADD
    assert journal.phase is OperationPhase.COMPLETED
    assert {str(mutation.path) for mutation in journal.mutations} == set(expected)
    assert read_lock(wiki) is None
    assert {name: (wiki / name).read_bytes() for name in expected} == expected
    assert (wiki / "index.md").read_bytes() == parent
    assert result(tmp_path, "check", "--root", str(wiki), no_wasm=True)["ok"] is True
    before = snapshot_tree(wiki)
    repeated = result(tmp_path, *PAIR, "--root", str(wiki), no_wasm=True)
    assert repeated["changed_paths"] == []
    assert "plugin_runs" not in repeated
    assert snapshot_tree(wiki) == before


def interrupt_after_first_page(tmp_path: Path, root: Path) -> None:
    # 使用现有耐久 I/O 观察者，在 A 已落盘、应用标记尚未落盘时终止真实 CLI 进程。
    script = """
import os
import sys
from pathlib import Path
from draft.cli import main
from draft.operations import DurabilityStep, durability_observer_scope
root = Path(sys.argv[1])
class Interrupt:
    def checkpoint(self, step):
        if (step is DurabilityStep.JOURNAL_WRITE
                and '> 质疑：[质疑](b.md)'.encode() in (root / 'pages/a.md').read_bytes()):
            os._exit(86)
with durability_observer_scope(Interrupt()):
    raise SystemExit(main(sys.argv[2:]))
"""
    interrupted = subprocess.run(
        [sys.executable, "-c", script, str(root), *PAIR, "--root", str(root), "--json"],
        env={**os.environ, "XDG_STATE_HOME": str(tmp_path / "state")},
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert interrupted.returncode == 86, interrupted.stdout + interrupted.stderr
    assert interrupted.stdout == ""
    assert interrupted.stderr == ""


def test_legacy_pair_process_exit_recovers_once_without_success_notice(
    tmp_path: Path, wiki: Path
) -> None:
    expected = expected_pair(wiki)
    second_before = (wiki / "pages/b.md").read_bytes()
    notices_before = (wiki / "pages/notices.md").read_bytes()
    registry_before = snapshot_tree(tmp_path / "state")
    interrupt_after_first_page(tmp_path, wiki)
    assert (wiki / "pages/a.md").read_bytes() == expected["pages/a.md"]
    assert (wiki / "pages/b.md").read_bytes() == second_before
    operation_id = read_lock(wiki)
    assert operation_id is not None
    journal = read_journal(operation_journal_path(wiki, operation_id))
    assert journal.phase is OperationPhase.APPLYING
    assert tuple(mutation.applied for mutation in journal.mutations) == (False, False)
    assert {str(mutation.path) for mutation in journal.mutations} == set(expected)
    assert (wiki / "pages/notices.md").read_bytes() == notices_before
    assert snapshot_tree(tmp_path / "state") == registry_before

    recovered = result(tmp_path, "recover", "--root", str(wiki), no_wasm=True)
    assert recovered["fixed_count"] == 1
    assert recovered["paths"] == ["pages/a.md", "pages/b.md"]
    assert (
        read_journal(operation_journal_path(wiki, operation_id)).phase is OperationPhase.COMPLETED
    )
    assert "plugin_runs" not in recovered
    assert {name: (wiki / name).read_bytes() for name in expected} == expected
    assert read_lock(wiki) is None
    settled = snapshot_tree(wiki)
    page_times = {name: (wiki / name).stat().st_mtime_ns for name in expected}
    repeated = result(tmp_path, "recover", "--root", str(wiki), no_wasm=True)
    assert repeated["fixed_count"] == 0
    assert repeated["paths"] == []
    assert "plugin_runs" not in repeated
    assert snapshot_tree(wiki) == settled
    assert {name: (wiki / name).stat().st_mtime_ns for name in expected} == page_times
    assert (wiki / "pages/notices.md").read_bytes() == notices_before
    assert snapshot_tree(tmp_path / "state") == registry_before
    assert result(tmp_path, "check", "--root", str(wiki), no_wasm=True)["ok"] is True


def test_legacy_pair_recovery_preserves_external_edit_and_evidence(
    tmp_path: Path, wiki: Path
) -> None:
    interrupt_after_first_page(tmp_path, wiki)
    page = wiki / "pages/b.md"
    page.write_bytes(page.read_bytes().replace("原始正文".encode(), "较新的正文".encode()))
    before = snapshot_tree(wiki)
    registry_before = snapshot_tree(tmp_path / "state")
    refused = cli(tmp_path, "recover", "--root", str(wiki), no_wasm=True)
    assert refused.returncode == 3
    response = json.loads(refused.stdout)
    assert response["error"]["code"] == OPERATION_EXTERNAL_CHANGE
    assert "plugin_runs" not in response
    assert snapshot_tree(wiki) == before
    assert snapshot_tree(tmp_path / "state") == registry_before


@pytest.mark.parametrize("edit", ["body", "relation"])
def test_legacy_pair_rejects_changed_observation_before_either_write(
    tmp_path: Path,
    wiki: Path,
    edit: str,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from draft.cli import main

    first = (wiki / "pages/a.md").read_bytes()
    second = wiki / "pages/b.md"
    original = second.read_bytes()
    changed = (
        original.replace("原始正文".encode(), "较新的正文".encode())
        if edit == "body"
        else original.replace(b"\n\n" + BODY, "\n> 依赖：[依赖](a.md)\n\n".encode() + BODY)
    )
    registry_before = snapshot_tree(tmp_path / "state")
    notices_before = (wiki / "pages/notices.md").read_bytes()
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))

    class ChangeAfterPlan:
        changed = False

        def checkpoint(self, step: DurabilityStep) -> None:
            # allocation 已保存计划所依据的观察，尚未进行业务写入。
            if step is DurabilityStep.JOURNAL_DIRECTORY_FSYNC and not self.changed:
                second.write_bytes(changed)
                self.changed = True

    observer = ChangeAfterPlan()
    with durability_observer_scope(observer):
        code = main([*PAIR, "--root", str(wiki), "--json"])
    assert observer.changed
    assert code == 3
    response = json.loads(capsys.readouterr().out)
    assert response["error"]["code"] == OPERATION_EXTERNAL_CHANGE
    assert "plugin_runs" not in response
    assert (wiki / "pages/a.md").read_bytes() == first
    assert second.read_bytes() == changed
    assert (wiki / "pages/notices.md").read_bytes() == notices_before
    assert snapshot_tree(tmp_path / "state") == registry_before
    assert read_lock(wiki) is None


def test_disabled_recorder_preserves_legacy_move_and_plain_text(tmp_path: Path, wiki: Path) -> None:
    paired = result(tmp_path, *PAIR, "--root", str(wiki))
    notices = delivered(wiki, paired)
    assert len(notices) == 4
    plugin_id = paired["plugin_runs"][0]["plugin_id"]
    manage(tmp_path, wiki, "disable", plugin_id)
    registry_before = snapshot_tree(tmp_path / "state")
    before = (wiki / "pages/a.md").read_bytes()
    notices_before = (wiki / "pages/notices.md").read_bytes()
    moved = result(tmp_path, "move", "pages/b.md", "pages/c.md", "--root", str(wiki), no_wasm=True)
    assert "plugin_runs" not in moved
    assert not (wiki / "pages/b.md").exists()
    assert (wiki / "pages/c.md").read_bytes().endswith(BODY)
    assert (wiki / "pages/a.md").read_bytes() == before.replace(
        "[质疑](b.md)".encode(), "[质疑](c.md)".encode()
    )
    assert (wiki / "pages/notices.md").read_bytes() == notices_before
    assert snapshot_tree(tmp_path / "state") == registry_before
    assert result(tmp_path, "check", "--root", str(wiki), no_wasm=True)["ok"] is True
