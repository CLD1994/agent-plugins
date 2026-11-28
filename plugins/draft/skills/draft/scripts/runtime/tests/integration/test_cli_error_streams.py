"""CLI 错误通道：真实初始化失败，不替换命令执行。"""

import json
from pathlib import Path

import pytest

from draft.cli import main


@pytest.mark.parametrize("json_mode", [False, True], ids=["human", "json"])
def test_init_nonempty_directory_reports_error_on_selected_stream(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], json_mode: bool
) -> None:
    root = tmp_path / "occupied"
    root.mkdir()
    existing = root / "keep.txt"
    existing.write_text("important\n", encoding="utf-8")
    argv = ["init", str(root)]
    if json_mode:
        argv.append("--json")

    code = main(argv, environ={}, get_cwd=lambda: tmp_path)
    captured = capsys.readouterr()

    assert code == 2
    assert set(root.iterdir()) == {existing}
    assert existing.read_text(encoding="utf-8") == "important\n"
    if json_mode:
        assert captured.err == ""
        payload = json.loads(captured.out)
        assert payload["error"]["code"] == "init.not_empty"
    else:
        assert captured.out == ""
        assert "init.not_empty" in captured.err
        assert str(root) in captured.err
