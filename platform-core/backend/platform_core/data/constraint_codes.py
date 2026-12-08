"""ConstraintCode and ConstraintCodes (CORE_DESIGN §4.2): DB constraint names to stable error codes."""

from __future__ import annotations

import logging
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, ClassVar

from sqlalchemy.exc import IntegrityError

from platform_core.kernel import BusinessError, Conflict, PlatformError
from platform_core.records import CatalogView

log = logging.getLogger("platform.data")

UNIQUE_VIOLATION = "23505"


@dataclass(frozen=True)
class ConstraintCode:
    key: str  # the stable error code, e.g. "crm.contact_type.code_taken"
    constraint: str  # its NAMING name, e.g. "uq_crm_contact_type_code"
    field: str | None = None  # the Python field the refusal is about (shown beside that field)
    definition_kind: ClassVar[str] = "constraint_code"

    def validate(self, catalog: CatalogView) -> list[str]:
        problems = []
        if "." not in self.key:
            problems.append(f"constraint_code.key_invalid: {self.key}")
        if not self.constraint:
            problems.append(f"constraint_code.constraint_missing: {self.key}")
        return problems


def _diag(exc: BaseException) -> tuple[str | None, str | None]:
    """(sqlstate, constraint name) from the DBAPI error or its driver cause."""
    sqlstate = constraint = None
    seen: list[Any] = [getattr(exc, "orig", None)]
    if seen[0] is not None:
        seen.append(getattr(seen[0], "__cause__", None))
    for err in seen:
        if err is None:
            continue
        sqlstate = sqlstate or getattr(err, "sqlstate", None) or getattr(err, "pgcode", None)
        constraint = constraint or getattr(err, "constraint_name", None)
        diag = getattr(err, "diag", None)
        if diag is not None:
            constraint = constraint or getattr(diag, "constraint_name", None)
    return sqlstate, constraint


class ConstraintCodes:
    def __init__(self, codes: Iterable[ConstraintCode] = ()):
        self._by_name: dict[str, ConstraintCode] = {}
        for c in codes:
            if c.constraint in self._by_name:
                raise ValueError(f"constraint {c.constraint} mapped twice")
            self._by_name[c.constraint] = c

    def code_for(self, constraint_name: str) -> str | None:
        found = self._by_name.get(constraint_name)
        return found.key if found else None

    def translate(self, exc: IntegrityError) -> PlatformError:
        """Unique -> 409, other constraints -> 422; unmapped -> 500 db.constraint_unmapped.
        Driver text and the constraint name never reach the client (the name is logged)."""
        sqlstate, name = _diag(exc)
        found = self._by_name.get(name) if name else None
        if found is None:
            log.error("unmapped constraint violation sqlstate=%s constraint=%s", sqlstate, name)
            return PlatformError("db.constraint_unmapped")
        if sqlstate == UNIQUE_VIOLATION:
            return Conflict(found.key, field=found.field)
        return BusinessError(found.key, field=found.field)
