from __future__ import annotations

import pytest

from draft.vocabulary import (
    EditableRelationCode,
    RelationCode,
    StatusCode,
    relation_code,
    relation_label,
    status_code,
    status_label,
)


@pytest.mark.parametrize(
    ("code", "label"),
    [
        (StatusCode.PENDING, "待讨论"),
        (StatusCode.PROPOSED, "当前提案"),
        (StatusCode.CONFIRMED, "已确认"),
        (StatusCode.SUPERSEDED, "已取代"),
        (StatusCode.CLOSED, "已关闭"),
    ],
)
def test_supported_status_labels_can_be_read_and_written(code: StatusCode, label: str) -> None:
    assert status_label(code) == label
    assert status_code(label) is code


@pytest.mark.parametrize(
    ("code", "label"),
    [
        (RelationCode.PARENT, "父主题"),
        (RelationCode.DEPENDS_ON, "依赖"),
        (RelationCode.SUPERSEDES, "取代"),
        (RelationCode.SUPERSEDED_BY, "被取代"),
        (RelationCode.CHALLENGES, "质疑"),
        (RelationCode.CHALLENGED_BY, "被质疑"),
    ],
)
def test_supported_relation_labels_can_be_read_and_written(code: RelationCode, label: str) -> None:
    assert relation_label(code) == label
    assert relation_code(label) is code


def test_editable_relations_are_only_active_directions() -> None:
    assert tuple(EditableRelationCode) == (
        EditableRelationCode.DEPENDS_ON,
        EditableRelationCode.SUPERSEDES,
        EditableRelationCode.CHALLENGES,
    )


def test_unknown_status_label_is_rejected() -> None:
    with pytest.raises(ValueError):
        status_code("进行中")


def test_removed_relation_label_is_rejected() -> None:
    with pytest.raises(ValueError):
        relation_code("产出")
