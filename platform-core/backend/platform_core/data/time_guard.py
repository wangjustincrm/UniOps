"""Time guard (CORE_DESIGN §4.1 Time model): naive timestamp columns and zone-less date casts are refused."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from sqlalchemy import Date, DateTime, MetaData
from sqlalchemy.sql import visitors
from sqlalchemy.sql.elements import BindParameter, Cast, Extract
from sqlalchemy.sql.functions import FunctionElement

from platform_core.kernel import PlatformError


def naive_timestamp_columns(metadata: MetaData, *, local_datetime: Iterable[str] = ()) -> list[str]:
    """Problems "field.naive_timestamp: <table>.<column>" for every TIMESTAMP without time zone whose
    field is not declared LOCAL_DATETIME (``local_datetime`` holds "table.column" names)."""
    allowed = set(local_datetime)
    problems = []
    for table in metadata.sorted_tables:
        for col in table.columns:
            if isinstance(col.type, DateTime) and not col.type.timezone and f"{table.name}.{col.name}" not in allowed:
                problems.append(f"field.naive_timestamp: {table.name}.{col.name}")
    return problems


def _is_tz(expr: Any) -> bool:
    t = getattr(expr, "type", None)
    return isinstance(t, DateTime) and bool(t.timezone)


def _literal(expr: Any) -> str | None:
    value = getattr(expr, "value", None) if isinstance(expr, BindParameter) else None
    return str(value).lower() if value is not None else None


def check_zone_safe(stmt: Any) -> None:
    """Refuse ``CAST(timestamptz AS date)``, ``date(timestamptz)``, two-argument ``date_trunc(unit, timestamptz)``,
    ``extract``/``date_part`` of any field but epoch, and ``to_char(timestamptz, fmt)``: day, month and clock
    boundaries need the business zone (wrap the column in ``timezone(zone, col)`` first)."""
    for elem in visitors.iterate(stmt):
        if isinstance(elem, Cast) and isinstance(elem.type, Date) and not isinstance(elem.type, DateTime) \
                and _is_tz(elem.clause):
            raise PlatformError("time.zone_less_date_cast", {"expr": "cast"})
        if isinstance(elem, Extract) and _is_tz(elem.expr) and str(elem.field).lower() != "epoch":
            raise PlatformError("time.zone_less_date_cast", {"expr": "extract"})
        if isinstance(elem, FunctionElement):
            name = str(getattr(elem, "name", "")).lower()
            args = list(elem.clauses.clauses) if hasattr(elem, "clauses") else []
            if name == "date" and len(args) == 1 and _is_tz(args[0]):
                raise PlatformError("time.zone_less_date_cast", {"expr": "date"})
            if name == "date_trunc" and len(args) == 2 and _is_tz(args[1]):
                raise PlatformError("time.zone_less_date_cast", {"expr": "date_trunc"})
            if name == "date_part" and len(args) == 2 and _is_tz(args[1]) and _literal(args[0]) != "epoch":
                raise PlatformError("time.zone_less_date_cast", {"expr": "date_part"})
            if name == "to_char" and len(args) == 2 and _is_tz(args[0]):
                raise PlatformError("time.zone_less_date_cast", {"expr": "to_char"})
