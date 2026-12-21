"""通过真实 CLI 验证已安装插件，不以静态清单代替执行。"""

from __future__ import annotations

import json
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Any

import pytest

from tests.integration.plugin_support import (
    FIXTURE,
    cli,
    enable,
    invoke,
    manage,
    result,
)

pytestmark = pytest.mark.usefixtures("formal_plugin_packages")


@pytest.fixture
def counter(tmp_path: Path) -> tuple[Path, Path, str]:
    root = tmp_path / "wiki"
    result(tmp_path, "init", str(root), "--experimental-yaml")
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
    package = tmp_path / "package"
    subprocess.run(
        [sys.executable, str(FIXTURE / "build.py"), str(package)], check=True, capture_output=True
    )
    installed = result(
        tmp_path,
        "plugin",
        "install",
        str(package),
        "--publisher-key",
        str(package / "publisher.pub"),
        "--root",
        str(root),
        "--experimental",
        no_wasm=True,
    )
    return root, package, installed["plugin_id"]


def test_installed_counter_and_confirmed_notification(
    tmp_path: Path, counter: tuple[Path, Path, str]
) -> None:
    root, _, plugin_id = counter
    commands = result(
        tmp_path, "plugin", "commands", "--root", str(root), "--experimental", no_wasm=True
    )
    assert commands["commands"][0]["plugin_id"] == plugin_id
    blocked = cli(
        tmp_path,
        "plugin",
        "invoke",
        plugin_id,
        "refresh",
        "--arguments",
        '{"topic":"pages","target":"pages/count.md"}',
        "--invocation-id",
        uuid.uuid4().hex,
        "--root",
        str(root),
        "--experimental",
        no_wasm=True,
    )
    assert blocked.returncode != 0
    assert not (root / "pages/count.md").exists()
    enable(tmp_path, root, plugin_id)
    call_id = uuid.uuid4().hex
    outcome = invoke(tmp_path, root, plugin_id, call_id)
    assert outcome["status"] == "completed"
    assert outcome["effects"][0]["status"] == "published"
    assert (root / "pages/count.md").read_text().endswith("2\n")
    receipt = result(
        tmp_path, "plugin", "receipt", call_id, "--root", str(root), "--experimental", no_wasm=True
    )
    assert receipt == outcome
    saved = result(
        tmp_path, "create", "pages/c.md", "--title", "C", "--status", "pending", "--root", str(root)
    )
    assert saved["plugin_runs"][0]["status"] == "completed"
    assert (root / "pages/count.md").read_text().endswith("3\n")


def test_counter_preserves_output_template_while_reading_long_pages(
    tmp_path: Path, counter: tuple[Path, Path, str]
) -> None:
    root, _, plugin_id = counter
    page = root / "pages/a.md"
    page.write_text(page.read_text() + "\n" + "页面正文。" * 1000 + "\n")
    enable(tmp_path, root, plugin_id)
    invoke(tmp_path, root, plugin_id)
    published = (root / "pages/count.md").read_text()
    assert published.split("---\n", 2)[2].startswith("# 统计\n")
    assert published.endswith("2\n")


def test_counter_refreshes_after_move_trash_and_restore(
    tmp_path: Path, counter: tuple[Path, Path, str]
) -> None:
    root, _, plugin_id = counter
    enable(tmp_path, root, plugin_id)
    invoke(tmp_path, root, plugin_id)
    moved = result(tmp_path, "move", "pages/a.md", "pages/c.md", "--root", str(root))
    assert len(moved["plugin_runs"]) == 1 and moved["plugin_runs"][0]["status"] == "completed"
    assert (root / "pages/count.md").read_text().endswith("2\n")
    trashed = result(tmp_path, "trash", "pages/c.md", "--root", str(root))
    assert len(trashed["plugin_runs"]) == 1 and trashed["plugin_runs"][0]["status"] == "completed"
    assert (root / "pages/count.md").read_text().endswith("1\n")
    restored = result(tmp_path, "restore", trashed["operation_id"], "--root", str(root))
    assert len(restored["plugin_runs"]) == 1 and restored["plugin_runs"][0]["status"] == "completed"
    assert (root / "pages/count.md").read_text().endswith("2\n")


