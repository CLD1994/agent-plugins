"""CLI-only tests; the write adapter never writes real notes."""

import json
import sys
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType

import pytest

from draft.cli import main
from draft.diagnostic_codes import CheckCode
from draft.errors import DraftError


@dataclass(frozen=True)
class _Outcome:
    status: str
    source: str | None = None
    destination: str | None = None


def _backend(monkeypatch: pytest.MonkeyPatch, **methods: object) -> None:
    stub = ModuleType("draft.wiki_move_apply")
    for name, fn in methods.items():
        setattr(stub, name, fn)
    monkeypatch.setitem(sys.modules, stub.__name__, stub)


@pytest.mark.parametrize(
    ("command", "operands", "outcome"),
    [
        ("move", ("a.md", "sub/b.md"), _Outcome("completed", "a.md", "sub/b.md")),
        ("move-recover", (), _Outcome("no_pending")),
    ],
)
def test_wiki_write_uses_explicit_root_and_result_type(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    command: str,
    operands: tuple[str, ...],
    outcome: _Outcome,
) -> None:
    def run(root: Path, *actual: str) -> _Outcome:
        assert root == tmp_path / "wiki"
        assert actual == operands
        return outcome

    _backend(monkeypatch, apply_move=run, recover_move=run)
    assert (
        main(
            ["wiki", command, "wiki", *operands, "--json"],
            environ={"DRAFT_ROOT": str(tmp_path / "elsewhere")},
            get_cwd=lambda: tmp_path,
        )
        == 0
    )
    captured = capsys.readouterr()
    assert captured.err == ""
    assert json.loads(captured.out) == {
        "result_type": f"wiki.{command}",
        "ok": True,
        "status": outcome.status,
        "source": outcome.source,
        "destination": outcome.destination,
    }


@pytest.mark.parametrize(
    ("error", "code", "exit_code"),
    [
        (
            DraftError(CheckCode.OPERATION_RECOVERY_REQUIRED.value, Path("a.md")),
            CheckCode.OPERATION_RECOVERY_REQUIRED.value,
            3,
        ),
        (OSError("read failure"), "runtime.os_error", 4),
    ],
)
def test_wiki_recover_reports_backend_error(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    error: Exception,
    code: str,
    exit_code: int,
) -> None:
    def recover(_root: Path) -> _Outcome:
        raise error

    _backend(monkeypatch, apply_move=recover, recover_move=recover)
    assert main(["wiki", "move-recover", ".", "--json"]) == exit_code
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is False
    assert payload["error"]["code"] == code
    if isinstance(error, DraftError):
        assert payload["error"]["paths"] == ["a.md"]
