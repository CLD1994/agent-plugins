"""Classify a plain Wiki move snapshot before any recovery write."""

from dataclasses import dataclass
from enum import Enum, auto


class IntentState(Enum):
    ABSENT = auto()
    ACCEPTED = auto()
    INVALID = auto()


class SourceState(Enum):
    BEFORE = auto()
    MISSING = auto()
    UNKNOWN = auto()


class DestinationState(Enum):
    ABSENT = auto()
    PUBLISHED = auto()
    COMPLETED = auto()
    OTHER = auto()


class BacklinkState(Enum):
    BEFORE = auto()
    AFTER = auto()
    UNKNOWN = auto()


class RecoveryAction(Enum):
    NO_OPERATION = auto()
    PUBLISH = auto()
    RESUME = auto()
    CLEANUP = auto()
    BLOCKED = auto()


@dataclass(frozen=True)
class MoveObservation:
    intent: IntentState
    record_path: str
    source_path: str
    source: SourceState
    destination_path: str
    destination: DestinationState
    backlinks: tuple[tuple[str, BacklinkState], ...] = ()
    new_inbound_paths: tuple[str, ...] = ()
    unverified_paths: tuple[str, ...] = ()


@dataclass(frozen=True)
class RecoveryPlan:
    action: RecoveryAction
    pending_backlinks: tuple[str, ...] = ()
    conflicts: tuple[str, ...] = ()


def classify_recovery(observation: MoveObservation) -> RecoveryPlan:
    """Interpret verified observations; RESUME always requires a final recheck."""
    if observation.intent is IntentState.ABSENT:
        return RecoveryPlan(RecoveryAction.NO_OPERATION)
    if observation.intent is not IntentState.ACCEPTED:
        return RecoveryPlan(RecoveryAction.BLOCKED, conflicts=(observation.record_path,))

    conflicts = set(observation.unverified_paths) | set(observation.new_inbound_paths)
    pending: list[str] = []
    for path, state in observation.backlinks:
        if state is BacklinkState.BEFORE:
            pending.append(path)
        elif state is not BacklinkState.AFTER:
            conflicts.add(path)
    if observation.destination is DestinationState.OTHER:
        conflicts.add(observation.destination_path)

    if observation.source is SourceState.BEFORE:
        if observation.destination is DestinationState.COMPLETED:
            conflicts.add(observation.source_path)
        action = (
            RecoveryAction.PUBLISH
            if observation.destination is DestinationState.ABSENT
            else RecoveryAction.RESUME
        )
    elif observation.source is SourceState.MISSING:
        if observation.destination not in {DestinationState.PUBLISHED, DestinationState.COMPLETED}:
            conflicts.update((observation.source_path, observation.destination_path))
        conflicts.update(pending)
        action = RecoveryAction.CLEANUP
    else:
        conflicts.add(observation.source_path)
        action = RecoveryAction.BLOCKED

    if conflicts:
        return RecoveryPlan(RecoveryAction.BLOCKED, conflicts=tuple(sorted(conflicts)))
    return RecoveryPlan(action, tuple(pending))
