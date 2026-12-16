import os
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from draft.wiki_move import scan_reachability


def test_reachability_aborts_when_page_enumeration_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "README.md").write_text("", encoding="utf-8")
    failure = PermissionError("simulated inaccessible subtree")

    def fail_walk(
        root: Path, *, onerror: Callable[[OSError], None]
    ) -> Iterator[tuple[str, list[str], list[str]]]:
        assert root == tmp_path.resolve()
        yield str(root), [], ["README.md"]
        onerror(failure)

    monkeypatch.setattr(os, "walk", fail_walk)
    with pytest.raises(PermissionError) as caught:
        scan_reachability(tmp_path, ("README.md",))
    assert caught.value is failure
