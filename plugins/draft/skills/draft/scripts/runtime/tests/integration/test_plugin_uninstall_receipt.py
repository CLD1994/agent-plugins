"""验证卸载提交、只读查证和清理重试各自的边界。"""

from __future__ import annotations

import json
from pathlib import Path

from tests.integration.plugin_support import cli, enable, invoke, manage, result
from tests.integration.test_plugin_lifecycle import installed as installed

_BEFORE = "a" * 32
_AFTER = "b" * 32


def _scope(wiki: Path) -> tuple[str, ...]:
    return ("--root", str(wiki), "--experimental")


def _receipt(base: Path, wiki: Path, request: str) -> dict[str, object]:
    return result(base, "plugin", "uninstall-receipt", request, *_scope(wiki), no_wasm=True)


def _recover(base: Path, wiki: Path, request: str) -> dict[str, object]:
    return result(base, "plugin", "recover-uninstall", request, *_scope(wiki), no_wasm=True)


def _stop_before_cleanup(base: Path, wiki: Path, identity: str, request: str) -> None:
    interrupted = cli(
        base,
        "plugin",
        "uninstall",
        identity,
        "--uninstall-id",
        request,
        *_scope(wiki),
        no_wasm=True,
        guard="""
import os
from draft.plugin_host import uninstallation
uninstallation.recover_uninstall = lambda *_: os._exit(87)
""",
    )
    assert interrupted.returncode == 87 and not interrupted.stdout, interrupted.stderr


def test_interrupted_uninstall_is_observable_before_independent_cleanup(
    tmp_path: Path, installed: tuple[Path, Path, str]
) -> None:
    wiki, _, identity = installed
    enable(tmp_path, wiki, identity)
    original_invoke = "d" * 32
    invocation = invoke(tmp_path, wiki, identity, original_invoke)
    page = wiki / "pages/count.md"
    published = page.read_bytes()
    (grant,) = (tmp_path / "state/draft/plugin-host/grants").glob("*/*.json")
    old_grant = grant.read_bytes()

    before = cli(
        tmp_path,
        "plugin",
        "uninstall",
        identity,
        "--uninstall-id",
        _BEFORE,
        *_scope(wiki),
        no_wasm=True,
        guard="""
import os
from contextlib import contextmanager
from draft.plugin_host import registry
database = registry.database
@contextmanager
def stop_before_commit(*, write=False):
    with database(write=write) as db:
        yield db
        if write:
            os._exit(87)
registry.database = stop_before_commit
""",
    )
    assert before.returncode == 87 and not before.stdout, before.stderr
    missing = cli(tmp_path, "plugin", "uninstall-receipt", _BEFORE, *_scope(wiki), no_wasm=True)
    assert json.loads(missing.stdout)["error"]["code"] == "plugin.uninstall_receipt_missing"
    assert grant.read_bytes() == old_grant
    assert len(result(tmp_path, "plugin", "commands", *_scope(wiki), no_wasm=True)["commands"]) == 1

    _stop_before_cleanup(tmp_path, wiki, identity, _AFTER)
    pending = _receipt(tmp_path, wiki, _AFTER)
    assert pending["registration_removed"] is True and pending["grant_cleanup"] == "pending"
    formal = ("plugin", "uninstall-receipt", _AFTER, "--root", str(wiki))
    assert result(tmp_path, *formal, no_wasm=True) == {
        "uninstall_id": _AFTER,
        "plugin_id": identity,
        "status": "removed",
        "grant_cleanup": "pending",
        "cache_cleanup": "deferred",
    }
    assert _receipt(tmp_path, wiki, _AFTER) == pending
    assert result(tmp_path, "plugin", "commands", *_scope(wiki), no_wasm=True)["commands"] == []
    assert grant.read_bytes() == old_grant
    assert (
        result(tmp_path, "plugin", "receipt", original_invoke, *_scope(wiki), no_wasm=True)
        == invocation
    )
    assert page.read_bytes() == published

    collision = cli(
        tmp_path,
        "plugin",
        "uninstall",
        identity,
        "--uninstall-id",
        _AFTER,
        "--root",
        str(wiki),
        no_wasm=True,
    )
    assert json.loads(collision.stdout)["error"]["code"] == "plugin.uninstall_request_conflict"
    assert grant.read_bytes() == old_grant
    recovered_formal = result(
        tmp_path, "plugin", "recover-uninstall", _AFTER, "--root", str(wiki), no_wasm=True
    )
    assert recovered_formal == result(tmp_path, *formal, no_wasm=True)
    assert (
        recovered_formal["grant_cleanup"] == "complete" and recovered_formal["status"] == "removed"
    )
    recovered = _recover(tmp_path, wiki, _AFTER)
    assert recovered["grant_cleanup"] == "complete"
    assert recovered == _receipt(tmp_path, wiki, _AFTER) == _recover(tmp_path, wiki, _AFTER)
    assert not grant.exists()
    assert page.read_bytes() == published


