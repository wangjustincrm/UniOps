"""Customers (user 2026-12-01): the online buyers, with what their orders say of them — how many, what they spent,
where they last ordered to — and the addresses their orders went to. Personal data: the page, the list, the detail,
the export and the history are sales.customer.read's (models/customers.py `Customer`); the orders' own customer key is
a gated field of the orders list (order_views.py), so only its holders list a customer's orders.

An export names who took it, how many rows and which fields it was filtered by — never the values — in the request's
audit log (every export.csv is kept there: app/main.py always_log_routes)."""
from __future__ import annotations

from typing import Any

from sqlalchemy import exists, func, select

from app.models.customers import Customer, Place
from app.models.orders import WITH_FACTS, Order
from app.platform.auditing.scope import current_scope
from app.platform.authorization import requires
from app.platform.query import FilterRule, QuerySpec, parse_bool
from app.platform.repository import Repository
from app.platform.resource import Resource
from app.platform.services import ReadOnlyService
from app.schemas.customers import CustomerAddress, CustomerDetail, CustomerRead

READ = "sales.customer.read"
ADDRESSES = 20  # the detail's addresses: the latest this many


class CustomerRepository(Repository[Customer]):
    model = Customer
    search_fields = ("name", "email", "phone")
    list_fields = ("name", "email", "phone", "shopify_customer_id", "first_order_at", "last_order_at", "created_at",
                   "updated_at")
    labels = {"shopify_customer_id": "Shopify customer ID", "first_order_at": "First order", "last_order_at": "Last order",
              "order_count": "Orders", "net_spent": "Net spent", "mixed_currency": "Mixed currencies", "last_place": "Last place",
              "ordered_to": "Ordered to (any order)"}
    sortable = {"order_count": Customer.order_count_sql, "net_spent": Customer.net_spent_sql,
                "currency": Customer.currency_sql, "last_place": Customer.last_place_sql}
    filterable = {"order_count": FilterRule(Customer.order_count_sql, kind="number", cast=int),
                  "net_spent": FilterRule(Customer.net_spent_sql, kind="number"),
                  "currency": FilterRule(Customer.currency_sql, kind="text"),
                  "mixed_currency": FilterRule(Customer.mixed_currency_sql, kind="bool", cast=parse_bool),
                  "last_place": FilterRule(Customer.last_place_sql, kind="text"),
                  # Any of their orders went to a place at or below these (the geography tree).
                  "ordered_to": FilterRule(Order.place_id, tree=Place,
                                           through=lambda c: exists().where(Order.customer_id == Customer.id, c))}
    field_groups = (
        ("Customer", ("name", "email", "phone", "shopify_customer_id")),
        ("Orders", ("order_count", "net_spent", "currency", "mixed_currency", "first_order_at", "last_order_at")),
        ("Place", ("last_place", "ordered_to")),
        ("Other", ("created_at", "updated_at")),
    )
    money_fields = ("net_spent",)
    money_currency = "currency"
    unsummed = ("net_spent",)  # a total over buyers is the Orders list's (its Net), not this page's
    groupable = ("last_place",)
    default_sort = ("-last_order_at",)

    def base_query(self):
        """A customer with their orders' facts (models/orders.py)."""
        return super().base_query().options(WITH_FACTS)


class CustomerService(ReadOnlyService[Customer, CustomerRead]):
    repo_cls = CustomerRepository
    read_schema = CustomerRead
    read_permission = READ
    record_type = "sales.customer"  # a page of its own (platform/record_types.py)
    resource = Resource(path="/customers", tags=("customers",), detail=CustomerDetail, history=True)

    async def _detail(self, id: int) -> CustomerDetail:
        base = await self._read_one(await self.repo.get(id))
        rows = (await self.uow.session.execute(
            select(Order.ship_to, func.count(), func.max(Order.first_received_at))
            .where(Order.customer_id == id, Order.ship_to.is_not(None))
            .group_by(Order.ship_to).order_by(func.max(Order.first_received_at).desc(), func.max(Order.id).desc())
            .limit(ADDRESSES))).all()
        return CustomerDetail(**base.model_dump(), addresses=[
            CustomerAddress(address=a, orders=n, last_used=at) for a, n, at in rows])

    @requires(READ)
    async def export_csv(self, spec: QuerySpec, columns: list[str] | None = None) -> bytes:
        data = await super().export_csv(spec, columns)
        await self._note_export(spec)
        return data

    async def _note_export(self, spec: QuerySpec) -> None:
        """Into the request's audit log: how many rows went out and the fields they were chosen by, never the values."""
        scope = current_scope()
        if scope is None:
            return
        export: dict[str, Any] = {"rows": await self.repo.count(spec),
                                  "filters": sorted({f.field for f in [*spec.scope, *spec.filters]}),
                                  "searched": bool((spec.search or "").strip())}
        scope.log.extra["export"] = export
