import json
from pathlib import Path
from typing import cast

import pytest

from draft.diagnostic_codes import CheckCode
from draft.errors import DraftError
from draft.operations import PUBLIC_CHANGED_PATHS_KEY, acquire_lock, read_lock, recover
from tests.integration.support import write_raw_journal


def test_recover_retains_terminal_lock_on_unreadable_result_metadata(
    registered_draft: Path,
) -> None:
    root = registered_draft
    journal_path = write_raw_journal(root)
    operation_id = journal_path.parent.name
    acquire_lock(root, operation_id)
    journal = cast("dict[str, object]", json.loads(journal_path.read_bytes()))
    journal["metadata"] = {PUBLIC_CHANGED_PATHS_KEY: "incomplete-json"}
    journal_path.write_text(json.dumps(journal), encoding="utf-8")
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
