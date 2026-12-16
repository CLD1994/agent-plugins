from collections.abc import Iterator
from pathlib import Path

import pytest

from draft import wiki_move
from draft.wiki_move import scan_reachability


def test_reachability_aborts_when_page_enumeration_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    failure = PermissionError("simulated inaccessible subtree")

    def fail_enumeration(root: Path) -> Iterator[Path]:
        yield root / "README.md"
        raise failure

    monkeypatch.setattr(wiki_move, "iter_markdown_pages", fail_enumeration)
    with pytest.raises(PermissionError) as caught:
        scan_reachability(tmp_path, ("README.md",))
    assert caught.value is failure
