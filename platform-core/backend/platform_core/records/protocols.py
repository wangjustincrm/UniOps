"""Types lower layers name and higher layers implement (CORE_DESIGN §4.1). Pure protocols or data."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, ClassVar, Literal, Protocol, runtime_checkable

from platform_core.kernel import ExecutionContext, Primitive

from .refs import RecordRef


@runtime_checkable
class Definition(Protocol):
    """Anything a module contributes besides records; validate() runs at install step 3."""

    definition_kind: ClassVar[str]
    key: str

    def validate(self, catalog: "CatalogView") -> list[str]: ...


@runtime_checkable
class CatalogView(Protocol):
    def record_type(self, key: str) -> Any: ...

    def definitions(self, kind: str) -> Mapping[str, "Definition"]: ...


class UowView(Protocol):
    """What a hook sees. ``items`` holds append-only lists only; a non-list value raises."""

    session: Any
    ctx: ExecutionContext
    now: datetime
    items: Mapping[str, list[Any]]

    def unread(self, key: str, hook: "SessionHook") -> list[Any]: ...


@runtime_checkable
class SessionHook(Protocol):
    """Run by data (L2), implemented at any rank.

    Ranks: 10-40 sync before_flush · 50 sync after_flush accumulators · 60-70 async before_commit ·
    90 after_commit hints. after_rollback never does business writes.
    """

    name: str
    rank: int
    consumes: tuple[str, ...]

    def before_flush(self, uow: UowView) -> None: ...

    def after_flush(self, uow: UowView) -> None: ...

    async def before_commit(self, uow: UowView) -> None: ...

    def after_commit(self, uow: UowView) -> None: ...

    def after_rollback(self, uow: UowView) -> None: ...


@runtime_checkable
class StatementFilter(Protocol):
    """Run by the UoW (L2) on every execute, implemented by access (L4).

    ``apply`` returns the narrowed statement or raises (fail closed). It must skip a statement whose
    options carry ``platform_integrity`` (L2 integrity reads).
    """

    name: str

    def apply(self, stmt: Any, uow: UowView, options: Mapping[str, Any]) -> Any: ...


class SeedContributor(Protocol):
    key: str

    async def seed(self, uow: UowView) -> None: ...


@dataclass(frozen=True)
class AuditEntry:
    action: str
    ref: RecordRef | None
    result: Literal["success", "failed", "denied"]
    safe: Mapping[str, Primitive] = field(default_factory=dict)
    security_kind: str | None = None


@dataclass(frozen=True)
class JobRequest:
    key: str
    payload: Mapping[str, Any]
    dedupe_key: str | None = None
    run_at: datetime | None = None
