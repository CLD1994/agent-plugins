"""查找依据的纯解析，不以模糊输入选择某个 Wiki 或条目。"""

from __future__ import annotations

import json

import pytest

from draft.errors import DraftError
from draft.plugin_host.handoff_receipts import HandoffLookup, ReceiptCode, parse_handoff_lookup


def valid_lookup() -> dict[str, str]:
    return {
        "wiki_id": "a" * 64,
        "trash_id": "b" * 32,
        "package_sha256": "c" * 64,
        "payload_sha256": "d" * 64,
    }


def test_lookup_preserves_all_four_bindings() -> None:
    assert parse_handoff_lookup(json.dumps(valid_lookup())) == HandoffLookup(
        "a" * 64, "b" * 32, "c" * 64, "d" * 64
    )


@pytest.mark.parametrize("value", ["null", "[]", "{}", "{", '{"trash_id":"a","trash_id":"b"}'])
def test_invalid_lookup_shape_is_rejected(value: str) -> None:
    with pytest.raises(DraftError) as raised:
        parse_handoff_lookup(value)
    assert raised.value.code == ReceiptCode.LOOKUP_INVALID


@pytest.mark.parametrize("key", ["wiki_id", "trash_id", "package_sha256", "payload_sha256"])
@pytest.mark.parametrize("value", [None, 12, "", "ABC", "../item"])
def test_invalid_binding_is_not_coerced(key: str, value: object) -> None:
    with pytest.raises(DraftError) as raised:
        parse_handoff_lookup(json.dumps({**valid_lookup(), key: value}))
    assert raised.value.code == ReceiptCode.LOOKUP_INVALID


def test_extra_lookup_fields_do_not_change_the_selected_entry() -> None:
    with pytest.raises(DraftError) as raised:
        parse_handoff_lookup(json.dumps({**valid_lookup(), "plugin_id": "a-plugin"}))
    assert raised.value.code == ReceiptCode.LOOKUP_INVALID
