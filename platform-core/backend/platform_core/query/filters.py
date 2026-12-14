"""One filter rule as SQL (contract §6.4): the value read by the field's kind, then one rule per operator.

Every value is read as an interval: a plain value is a single point; an INSTANT's ``{"day": …}`` is the business-zone
day, from its start up to (not including) the next day's start. The operators then mean the same for every kind:
``<`` is before the interval, ``<=`` up to its end, ``>`` after it, ``>=`` from its start, ``=`` inside it, ``between``
from the first value's start to the second value's end. ``!=`` and ``not_in`` never match an empty value (§6.4).
A value of the wrong shape → 422 ``query.value_invalid`` naming the field, never echoing the value.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import and_, not_
from sqlalchemy.sql.elements import ColumnElement

from platform_core.data import field_kind
from platform_core.kernel import InvalidInput, start_of_day
from platform_core.records import FieldKind, wire_name

DECIMAL_TEXT = re.compile(r"^-?(0|[1-9][0-9]*)(\.[0-9]+)?$")
DATE_TEXT = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
ORDER = frozenset({"<", "<=", ">", ">=", "between"})
EQUAL = frozenset({"=", "!=", "empty"})
#: the operators a kind can take (contract §6.4); ordering on TEXT only where a field lists it
KIND_OPS: dict[FieldKind, frozenset[str]] = {
    **{k: EQUAL | {"in", "not_in"} | ORDER for k in (FieldKind.TEXT, FieldKind.CODE, FieldKind.EMAIL, FieldKind.PHONE,
                                                    FieldKind.URL, FieldKind.ENUM)},
    **{k: EQUAL | ORDER for k in (FieldKind.INT, FieldKind.DECIMAL, FieldKind.MONEY, FieldKind.QTY, FieldKind.PERCENT,
                                  FieldKind.DATE, FieldKind.INSTANT)},
    FieldKind.BOOL: EQUAL,
    FieldKind.REF: EQUAL | {"in", "not_in"},
    FieldKind.LONGTEXT: frozenset({"empty"}),
}
NUMBERS = (FieldKind.DECIMAL, FieldKind.MONEY, FieldKind.QTY, FieldKind.PERCENT)
TEXTS = (FieldKind.TEXT, FieldKind.CODE, FieldKind.EMAIL, FieldKind.PHONE, FieldKind.URL)


@dataclass(frozen=True)
class Interval:
    lo: Any
    hi: Any
    hi_open: bool = False  # the interval ends just before ``hi`` (a day ends at the next day's start)


class _Bad(Exception):
    pass


def _point(col: Any, kind: FieldKind, value: Any, zone: str) -> Interval:
    if value is None or isinstance(value, (list, dict)) and kind is not FieldKind.INSTANT:
        raise _Bad
    if kind is FieldKind.BOOL:
        if not isinstance(value, bool):
            raise _Bad
        return Interval(value, value)
    if kind is FieldKind.INT:
        if isinstance(value, bool) or not isinstance(value, int):
            raise _Bad
        return Interval(value, value)
    if kind in NUMBERS:
        if not isinstance(value, str) or not DECIMAL_TEXT.match(value):
            raise _Bad
        try:
            d = Decimal(value)
        except InvalidOperation:
            raise _Bad from None
        return Interval(d, d)
    if kind is FieldKind.DATE:
        if not isinstance(value, str) or not DATE_TEXT.match(value):
            raise _Bad
        try:
            d = date.fromisoformat(value)
        except ValueError:
            raise _Bad from None
        return Interval(d, d)
    if kind is FieldKind.INSTANT:
        if not isinstance(value, dict) or len(value) != 1:
            raise _Bad
        if isinstance(value.get("day"), str) and DATE_TEXT.match(value["day"]):
            try:
                day = date.fromisoformat(value["day"])
            except ValueError:
                raise _Bad from None
            return Interval(start_of_day(day, zone), start_of_day(day + timedelta(days=1), zone), hi_open=True)
        if isinstance(value.get("at"), str):
            try:
                at = datetime.fromisoformat(value["at"].replace("Z", "+00:00"))
            except ValueError:
                raise _Bad from None
            if at.tzinfo is None:
                raise _Bad
            return Interval(at, at)
        raise _Bad
    if kind is FieldKind.ENUM:
        if not isinstance(value, str) or value not in (col.info.get("enum") or ()):
            raise _Bad
        return Interval(value, value)
    if kind is FieldKind.REF or _is_uuid(col):
        if not isinstance(value, str):
            raise _Bad
        try:
            key: Any = uuid.UUID(value) if _is_uuid(col) else value
        except ValueError:
            raise _Bad from None
        return Interval(key, key)
    if kind in TEXTS:
        if not isinstance(value, str):
            raise _Bad
        return Interval(value, value)
    raise _Bad


def _is_uuid(col: Any) -> bool:
    try:
        return col.type.python_type is uuid.UUID
    except NotImplementedError:
        return False


def _inside(col: Any, v: Interval) -> ColumnElement[bool]:
    if v.lo == v.hi and not v.hi_open:
        return col == v.lo
    return and_(col >= v.lo, col < v.hi if v.hi_open else col <= v.hi)


def condition(col: Any, op: str, value: Any, *, zone: str, kind: FieldKind | None = None,
              field: str | None = None) -> ColumnElement[bool]:
    """The SQL of one filter rule on ``col``; ``kind`` defaults to the column's declared kind."""
    kind = kind or field_kind(col.property.columns[0] if hasattr(col, "property") else col)
    try:
        if op == "empty":
            if not isinstance(value, bool):
                raise _Bad
            return col.is_(None) if value else col.is_not(None)
        if op in ("in", "not_in"):
            if not isinstance(value, list) or not value:
                raise _Bad
            points = [_point(col, kind, v, zone).lo for v in value]
            return col.in_(points) if op == "in" else and_(col.is_not(None), col.not_in(points))
        if op == "between":
            if not isinstance(value, list) or len(value) != 2:
                raise _Bad
            a, b = (_point(col, kind, v, zone) for v in value)
            return and_(col >= a.lo, col < b.hi if b.hi_open else col <= b.hi)
        v = _point(col, kind, value, zone)
        if op == "=":
            return _inside(col, v)
        if op == "!=":
            return and_(col.is_not(None), not_(_inside(col, v)))
        if op == "<":
            return col < v.lo
        if op == "<=":
            return col < v.hi if v.hi_open else col <= v.hi
        if op == ">":
            return col >= v.hi if v.hi_open else col > v.hi
        if op == ">=":
            return col >= v.lo
        raise _Bad
    except _Bad:
        raise InvalidInput([(("$query", "filter"), "query.value_invalid",
                             {"field": field or wire_name(getattr(col, "key", "") or "")})]) from None


__all__ = ["KIND_OPS", "Interval", "condition"]
