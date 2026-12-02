"""Sales by customer group / place (design step 3 P3b, user 2026-12-01): one level of a tree at a time — each node
under a parent with the orders received in a date range that are filed at it or below it, their shipped EA and their
goods value — and the parent's own total, what is filed at the parent itself, and the orders filed nowhere in that tree.

- Which orders: received in the range — the order's Received (`first_received_at`, the Orders list's "Received") as a
  business day (Toronto), from the first day's midnight to the midnight after the last — and not Draft nor Cancelled
  (user 2026-12-01). The Order status is Draft / Cancelled exactly when the fulfillment status is (the first two
  status rules, app/domain/order_status.py), so the list's "Status not in Draft, Cancelled" selects the same orders.
- EA: what shipped net of returns, per line max(shipped_ea − returned_ea, 0), removed lines left out.
- Goods value, before shipping (user 2026-12-01): an online (Shopify) order's subtotal (Shopify's subtotal_price:
  after discounts, before shipping and taxes) less its refunded lines; any other order's lines at the PO price (the
  Orders list's Total for an order without a source total) — so a retail order has its value before it is invoiced.
- Currencies are never added together: each measure has its value per currency (`values`), and `value` only when the
  range holds one currency (`currencies` says which; more than one: `value` is null).
- Never counted twice: the lines and refunds are summed per order first (only the orders in the range); an order is in
  one node of each tree, and the platform's roll-up (tree.rollup_level) counts a record once per node.
"""
from __future__ import annotations

from datetime import date, time, timedelta
from typing import Any, Literal

from sqlalchemy import Integer, Numeric, case, func, literal, select, union_all

from app.domain.status import Fulfillment
from app.models.orders import Order, OrderLine
from app.models.payments import OrderRefund
from app.platform.authorization import requires
from app.platform.clock import clock
from app.platform.errors import InvalidInput, NotFound
from app.platform.services import Service
from app.platform.tree import rollup_level, rollup_total, tree_column
from app.services.config.trees import CustomerGroupService, PlaceService

READ = "sales.read"
Tree = Literal["customer-groups", "places"]
TREES = {"customer-groups": (CustomerGroupService, "customer"), "places": (PlaceService, "place")}
MAX_DAYS = 3 * 366 + 1  # about three years, both ends included
ONLINE = "SHOPIFY"
NOT_COUNTED = (Fulfillment.DRAFT.value, Fulfillment.CANCELLED.value)  # the Order status Draft / Cancelled
COUNTS = ("ea", "online", "retail")


def _orders(column, start, end):
    """The orders counted: received in [start, end), neither Draft nor Cancelled; with their node in the tree."""
    return (select(Order.id, column.label("node_id"), Order.source_type, Order.subtotal, Order.currency)
            .where(Order.first_received_at >= start, Order.first_received_at < end,
                   Order.fulfillment_status.not_in(NOT_COUNTED)).cte("rollup_orders"))


def _facts(orders):
    """One row per counted order: its node, its net shipped EA, its goods value, its channel and currency."""
    ids = select(orders.c.id)
    net = func.greatest(func.coalesce(OrderLine.shipped_ea, 0) - func.coalesce(OrderLine.returned_ea, 0), 0)
    lines = (select(OrderLine.order_id, func.sum(net).label("ea"),
                    func.round(func.sum(OrderLine.ordered_qty * OrderLine.unit_price), 2).label("po"))
             .where(OrderLine.removed.is_(False), OrderLine.order_id.in_(ids)).group_by(OrderLine.order_id).subquery())
    refunds = (select(OrderRefund.order_id, func.sum(OrderRefund.lines_amount).label("refunded"))
               .where(OrderRefund.order_id.in_(ids)).group_by(OrderRefund.order_id).subquery())
    online = orders.c.source_type == ONLINE
    po = func.coalesce(lines.c.po, 0)
    one = literal(1, Integer)
    value = case((online, func.coalesce(orders.c.subtotal, po) - func.coalesce(refunds.c.refunded, 0)), else_=po)
    return (select(orders.c.id.label("record_id"), orders.c.node_id, orders.c.currency,
                   func.coalesce(lines.c.ea, 0).label("ea"), value.cast(Numeric(16, 2)).label("value"),
                   case((online, one), else_=0).label("online"), case((online, 0), else_=one).label("retail"))
            .select_from(orders).outerjoin(lines, lines.c.order_id == orders.c.id)
            .outerjoin(refunds, refunds.c.order_id == orders.c.id)).cte("rollup_facts")


