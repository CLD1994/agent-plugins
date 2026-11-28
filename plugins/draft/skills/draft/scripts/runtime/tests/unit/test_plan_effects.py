from __future__ import annotations

from pathlib import Path

import pytest

from draft.plan_effects import (
    PlanAction,
    PlanEffect,
    public_changed_paths,
)


@pytest.mark.parametrize(
    "path,from_path,to_path",
    [
        pytest.param(None, None, Path("b.md"), id="missing-source"),
        pytest.param(None, Path("a.md"), None, id="missing-destination"),
        pytest.param(Path("a.md"), Path("a.md"), Path("b.md"), id="unexpected-single-path"),
    ],
)
def test_move_rejects_incomplete_or_mixed_endpoints(
    path: Path | None, from_path: Path | None, to_path: Path | None
) -> None:
    with pytest.raises(ValueError):
        PlanEffect(action=PlanAction.MOVE, path=path, from_path=from_path, to_path=to_path)


@pytest.mark.parametrize("action", [PlanAction.CREATE, PlanAction.MODIFY, PlanAction.REMOVE])
@pytest.mark.parametrize(
    "path,from_path,to_path",
    [
        pytest.param(None, None, None, id="missing-path"),
        pytest.param(Path("a.md"), Path("a.md"), None, id="unexpected-source"),
        pytest.param(Path("a.md"), None, Path("b.md"), id="unexpected-destination"),
    ],
)
def test_single_path_action_rejects_missing_path_or_move_fields(
    action: PlanAction, path: Path | None, from_path: Path | None, to_path: Path | None
) -> None:
    with pytest.raises(ValueError):
        PlanEffect(action=action, path=path, from_path=from_path, to_path=to_path)


def test_public_changed_paths_is_empty_without_effects() -> None:
    assert public_changed_paths(()) == ()


def test_public_changed_paths_deduplicates_in_order() -> None:
    effects = (
        PlanEffect(action=PlanAction.CREATE, path=Path("pages/a.md")),
        PlanEffect(
            action=PlanAction.MOVE, from_path=Path("pages/b.md"), to_path=Path("pages/c.md")
        ),
        PlanEffect(action=PlanAction.MODIFY, path=Path("pages/a.md")),
        PlanEffect(action=PlanAction.REMOVE, path=Path("pages/b.md")),
    )
    assert public_changed_paths(effects) == (
        Path("pages/a.md"),
        Path("pages/b.md"),
        Path("pages/c.md"),
    )
