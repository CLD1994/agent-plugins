"""Verify metadata operations across independent Wiki and CLI processes."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import monotonic, sleep

from tests.integration.metadata_support import (
    install_metadata_writer,
    metadata_invocation,
    metadata_pages,
    metadata_receipt,
)
from tests.integration.plugin_support import cli, manage, result


def test_another_wiki_commits_metadata_while_first_wiki_is_paused(tmp_path: Path) -> None:
    a, plugin = install_metadata_writer(tmp_path)
    b = tmp_path / "other"
    result(tmp_path, "init", str(b), "--experimental-yaml")
    for name in ("pages/a.md", "pages/b.md"):
        result(tmp_path, "create", name, "--title", name, "--status", "proposed", "--root", str(b))
    assert (
        manage(
            tmp_path,
            b,
            "install",
            str(tmp_path / "package"),
            "--publisher-key",
            str(tmp_path / "package/publisher.pub"),
        )["plugin_id"]
        == plugin
    )
    manage(tmp_path, b, "enable", plugin)
    manage(tmp_path, b, "grant", plugin, "--read", "pages", "--write-metadata", "pages")
    initial = metadata_pages(b)
    guard = """
import sys, time
from contextlib import ExitStack
from pathlib import Path
from draft.operations import DurabilityStep, durability_observer_scope
root = Path(sys.argv[sys.argv.index("--root") + 1])
class Pause:
    def checkpoint(self, step):
        if step is DurabilityStep.JOURNAL_WRITE:
            a = b'"$page": "pages/b.md"' in (root / "pages/a.md").read_bytes()
            b = b'"$page": "pages/a.md"' in (root / "pages/b.md").read_bytes()
            if a != b:
                Path("paused").touch()
                until = time.monotonic() + 10
                while not Path("release").exists():
                    if time.monotonic() > until:
                        raise TimeoutError("test barrier")
                    time.sleep(.01)
scope = ExitStack()
scope.enter_context(durability_observer_scope(Pause()))
"""
    with ThreadPoolExecutor(max_workers=1) as worker:
        run_a = worker.submit(cli, tmp_path, *metadata_invocation(a, plugin), guard=guard)
        try:
            until = monotonic() + 8
            while not (tmp_path / "paused").exists():
                if run_a.done():
                    completed_early = run_a.result()
                    raise AssertionError(completed_early.stdout + completed_early.stderr)
                assert monotonic() < until, "first Wiki did not reach its commit checkpoint"
                sleep(0.01)
            completed = cli(tmp_path, *metadata_invocation(b, plugin))
            assert completed.returncode == 0, completed.stdout + completed.stderr
            outcome = json.loads(completed.stdout)
            assert outcome["effects"][0]["status"] == "updated"
            assert metadata_receipt(tmp_path, b) == outcome
            assert all(
                before != after for before, after in zip(initial, metadata_pages(b), strict=True)
            )
            assert not run_a.done()
        finally:
            (tmp_path / "release").touch()
        done = run_a.result(timeout=10)
    assert done.returncode == 0, done
    assert metadata_receipt(tmp_path, a)["effects"][0]["status"] == "updated"


def test_grant_change_does_not_modify_running_metadata_invocation(tmp_path: Path) -> None:
    root, plugin = install_metadata_writer(tmp_path)
    guard = """
import sys, subprocess
from draft.plugin_host.host import HostSession
update = HostSession.update_metadata
def update_after_config_change(host, body):
    subprocess.run(
        [sys.executable, "-c", "from draft.cli import main; raise SystemExit(main())",
         "plugin", "revoke", host.plugin.plugin_id,
         "--root", str(host.wiki), "--experimental", "--json"],
        check=True, capture_output=True,
    )
    return update(host, body)
HostSession.update_metadata = update_after_config_change
"""
    first = cli(tmp_path, *metadata_invocation(root, plugin), guard=guard)
    assert first.returncode == 0, first.stdout + first.stderr
    outcome = json.loads(first.stdout)
    assert outcome["effects"][0]["status"] == "updated"
    committed = metadata_pages(root)
    assert metadata_receipt(tmp_path, root) == outcome
    second = cli(tmp_path, *metadata_invocation(root, plugin, "b" * 32))
    assert second.returncode != 0
    assert json.loads(second.stdout)["error"]["code"] == "plugin.permission_denied"
    assert metadata_pages(root) == committed
