"""Column helpers and generated CHECKs (M1 §2.5; DSC §1.8–§1.13). Stage-1 subset: TEXT, CODE, REF, live unique.

A helper returns ``mapped_column(...)`` with ``info={"kind": ..., "checks": ((name, sql), ...)}``. The data Base
turns each check into ``CheckConstraint`` after mapping; ``{c}`` in name and SQL is the column name, and the
naming convention makes the final name ``ck_<table>_<name>``.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from typing import Any

from sqlalchemy import String, TypeDecorator
from sqlalchemy.orm import mapped_column

from platform_core.records import FieldKind

CODE_PATTERN = r"^[A-Za-z0-9_.:-]+$"
MAX_CODE_LENGTH = 64


class NfcString(TypeDecorator[str]):
    """varchar(n); every bound value is normalised to NFC (DSC §1.10, D-42)."""

    impl = String
    cache_ok = True

    def process_bind_param(self, value: Any, dialect: Any) -> Any:
        return None if value is None else unicodedata.normalize("NFC", value)


def _sql_string(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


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


def column_constraints(column: Any) -> dict[str, Any]:
    """The input limits a column implies, in JSON Schema words (``maxLength``, ``pattern``). The one source for
    the published request schemas and for the service's input check, so the two never differ."""
    out: dict[str, Any] = {}
    length = getattr(column.type, "length", None)
    if isinstance(length, int):
        out["maxLength"] = length
    if column.info.get("pattern"):
        out["pattern"] = column.info["pattern"]
    return out


@dataclass(frozen=True)
class RefColumn:
    """Placeholder returned by ``ref_column``; the data Base replaces it by the FK column before mapping,
    because the column type is the target's key type (DSC §1.16)."""

    target: str
    nullable: bool


def ref_column(target: str, *, nullable: bool = False) -> Any:
    """REF: FK to the target record type's key, ON DELETE RESTRICT, indexed."""
    if "." not in target:
        raise TypeError("ref.target_invalid: ref_column takes a record type key '<module>.<name>'")
    return RefColumn(target, nullable)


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
