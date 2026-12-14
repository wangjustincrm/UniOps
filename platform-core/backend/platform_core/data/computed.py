"""Computed fields (CORE §4.1 ``FieldDef(expr=…)``; delivery row 9d): a read-only value of a record worked out in SQL,
often from a related table (a customer's number of orders). It is read with the record, and lists sort and filter by
it like any column, because it is the same SQL expression in the SELECT, the WHERE and the ORDER BY.

A computed field is never written, never in a write DTO, never in history, and always nullable. Declare it after both
classes exist::

    computed(Customer, "order_count", select(func.count()).where(Order.customer_id == Customer.id)
             .correlate_except(Order).scalar_subquery(), kind=FieldKind.INT)
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import inspect
from sqlalchemy.orm import column_property

from platform_core.records import FieldKind


def computed(cls: type, name: str, expr: Any, *, kind: FieldKind, **info: Any) -> None:
    """Adds ``name`` to the mapped class ``cls`` as a read-only SQL expression of the given kind. Extra ``info`` keys
    are the column helpers' own (``decimal``, ``enum``, ``ref``)."""
    if not isinstance(kind, FieldKind):
        raise TypeError(f"field.kind_unknown: computed({cls.__name__}.{name}) needs a FieldKind")
    if name in inspect(cls).attrs:
        raise TypeError(f"field.duplicate: {cls.__name__}.{name} already exists")
    meta = {**info, "kind": kind, "computed": True}
    setattr(cls, name, column_property(expr, info=meta))
    # the mapper lists the expression as a label: give it the same info, so every reader of `columns[name].info`
    # (field kind, OpenAPI, filters) sees one definition
    inspect(cls).columns[name].info = meta


def is_computed(column: Any) -> bool:
    return bool(getattr(column, "info", {}).get("computed"))
