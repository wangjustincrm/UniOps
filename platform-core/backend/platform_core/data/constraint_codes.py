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
NOT_NULL_VIOLATION = "23502"
CHECK_VIOLATION = "23514"
# Platform-generated CHECKs ``ck_<table>_<column>_<suffix>`` map without a ConstraintCode (M1 §2.6 check_models).
GENERATED_CHECKS = {"range": "field.out_of_range", "scale": "field.out_of_range", "canonical": "field.not_canonical",
                    "values": "field.value_unknown", "nfc": "field.not_normalized", "pattern": "field.invalid",
                    "format": "field.invalid", "scheme": "field.invalid", "len": "field.too_long",
                    "zone_pair": "field.zone_missing"}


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
    sqlstate, constraint, _, _ = _diag_full(exc)
    return sqlstate, constraint


def _diag_full(exc: BaseException) -> tuple[str | None, str | None, str | None, str | None]:
    """(sqlstate, constraint, table, column) from the DBAPI error or its driver cause."""
    sqlstate = constraint = table = column = None
    seen: list[Any] = [getattr(exc, "orig", None)]
    if seen[0] is not None:
        seen.append(getattr(seen[0], "__cause__", None))
    for err in seen:
        if err is None:
            continue
        sqlstate = sqlstate or getattr(err, "sqlstate", None) or getattr(err, "pgcode", None)
        constraint = constraint or getattr(err, "constraint_name", None)
        table = table or getattr(err, "table_name", None)
        column = column or getattr(err, "column_name", None)
        diag = getattr(err, "diag", None)
        if diag is not None:
            constraint = constraint or getattr(diag, "constraint_name", None)
    return sqlstate, constraint, table, column


def generated_check(constraint: str | None, table: str | None) -> tuple[str, str] | None:
    """(code, column) for a platform-generated CHECK of ``table``; None otherwise."""
    prefix = f"ck_{table}_"
    if not constraint or not table or not constraint.startswith(prefix):
        return None
    rest = constraint[len(prefix):]
    for suffix in sorted(GENERATED_CHECKS, key=len, reverse=True):
        if rest.endswith("_" + suffix) and len(rest) > len(suffix) + 1:
            return GENERATED_CHECKS[suffix], rest[: -len(suffix) - 1]
    return None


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
        """Unique -> 409, other constraints -> 422; NOT NULL -> 422 field.required; a platform-generated CHECK ->
        its field code (422); unmapped -> 500 db.constraint_unmapped.
        Driver text and the constraint name never reach the client (the name is logged)."""
        sqlstate, name, table, column = _diag_full(exc)
        found = self._by_name.get(name) if name else None
        if found is None and sqlstate == NOT_NULL_VIOLATION and column:
            return BusinessError("field.required", field=column)
        if found is None and sqlstate == CHECK_VIOLATION and (gen := generated_check(name, table)) is not None:
            return BusinessError(gen[0], field=gen[1])
        if found is None:
            log.error("unmapped constraint violation sqlstate=%s constraint=%s", sqlstate, name)
            return PlatformError("db.constraint_unmapped")
        if sqlstate == UNIQUE_VIOLATION:
            return Conflict(found.key, field=found.field)
        return BusinessError(found.key, field=found.field)
