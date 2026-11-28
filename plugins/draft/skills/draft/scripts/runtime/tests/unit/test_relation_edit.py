from __future__ import annotations

from pathlib import Path

from draft.markdown import parse_page
from draft.page_metadata import (
    append_machine_relation,
    remove_machine_relation,
)
from draft.vocabulary import RelationCode

PAGE = "# 标题\n\n> 状态：`待讨论`\n>\n> 父主题：[根](../index.md)\n\n正文。\n"


def test_append_machine_relation_inserts_only_the_requested_line() -> None:
    result = append_machine_relation(
        PAGE, RelationCode.DEPENDS_ON, Path("pages/b.md"), source=Path("pages/a.md")
    )

    assert result == PAGE.replace(
        "> 父主题：[根](../index.md)\n",
        "> 父主题：[根](../index.md)\n> 依赖：[依赖](b.md)\n",
        1,
    )
    parsed = parse_page(Path("pages/a.md"), result)
    assert [(r.code, r.link.destination) for r in parsed.relations] == [
        (RelationCode.PARENT, "../index.md"),
        (RelationCode.DEPENDS_ON, "b.md"),
    ]


def test_remove_machine_relation_removes_only_target_line() -> None:
    text = PAGE.replace(
        "> 父主题：[根](../index.md)",
        "> 父主题：[根](../index.md)\n>\n> 依赖：[甲](a.md)\n>\n> 依赖：[乙](b.md)",
    ).replace("正文。", "正文仍然见 [甲](a.md)。")

    result = remove_machine_relation(
        text, RelationCode.DEPENDS_ON, Path("pages/a.md"), source=Path("pages/a.md")
    )

    assert result == text.replace("> 依赖：[甲](a.md)\n", "", 1)
    parsed = parse_page(Path("pages/a.md"), result)
    assert [(r.code, r.link.destination) for r in parsed.relations] == [
        (RelationCode.PARENT, "../index.md"),
        (RelationCode.DEPENDS_ON, "b.md"),
    ]


def test_remove_missing_machine_relation_preserves_text() -> None:
    text = PAGE.replace("正文。", "见 [甲](a.md)。")

    assert (
        remove_machine_relation(
            text, RelationCode.DEPENDS_ON, Path("pages/a.md"), source=Path("pages/a.md")
        )
        == text
    )
