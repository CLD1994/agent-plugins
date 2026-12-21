"""从独立 CLI 进程查证一个批次，不重新执行插件或改写证据。"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.integration.metadata_support import METADATA_INVOCATION_ID, METADATA_TARGETS
from tests.integration.plugin_support import cli, result
from tests.integration.support import snapshot_tree

_PRODUCE = """
import json
import sys
from pathlib import Path
from tests.integration.metadata_support import (
    install_metadata_writer, metadata_invocation, metadata_receipt,
)
from tests.integration.plugin_support import cli

tmp = Path(sys.argv[1])
root, plugin = install_metadata_writer(tmp)
if sys.argv[2] != "updated":
    checkpoint = (
        "host.commit_metadata_batch" if sys.argv[2] == "unconfirmed"
        else "host.metadata_records.settle_metadata_effect"
    )
    invocation = cli(
        tmp, *metadata_invocation(root, plugin),
        guard="import os\\nfrom draft.plugin_host import host\\n"
              "def stop(*args, **kwargs): os._exit(87)\\n"
              f"{checkpoint} = stop\\n",
    )
    assert invocation.returncode == 87, invocation.stdout + invocation.stderr
else:
    invocation = cli(tmp, *metadata_invocation(root, plugin))
    assert invocation.returncode == 0, invocation.stdout + invocation.stderr
receipt = metadata_receipt(tmp, root)
effect = receipt["effects"][0]
expected = "updated" if sys.argv[2] == "updated" else "unconfirmed"
assert effect["status"] == expected, effect
print(json.dumps(effect))
"""


@pytest.mark.parametrize("state", ["updated", "unconfirmed", "updated_from_journal"])
def test_batch_receipt_is_read_only_across_processes(tmp_path: Path, state: str) -> None:
    producer = os.environ.get("DRAFT_RECEIPT_PRODUCER_PYTHON", sys.executable)
    generated = subprocess.run(
        [producer, "-c", _PRODUCE, str(tmp_path), state],
        cwd=Path(__file__).resolve().parents[2],
        env={**os.environ, "PYTHONPATH": ""},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert generated.returncode == 0, generated.stdout + generated.stderr
    operation = json.loads(generated.stdout)["operation_id"]
    before = snapshot_tree(tmp_path)
    request = ("plugin", "metadata-receipt", METADATA_INVOCATION_ID)
    scope = ("--root", str(tmp_path / "wiki"))
    read = cli(tmp_path, *request, operation, *scope, no_wasm=True)
    status = "updated" if state == "updated_from_journal" else state
    expected = {"operation_id": operation, "targets": METADATA_TARGETS, "status": status}
    if state == "unconfirmed":
        expected["reason"] = "insufficient_evidence"
    assert read.returncode == 0, read.stdout + read.stderr
    assert json.loads(read.stdout) == expected
    total = result(tmp_path, "plugin", "receipt", METADATA_INVOCATION_ID, *scope, no_wasm=True)
    assert total["status"] == ("completed" if state == "updated" else "unconfirmed")
    assert total["effects"] == [{"kind": "metadata", **expected}]
    assert "metadata_evidence" not in total
    for invocation, op in [(METADATA_INVOCATION_ID, "f" * 32), ("e" * 32, operation)]:
        missing = cli(tmp_path, "plugin", "metadata-receipt", invocation, op, *scope, no_wasm=True)
        assert missing.returncode != 0
        assert json.loads(missing.stdout) == {"error": {"code": "plugin.receipt_missing"}}
    assert snapshot_tree(tmp_path) == before

    if state == "updated":
        # 模拟更新版写入了本版不支持的存储格式。
        records = list((tmp_path / "state").glob(f"**/admissions/**/{METADATA_INVOCATION_ID}.json"))
        assert len(records) == 1
        record = json.loads(records[0].read_text())
        record["version"] = 99
        records[0].write_text(json.dumps(record))
        unsupported_before = snapshot_tree(tmp_path)
        unsupported = cli(tmp_path, *request, operation, *scope, no_wasm=True)
        assert unsupported.returncode != 0
        assert json.loads(unsupported.stdout) == {"error": {"code": "plugin.state_invalid"}}
        assert snapshot_tree(tmp_path) == unsupported_before


def test_read_only_batch_receipt_does_not_open_legacy_plugin_scope(tmp_path: Path) -> None:
    root = tmp_path / "legacy"
    result(tmp_path, "init", str(root))
    before = snapshot_tree(tmp_path)
    response = cli(
        tmp_path,
        "plugin",
        "metadata-receipt",
        "a" * 32,
        "b" * 32,
        "--root",
        str(root),
        no_wasm=True,
    )
    assert response.returncode != 0
    assert json.loads(response.stdout) == {"error": {"code": "plugin.page_protocol_unsupported"}}
    assert snapshot_tree(tmp_path) == before
