from __future__ import annotations

from pathlib import Path

import pytest

from draft.errors import DraftError
from draft.markdown import parse_page
from draft.page_metadata import replace_status
from draft.vocabulary import StatusCode

PAGE = "# 标题\n\n> 状态：`待讨论`\n>\n> 父主题：[根](../index.md)\n\n正文。\n"


@pytest.mark.parametrize(
    ("initial", "code", "note", "expected_status", "expected_note"),
    [
        ("待讨论", StatusCode.CONFIRMED, None, "已确认", None),
        ("待讨论", StatusCode.SUPERSEDED, "旧方案", "已取代：旧方案", "旧方案"),
        ("已关闭：历史记录", StatusCode.PENDING, None, "待讨论：历史记录", "历史记录"),
        ("已关闭：历史记录", StatusCode.PENDING, "", "待讨论", None),
        ("已关闭：历史记录", StatusCode.CLOSED, None, "已关闭：历史记录", "历史记录"),
    ],
    ids=["change", "set-note", "keep-note", "clear-note", "idempotent"],
)
def test_replace_status_edits_only_the_machine_value(
    initial: str,
    code: StatusCode,
    note: str | None,
    expected_status: str,
    expected_note: str | None,
) -> None:
    body = f"正文中也提到 `{initial}`。"
    before = PAGE.replace("`待讨论`", f"`{initial}`").replace("正文。", body)

    result = replace_status(before, code, note)

    assert result == before.replace(f"> 状态：`{initial}`", f"> 状态：`{expected_status}`", 1)
    parsed = parse_page(Path("pages/a.md"), result)
    assert parsed.status.code is code
    assert parsed.status.explanation == expected_note


@pytest.mark.parametrize(
    "note",
    ["换行\n标题", "回车\r标题", "制表\t符", "不可见\u200b字符"],
    ids=["line-feed", "carriage-return", "tab", "format-character"],
)
def test_replace_status_rejects_control_chars_in_explanation(note: str) -> None:
    with pytest.raises(DraftError) as caught:
        replace_status(PAGE, StatusCode.CONFIRMED, note)

    assert caught.value.code == "status.invalid_note"
