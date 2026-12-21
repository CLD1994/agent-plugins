"""在 YAML 隔离 Wiki 用旧进程留下两页批次，再由独立进程显式恢复。"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from draft.diagnostic_codes import CheckCode
from tests.integration.metadata_support import METADATA_INVOCATION_ID, METADATA_TARGETS
from tests.integration.plugin_support import cli, result
from tests.integration.support import snapshot_tree

_PRODUCE = """
import json
import sys
from pathlib import Path
from tests.integration.metadata_support import (
    INTERRUPT_AFTER_ONE_PAGE, install_metadata_writer, metadata_invocation,
    metadata_pages, metadata_receipt,
)
from tests.integration.plugin_support import cli

tmp = Path(sys.argv[1])
root, plugin = install_metadata_writer(tmp)
before = metadata_pages(root)
stopped = cli(tmp, *metadata_invocation(root, plugin), guard=INTERRUPT_AFTER_ONE_PAGE)
assert stopped.returncode == 87 and not stopped.stdout, stopped.stdout + stopped.stderr
after = metadata_pages(root)
assert after[0] != before[0] and after[1] == before[1]
effect = metadata_receipt(tmp, root)["effects"][0]
assert effect["status"] == "unconfirmed"
print(json.dumps(effect))
"""


@pytest.mark.parametrize("external_edit", [False, True], ids=["original-pages", "external-edit"])
def test_recover_partially_written_batch_across_processes(
    tmp_path: Path, external_edit: bool
) -> None:
    producer = os.environ.get("DRAFT_RECEIPT_PRODUCER_PYTHON", sys.executable)
    r = subprocess.run(
        [producer, "-c", _PRODUCE, str(tmp_path)],
        cwd=Path(__file__).resolve().parents[2],
        env={**os.environ, "PYTHONPATH": ""},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert r.returncode == 0, r.stdout + r.stderr
    effect = json.loads(r.stdout)
    operation = effect["operation_id"]
    root = tmp_path / "wiki"
    first, second = (root / name for name in METADATA_TARGETS)
    scope = ("--root", str(root))
    query = ("plugin", "metadata-receipt", METADATA_INVOCATION_ID, operation, *scope)
    before = snapshot_tree(tmp_path)
    observed = cli(tmp_path, *query, no_wasm=True)
    assert observed.returncode == 0
    assert json.loads(observed.stdout) == {
        "operation_id": operation,
        "targets": METADATA_TARGETS,
        "status": "unconfirmed",
        "reason": "insufficient_evidence",
    }
    assert snapshot_tree(tmp_path) == before

    wrong = cli(
        tmp_path,
        "plugin",
        "recover-metadata",
        METADATA_INVOCATION_ID,
        "f" * 32,
        *scope,
        no_wasm=True,
    )
    assert wrong.returncode != 0
    assert json.loads(wrong.stdout)["error"]["code"] == "plugin.metadata_effect_missing"
    assert snapshot_tree(tmp_path) == before

    recover = (
        "plugin",
        "recover-metadata",
        METADATA_INVOCATION_ID,
        operation,
        *scope,
    )
    if external_edit:
        second.write_bytes(second.read_bytes() + b"\nExternal body edit.\n")
        changed = (first.read_bytes(), second.read_bytes())
        refused = cli(tmp_path, *recover, no_wasm=True)
        assert refused.returncode != 0, refused.stdout + refused.stderr
        assert json.loads(refused.stdout)["error"]["code"] == "operation.external_change"
        assert (first.read_bytes(), second.read_bytes()) == changed
        observed_again = cli(tmp_path, *query, no_wasm=True)
        assert observed_again.returncode == 0
        assert json.loads(observed_again.stdout)["status"] == "unconfirmed"
        return

    continued = cli(tmp_path, *recover, no_wasm=True)
    assert continued.returncode == 0, continued.stdout + continued.stderr
    assert json.loads(continued.stdout) == {
        "operation_id": operation,
        "targets": METADATA_TARGETS,
        "status": "updated",
    }
    assert b'"$page": "pages/b.md"' in first.read_bytes()
    assert b'"$page": "pages/a.md"' in second.read_bytes()
    settled = snapshot_tree(tmp_path)
    observed_again = cli(tmp_path, *query, no_wasm=True)
    assert observed_again.returncode == 0
    assert json.loads(observed_again.stdout) == {
        "operation_id": operation,
        "targets": METADATA_TARGETS,
        "status": "updated",
    }
    repeated = cli(tmp_path, *recover, no_wasm=True)
    assert repeated.returncode == 0, repeated.stdout + repeated.stderr
    assert json.loads(repeated.stdout) == json.loads(continued.stdout)
    assert snapshot_tree(tmp_path) == settled


@pytest.mark.parametrize("registered", [False, True], ids=["unregistered", "legacy"])
def test_formal_recovery_refuses_other_roots(tmp_path: Path, registered: bool) -> None:
    root = tmp_path / "wiki"
    if registered:
        result(tmp_path, "init", str(root))
    else:
        root.mkdir()
    before = snapshot_tree(tmp_path)
    refused = cli(
        tmp_path,
        "plugin",
        "recover-metadata",
        "a" * 32,
        "b" * 32,
        "--root",
        str(root),
        no_wasm=True,
    )
    expected = "plugin.page_protocol_unsupported" if registered else CheckCode.FORMAT_MISSING
    assert refused.returncode != 0
    assert json.loads(refused.stdout) == {"error": {"code": expected}}
    assert snapshot_tree(tmp_path) == before
