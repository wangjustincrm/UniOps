"""Customer and the orders its facts are read from.

A customer is an online buyer. Email and phone are personal: masked in every answer, read with a reveal by holders of
``sales.customer.read`` (today's rule). The name stays visible to them; the whole record needs that key anyway.

What a customer's orders say of them is computed from the orders, never stored: how many, what they spent (only when
every order is in one currency: amounts are never added across currencies), the first and last order, and the city
the last order went to. The list sorts and filters by these like by any column.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import DateTime, case, func, select
from sqlalchemy.orm import Mapped, mapped_column

from platform_core.data import (AuditedAggregateRoot, classified, code_column, computed, decimal_column, make_base,
                                ref_column, text_column)
from platform_core.records import FieldKind, RecordKind

from .. import SCHEMA
from ..contracts import CUSTOMER_READ, READ

Base = make_base(SCHEMA)


class Customer(AuditedAggregateRoot[UUID], Base, record_type="sales.customer", kind=RecordKind.MASTER,
               title_field="name", read=CUSTOMER_READ):
    __tablename__ = "sales_customer"

    email: Mapped[str] = classified(text_column(255, nullable=False), "PERSONAL", reveal=CUSTOMER_READ)
    name: Mapped[str | None] = text_column(255)
    phone: Mapped[str | None] = classified(text_column(60), "PERSONAL", reveal=CUSTOMER_READ)
    shopify_customer_id: Mapped[str | None] = code_column(40)


class SalesOrder(AuditedAggregateRoot[UUID], Base, record_type="sales.order", kind=RecordKind.DOCUMENT,
                 title_field="number", read=READ):
    """Only what the customer facts read; no routes in this slice."""

    __tablename__ = "sales_order"

    number: Mapped[str] = code_column(40, nullable=False)
    customer_id: Mapped[UUID | None] = ref_column("sales.customer", nullable=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    net: Mapped[Decimal] = decimal_column(12, 2)
    currency: Mapped[str] = code_column(3, nullable=False)
    ship_city: Mapped[str | None] = text_column(120)


def _of_customer(*columns: object) -> object:
    return select(*columns).where(SalesOrder.customer_id == Customer.id).correlate_except(SalesOrder)


_currencies = func.count(SalesOrder.currency.distinct())
computed(Customer, "order_count", _of_customer(func.count()).scalar_subquery(), kind=FieldKind.INT)
computed(Customer, "net_spent", _of_customer(case((_currencies == 1, func.sum(SalesOrder.net)))).scalar_subquery(),
         kind=FieldKind.DECIMAL, decimal=(14, 2))
computed(Customer, "currency", _of_customer(case((_currencies == 1, func.min(SalesOrder.currency)))).scalar_subquery(),
         kind=FieldKind.CODE)
computed(Customer, "mixed_currency", _of_customer(_currencies > 1).scalar_subquery(), kind=FieldKind.BOOL)
computed(Customer, "first_order_at", _of_customer(func.min(SalesOrder.received_at)).scalar_subquery(),
         kind=FieldKind.INSTANT)
computed(Customer, "last_order_at", _of_customer(func.max(SalesOrder.received_at)).scalar_subquery(),
         kind=FieldKind.INSTANT)
computed(Customer, "last_place", _of_customer(SalesOrder.ship_city).order_by(SalesOrder.received_at.desc(),
                                                                            SalesOrder.id.desc()).limit(1)
         .scalar_subquery(), kind=FieldKind.TEXT)
