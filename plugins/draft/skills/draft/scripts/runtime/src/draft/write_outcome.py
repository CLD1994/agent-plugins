"""Per-request evidence for a managed page mutation; never a recovery authority."""

from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar
from enum import StrEnum


class WriteOutcome(StrEnum):
    NOT_WRITTEN = "not_written"
    UNCONFIRMED = "unconfirmed"


_attempt: ContextVar[WriteOutcome | None] = ContextVar("page_write_outcome", default=None)


@contextmanager
def observe_page_write(enabled: bool) -> Generator[None, None, None]:
    """Only track the command itself, not earlier lifecycle effects or another request."""
    token = _attempt.set(WriteOutcome.NOT_WRITTEN if enabled else None)
    try:
        yield
    finally:
        _attempt.reset(token)


def potential_page_write() -> None:
    """Publish may have changed user-visible files even when the filesystem raises."""
    if _attempt.get() is not None:
        _attempt.set(WriteOutcome.UNCONFIRMED)


def page_write_outcome() -> WriteOutcome | None:
    return _attempt.get()
