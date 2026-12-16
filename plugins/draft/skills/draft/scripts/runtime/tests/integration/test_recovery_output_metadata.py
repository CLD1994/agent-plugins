import json
from pathlib import Path
from typing import cast

import pytest

from draft.diagnostic_codes import CheckCode
from draft.errors import DraftError
from draft.operations import (
    PUBLIC_CHANGED_PATHS_KEY,
    acquire_lock,
    read_journal,
    read_lock,
    recover,
)
from tests.integration.support import write_raw_journal


def _write_result_metadata(path: Path, raw: str, *, destination: Path | None = None) -> bytes:
    journal = cast("dict[str, object]", json.loads(path.read_bytes()))
    journal["metadata"] = {PUBLIC_CHANGED_PATHS_KEY: raw}
    payload = json.dumps(journal).encode()
    (destination or path).write_bytes(payload)
    return payload


@pytest.mark.parametrize(
    ("raw", "pending"),
    [
        pytest.param("incomplete-json", True, id="malformed-pending-journal"),
        pytest.param("not-json", False, id="malformed-final-journal"),
        pytest.param('{"a": 1}', False, id="object-instead-of-array"),
        pytest.param('"str"', False, id="string-instead-of-array"),
        pytest.param("42", False, id="number-instead-of-array"),
        pytest.param("[1]", False, id="number-member"),
        pytest.param('["conclusions.md", 2]', False, id="number-after-valid-member"),
        *(
            pytest.param(json.dumps(["conclusions.md", entry]), False, id=case_id)
            for entry, case_id in (
                ("/outside.md", "absolute-path"),
                ("/etc/passwd", "absolute-system-path"),
                ("../outside.md", "parent-path"),
                ("../secret.md", "parent-sensitive-looking-path"),
                (".draft/draft.json", "internal-path"),
                ("pages/../a.md", "nested-parent-path"),
                ("a/../../b.md", "multiple-parent-steps"),
            )
        ),
    ],
)
def test_read_journal_rejects_malformed_public_result_metadata(
    registered_draft: Path, raw: str, pending: bool
) -> None:
    current = write_raw_journal(registered_draft)
    committed = current.read_bytes()
    source = current.with_suffix(".json.pending") if pending else current
    valid_raw = "[]"
    _write_result_metadata(current, valid_raw, destination=source)
    assert read_journal(source).metadata == {PUBLIC_CHANGED_PATHS_KEY: valid_raw}

    payload = _write_result_metadata(current, raw, destination=source)

    with pytest.raises(DraftError) as caught:
        read_journal(source)

    assert caught.value.code == CheckCode.OPERATION_JOURNAL_CORRUPT.value
    assert caught.value.paths == (source,)
    assert source.read_bytes() == payload
    if pending:
        assert current.read_bytes() == committed


def test_recover_retains_terminal_lock_on_unreadable_result_metadata(
    registered_draft: Path,
) -> None:
    root = registered_draft
    journal_path = write_raw_journal(root)
    operation_id = journal_path.parent.name
    acquire_lock(root, operation_id)
    _write_result_metadata(journal_path, "incomplete-json")
    before = {
        path.relative_to(root): path.read_bytes() for path in root.rglob("*") if path.is_file()
    }

    with pytest.raises(DraftError) as caught:
        recover(root)

    assert caught.value.code == CheckCode.OPERATION_JOURNAL_CORRUPT.value
    assert caught.value.paths == (journal_path,)
    assert read_lock(root) == operation_id
    assert {
        path.relative_to(root): path.read_bytes() for path in root.rglob("*") if path.is_file()
    } == before
