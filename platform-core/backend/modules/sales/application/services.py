"""CustomerAppService: today's Sales customer list on the core. Read only (customers are made by orders).

Compared with today's list (sales-api services/config/customers.py): the same key, the same facts, sort and filter
by them. Differences, by the contract: ``q`` searches the name and the Shopify id, never email or phone (contract §6.6:
a personal value is never matched by ``q``); email and phone are not sorted or filtered by.
"""

from __future__ import annotations

from uuid import UUID

from platform_core.query import QuerySpecIn
from platform_core.services import ReadOnlyAppService

from ..contracts import CUSTOMER_READ, CustomerDto
from ..domain.entities import Customer

RANGE = ("=", "!=", "<", "<=", ">", ">=", "between", "empty")


class CustomerAppService(ReadOnlyAppService[Customer, CustomerDto, CustomerDto, UUID, QuerySpecIn]):
    get_policy_name = CUSTOMER_READ
    default_sort = (("last_order_at", True),)
    sortable = ("name", "order_count", "net_spent", "currency", "last_place", "first_order_at", "last_order_at",
                "created_at")
    filterable = {"order_count": RANGE, "net_spent": RANGE, "currency": ("=", "in", "empty"),
                  "mixed_currency": ("=",), "last_place": ("=", "in", "empty"), "first_order_at": RANGE,
                  "last_order_at": RANGE}
    searchable = ("name", "shopify_customer_id")
