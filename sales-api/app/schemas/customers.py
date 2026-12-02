"""Customers (sales.customer.read; user 2026-12-01): an online buyer as the Customers page reads them, with the facts
of their orders (app/models/orders.py `Customer.*_sql`)."""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_serializer

from app.models.customers import Customer
from app.platform.sensitive import MaskedRead, mask_paths, sensitive_of


class CustomerRead(MaskedRead):
    masks = Customer  # email and phone masked in every answer (models/customers.py)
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
    # Their counted orders are in more than one currency: no Net spent (amounts are never added across currencies).
    mixed_currency: bool = Field(False, validation_alias="mixed_currency_sql")
    last_place: str | None = Field(None, validation_alias="last_place_sql")
    version: int
    created_at: datetime
    updated_at: datetime | None


class CustomerAddress(BaseModel):
    """An address their orders were shipped to (read from the orders, never kept on the customer)."""
    address: dict[str, Any]
    orders: int               # how many of their orders went there
    last_used: datetime       # the latest of them (received)

    @field_serializer("address", when_used="json")
    def _masked(self, address: dict[str, Any]) -> dict[str, Any]:
        """An order's ship-to: masked as the order masks it (its phone; models/orders.py)."""
        from app.models.orders import Order
        return mask_paths({"ship_to": address}, sensitive_of(Order))["ship_to"]


class CustomerDetail(CustomerRead):
    """The customer with the addresses their orders went to (at most ADDRESSES, the latest first)."""
    addresses: list[CustomerAddress] = []
