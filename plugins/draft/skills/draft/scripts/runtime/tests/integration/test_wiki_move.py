from __future__ import annotations

import json
from pathlib import Path

import pytest

from draft.cli import main


def test_move_keeps_link_target_identity(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    files = {
        "old/topic.md": (
            b"[a][basis]\r\n[b][basis]\r\n[self](#s)\r\n\r\n[basis]: basis.md?x=1#s\r\n"
        ),
        "old/basis.md": b"# Original\n",
        "new/basis.md": b"# Different file\n",
        "README.md": b"[Start](old/topic.md#s)\n",
    }
    for name, body in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)
    paths = sorted(tmp_path.rglob("*"))

    assert main(["wiki", "move-plan", str(tmp_path), "old/topic.md", "new/topic.md", "--json"]) == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["ok"] is True
    assert [(e["path"], e["before"], e["after"]) for e in plan["edits"]] == [
        ("README.md", "old/topic.md#s", "new/topic.md#s"),
        ("old/topic.md", "basis.md?x=1#s", "../old/basis.md?x=1#s"),
    ]
    for edit in plan["edits"]:
        original = files[edit["path"]].decode("utf-8")
        assert original[edit["start"] : edit["end"]] == edit["before"]
    assert sorted(tmp_path.rglob("*")) == paths
    assert all((tmp_path / name).read_bytes() == body for name, body in files.items())


@pytest.mark.parametrize(
    ("target", "link", "error"),
    [
        ("existing.md", "#ok", "wiki.move_destination_exists"),
        ("new/topic.md", "../outside.md", "wiki.move_link_unverified"),
        ("new/topic.md", "missing.md", "wiki.move_link_unverified"),
    ],
)
def test_move_plan_rejects_blockers(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], target: str, link: str, error: str
) -> None:
    (tmp_path / "topic.md").write_text(f"[link]({link})\n", encoding="utf-8")
    (tmp_path / "existing.md").write_bytes(b"# existing\n")
    paths = sorted(tmp_path.rglob("*"))

    assert main(["wiki", "move-plan", str(tmp_path), "topic.md", target, "--json"]) != 0
    assert json.loads(capsys.readouterr().out)["error"]["code"] == error
    assert sorted(tmp_path.rglob("*")) == paths


def test_move_rejects_symlink_before_parent_component(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = tmp_path / "folder"
    folder.mkdir()
    try:
        (tmp_path / "alias").symlink_to(folder, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("当前环境不能创建目录符号链接")
    (tmp_path / "topic.md").write_text("[related](alias/../basis.md)\n", encoding="utf-8")
    (tmp_path / "basis.md").write_bytes(b"# basis\n")

    assert main(["wiki", "move-plan", str(tmp_path), "topic.md", "new/topic.md", "--json"]) != 0
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "wiki.move_link_unverified"


def test_move_rewrites_explicit_self_link_and_keeps_uri_suffix(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "topic.md").write_text(
        '[self](topic.md?a=1&b=2#h "Title")\n[anchor](#heading)\n',
        encoding="utf-8",
    )

    assert (
        main(["wiki", "move-plan", str(tmp_path), "topic.md", "sub/Other Name.md", "--json"]) == 0
    )
    (edit,) = json.loads(capsys.readouterr().out)["edits"]
    assert edit["after"] == "Other%20Name.md?a=1&b=2#h"
    assert edit["path_after_move"] == "sub/Other Name.md"
