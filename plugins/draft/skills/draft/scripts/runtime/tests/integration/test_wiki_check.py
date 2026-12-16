from __future__ import annotations

import json
from pathlib import Path

import pytest

from draft.cli import main


def test_checks_plain_wiki_without_creating_files(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    topics = tmp_path / "topics"
    topics.mkdir()
    (tmp_path / "Start Here.md").write_text("# 起点\n", encoding="utf-8")
    page = topics / "sample.md"
    original = (
        "[现有](../Start%20Here.md#heading)\n"
        "![缺少图片](../attachments/missing.png)\n"
        "[站外](https://example.org/no-request)\n"
        "[根外](../../outside.md)\n"
        "`[代码](ignored.md)`\n"
    )
    page.write_text(original, encoding="utf-8")
    before = sorted(p.relative_to(tmp_path) for p in tmp_path.rglob("*"))
    code = main(["wiki", "check", str(tmp_path), "--json"])
    result = json.loads(capsys.readouterr().out)
    assert code == 1
    assert result == {
        "result_type": "wiki.check",
        "ok": False,
        "pages_checked": 2,
        "issues": [
            {
                "code": "wiki.link_missing",
                "path": "topics/sample.md",
                "line": 2,
                "destination": "../attachments/missing.png",
            }
        ],
    }
    assert sorted(p.relative_to(tmp_path) for p in tmp_path.rglob("*")) == before
    assert page.read_text(encoding="utf-8") == original


def test_reports_link_through_symlink_without_following_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "wiki"
    root.mkdir()
    try:
        (root / "alias").symlink_to(tmp_path, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("当前环境不能创建目录符号链接")
    (root / "README.md").write_text("[别名](alias/no.md)\n", encoding="utf-8")
    assert main(["wiki", "check", str(root), "--json"]) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["pages_checked"] == 1
    assert [entry["code"] for entry in result["issues"]] == ["wiki.link_unchecked_symlink"]


def test_invalid_utf8_is_reported_instead_of_passing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "damaged.md").write_bytes(b"\xff")
    assert main(["wiki", "check", str(tmp_path), "--json"]) == 2
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "wiki.source_unreadable"


def test_clean_wiki_returns_success(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "README.md").write_text("[本页](#heading)\n", encoding="utf-8")
    assert main(["wiki", "check", str(tmp_path), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["issues"] == []
