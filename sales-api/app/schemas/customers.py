"""Customers (sales.customer.read; user 2026-12-01): an online buyer as the Customers page reads them, with the facts
of their orders (app/models/orders.py `Customer.*_sql`)."""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class CustomerRead(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: int
    name: str | None
    email: str
    phone: str | None
    shopify_customer_id: str | None
    first_order_at: datetime | None
    last_order_at: datetime | None
    order_count: int = Field(0, validation_alias="order_count_sql")
    net_spent: Decimal | None = Field(None, validation_alias="net_spent_sql")
    currency: str | None = Field(None, validation_alias="currency_sql")
    last_place: str | None = Field(None, validation_alias="last_place_sql")
    version: int
    created_at: datetime
    updated_at: datetime | None


class CustomerAddress(BaseModel):
    """An address their orders were shipped to (read from the orders, never kept on the customer)."""
    address: dict[str, Any]
    orders: int               # how many of their orders went there
    last_used: datetime       # the latest of them (received)


class CustomerDetail(CustomerRead):
    """The customer with the addresses their orders went to (at most ADDRESSES, the latest first)."""
    addresses: list[CustomerAddress] = []
