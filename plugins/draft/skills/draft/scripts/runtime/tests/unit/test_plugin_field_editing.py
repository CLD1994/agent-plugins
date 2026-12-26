from pathlib import Path

import pytest

from draft.frontmatter import parse_frontmatter, write_frontmatter_plugin_fields

_PAGE = Path("pages/a.md")
_OWNER = "ed25519:" + "a" * 64 + "/relations"
_OTHER = "ed25519:" + "b" * 64 + "/notes"
_HEADER = '---\r\nstatus: proposed\r\nnote: "核心说明"\r\nparent: "index.md"\r\n'
_BODY = "---\r\n# 页面\n\n正文保持原样。  \r\n"


def test_plugin_edit_does_not_reserialize_core_fields_or_another_owner() -> None:
    original = (
        _HEADER + "plugins:\r\n"
        f'  "{_OWNER}":\r\n'
        '    old: ["留着", true]\r\n'
        f'  "{_OTHER}":\r\n'
        '    note: "不动"\r\n' + _BODY
    )
    result = write_frontmatter_plugin_fields(
        original, _PAGE, _OWNER, {"peer": {"$page": "pages/b.md"}}
    )
    assert result == original.replace(
        'old: ["留着", true]',
        '{"old": ["留着", true], "peer": {"$page": "pages/b.md"}}',
    )
    assert (
        write_frontmatter_plugin_fields(result, _PAGE, _OWNER, {"peer": {"$page": "pages/b.md"}})
        == result
    )
    parsed = parse_frontmatter(result, _PAGE)
    assert parsed.metadata is not None and parsed.metadata.plugin_fields is not None
    assert parsed.metadata.plugin_fields.references[0].target == Path("pages/b.md")


@pytest.mark.parametrize("existing", ["absent", "block", "flow"])
def test_an_owner_can_be_added_without_touching_unrelated_source(existing: str) -> None:
    prefix = {
        "absent": "",
        "block": f'plugins:\r\n  "{_OTHER}": {{note: "不动"}}\r\n',
        "flow": f'plugins: {{"{_OTHER}": {{note: "不动"}}}}\r\n',
    }[existing]
    original = _HEADER + prefix + _BODY
    result = write_frontmatter_plugin_fields(original, _PAGE, _OWNER, {"count": 2})
    assert result.startswith(_HEADER) and result.endswith(_BODY)
    if existing != "absent":
        assert f'"{_OTHER}": {{note: "不动"}}' in result
    parsed = parse_frontmatter(result, _PAGE)
    assert parsed.metadata is not None and parsed.metadata.plugin_fields is not None
    assert parsed.metadata.plugin_fields.owners[_OWNER]["count"] == 2
    assert (_OTHER in parsed.metadata.plugin_fields.owners) is (existing != "absent")


def test_a_short_display_name_is_not_a_plugin_owner() -> None:
    with pytest.raises(ValueError, match="full plugin identity"):
        write_frontmatter_plugin_fields(_HEADER + _BODY, _PAGE, "relations", {"count": 2})


def test_boolean_and_number_are_distinct_plugin_values() -> None:
    original = write_frontmatter_plugin_fields(_HEADER + _BODY, _PAGE, _OWNER, {"value": True})
    changed = write_frontmatter_plugin_fields(original, _PAGE, _OWNER, {"value": 1})
    assert '"value": 1' in changed and changed != original
