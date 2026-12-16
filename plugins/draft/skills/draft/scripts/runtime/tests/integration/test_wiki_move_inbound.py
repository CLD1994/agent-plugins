from pathlib import Path

import pytest

from draft.errors import DraftError
from draft.wiki_move import scan_move_inbound_pages


def test_scan_finds_new_inbound_only_with_destination_published(tmp_path: Path) -> None:
    (tmp_path / "old dir").mkdir()
    (tmp_path / "new").mkdir()
    (tmp_path / "old dir" / "page.md").write_text("[self](page.md)\n", encoding="utf-8")
    (tmp_path / "new" / "page.md").write_text("# Published\n", encoding="utf-8")
    (tmp_path / "unrelated.md").write_text("[other](absent.md)\n", encoding="utf-8")
    assert scan_move_inbound_pages(tmp_path, "old dir/page.md") == ()

    late = tmp_path / "new" / "late.md"
    body = "[one][ref]\n[two][ref]\n\n[ref]: ../old%20dir/page.md?x=1#part\n"
    late.write_text(body, encoding="utf-8")
    assert scan_move_inbound_pages(tmp_path, "old dir/page.md") == ("new/late.md",)
    assert late.read_text(encoding="utf-8") == body


@pytest.mark.parametrize("kind", ["symlink", "unsupported", "unparseable"])
def test_scan_refuses_ambiguous_pages(tmp_path: Path, kind: str) -> None:
    (tmp_path / "source.md").write_text("# source\n", encoding="utf-8")
    candidate = tmp_path / "late.md"
    code = "wiki.move_link_unverified"
    if kind == "symlink":
        (tmp_path / "alias.md").symlink_to(tmp_path / "source.md")
        candidate.write_text("[alias](alias.md)\n", encoding="utf-8")
    elif kind == "unsupported":
        candidate.write_text("[alias](dir%2F..%2Fsource.md)\n", encoding="utf-8")
    else:
        candidate.write_text("看 [x](a\\.md)。\n", encoding="utf-8")
        code = "wiki.source_unparseable"
    with pytest.raises(DraftError, match=code) as error:
        scan_move_inbound_pages(tmp_path, "source.md")
    assert error.value.paths == (Path("late.md"),)
