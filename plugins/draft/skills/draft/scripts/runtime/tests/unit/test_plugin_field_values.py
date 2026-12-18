from pathlib import PurePosixPath

import pytest

from draft.plugin_field_values import (
    parse_plugin_field_value,
    remap_plugin_field_value,
    serialize_plugin_field_value,
)


def test_only_marked_reference_is_remapped_in_nested_plugin_value() -> None:
    source = {
        "relations": [
            {"target": {"$page": "pages/原页.md"}, "note": "pages/原页.md"},
            {"target": {"$page": "pages/other.md"}},
        ],
        "enabled": True,
    }
    value = parse_plugin_field_value(source)
    assert serialize_plugin_field_value(value) == source
    updated = remap_plugin_field_value(
        value, {PurePosixPath("pages/原页.md"): PurePosixPath("pages/new.md")}
    )
    assert serialize_plugin_field_value(updated) == {
        "relations": [
            {"target": {"$page": "pages/new.md"}, "note": "pages/原页.md"},
            {"target": {"$page": "pages/other.md"}},
        ],
        "enabled": True,
    }
    assert serialize_plugin_field_value(value) == source


@pytest.mark.parametrize(
    "invalid",
    [
        {"$page": "pages/a.md", "label": "A"},
        {"$page": 12},
        {"$page": "pages/../escape.md"},
        {"$page": "pages//a.md"},
        {"$page": "pages/index.md"},
        {"$page": "pages/a.md#heading"},
        {"$page": ".draft/private.md"},
        {"$page": "/pages/a.md"},
        {1: "invalid key"},
        float("nan"),
    ],
)
def test_plugin_field_rejects_ambiguous_or_invalid_references(invalid: object) -> None:
    with pytest.raises(ValueError):
        parse_plugin_field_value(invalid)