def _measures(row: Any | None, currencies: list[str]) -> dict[str, Any]:
    get = (lambda k: getattr(row, k)) if row is not None else (lambda k: 0)  # noqa: E731
    values = {c: str(get(f"v{i}") or "0.00") for i, c in enumerate(currencies)}
    return {"orders": int(get("n") or 0), "ea": int(get("ea") or 0),
            "value": values[currencies[0]] if len(currencies) == 1 else ("0.00" if not currencies else None),
            "values": values, "channels": {"online": int(get("online") or 0), "retail": int(get("retail") or 0)}}


class SalesRollup(Service):
    """The roll-up report: `level(tree, from, to, parent)` (sales.read)."""

    @staticmethod
    def _range(first: date | None, last: date | None) -> tuple[date, date, Any, Any]:
        today = clock().today()  # the business day (Toronto)
        first = first or today.replace(month=1, day=1)
        last = last or today
        if first > last:
            raise InvalidInput("rollup.range", "from is after to", {"from": first.isoformat(), "to": last.isoformat()})
        if (last - first).days + 1 > MAX_DAYS:
            raise InvalidInput("rollup.range_too_long", "a range is at most three years", {"max_days": MAX_DAYS})
        try:
            return first, last, clock().at(first, time(0)), clock().at(last + timedelta(days=1), time(0))
        except OverflowError:  # the day after the last cannot be written (9999-12-31)
            raise InvalidInput("rollup.range", "to is beyond the last day there is", {"to": last.isoformat()}) from None

    @requires(READ)
    async def level(self, tree: str, first: date | None, last: date | None, parent_id: int | None) -> dict[str, Any]:
        if tree not in TREES:
            raise InvalidInput("rollup.tree", "tree is customer-groups or places", {"allowed": sorted(TREES)})
        first, last, start, end = self._range(first, last)
        service, name = TREES[tree]
        nodes = service(self.uow)
        model = nodes.model
        parent = None
        if parent_id is not None:
            parent = await self.s.get(model, parent_id) if 0 < parent_id < 2**31 else None  # an id the column cannot hold: none
            if parent is None:
                raise NotFound(model.__name__, parent_id)
        orders = _orders(tree_column(Order, name), start, end)
        currencies = sorted((await self.s.execute(select(orders.c.currency).distinct())).scalars())
        facts = _facts(orders)
        # One column per currency: values are summed within a currency only.
        per = select(facts, *[case((facts.c.currency == c, facts.c.value), else_=0).label(f"v{i}") for i, c in enumerate(currencies)])
        sums = (*COUNTS, *(f"v{i}" for i in range(len(currencies))))
        under = parent.path if parent is not None else None
        # One statement (the facts are read once): the level's rows, the parent's total, what is at the parent itself,
        # and the unfiled — each tagged with its part.
        level = rollup_level(model, per, depth=(parent.depth if parent else 0) + 1, under_path=under, sums=sums).subquery()
        total = rollup_total(model, per, under_path=under, sums=sums).subquery()
        p = per.subquery()
        plain = [func.count().label("n"), *[func.sum(p.c[m]).label(m) for m in sums]]
        none = literal(None, Integer)

        def part(name: str, q, node=none):
            return select(literal(name).label("part"), node.label("node_id"), q.c.n, *[q.c[m] for m in sums])
        parts = [part("row", level, level.c.node_id), part("total", total),
                 part("unfiled", select(*plain).where(p.c.node_id.is_(None)).subquery())]
        if parent is not None:
            parts.append(part("here", select(*plain).where(p.c.node_id == parent_id).subquery()))
        got = (await self.s.execute(union_all(*parts))).all()
        by_node = {r.node_id: r for r in got if r.part == "row"}
        total, unfiled = (next(r for r in got if r.part == k) for k in ("total", "unfiled"))
        here = next((r for r in got if r.part == "here"), None)
        rows = [{**{k: n.get(k) for k in ("id", "name", "kind", "child_count", "active")}, **_measures(by_node.get(n["id"]), currencies)}
                for n in await nodes.children(parent_id)]
        return {"tree": tree, "from": first.isoformat(), "to": last.isoformat(), "currencies": currencies,
                # The Orders list's filters for the same orders: Received on these days (its `between` takes both ends),
                # Status neither Draft nor Cancelled.
                "received_between": [start.isoformat(), (end - timedelta(microseconds=1)).isoformat()],
                "excluded_statuses": list(NOT_COUNTED),
                "parent": {"id": parent.id, "name": parent.name, "kind": parent.kind} if parent else None,
                "totals": _measures(total, currencies), "here": _measures(here, currencies) if parent else None,
                "unfiled": _measures(unfiled, currencies), "rows": rows}