def test_old_uninstall_cannot_remove_fresh_grant_or_repeat_removal(
    tmp_path: Path, installed: tuple[Path, Path, str]
) -> None:
    wiki, package, identity = installed
    enable(tmp_path, wiki, identity)
    _stop_before_cleanup(tmp_path, wiki, identity, _AFTER)
    manage(
        tmp_path, wiki, "install", str(package), "--publisher-key", str(package / "publisher.pub")
    )
    manage(tmp_path, wiki, "enable", identity)
    denied = cli(
        tmp_path,
        "plugin",
        "invoke",
        identity,
        "refresh",
        "--arguments",
        '{"topic":"pages","target":"pages/count.md"}',
        "--invocation-id",
        "e" * 32,
        *_scope(wiki),
        no_wasm=True,
    )
    assert json.loads(denied.stdout)["error"]["code"] == "plugin.permission_denied"
    enable(tmp_path, wiki, identity)
    (grant,) = (tmp_path / "state/draft/plugin-host/grants").glob("*/*.json")
    renewed = grant.read_bytes()
    recovered = _recover(tmp_path, wiki, _AFTER)
    assert recovered["grant_cleanup"] == "superseded"
    assert result(
        tmp_path, "plugin", "uninstall-receipt", _AFTER, "--root", str(wiki), no_wasm=True
    ) == {
        "uninstall_id": _AFTER,
        "plugin_id": identity,
        "status": "removed",
        "grant_cleanup": "superseded",
        "cache_cleanup": "superseded",
    }
    assert grant.read_bytes() == renewed
    retry = result(
        tmp_path,
        "plugin",
        "uninstall",
        identity,
        "--uninstall-id",
        _AFTER,
        *_scope(wiki),
        no_wasm=True,
    )
    assert retry["grant_cleanup"] == "superseded"
    conflict = cli(
        tmp_path,
        "plugin",
        "uninstall",
        "another-plugin",
        "--uninstall-id",
        _AFTER,
        *_scope(wiki),
        no_wasm=True,
    )
    assert json.loads(conflict.stdout)["error"]["code"] == "plugin.uninstall_request_conflict"
    assert grant.read_bytes() == renewed
    assert len(result(tmp_path, "plugin", "commands", *_scope(wiki), no_wasm=True)["commands"]) == 1


def test_cleanup_interrupted_after_unlink_and_superseded_generation(
    tmp_path: Path, installed: tuple[Path, Path, str]
) -> None:
    wiki, package, identity = installed
    enable(tmp_path, wiki, identity)
    _stop_before_cleanup(tmp_path, wiki, identity, _BEFORE)
    manage(
        tmp_path, wiki, "install", str(package), "--publisher-key", str(package / "publisher.pub")
    )
    enable(tmp_path, wiki, identity)
    _stop_before_cleanup(tmp_path, wiki, identity, _AFTER)
    (grant,) = (tmp_path / "state/draft/plugin-host/grants").glob("*/*.json")
    newer = grant.read_bytes()

    assert _recover(tmp_path, wiki, _BEFORE)["grant_cleanup"] == "superseded"
    assert grant.read_bytes() == newer
    interrupted = cli(
        tmp_path,
        "plugin",
        "recover-uninstall",
        _AFTER,
        *_scope(wiki),
        no_wasm=True,
        guard="""
import os
from draft.plugin_host import uninstallation
unlink = uninstallation.remove_grants
def stop_after_unlink(directory, wiki, plugin):
    unlink(directory, wiki, plugin)
    os._exit(87)
uninstallation.remove_grants = stop_after_unlink
""",
    )
    assert interrupted.returncode == 87 and not interrupted.stdout, interrupted.stderr
    assert not grant.exists()
    assert _receipt(tmp_path, wiki, _AFTER)["grant_cleanup"] == "pending"
    assert _recover(tmp_path, wiki, _AFTER)["grant_cleanup"] == "complete"
    assert not grant.exists()
