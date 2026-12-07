"""compile_criteria (SQL, the evaluator) and admits (Python, unflushed rows only); CORE_DESIGN §4.2, §4.4.

NULL rule: every operator except ``empty`` is FALSE when the column is NULL, in SQL and in Python alike;
SQL emits ``col IS NOT NULL AND ...`` so the output is two-valued (``!=`` and ``not_in`` never yield NULL).
A condition on a MONEY field takes a Money value and compiles to currency equality plus the amount
comparison; a bare number there, or a Money value on another field, is refused.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Boolean, Date, DateTime, Enum, Float, Integer, Numeric, String, and_, false, or_, true
from sqlalchemy.sql.elements import ColumnElement

from platform_core.kernel import BusinessError, Money
from platform_core.records import Condition, Criteria, FieldDef, FieldKind, UowView, is_placeholder

_ORDER_OPS = {"<", "<=", ">", ">=", "between"}
_UNORDERED_KINDS = {"text", "bool"}  # text ordering follows the DB collation, Python code points (M0_NOTES 5)


def _kind(col: Any, fdef: FieldDef | None) -> tuple[str, int | None]:
    """(operand kind, numeric scale) from the column type; MONEY from the FieldDef."""
    t = getattr(col, "type", None)
    scale = getattr(t, "scale", None) if isinstance(t, Numeric) else None
    if fdef is not None and fdef.kind is FieldKind.MONEY:
        return "money", scale
    if isinstance(t, Boolean):
        return "bool", None
    if isinstance(t, Float):
        return "float_column", None
    if isinstance(t, Integer):
        return "int", None
    if isinstance(t, Numeric):
        return "decimal", scale
    if isinstance(t, DateTime):
        return "instant", None
    if isinstance(t, Date):
        return "date", None
    if isinstance(t, (String, Enum)):
        return "text", None
    return "other", None


def _type_ok(kind: str, v: Any) -> bool:
    if isinstance(v, float):
        return False  # never a float operand (§1 rule 12)
    if kind == "int":
        return type(v) is int
    if kind in ("decimal", "money"):
        return isinstance(v, Decimal) or type(v) is int
    if kind == "date":
        return isinstance(v, date) and not isinstance(v, datetime)
    if kind == "instant":
        return isinstance(v, datetime) and v.tzinfo is not None
    if kind == "text":
        return isinstance(v, str)
    if kind == "bool":
        return isinstance(v, bool)
    return kind == "other"


def _check_operands(cond: Condition, kind: str, scale: int | None, operand: Any) -> None:
    values = _flat(operand)
    for v in values:
        if not _type_ok(kind, v):
            raise BusinessError("criteria.value_type", {"field": cond.field})
        if scale is not None and isinstance(v, Decimal):
            step = Decimal(1).scaleb(-scale)
            if v.quantize(step) != v:
                raise BusinessError("criteria.value_scale", {"field": cond.field, "scale": scale})


def _fields(model: Any, fields: Mapping[str, FieldDef] | None) -> Mapping[str, FieldDef] | None:
    return fields if fields is not None else getattr(model, "__fields__", None)


def _column(model: Any, name: str, fields: Mapping[str, FieldDef] | None) -> Any:
    if "." in name:  # one relation hop is P1 (stored criteria)
        raise BusinessError("criteria.field_unknown", {"field": name})
    if fields is not None and name not in fields:
        raise BusinessError("criteria.field_unknown", {"field": name})
    cols = getattr(model, "c", None)
    if cols is not None and hasattr(cols, "keys"):  # a Core Table or alias
        if name not in cols:
            raise BusinessError("criteria.field_unknown", {"field": name})
        return cols[name]
    attr = getattr(model, name, None)
    if attr is None or not hasattr(attr, "is_not"):
        raise BusinessError("criteria.field_unknown", {"field": name})
    return attr


def _resolve(value: Any, placeholders: Mapping[str, Any]) -> Any:
    if isinstance(value, tuple):
        return tuple(_resolve(v, placeholders) for v in value)
    if is_placeholder(value):
        if value not in placeholders:
            raise BusinessError("criteria.placeholder_unresolved", {"placeholder": value})
        return placeholders[value]
    return value


def _flat(value: Any) -> tuple[Any, ...]:
    return value if isinstance(value, tuple) else (value,)


def _money_split(cond: Condition, value: Any, fdef: FieldDef) -> tuple[Any, str]:
    """(amount or tuple of amounts, currency) from Money values that share one currency."""
    if not fdef.currency_field:
        raise BusinessError("criteria.money_currency_field_missing", {"field": cond.field})
    items = _flat(value)
    if not items or not all(isinstance(v, Money) for v in items):
        if cond.op in ("in", "not_in") and not items:
            raise BusinessError("criteria.money_value_required", {"field": cond.field})
        raise BusinessError("criteria.money_value_required", {"field": cond.field})
    currencies = {v.currency for v in items}
    if len(currencies) != 1:
        raise BusinessError("criteria.money_currency_mixed", {"field": cond.field})
    amounts = tuple(v.amount for v in items)
    return (amounts if isinstance(value, tuple) else amounts[0]), currencies.pop()


def _check_value(cond: Condition, value: Any) -> None:
    if cond.op == "empty":
        return
    for v in _flat(value):
        if v is None:
            raise BusinessError("criteria.null_value", {"field": cond.field})  # use `empty` for NULL
        if isinstance(v, Money):
            raise BusinessError("criteria.money_on_non_money", {"field": cond.field})


def _prepare(cond: Condition, model: Any, placeholders: Mapping[str, Any],
             fields: Mapping[str, FieldDef] | None) -> tuple[Any, Any, str | None]:
    """(value, amount-or-value, currency or None); every operand type-checked against the field."""
    if cond.op == "child_of":
        raise BusinessError("criteria.op_unsupported", {"op": cond.op})  # trees: build step B4
    col = _column(model, cond.field, fields)
    fdef = (fields or {}).get(cond.field)
    kind, scale = _kind(col, fdef)
    if kind == "float_column":
        raise BusinessError("criteria.field_float", {"field": cond.field})  # float columns fail install
    if cond.op in _ORDER_OPS and kind in _UNORDERED_KINDS:
        raise BusinessError("criteria.op_not_allowed", {"field": cond.field, "op": cond.op})
    value = _resolve(cond.value, placeholders)
    if cond.op == "empty":
        return value, value, None
    if kind == "money":
        amount, currency = _money_split(cond, value, fdef)  # type: ignore[arg-type]
        _check_operands(cond, kind, scale, amount)
        return value, amount, currency
    _check_value(cond, value)
    _check_operands(cond, kind, scale, value)
    return value, value, None


# ── SQL ──────────────────────────────────────────────────────────────────────────────────────────
def _sql_cmp(col: Any, op: str, v: Any) -> ColumnElement[bool]:
    nn = col.is_not(None)
    if op == "=":
        return and_(nn, col == v)
    if op == "!=":
        return and_(nn, col != v)
    if op == "<":
        return and_(nn, col < v)
    if op == "<=":
        return and_(nn, col <= v)
    if op == ">":
        return and_(nn, col > v)
    if op == ">=":
        return and_(nn, col >= v)
    if op == "between":
        lo, hi = v
        return and_(nn, col >= lo, col <= hi)
    if op == "in":
        return and_(nn, col.in_(list(v))) if v else false()
    if op == "not_in":
        return and_(nn, col.not_in(list(v))) if v else nn
    raise BusinessError("criteria.op_unsupported", {"op": op})


def _compile_condition(cond: Condition, model: Any, placeholders: Mapping[str, Any],
                       fields: Mapping[str, FieldDef] | None) -> ColumnElement[bool]:
    col = _column(model, cond.field, fields)
    value, operand, currency = _prepare(cond, model, placeholders, fields)
    if cond.op == "empty":
        return col.is_(None) if value else col.is_not(None)
    expr = _sql_cmp(col, cond.op, operand)
    if currency is not None:
        cur = _column(model, fields[cond.field].currency_field, None)  # type: ignore[index,arg-type]
        return and_(cur.is_not(None), cur == currency, expr)
    return expr


def compile_criteria(c: Criteria, model: Any, uow: UowView | None = None,
                     placeholders: Mapping[str, Any] | None = None, *,
                     fields: Mapping[str, FieldDef] | None = None) -> ColumnElement[bool]:
    """``placeholders`` holds values resolved by ``resolve_placeholders`` (see M0_NOTES.md)."""
    fields = _fields(model, fields)
    placeholders = placeholders or {}
    parts = [_compile_condition(cond, model, placeholders, fields) for cond in c.all_of]
    if c.any_of:
        parts.append(or_(*[compile_criteria(sub, model, uow, placeholders, fields=fields) for sub in c.any_of]))
    if not parts:
        return true()
    return parts[0] if len(parts) == 1 else and_(*parts)


# ── Python ───────────────────────────────────────────────────────────────────────────────────────
def _py_cmp(x: Any, op: str, v: Any) -> bool:
    if x is None:
        return False
    if op == "=":
        return bool(x == v)
    if op == "!=":
        return bool(x != v)
    if op == "<":
        return bool(x < v)
    if op == "<=":
        return bool(x <= v)
    if op == ">":
        return bool(x > v)
    if op == ">=":
        return bool(x >= v)
    if op == "between":
        lo, hi = v
        return bool(lo <= x <= hi)
    if op == "in":
        return x in v
    if op == "not_in":
        return x not in v
    raise BusinessError("criteria.op_unsupported", {"op": op})


def _admit_condition(cond: Condition, row: Any, model: Any, placeholders: Mapping[str, Any],
                     fields: Mapping[str, FieldDef] | None) -> bool:
    value, operand, currency = _prepare(cond, model, placeholders, fields)
    x = getattr(row, cond.field)
    if cond.op == "empty":
        return (x is None) if value else (x is not None)
    if currency is not None:
        cur = getattr(row, fields[cond.field].currency_field)  # type: ignore[index,arg-type]
        if cur is None or cur != currency:
            return False
    return _py_cmp(x, cond.op, operand)


def admits(c: Criteria, row: Any, uow: UowView | None = None, placeholders: Mapping[str, Any] | None = None, *,
           model: Any = None, fields: Mapping[str, FieldDef] | None = None) -> bool:
    """Python evaluation for unflushed rows; agrees with compile_criteria (property-tested)."""
    model = model if model is not None else type(row)
    fields = _fields(model, fields)
    placeholders = placeholders or {}
    for cond in c.conditions():  # refuse exactly what compile_criteria refuses, before any short-circuit
        _prepare(cond, model, placeholders, fields)
    return _admits(c, row, model, placeholders, fields)


def _admits(c: Criteria, row: Any, model: Any, placeholders: Mapping[str, Any],
            fields: Mapping[str, FieldDef] | None) -> bool:
    if not all(_admit_condition(cond, row, model, placeholders, fields) for cond in c.all_of):
        return False
    if c.any_of:
        return any(_admits(sub, row, model, placeholders, fields) for sub in c.any_of)
    return True
