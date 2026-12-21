"""跨安装版本查证派生页，不恢复已卸载插件的权限。"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.integration.plugin_support import cli, result
from tests.integration.support import snapshot_tree

_INVOCATION = "a" * 32
_TARGET = "pages/count.md"
_PRODUCE = """
import json
import subprocess
import sys
from pathlib import Path

from tests.integration.plugin_support import FIXTURE, cli, enable, invoke, manage, result

tmp = Path(sys.argv[1])
interrupted = sys.argv[2] == "True"
root = tmp / "wiki"
package = tmp / "package"
result(tmp, "init", str(root), "--experimental-yaml")
result(tmp, "create", "pages/a.md", "--title", "A", "--status", "pending", "--root", str(root))
subprocess.run([sys.executable, str(FIXTURE / "build.py"), str(package)],
               check=True, capture_output=True)
plugin = manage(tmp, root, "install", str(package), "--publisher-key",
                str(package / "publisher.pub"))["plugin_id"]
enable(tmp, root, plugin)
invocation = "a" * 32
scope = ("--root", str(root), "--experimental")
if interrupted:
    guard = '''
import os
from draft.plugin_host import host
execute = host.execute_plan
def stop_after_page_write(plan):
    execute(plan)
    os._exit(87)
host.execute_plan = stop_after_page_write
'''
    stopped = cli(
        tmp, "plugin", "invoke", plugin, "refresh", "--invocation-id", invocation,
        "--arguments", '{"topic":"pages","target":"pages/count.md"}', *scope, guard=guard,
    )
    assert stopped.returncode == 87 and not stopped.stdout, stopped.stdout + stopped.stderr
else:
    assert invoke(tmp, root, plugin, invocation)["status"] == "completed"
record = result(tmp, "plugin", "receipt", invocation, *scope, no_wasm=True)
manage(tmp, root, "uninstall", plugin)
assert manage(tmp, root, "commands")["commands"] == []
print(json.dumps(record))
"""


@pytest.mark.parametrize("interrupted", [False, True], ids=["published", "file-only"])
def test_publication_receipt_remains_readable_after_uninstall(
    tmp_path: Path, interrupted: bool
) -> None:
    producer = os.environ.get("DRAFT_RECEIPT_PRODUCER_PYTHON", sys.executable)
    created = subprocess.run(
        [producer, "-c", _PRODUCE, str(tmp_path), str(interrupted)],
        cwd=Path(__file__).resolve().parents[2],
        env={**os.environ, "PYTHONPATH": ""},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert created.returncode == 0, created.stdout + created.stderr
    original = json.loads(created.stdout)
    root = tmp_path / "wiki"
    page = root / _TARGET
    assert page.read_text().endswith("1\n")
    scope = ("--root", str(root), "--experimental")
    before = snapshot_tree(tmp_path)
    mtime = page.stat().st_mtime_ns

    for _ in range(2):
        receipt = result(tmp_path, "plugin", "receipt", _INVOCATION, *scope, no_wasm=True)
        assert receipt == original
        assert receipt["effects"][0]["path"] == _TARGET
        if interrupted:
            assert receipt["effects"][0]["status"] == "unconfirmed"
            assert receipt["publication_evidence"] == [
                {
                    "operation_id": receipt["effects"][0]["operation_id"],
                    "target": _TARGET,
                    "state": "file_write_confirmed",
                }
            ]
        else:
            assert receipt["effects"][0]["status"] == "published"
            assert "publication_evidence" not in receipt
    total = result(tmp_path, "plugin", "receipt", _INVOCATION, *scope[:-1], no_wasm=True)
    expected = {
        "kind": "publication",
        "operation_id": original["effects"][0]["operation_id"],
        "target": _TARGET,
        "status": "unconfirmed" if interrupted else "published",
    }
    if interrupted:
        expected["reason"] = "file_write_confirmed"
    assert total == {
        "invocation_id": _INVOCATION,
        "plugin_id": original["plugin_id"],
        "status": "unconfirmed" if interrupted else "completed",
        "effects": [expected],
    }
    absent = cli(tmp_path, "plugin", "receipt", "b" * 32, *scope[:-1], no_wasm=True)
    assert absent.returncode != 0
    assert json.loads(absent.stdout) == {"error": {"code": "plugin.receipt_missing"}}
    missing = cli(tmp_path, "plugin", "receipt", "b" * 32, *scope, no_wasm=True)
    assert missing.returncode != 0
    error = json.loads(missing.stdout)
    assert error["error"]["code"] == "plugin.receipt_missing"
    assert "effects" not in error and "publication_evidence" not in error
    assert snapshot_tree(tmp_path) == before
    assert page.stat().st_mtime_ns == mtime