def test_unknown_target_and_wiki_authorization(
    tmp_path: Path, counter: tuple[Path, Path, str]
) -> None:
    root, package, plugin_id = counter
    enable(tmp_path, root, plugin_id)
    (root / "pages/count.md").write_text("保留原文\n")
    failure = cli(
        tmp_path,
        "plugin",
        "invoke",
        plugin_id,
        "refresh",
        "--arguments",
        '{"topic":"pages","target":"pages/count.md"}',
        "--invocation-id",
        uuid.uuid4().hex,
        "--root",
        str(root),
        "--experimental",
    )
    assert failure.returncode != 0
    assert "plugin.target_unowned" in failure.stdout
    assert (root / "pages/count.md").read_text() == "保留原文\n"
    other = tmp_path / "other"
    result(tmp_path, "init", str(other), "--experimental-yaml")
    result(
        tmp_path,
        "plugin",
        "install",
        str(package),
        "--publisher-key",
        str(package / "publisher.pub"),
        "--root",
        str(other),
        "--experimental",
    )
    manage(tmp_path, other, "enable", plugin_id)
    rejected = cli(
        tmp_path,
        "plugin",
        "invoke",
        plugin_id,
        "refresh",
        "--arguments",
        '{"topic":"pages","target":"pages/count.md"}',
        "--invocation-id",
        uuid.uuid4().hex,
        "--root",
        str(other),
        "--experimental",
        no_wasm=True,
    )
    assert rejected.returncode != 0
    assert "plugin.permission_denied" in rejected.stdout
    assert not (other / "pages/count.md").exists()


def test_discovery_disabled_unmatched_and_dry_run_do_not_load_engine(
    tmp_path: Path, counter: tuple[Path, Path, str]
) -> None:
    root, _, plugin_id = counter
    # Installed but disabled: a real save has no matching runnable subscriber.
    result(
        tmp_path,
        "create",
        "pages/c.md",
        "--title",
        "C",
        "--status",
        "pending",
        "--root",
        str(root),
        no_wasm=True,
    )
    enable(tmp_path, root, plugin_id)
    result(
        tmp_path,
        "create",
        "pages/d.md",
        "--title",
        "D",
        "--status",
        "pending",
        "--root",
        str(root),
        "--dry-run",
        no_wasm=True,
    )
    result(tmp_path, "status", "set", "pages/a.md", "pending", "--root", str(root), no_wasm=True)
    assert not (root / "pages/count.md").exists()


def test_core_save_survives_plugin_failure(tmp_path: Path, counter: tuple[Path, Path, str]) -> None:
    root, _, plugin_id = counter
    enable(tmp_path, root, plugin_id)
    # A valid, user-owned page must not be silently taken over.
    manage(tmp_path, root, "disable", plugin_id)
    result(
        tmp_path,
        "create",
        "pages/count.md",
        "--title",
        "用户页面",
        "--status",
        "pending",
        "--root",
        str(root),
    )
    before = (root / "pages/count.md").read_bytes()
    manage(tmp_path, root, "enable", plugin_id)
    saved = result(tmp_path, "status", "set", "pages/a.md", "proposed", "--root", str(root))
    assert saved["plugin_runs"][0]["error"] == "plugin.target_unowned"
    assert "status: proposed\n" in (root / "pages/a.md").read_text()
    assert (root / "pages/count.md").read_bytes() == before


def test_new_page_at_old_derived_path_is_not_owned_by_plugin(
    tmp_path: Path, counter: tuple[Path, Path, str]
) -> None:
    root, _, plugin_id = counter
    enable(tmp_path, root, plugin_id)
    invoke(tmp_path, root, plugin_id)
    manage(tmp_path, root, "disable", plugin_id)
    result(tmp_path, "move", "pages/count.md", "pages/archived-count.md", "--root", str(root))
    result(
        tmp_path,
        "create",
        "pages/count.md",
        "--title",
        "Manual",
        "--status",
        "pending",
        "--root",
        str(root),
    )
    manual = root / "pages/count.md"
    before = manual.read_bytes()
    moved = root / "pages/archived-count.md"
    archive = moved.read_bytes()

    manage(tmp_path, root, "enable", plugin_id)
    saved = result(tmp_path, "status", "set", "pages/a.md", "proposed", "--root", str(root))

    assert saved["plugin_runs"][0]["error"] == "plugin.target_unowned"
    assert manual.read_bytes() == before
    assert moved.read_bytes() == archive


