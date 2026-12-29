"""What a sale is, written once (user 2026-12-01, for Sales by group; reused by the Sales overview, user 2026-12-15).
Both reports read these expressions, so a change of a definition changes both.

- Which orders count: neither Draft nor Cancelled (`counted`). The Order status is Draft / Cancelled exactly when the
  fulfillment status is (the first two status rules, app/domain/order_status.py), so the Orders list's "Status not in
  Draft, Cancelled" selects the same orders.
- A line counts unless it was removed (`line_counts`).
- Shipped EA: what shipped net of returns, per line max(shipped_ea − returned_ea, 0) (`net_shipped_ea`).
- Ordered EA: what was ordered net of returns, per line max(qty_ea − returned_ea, 0) (`net_ordered_ea`): the quantity
  the goods value is priced on, known from the day the order arrives (shipped EA is 0 until the warehouse ships, and
  the Shopify history read from the store has no shipments).
- Goods value, before shipping (`goods_value`): an online (Shopify, Amazon) order's subtotal (Shopify's subtotal_price;
  Amazon's item prices less promotions: after discounts, before shipping and taxes) less its refunded lines (Amazon's
  refunds are not subtracted yet: P2, user 2026-12-17); any other order's lines at the PO price (the Orders
  list's Total for an order without a source total) — so a retail order has its value before it is invoiced.
- Currencies are never added together (each report keeps a value per currency).
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import case, func, select

from app.domain.channels import OWN_STORE_SOURCES, SUBTOTAL_SOURCES
from app.domain.status import Fulfillment
from app.models.orders import Order, OrderLine
from app.models.payments import OrderRefund

ONLINE = SUBTOTAL_SOURCES       # Order.source_type of an online order (its value is its subtotal)
OWN_STORE = OWN_STORE_SOURCES   # … of an order from our own online store (Home's Online store section)
NOT_COUNTED = (Fulfillment.DRAFT.value, Fulfillment.CANCELLED.value)  # the Order status Draft / Cancelled


def counted(status: Any = None) -> Any:
    """An order that counts: neither Draft nor Cancelled (`status`: the fulfillment status column, default the Order's)."""
    return (Order.fulfillment_status if status is None else status).not_in(NOT_COUNTED)


def line_counts() -> Any:
    return OrderLine.removed.is_(False)


def net_shipped_ea() -> Any:
    return func.greatest(func.coalesce(OrderLine.shipped_ea, 0) - func.coalesce(OrderLine.returned_ea, 0), 0)


def net_ordered_ea() -> Any:
    return func.greatest(func.coalesce(OrderLine.qty_ea, 0) - func.coalesce(OrderLine.returned_ea, 0), 0)


# The EA a report can count, both net of returns (the overview's UNITS names one; its "what is counted" line says which).
EA_MEASURES = {"ordered": net_ordered_ea, "shipped": net_shipped_ea}


def po_amount() -> Any:
    """A line at the PO price (null when the line has no price)."""
    return OrderLine.ordered_qty * OrderLine.unit_price


def order_lines(ids: Any, *extra: Any):
    """Per order among `ids` (a select of order ids): its lines' net shipped EA (`ea`) and amount at the PO price
    (`po`, rounded to the cent), and any `extra` labelled sums."""
    return (select(OrderLine.order_id, func.sum(net_shipped_ea()).label("ea"),
                   func.round(func.sum(po_amount()), 2).label("po"), *extra)
            .where(line_counts(), OrderLine.order_id.in_(ids)).group_by(OrderLine.order_id).subquery())


def order_refunds(ids: Any):
    """Per order among `ids`: its refunded lines (`refunded`; shipping and adjustments are not goods)."""
    return (select(OrderRefund.order_id, func.sum(OrderRefund.lines_amount).label("refunded"))
            .where(OrderRefund.order_id.in_(ids)).group_by(OrderRefund.order_id).subquery())


def goods_value(online: Any, subtotal: Any, po: Any, refunded: Any) -> Any:
    """An order's goods value from its parts: online → subtotal (else its lines) less refunded lines; other → lines."""
    po = func.coalesce(po, 0)
    return case((online, func.coalesce(subtotal, po) - func.coalesce(refunded, 0)), else_=po)
