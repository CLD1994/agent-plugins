"""实验初始化明确选择格式；未获准的现用入口仍拒绝该登记。"""

import json
from pathlib import Path

import pytest

from draft.checker import check_draft
from draft.cli import main
from draft.diagnostic_codes import CheckCode
from draft.errors import DraftError
from draft.graph import ROOT_PAGE, WikiPageProtocol, load_graph, read_marker_snapshot
from draft.lifecycle import initialize
from draft.models import RootState


def test_yaml_initialization_creates_one_coherent_root(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "练习 [Wiki]"
    initialize(root, protocol=WikiPageProtocol.YAML)
    marker = read_marker_snapshot(root, allow_yaml=True)
    assert marker.state.root_state is RootState.REGISTERED
    assert marker.state.page_protocol is WikiPageProtocol.YAML
    assert not check_draft(root, marker_state=marker.state).errors
    assert load_graph(root, marker_state=marker.state).pages[ROOT_PAGE].title == root.name
    index = (root / ROOT_PAGE).read_bytes()

    assert main(["check", "--root", str(root), "--json"]) != 0
    result = json.loads(capsys.readouterr().out)
    assert result["error"]["code"] == CheckCode.FORMAT_UNSUPPORTED.value
    assert (root / ROOT_PAGE).read_bytes() == index
    assert read_marker_snapshot(root, allow_yaml=True) == marker


def test_yaml_candidate_is_rejected_before_creating_the_root(tmp_path: Path) -> None:
    root = tmp_path / "candidate"
    with pytest.raises(DraftError, match=CheckCode.FORMAT_INVALID.value):
        initialize(root, root_state=RootState.CANDIDATE, protocol=WikiPageProtocol.YAML)
    assert not root.exists()