def test_derived_page_can_be_rebuilt_after_a_body_edit(
    tmp_path: Path, counter: tuple[Path, Path, str]
) -> None:
    root, _, plugin_id = counter
    enable(tmp_path, root, plugin_id)
    invoke(tmp_path, root, plugin_id)
    derived = root / "pages/count.md"
    replacement = tmp_path / "edited.md"
    replacement.write_bytes(derived.read_bytes() + b"\nManual body note.\n")
    replacement.replace(derived)

    refreshed = invoke(tmp_path, root, plugin_id)

    assert refreshed["effects"][0]["status"] == "published"
    assert b"Manual body note." not in derived.read_bytes()
    assert derived.read_bytes().endswith(b"2\n")


def test_repeat_call_disable_revoke_and_uninstall(
    tmp_path: Path, counter: tuple[Path, Path, str]
) -> None:
    root, package, plugin_id = counter
    enable(tmp_path, root, plugin_id)
    call_id = uuid.uuid4().hex
    first = invoke(tmp_path, root, plugin_id, call_id)
    before = (root / "pages/count.md").stat().st_mtime_ns
    assert invoke(tmp_path, root, plugin_id, call_id) == first
    assert (root / "pages/count.md").stat().st_mtime_ns == before
    manage(tmp_path, root, "disable", plugin_id)
    result(
        tmp_path,
        "create",
        "pages/c.md",
        "--title",
        "C",
        "--status",
        "pending",
        "--root",
        str(root),
        no_wasm=True,
    )
    assert (root / "pages/count.md").stat().st_mtime_ns == before
    manage(tmp_path, root, "enable", plugin_id)
    invoke(tmp_path, root, plugin_id)
    assert (root / "pages/count.md").read_text().endswith("3\n")
    manage(tmp_path, root, "revoke", plugin_id)
    denied = cli(
        tmp_path,
        "plugin",
        "invoke",
        plugin_id,
        "refresh",
        "--arguments",
        '{"topic":"pages","target":"pages/count.md"}',
        "--invocation-id",
        uuid.uuid4().hex,
        "--root",
        str(root),
        "--experimental",
        no_wasm=True,
    )
    assert "plugin.permission_denied" in denied.stdout
    manage(tmp_path, root, "uninstall", plugin_id)
    manage(
        tmp_path, root, "install", str(package), "--publisher-key", str(package / "publisher.pub")
    )
    manage(tmp_path, root, "enable", plugin_id)
    denied_again = cli(
        tmp_path,
        "plugin",
        "invoke",
        plugin_id,
        "refresh",
        "--arguments",
        '{"topic":"pages","target":"pages/count.md"}',
        "--invocation-id",
        uuid.uuid4().hex,
        "--root",
        str(root),
        "--experimental",
        no_wasm=True,
    )
    assert "plugin.permission_denied" in denied_again.stdout
    assert (root / "pages/count.md").exists()


