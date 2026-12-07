"""ExecutionContext and Origin (CORE_DESIGN §4.0): one ambient context per request, job or outbox run."""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from enum import StrEnum

from .actor import Actor
from .clock import Clock, Locale
from .errors import PlatformError


class Origin(StrEnum):
    REQUEST = "request"
    JOB = "job"
    OUTBOX = "outbox"
    CLI = "cli"
    TEST = "test"


_CORRELATION = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def new_correlation_id() -> str:
    return uuid.uuid4().hex


def accept_correlation_id(value: str | None) -> str:
    """An inbound id is kept only if it is <= 64 chars of [A-Za-z0-9._-]; otherwise it is replaced."""
    if value and _CORRELATION.match(value):
        return value
    return new_correlation_id()


_current: ContextVar["ExecutionContext | None"] = ContextVar("platform_execution_context", default=None)


@dataclass(frozen=True)
class ExecutionContext:
    actor: Actor
    correlation_id: str
    causation_id: str | None
    clock: Clock
    locale: Locale
    origin: Origin

    def __post_init__(self) -> None:
        if not _CORRELATION.match(self.correlation_id):
            raise ValueError("invalid correlation_id")

    @classmethod
    def current(cls) -> "ExecutionContext":
        ctx = _current.get()
        if ctx is None:
            raise PlatformError("context.missing")
        return ctx

    @classmethod
    def current_or_none(cls) -> "ExecutionContext | None":
        return _current.get()

    def derive(self, *, actor: Actor | None = None, origin: Origin | None = None,
               causation_id: str | None = None) -> "ExecutionContext":
        return replace(self, actor=actor or self.actor, origin=origin or self.origin,
                       causation_id=causation_id if causation_id is not None else self.causation_id)


@contextmanager
def bind_context(ctx: ExecutionContext) -> Iterator[ExecutionContext]:
    """Set the ambient context; always reset in finally. The context holds no UoW."""
    token = _current.set(ctx)
    try:
        yield ctx
    finally:
        _current.reset(token)
