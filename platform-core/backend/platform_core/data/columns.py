"""Column helpers and generated CHECKs (M1 §2.5; DSC §1.8–§1.13). Built: TEXT, CODE, DECIMAL, ENUM, REF, live unique.

A helper returns ``mapped_column(...)`` with ``info={"kind": ..., "checks": ((name, sql), ...)}``. The data Base
turns each check into ``CheckConstraint`` after mapping; ``{c}`` in name and SQL is the column name, and the
naming convention makes the final name ``ck_<table>_<name>``.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import Boolean, Date, DateTime, Integer, Numeric, String, TypeDecorator, Uuid, text
from sqlalchemy.orm import mapped_column

from platform_core.records import FieldKind, canonical_decimal

CODE_PATTERN = r"^[A-Za-z0-9_.:-]+$"
MAX_CODE_LENGTH = 64


class NfcString(TypeDecorator[str]):
    """varchar(n); every bound value is normalised to NFC (DSC §1.10, D-42)."""

    impl = String
    cache_ok = True

    def process_bind_param(self, value: Any, dialect: Any) -> Any:
        return None if value is None else unicodedata.normalize("NFC", value)


class ExactDecimal(TypeDecorator[Decimal]):
    """numeric without a type modifier, written in minimal scale (DSC §1.9): PostgreSQL refuses a value that does not
    fit (the column's CHECKs) instead of rounding it."""

    impl = Numeric
    cache_ok = True

    def process_bind_param(self, value: Any, dialect: Any) -> Any:
        return None if value is None else Decimal(canonical_decimal(value))


def _sql_string(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


_BY_TYPE = ((Boolean, FieldKind.BOOL), (DateTime, FieldKind.INSTANT), (Date, FieldKind.DATE), (Integer, FieldKind.INT),
            (Numeric, FieldKind.DECIMAL), (String, FieldKind.TEXT), (Uuid, FieldKind.TEXT))


def field_kind(column: Any) -> FieldKind:
    """The column helper's declared kind; columns without one (mixins: ``active``, ``version``, audit stamps) by
    their SQL type. Anything else is a definition error, never a silent ``JSON``."""
    declared = column.info.get("kind")
    if declared is not None:
        return FieldKind(declared)
    t = column.type
    t = t.impl_instance if isinstance(t, TypeDecorator) else t
    for typ, kind in _BY_TYPE:
        if isinstance(t, typ):
            return kind
    raise TypeError(f"field.kind_unknown: {column.table.name}.{column.name} ({type(column.type).__name__})")


#: masked in every answer (CORE §4.4 *Field policy*): the value only through ``reveal``
MASKED = frozenset({"PERSONAL", "CONFIDENTIAL", "SECRET"})


def classified(column: Any, sensitivity: str, *, reveal: str | None) -> Any:
    """Marks a column helper's column PERSONAL, CONFIDENTIAL or SECRET. It is then masked in every answer (null, and
    named in ``_masked``); a holder of ``reveal`` reads it with ``POST …/reveal``. ``reveal=None``: never revealable.
    History keeps only that it changed; ``q`` never searches it, and no list default sorts or filters by it."""
    if str(sensitivity).upper() not in MASKED:
        raise TypeError(f"field.sensitivity_invalid: {sensitivity!r} (one of {', '.join(sorted(MASKED))})")
    column.column.info.update(sensitivity=str(sensitivity).upper(), reveal=reveal)
    return column


def is_masked(column: Any) -> bool:
    return str(column.info.get("sensitivity", "")).upper() in MASKED


def text_column(n: int, *, nullable: bool = True) -> Any:
    """TEXT: varchar(n), NFC on write."""
    if not isinstance(n, int) or n < 1:
        raise TypeError("field.length_missing: text_column(n) needs a positive length")
    return mapped_column(NfcString(n), nullable=nullable, info={"kind": FieldKind.TEXT})


def code_column(n: int = MAX_CODE_LENGTH, *, pattern: str | None = None, nullable: bool = True) -> Any:
    """CODE: varchar(n) COLLATE "C", n ≤ 64; generated ``<c>_pattern`` and ``<c>_nfc`` CHECKs."""
    if not isinstance(n, int) or not 1 <= n <= MAX_CODE_LENGTH:
        raise TypeError(f"field.length_invalid: code_column(n) takes 1..{MAX_CODE_LENGTH}")
    pattern = pattern or CODE_PATTERN
    checks = (("{c}_pattern", "{c} ~ " + _sql_string(pattern)),
              ("{c}_nfc", "{c} IS NFC NORMALIZED"))
    return mapped_column(NfcString(n, collation="C"), nullable=nullable,
                         info={"kind": FieldKind.CODE, "pattern": pattern, "checks": checks})


def decimal_column(precision: int, scale: int, *, positive: bool = False, nullable: bool = False) -> Any:
    """DECIMAL(p, s): the scale, range and canonical CHECKs of DSC §1.9; ``positive`` also refuses zero and less."""
    if not (isinstance(precision, int) and isinstance(scale, int) and 0 <= scale < precision <= 30):
        raise TypeError("field.precision_missing: decimal_column(p, s) needs 0 <= s < p <= 30")
    limit = "1" + "0" * (precision - scale)
    checks = (("{c}_scale", f"{{c}} = round({{c}}, {scale})"),
              ("{c}_range", f"{{c}} <> 'NaN'::numeric AND abs({{c}}) < {limit}::numeric"),
              ("{c}_canonical", "scale({c}) = scale(trim_scale({c}))"),
              *((("{c}_positive", "{c} > 0"),) if positive else ()))
    return mapped_column(ExactDecimal(), nullable=nullable, info={
        "kind": FieldKind.DECIMAL, "decimal": (precision, scale), "positive": positive, "checks": checks})


def enum_column(enum: type[StrEnum], *, default: StrEnum | None = None, nullable: bool = False) -> Any:
    """ENUM: varchar(32) COLLATE "C" with a ``<c>_value`` CHECK of the members. A new member is a new CHECK, so it
    needs a migration; a released value is never renamed."""
    values = tuple(m.value for m in enum)
    if not values or any(len(v) > 32 for v in values):
        raise TypeError("field.enum_invalid: enum_column takes a StrEnum whose values have at most 32 characters")
    if default is not None and not isinstance(default, enum):
        raise TypeError(f"field.enum_invalid: {default!r} is not a {enum.__name__}")
    members = ", ".join(_sql_string(v) for v in values)
    given = {} if default is None else {"default": default.value, "server_default": text(_sql_string(default.value))}
    return mapped_column(String(32, collation="C"), nullable=nullable, **given,
                         info={"kind": FieldKind.ENUM, "enum": values, "checks": (("{c}_value", f"{{c}} IN ({members})"),)})


def column_constraints(column: Any) -> dict[str, Any]:
    """The input limits a column implies, in JSON Schema words (``maxLength``, ``pattern``). The one source for
    the published request schemas and for the service's input check, so the two never differ."""
    out: dict[str, Any] = {}
    length = getattr(column.type, "length", None)
    if isinstance(length, int):
        out["maxLength"] = length
    if column.info.get("pattern"):
        out["pattern"] = column.info["pattern"]
    if column.info.get("decimal"):
        precision, scale = column.info["decimal"]
        fraction = rf"(\.[0-9]{{1,{scale}}})?" if scale else ""
        sign = "" if column.info.get("positive") else "-?"
        out["pattern"] = rf"^{sign}[0-9]{{1,{precision - scale}}}{fraction}$"
    return out


@dataclass(frozen=True)
class RefColumn:
    """Placeholder returned by ``ref_column``; the data Base replaces it by the FK column before mapping,
    because the column type is the target's key type (DSC §1.16)."""

    target: str
    nullable: bool
    root: bool = False  # a line's reference to its document: removed with it


def ref_column(target: str, *, nullable: bool = False) -> Any:
    """REF: FK to the target record type's key, ON DELETE RESTRICT, indexed."""
    if "." not in target:
        raise TypeError("ref.target_invalid: ref_column takes a record type key '<module>.<name>'")
    return RefColumn(target, nullable)


def root_column(target: str) -> Any:
    """A PART's reference to its root, ON DELETE CASCADE (DSC §1.16). It has no index of its own: the class declares
    ``UniqueConstraint("<root>_id", "line_no")``, which leads with it."""
    return RefColumn(ref_column(target).target, nullable=False, root=True)


@dataclass(frozen=True)
class LiveUnique:
    """Placeholder returned by ``live_unique``; the data Base makes a partial unique index whose predicate is
    the class's live condition: ``active`` (Deactivatable) and ``deleted_at IS NULL`` (SoftDelete)."""

    columns: tuple[str, ...]
    name: str | None


def live_unique(*columns: str, name: str | None = None) -> Any:
    if not columns:
        raise TypeError("live_unique needs at least one column")
    return LiveUnique(tuple(columns), name)