def run_in_process(
    tmp_path: Path,
    root: Path,
    plugin_id: str,
    topic: str,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[int, dict[str, Any]]:
    from draft.cli import main

    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    code = main(
        [
            "plugin",
            "invoke",
            plugin_id,
            "refresh",
            "--arguments",
            json.dumps({"topic": topic, "target": "pages/count.md"}),
            "--invocation-id",
            uuid.uuid4().hex,
            "--root",
            str(root),
            "--experimental",
            "--json",
        ]
    )
    return code, json.loads(capsys.readouterr().out)


def test_new_query_member_rejects_old_candidate_and_reports_busy(
    tmp_path: Path,
    counter: tuple[Path, Path, str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from draft.plugin_host.host import HostSession

    root, _, plugin_id = counter
    enable(tmp_path, root, plugin_id)
    invoke(tmp_path, root, plugin_id)
    before = (root / "pages/count.md").read_bytes()
    publish = HostSession.publish

    def concurrent_create(self: HostSession, target: str, content: bytes) -> int:
        saved = result(
            tmp_path,
            "create",
            "pages/c.md",
            "--title",
            "C",
            "--status",
            "pending",
            "--root",
            str(root),
        )
        assert saved["plugin_runs"][0]["status"] == "busy"
        return publish(self, target, content)

    monkeypatch.setattr(HostSession, "publish", concurrent_create)
    code, outcome = run_in_process(tmp_path, root, plugin_id, "pages", capsys, monkeypatch)
    assert code == 3
    assert outcome["error"] == "operation.external_change"
    assert outcome["effects"][0]["status"] == "rejected"
    assert (root / "pages/count.md").read_bytes() == before
    assert (root / "pages/c.md").exists()


def test_unrelated_page_edit_does_not_invalidate_candidate(
    tmp_path: Path,
    counter: tuple[Path, Path, str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from draft.plugin_host.host import HostSession

    root, _, plugin_id = counter
    result(tmp_path, "promote", "pages/a.md", "pages/b.md", "--root", str(root))
    result(
        tmp_path, "create", "pages/d.md", "--title", "D", "--status", "pending", "--root", str(root)
    )
    enable(tmp_path, root, plugin_id)
    publish = HostSession.publish

    def concurrent_edit(self: HostSession, target: str, content: bytes) -> int:
        result(tmp_path, "status", "set", "pages/d.md", "proposed", "--root", str(root))
        return publish(self, target, content)

    monkeypatch.setattr(HostSession, "publish", concurrent_edit)
    code, outcome = run_in_process(tmp_path, root, plugin_id, "pages/a", capsys, monkeypatch)
    assert code == 0, outcome
    assert (root / "pages/count.md").read_text().endswith("2\n")


@pytest.mark.parametrize("refresh_needed", [False, True])
def test_unrelated_attachment_does_not_invalidate_page_count(
    tmp_path: Path,
    counter: tuple[Path, Path, str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    refresh_needed: bool,
) -> None:
    from draft.plugin_host.host import HostSession

    root, _, plugin_id = counter
    enable(tmp_path, root, plugin_id)
    invoke(tmp_path, root, plugin_id)
    before = (root / "pages/count.md").read_bytes()
    if refresh_needed:
        manage(tmp_path, root, "disable", plugin_id)
        result(
            tmp_path,
            "create",
            "pages/c.md",
            "--title",
            "C",
            "--status",
            "pending",
            "--root",
            str(root),
        )
        manage(tmp_path, root, "enable", plugin_id)
    attachment = root / "pages/diagram.svg"
    body = b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"/>'
    publish = HostSession.publish

    def save_attachment_before_publish(self: HostSession, target: str, content: bytes) -> int:
        attachment.write_bytes(body)
        return publish(self, target, content)

    monkeypatch.setattr(HostSession, "publish", save_attachment_before_publish)
    code, outcome = run_in_process(tmp_path, root, plugin_id, "pages", capsys, monkeypatch)

    assert code == 0, outcome
    assert outcome["status"] == "completed"
    assert outcome["effects"][0]["status"] == ("published" if refresh_needed else "unchanged")
    after = (root / "pages/count.md").read_bytes()
    if refresh_needed:
        import re

        marker = rb"(?m)^<!-- draft:publication:[0-9a-f]{32} -->$"
        assert re.sub(marker, b"", after) == re.sub(marker, b"", before[:-2] + b"3\n")
    else:
        assert after == before
    assert attachment.read_bytes() == body


def test_revocation_during_run_only_applies_to_next_publication(
    tmp_path: Path,
    counter: tuple[Path, Path, str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from draft.plugin_host.host import HostSession

    root, _, plugin_id = counter
    enable(tmp_path, root, plugin_id)
    invoke(tmp_path, root, plugin_id)
    before = (root / "pages/count.md").read_bytes()
    publish = HostSession.publish

    def revoke(self: HostSession, target: str, content: bytes) -> int:
        manage(tmp_path, root, "revoke", plugin_id)
        return publish(self, target, content)

    monkeypatch.setattr(HostSession, "publish", revoke)
    code, outcome = run_in_process(tmp_path, root, plugin_id, "pages", capsys, monkeypatch)
    assert code == 0, outcome
    assert outcome["effects"][0]["status"] == "unchanged"
    denied = cli(
        tmp_path,
        "plugin",
        "invoke",
        plugin_id,
        "refresh",
        "--arguments",
        '{"topic":"pages","target":"pages/count.md"}',
        "--invocation-id",
        "b" * 32,
        "--root",
        str(root),
        "--experimental",
        no_wasm=True,
    )
    assert denied.returncode != 0
    assert json.loads(denied.stdout)["error"]["code"] == "plugin.permission_denied"
    assert (root / "pages/count.md").read_bytes() == before


def signed_variant(package: Path, wat: str, *, seed: int = 0) -> None:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from wasmtime import wat2wasm

    raw = (package / "manifest.json").read_bytes()
    if json.loads(raw)["runtime"]["abi"] == "draft_1":
        wat = wat.replace('"draft_experimental_1"', '"draft_1"')
    module = bytes(wat2wasm(wat))
    key = Ed25519PrivateKey.from_private_bytes(bytes([seed]) * 32)
    (package / "module.wasm").write_bytes(module)
    (package / "signature.ed25519").write_bytes(
        key.sign(b"draft-plugin-v1\0" + raw + b"\0" + module)
    )
    (package / "publisher.pub").write_bytes(key.public_key().public_bytes_raw())


@pytest.mark.parametrize(
    ("wat", "error"),
    [
        (
            '(module (import "wasi_snapshot_preview1" "proc_exit" (func (param i32))) '
            '(func (export "run") (result i32) i32.const 0))',
            "plugin.abi_invalid",
        ),
        (
            '(module (func (export "run") (result i32) (loop $forever br $forever) i32.const 0))',
            "plugin.fuel_exhausted",
        ),
        (
            '(module (import "draft_experimental_1" "pages" '
            "(func $p (param i32 i32 i32 i32) (result i32))) "
            '(memory (export "memory") 1) (func (export "run") (result i32) '
            "i32.const -1 i32.const 8 i32.const 0 i32.const 0 call $p))",
            "plugin.memory_invalid",
        ),
    ],
)
def test_wasm_capability_and_budget_limits(
    tmp_path: Path, counter: tuple[Path, Path, str], wat: str, error: str
) -> None:
    root, package, _ = counter
    signed_variant(package, wat)
    plugin_id = manage(
        tmp_path, root, "install", str(package), "--publisher-key", str(package / "publisher.pub")
    )["plugin_id"]
    enable(tmp_path, root, plugin_id)
    invocation = uuid.uuid4().hex
    failed = cli(
        tmp_path,
        "plugin",
        "invoke",
        plugin_id,
        "refresh",
        "--arguments",
        '{"topic":"pages","target":"pages/count.md"}',
        "--invocation-id",
        invocation,
        "--root",
        str(root),
        "--experimental",
    )
    assert failed.returncode == 3
    assert json.loads(failed.stdout)["error"] == error
    receipt = result(tmp_path, "plugin", "receipt", invocation, "--root", str(root), no_wasm=True)
    assert receipt == {
        "invocation_id": invocation,
        "plugin_id": plugin_id,
        "status": "failed",
        "effects": [],
        "error": {"code": error},
    }
    assert not (root / "pages/count.md").exists()


def test_signature_and_ambiguous_display_name(
    tmp_path: Path, counter: tuple[Path, Path, str]
) -> None:
    root, package, _ = counter
    original = (package / "module.wasm").read_bytes()
    (package / "module.wasm").write_bytes(original + b"changed")
    rejected = cli(
        tmp_path,
        "plugin",
        "install",
        str(package),
        "--publisher-key",
        str(package / "publisher.pub"),
        "--root",
        str(root),
        "--experimental",
        no_wasm=True,
    )
    assert rejected.returncode == 2 and "plugin.signature_invalid" in rejected.stdout
    signed_variant(package, '(module (func (export "run") (result i32) i32.const 0))')
    manage(
        tmp_path, root, "install", str(package), "--publisher-key", str(package / "publisher.pub")
    )
    ambiguous = cli(
        tmp_path,
        "plugin",
        "enable",
        "topic-counter",
        "--root",
        str(root),
        "--experimental",
        no_wasm=True,
    )
    assert ambiguous.returncode == 2 and "plugin.ambiguous" in ambiguous.stdout


def test_unconfirmed_effect_receipt_never_repeats_the_write(
    tmp_path: Path,
    counter: tuple[Path, Path, str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from draft.models import OperationPlan, OperationResult
    from draft.plugin_host import host

    root, _, plugin_id = counter
    enable(tmp_path, root, plugin_id)
    execute = host.execute_plan

    def lose_reply(plan: OperationPlan) -> OperationResult:
        execute(plan)
        raise OSError("lost publication reply")

    monkeypatch.setattr(host, "execute_plan", lose_reply)
    code, outcome = run_in_process(tmp_path, root, plugin_id, "pages", capsys, monkeypatch)
    assert code == 3
    assert outcome["effects"][0]["status"] == "unconfirmed"
    assert (root / "pages/count.md").read_text().endswith("2\n")
    before = (root / "pages/count.md").stat().st_mtime_ns
    receipt = result(
        tmp_path,
        "plugin",
        "receipt",
        outcome["invocation_id"],
        "--root",
        str(root),
        "--experimental",
        no_wasm=True,
    )
    assert receipt.pop("publication_evidence") == [
        {
            "operation_id": outcome["effects"][0]["operation_id"],
            "target": "pages/count.md",
            "state": "file_write_confirmed",
        }
    ]
    assert receipt == outcome
    replay = cli(
        tmp_path,
        "plugin",
        "invoke",
        plugin_id,
        "refresh",
        "--arguments",
        '{"topic":"pages","target":"pages/count.md"}',
        "--invocation-id",
        outcome["invocation_id"],
        "--root",
        str(root),
        "--experimental",
        no_wasm=True,
    )
    assert json.loads(replay.stdout) == outcome
    assert (root / "pages/count.md").stat().st_mtime_ns == before

    # Later edits do not erase historical proof, and receipt must not undo them.
    page = root / "pages/count.md"
    edited = page.read_bytes() + b"\nLater edit.\n"
    page.write_bytes(edited)
    later = result(
        tmp_path,
        "plugin",
        "receipt",
        outcome["invocation_id"],
        "--root",
        str(root),
        "--experimental",
        no_wasm=True,
    )
    assert later["publication_evidence"][0]["state"] == "file_write_confirmed"
    assert page.read_bytes() == edited


@pytest.mark.parametrize("replace_page, prior", [(False, False), (True, False), (False, True)])
def test_explicit_publication_recovery_requires_the_original_page(
    tmp_path: Path,
    counter: tuple[Path, Path, str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    replace_page: bool,
    prior: bool,
) -> None:
    from draft.models import OperationPlan, OperationResult
    from draft.plugin_host import host

    root, _, plugin_id = counter
    enable(tmp_path, root, plugin_id)
    if prior:
        invoke(tmp_path, root, plugin_id)
        derived = root / "pages/count.md"
        derived.write_bytes(derived.read_bytes() + b"\nEdited before the update.\n")
    execute = host.execute_plan

    def lose_reply(plan: OperationPlan) -> OperationResult:
        execute(plan)
        raise OSError("lost publication reply")

    monkeypatch.setattr(host, "execute_plan", lose_reply)
    code, outcome = run_in_process(tmp_path, root, plugin_id, "pages", capsys, monkeypatch)
    assert code == 3
    page = root / "pages/count.md"
    if replace_page:
        page.write_bytes((root / "pages/a.md").read_bytes())
    before = page.read_bytes()
    timestamp = page.stat().st_mtime_ns
    call_id = outcome["invocation_id"]
    operation_id = outcome["effects"][0]["operation_id"]
    scope = ("--root", str(root), "--experimental")
    command = ("plugin", "recover-publication", call_id, operation_id, *scope)

    if replace_page:
        refused = cli(tmp_path, *command, no_wasm=True)
        assert refused.returncode != 0
        assert json.loads(refused.stdout)["error"]["code"] == "plugin.target_unowned"
        receipt = result(tmp_path, "plugin", "receipt", call_id, *scope, no_wasm=True)
        assert receipt["effects"][0]["status"] == "unconfirmed"
    else:
        recovered = result(tmp_path, *command, no_wasm=True)
        assert recovered["status"] == outcome["status"]
        assert recovered["effects"][0]["status"] == "published"
        assert result(tmp_path, *command, no_wasm=True) == recovered
        assert result(tmp_path, "plugin", "receipt", call_id, *scope, no_wasm=True) == recovered
        refreshed = invoke(tmp_path, root, plugin_id)
        assert refreshed["effects"][0]["status"] == "unchanged"
        assert refreshed["effects"][0]["operation_id"] == operation_id

    assert page.read_bytes() == before
    assert page.stat().st_mtime_ns == timestamp


def test_receipt_does_not_confirm_visible_file_before_core_commit(
    tmp_path: Path,
    counter: tuple[Path, Path, str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from draft.operations import DurabilityStep, durability_observer_scope

    root, _, plugin_id = counter
    enable(tmp_path, root, plugin_id)
    page = root / "pages/count.md"

    class RefuseCompletion:
        def checkpoint(self, step: DurabilityStep) -> None:
            if step is DurabilityStep.JOURNAL_WRITE and page.is_file():
                raise OSError("journal unavailable once the output is visible")

    with durability_observer_scope(RefuseCompletion()):
        code, outcome = run_in_process(tmp_path, root, plugin_id, "pages", capsys, monkeypatch)
    assert code == 3
    assert outcome["effects"][0]["status"] == "unconfirmed"
    assert page.read_bytes().endswith(b"2\n")

    receipt = result(
        tmp_path,
        "plugin",
        "receipt",
        outcome["invocation_id"],
        "--root",
        str(root),
        "--experimental",
        no_wasm=True,
    )
    assert receipt["publication_evidence"][0]["state"] == "unconfirmed"
    assert page.read_bytes().endswith(b"2\n")


def test_unconfirmed_core_write_does_not_notify_plugin(
    tmp_path: Path,
    counter: tuple[Path, Path, str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from draft.cli import main
    from draft.operations import DurabilityStep, durability_observer_scope

    root, _, plugin_id = counter
    enable(tmp_path, root, plugin_id)
    invoke(tmp_path, root, plugin_id)
    original = (root / "pages/a.md").read_bytes()
    published = (root / "pages/count.md").read_bytes()
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))

    class RefuseCompletion:
        def checkpoint(self, step: DurabilityStep) -> None:
            if (
                step is DurabilityStep.JOURNAL_WRITE
                and (root / "pages/a.md").read_bytes() != original
            ):
                raise OSError("journal write unavailable after content changed")

    with durability_observer_scope(RefuseCompletion()):
        code = main(["status", "set", "pages/a.md", "proposed", "--root", str(root), "--json"])
    response = json.loads(capsys.readouterr().out)
    assert code != 0 and response["write_outcome"] == "unconfirmed"
    assert "plugin_runs" not in response
    assert (root / "pages/count.md").read_bytes() == published
    result(tmp_path, "recover", "--root", str(root))


@pytest.mark.parametrize("kind", ["symlink", "escape"])
def test_plugin_read_stays_inside_authorized_wiki(
    tmp_path: Path,
    counter: tuple[Path, Path, str],
    kind: str,
) -> None:
    root, _, plugin_id = counter
    enable(tmp_path, root, plugin_id)
    outside = tmp_path / "outside.md"
    outside.write_text("不属于 Wiki 的测试文件")
    topic = "pages"
    if kind == "symlink":
        (root / "pages/outside.md").symlink_to(outside)
    else:
        topic = "../"
    rejected = cli(
        tmp_path,
        "plugin",
        "invoke",
        plugin_id,
        "refresh",
        "--arguments",
        json.dumps({"topic": topic, "target": "pages/count.md"}),
        "--invocation-id",
        uuid.uuid4().hex,
        "--root",
        str(root),
        "--experimental",
    )
    assert rejected.returncode == 3
    assert json.loads(rejected.stdout)["error"] == "plugin.path_invalid"
    assert "不属于 Wiki" not in rejected.stdout
    assert outside.read_text() == "不属于 Wiki 的测试文件"
    assert not (root / "pages/count.md").exists()
