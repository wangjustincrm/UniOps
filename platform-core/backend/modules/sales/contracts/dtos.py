"""Wire DTO of `sales.customer`: who they are (email and phone masked: null, named in ``_masked``) and what their
orders say of them (computed)."""

from __future__ import annotations

from uuid import UUID

from platform_core.records import DecimalText, Instant
from platform_core.services import AuditedEntityDto, HasVersionDto


class CustomerDto(AuditedEntityDto[UUID], HasVersionDto):
    email: str | None = None
    name: str | None = None
    phone: str | None = None
    shopify_customer_id: str | None = None
    order_count: int | None = None
    net_spent: DecimalText | None = None
    currency: str | None = None
    mixed_currency: bool | None = None
    first_order_at: Instant | None = None
    last_order_at: Instant | None = None
    last_place: str | None = None
