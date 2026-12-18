"""受管理 YAML 页的核心命令只改已认证的插件引用位置。"""

import json
from pathlib import Path

import pytest

from draft.cli import main
from draft.frontmatter import parse_frontmatter

_OWNER = "ed25519:" + "a" * 64 + "/relations"
_OTHER = "ed25519:" + "b" * 64 + "/notes"


def _command(
    root: Path, capture: pytest.CaptureFixture[str], *args: str, success: bool = True
) -> dict[str, object]:
    code = main([*args, "--root", str(root), "--json"])
    result: dict[str, object] = json.loads(capture.readouterr().out)
    assert (code == 0) is success, result
    return result


def _add_namespace(page: Path, extension: str) -> bytes:
    original = page.read_bytes()
    # 样本页由 CLI 生成，原始正文保留，故意混用头部 CRLF 与正文 LF。
    _, header, body = original.split(b"---\n", 2)
    mixed = b"---\r\n" + header.replace(b"\n", b"\r\n") + extension.encode()
    mixed += b"---\r\n" + body + b"\nBody is not plugin metadata.\n"
    page.write_bytes(mixed)
    return mixed


def test_move_only_rewrites_marked_targets_even_without_the_plugin(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "plugin-state"))
    root = tmp_path / "wiki"
    assert main(["init", str(root), "--experimental-yaml", "--json"]) == 0
    capsys.readouterr()
    for name in ("source", "target"):
        _command(
            root, capsys, "create", f"pages/{name}.md", "--title", name, "--status", "proposed"
        )
    page = root / "pages/source.md"
    extension = (
        "plugins:\r\n"
        f'  "{_OWNER}":\r\n'
        '    links: [{target: {$page: "pages/target.md"}, note: "pages/target.md"}]\r\n'
        f'  "{_OTHER}":\r\n'
        '    note: "pages/target.md"\r\n'
    )
    raw = _add_namespace(page, extension)
    plugin_fields = parse_frontmatter(raw.decode(), "pages/source.md").metadata
    assert plugin_fields is not None and plugin_fields.plugin_fields is not None
    references = plugin_fields.plugin_fields.references
    assert len(references) == 1
    (reference,) = references
    assert raw.decode()[reference.span.start : reference.span.end] == '"pages/target.md"'
    assert _command(root, capsys, "check")["ok"] is True
    assert _command(root, capsys, "query", "backlinks", "pages/target.md")["total"] == 1
    before = page.read_bytes()
    blocked = _command(root, capsys, "trash", "pages/target.md", success=False)
    assert (
        isinstance(blocked["error"], dict) and blocked["error"]["code"] == "trash.inbound_reference"
    )
    assert page.read_bytes() == before

    _command(root, capsys, "move", "pages/target.md", "pages/new.md")
    moved = raw.replace(b'$page: "pages/target.md"', b'$page: "pages/new.md"')
    assert page.read_bytes() == moved
    _command(root, capsys, "status", "set", "pages/source.md", "confirmed")
    assert page.read_bytes() == moved.replace(b"status: proposed", b"status: confirmed")
    assert _command(root, capsys, "check")["ok"] is True
    assert not (tmp_path / "plugin-state").exists()


def test_marked_reference_follows_hub_collapse_and_restore(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "plugin-state"))
    root = tmp_path / "wiki"
    assert main(["init", str(root), "--experimental-yaml", "--json"]) == 0
    capsys.readouterr()
    for name in ("hub", "child", "observer"):
        _command(
            root, capsys, "create", f"pages/{name}.md", "--title", name, "--status", "proposed"
        )
    _command(root, capsys, "promote", "pages/hub.md", "pages/child.md")
    observer = root / "pages/observer.md"
    original = _add_namespace(
        observer,
        f'plugins:\r\n  "{_OWNER}":\r\n'
        '    target: {$page: "pages/hub/index.md"}\r\n'
        '    note: "pages/hub/index.md"\r\n',
    )
    removed = _command(root, capsys, "trash", "pages/hub/child.md")
    assert (root / "pages/hub.md").is_file()
    assert observer.read_bytes() == original.replace(
        b'$page: "pages/hub/index.md"', b'$page: "pages/hub.md"'
    )
    _command(root, capsys, "restore", str(removed["operation_id"]))
    assert (root / "pages/hub/child.md").is_file()
    assert observer.read_bytes() == original
    assert _command(root, capsys, "check")["ok"] is True
