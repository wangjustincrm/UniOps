"""IntegrityReads (CORE_DESIGN §4.2, §4.4 Integrity reads): unfiltered, counts and bools only."""

from __future__ import annotations

from typing import Any

from sqlalchemy import Delete, Insert, Select, Update, func, select

from platform_core.kernel import PlatformError

from .markers import integrity_options


class IntegrityReads:
    def __init__(self, uow: Any, reason: str):  # the UnitOfWork (no import: uow imports this module)
        if not reason:
            raise ValueError("integrity() needs a reason")
        self._uow = uow
        self.reason = reason

    def _options(self) -> dict[str, Any]:
        return integrity_options(self.reason)  # carries the module-private token; a bare option is refused

    async def exists(self, stmt: Select) -> bool:
        self._uow._usable()
        if not isinstance(stmt, Select):
            raise PlatformError("uow.integrity_statement")
        result = await self._uow.session.execute(select(stmt.exists()).execution_options(**self._options()))
        return bool(result.scalar())

    async def count(self, stmt: Select) -> int:
        self._uow._usable()
        if not isinstance(stmt, Select):
            raise PlatformError("uow.integrity_statement")
        q = select(func.count()).select_from(stmt.subquery())
        result = await self._uow.session.execute(q.execution_options(**self._options()))
        return int(result.scalar_one())

    async def execute(self, dml: Any) -> int:
        """Insert/Update/Delete constructs only (no text(), whose kind cannot be verified), never RETURNING;
        returns the row count."""
        self._uow._usable()
        if not isinstance(dml, (Insert, Update, Delete)) or dml._returning:
            raise PlatformError("uow.integrity_statement")
        result = await self._uow.session.execute(dml.execution_options(**self._options()))
        if getattr(result, "returns_rows", False):
            result.close()
            raise PlatformError("uow.integrity_statement")
        return int(result.rowcount)
