"""Turning a data filter off for one block (CORE_DESIGN §4.4a; M1 §2.7), and the domain service base.

``async with data_filter.disable(uow, SoftDelete, reason="restore screen", require="x.restore"):`` shows soft-deleted
rows inside the block only. Every disable needs a reason; an audited filter (both platform filters are) also needs a
permission the actor holds, and leaves one audit row (denied or success). Turning off ``Scoped`` (the read side of
row scope) is a security event. Writes are still checked against the write scope inside the block, and the
integrity rules (append-only, versions, raw-SQL refusal) are never filters.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from platform_core.data import SCOPE_FILTER, Scoped, SoftDelete, UnitOfWork, claim_suspension_token
from platform_core.kernel import BusinessError, PermissionDenied, PlatformError
from platform_core.records import AuditEntry

MAX_REASON = 2000


class DataFilters:
    """Holds the suspension token; ``data_filter`` below is the only instance."""

    def __init__(self) -> None:
        self._token = claim_suspension_token()

    @staticmethod
    def _name(f: type | str) -> str:
        if f is SoftDelete:
            return "platform.soft_delete"
        if f is Scoped:
            return SCOPE_FILTER
        if isinstance(f, str):
            return f
        raise BusinessError("filter.unknown", {"filter": getattr(f, "__name__", str(f))})

    def is_enabled(self, uow: UnitOfWork, f: type | str) -> bool:
        return self._name(f) in uow.filter_state.active()

    @asynccontextmanager
    async def disable(self, uow: UnitOfWork, *filters: type | str, reason: str,
                      require: str | None = None) -> AsyncIterator[None]:
        names = [self._name(f) for f in filters]
        if not names:
            raise BusinessError("filter.unknown", {"filter": ""})
        for n in names:
            if n not in uow.filter_state.attached:
                raise BusinessError("filter.unknown", {"filter": n})
        text = (reason or "").strip()
        if not 1 <= len(text) <= MAX_REASON:
            raise BusinessError("filter.reason_required")
        defs = {d.name: d for d in uow.factory.data_filters.defs}
        audited = [n for n in names if n == SCOPE_FILTER or defs[n].audited]
        joined = ",".join(names)
        if audited:
            if not require:
                raise PlatformError("filter.permission_required")
            keys = {require, *(defs[n].disable_permission for n in audited if n in defs and defs[n].disable_permission)}
            for key in sorted(keys):
                if not await uow.permissions.has(uow, key):
                    await uow.permissions.denied(uow, "data_filter.disable", {"filters": joined})  # survives rollback
                    raise PermissionDenied("filter.disable_denied")
            uow.items["audit"].append(AuditEntry(
                "data_filter.disable", None, "success", {"filters": joined, "reason": text},
                security_kind="scope_bypass" if SCOPE_FILTER in names else None))
        uow.filter_state.suspend(names, token=self._token)
        try:
            yield
        finally:
            uow.filter_state.resume(names, token=self._token)


data_filter = DataFilters()


class DomainService:
    """Rules that span several aggregates of ONE module (ABP ``DomainService``): built on repositories, no
    permission checks, no DTOs, never commits. The application service calls it inside its unit of work."""

    def __init__(self, uow: UnitOfWork) -> None:
        self.uow = uow

    @property
    def now(self) -> Any:
        return self.uow.now


__all__ = ["DataFilters", "DomainService", "data_filter"]
