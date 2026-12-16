import json
from pathlib import Path

import pytest

from draft.cli import main


def test_exact_heading_opt_in_preserves_ordinary_file_checks(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "notes").mkdir()
    (tmp_path / "notes/目标.md").write_text(
        "# 中文 标题?\n\n预算%20\n=======\n\n## 重复\n\n## 重复\n", encoding="utf-8"
    )
    (tmp_path / ".hidden.md").write_bytes(b"\xff")
    (tmp_path / "asset.svg").write_text("<svg></svg>", encoding="utf-8")
    source = tmp_path / "README.md"
    source.write_text(
        "# 首页\n"
        "[本页](#首页)\n"
        "[远端标题](notes/%E7%9B%AE%E6%A0%87.md#%E4%B8%AD%E6%96%87%20%E6%A0%87%E9%A2%98?)\n"
        "[只解码一次](notes/%E7%9B%AE%E6%A0%87.md#%E9%A2%84%E7%AE%97%2520)\n"
        "[缺标题](notes/目标.md#缺少)\n"
        "[重名](notes/目标.md#重复)\n"
        "[缺文件](missing.md#标题)\n"
        "[块](notes/目标.md#^block)\n"
        "[无效UTF8](#%FF)\n"
        "[隐藏](.hidden.md#标题)\n"
        "[非Markdown](asset.svg#element)\n"
        "[站外](https://example.com/#whatever)\n"
        "[根外](../outside.md#whatever)\n"
        "[顶端](#)\n"
        "[无效转义](#bad%2)\n"
        "[复合](notes/目标.md#重复#第二层)\n",
        encoding="utf-8",
    )
    before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    command = ["wiki", "check", str(tmp_path), "--json"]
    assert main(command) == 1
    ordinary = json.loads(capsys.readouterr().out)
    assert [(row["line"], row["code"]) for row in ordinary["issues"]] == [(7, "wiki.link_missing")]

    assert main([*command, "--anchors"]) == 1
    opt_in = json.loads(capsys.readouterr().out)
    assert opt_in["pages_checked"] == 2
    assert [
        (row["path"], row["line"], row["destination"], row["code"]) for row in opt_in["issues"]
    ] == [
        ("README.md", 5, "notes/目标.md#缺少", "wiki.anchor_missing"),
        ("README.md", 6, "notes/目标.md#重复", "wiki.anchor_unverified"),
        ("README.md", 7, "missing.md#标题", "wiki.link_missing"),
        ("README.md", 8, "notes/目标.md#^block", "wiki.anchor_unverified"),
        ("README.md", 9, "#%FF", "wiki.anchor_unverified"),
        ("README.md", 10, ".hidden.md#标题", "wiki.anchor_unverified"),
        ("README.md", 11, "asset.svg#element", "wiki.anchor_unverified"),
        ("README.md", 15, "#bad%2", "wiki.anchor_unverified"),
        ("README.md", 16, "notes/目标.md#重复#第二层", "wiki.anchor_unverified"),
    ]
    assert {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()} == before


@pytest.mark.parametrize("uncertain", ["# **标题**", '<a id="custom"></a>'])
def test_unknown_heading_or_html_convention_is_not_reported_missing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], uncertain: str
) -> None:
    (tmp_path / "README.md").write_text(f"{uncertain}\n\n[链接](#custom)\n", encoding="utf-8")
    assert main(["wiki", "check", str(tmp_path), "--anchors", "--json"]) == 1
    rows = json.loads(capsys.readouterr().out)["issues"]
    assert rows == [
        {"code": "wiki.anchor_unverified", "path": "README.md", "line": 3, "destination": "#custom"}
    ]


def test_matching_ordinary_heading_still_unverified_with_unmodeled_rich_heading(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "README.md").write_text(
        "# 标题\n\n## **标题**\n\n[无法确认唯一](#标题)\n", encoding="utf-8"
    )
    assert main(["wiki", "check", str(tmp_path), "--anchors", "--json"]) == 1
    rows = json.loads(capsys.readouterr().out)["issues"]
    assert rows == [
        {"code": "wiki.anchor_unverified", "path": "README.md", "line": 5, "destination": "#标题"}
    ]


def test_symlink_even_before_parent_segment_is_not_used_for_heading_proof(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "other").mkdir()
    try:
        (tmp_path / "alias").symlink_to(tmp_path / "other", target_is_directory=True)
    except OSError:
        pytest.skip("symlinks unavailable")
    (tmp_path / "README.md").write_text(
        "# Exact\n\n[direct](#Exact)\n[alias](alias/../README.md#Exact)\n", encoding="utf-8"
    )
    assert main(["wiki", "check", str(tmp_path), "--anchors", "--json"]) == 1
    rows = json.loads(capsys.readouterr().out)["issues"]
    assert rows == [
        {
            "code": "wiki.anchor_unverified",
            "path": "README.md",
            "line": 4,
            "destination": "alias/../README.md#Exact",
        }
    ]
