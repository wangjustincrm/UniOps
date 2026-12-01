"""Sales by customer group / place (design step 3 P3b, user 2026-12-01): one level of a tree at a time — each node
under a parent with the orders received in a date range that are filed at it or below it, their shipped EA and their
value — and the parent's own total, what is filed at the parent itself, and the orders filed nowhere in that tree.

- The date is the order's Received (`first_received_at`, the Orders list's "Received"), as a business day (Toronto):
  from the first day's midnight to the midnight after the last day.
- EA is what shipped: the order lines' `shipped_ea` (set by an applied 945), removed lines left out; an order not yet
  shipped adds 0.
- Value: an online (Shopify) order's own total (the store's, after refunds); any other order (850, manual, from a
  945) carries no total, so its value is what was invoiced (its invoice's total). Each row says how many orders took
  which basis, and how many are not invoiced yet (value 0).
- Never counted twice: the lines and invoices are summed per order first; an order is in one node of each tree, and
  the platform's roll-up (tree.rollup_level) counts a record once per node.
"""
from __future__ import annotations

from datetime import date, time, timedelta
from typing import Any, Literal

from sqlalchemy import Integer, Numeric, case, func, literal, select

from app.models.invoices import Invoice
from app.models.orders import Order, OrderLine
from app.platform.authorization import requires
from app.platform.clock import clock
from app.platform.errors import InvalidInput, NotFound
from app.platform.services import Service
from app.platform.tree import rollup_level, rollup_total, tree_column
from app.services.trees import CustomerGroupService, PlaceService

READ = "sales.read"
Tree = Literal["customer-groups", "places"]
TREES = {"customer-groups": (CustomerGroupService, "customer"), "places": (PlaceService, "place")}
MAX_DAYS = 3 * 366 + 1  # about three years, both ends included
ONLINE = "SHOPIFY"
MEASURES = ("ea", "value", "by_total", "by_invoice", "not_invoiced")


def _facts(column, start, end):
    """One row per order received in [start, end): its node in the tree, its shipped EA, its value and its basis."""
    shipped = (select(OrderLine.order_id, func.sum(OrderLine.shipped_ea).label("ea"))
               .where(OrderLine.removed.is_(False)).group_by(OrderLine.order_id).subquery())
    invoiced = select(Invoice.order_id, func.sum(Invoice.total).label("total")).group_by(Invoice.order_id).subquery()
    online = Order.source_type == ONLINE
    one = literal(1, Integer)
    return (select(Order.id.label("record_id"), column.label("node_id"),
                   func.coalesce(shipped.c.ea, 0).label("ea"),
                   func.coalesce(case((online, Order.total), else_=invoiced.c.total), 0).cast(Numeric(16, 2)).label("value"),
                   case((online, one), else_=0).label("by_total"),
                   case((~online & invoiced.c.order_id.is_not(None), one), else_=0).label("by_invoice"),
                   case((~online & invoiced.c.order_id.is_(None), one), else_=0).label("not_invoiced"))
            .outerjoin(shipped, shipped.c.order_id == Order.id).outerjoin(invoiced, invoiced.c.order_id == Order.id)
            .where(Order.first_received_at >= start, Order.first_received_at < end))


def _measures(row: Any | None) -> dict[str, Any]:
    get = (lambda k: getattr(row, k)) if row is not None else (lambda k: 0)
    return {"orders": int(get("n") or 0), "ea": int(get("ea") or 0), "value": str(get("value") or "0.00"),
            "value_basis": {"order_total": int(get("by_total") or 0), "invoiced": int(get("by_invoice") or 0),
                            "not_invoiced": int(get("not_invoiced") or 0)}}


class SalesRollup(Service):
    """The roll-up report: `level(tree, from, to, parent)` (sales.read)."""

    @requires(READ)
    async def level(self, tree: str, first: date, last: date, parent_id: int | None) -> dict[str, Any]:
        if tree not in TREES:
            raise InvalidInput("rollup.tree", "tree is customer-groups or places", {"allowed": sorted(TREES)})
        if first > last:
            raise InvalidInput("rollup.range", "from is after to", {"from": first.isoformat(), "to": last.isoformat()})
        if (last - first).days + 1 > MAX_DAYS:
            raise InvalidInput("rollup.range_too_long", "a range is at most three years", {"max_days": MAX_DAYS})
        service, name = TREES[tree]
        nodes = service(self.uow)
        model = nodes.model
        parent = None
        if parent_id is not None:
            parent = await self.s.get(model, parent_id) if 0 < parent_id < 2**31 else None  # an id the column cannot hold: none
            if parent is None:
                raise NotFound(model.__name__, parent_id)
        column = tree_column(Order, name)
        start, end = clock().at(first, time(0)), clock().at(last + timedelta(days=1), time(0))
        facts = _facts(column, start, end).cte("rollup_facts")
        under = parent.path if parent is not None else None
        level = (await self.s.execute(rollup_level(model, select(facts), depth=(parent.depth if parent else 0) + 1,
                                                   under_path=under, sums=MEASURES))).all()
        total = (await self.s.execute(rollup_total(model, select(facts), under_path=under, sums=MEASURES))).one()
        sums = [func.count().label("n"), *[func.sum(getattr(facts.c, m)).label(m) for m in MEASURES]]
        here = (await self.s.execute(select(*sums).where(facts.c.node_id == parent_id))).one() if parent else None
        unfiled = (await self.s.execute(select(*sums).where(facts.c.node_id.is_(None)))).one()
        by_node = {r.node_id: r for r in level}
        children = await nodes.children(parent_id)
        rows = [{**{k: n.get(k) for k in ("id", "name", "kind", "child_count", "active")}, **_measures(by_node.get(n["id"]))}
                for n in children]
        return {"tree": tree, "from": first.isoformat(), "to": last.isoformat(),
                # The Orders list's Received filter for the same days (its `between` takes both ends).
                "received_between": [start.isoformat(), (end - timedelta(microseconds=1)).isoformat()],
                "parent": {"id": parent.id, "name": parent.name, "kind": parent.kind} if parent else None,
                "totals": _measures(total), "here": _measures(here) if parent else None,
                "unfiled": _measures(unfiled), "rows": rows}
