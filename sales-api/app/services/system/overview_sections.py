"""Sales → Home by section (user 2026-12-29, PLAN.md P2): all channels, Retail and Online, each read on its own
(`GET /reports/sales-sections?section=`), every sum done in one grouped SQL statement (no pass over orders in Python).

Which orders are which (app/domain/channels.py, by the order's source):
- Retail: RETAIL_SOURCES (EDI 850 purchase orders; Walmart's OMNI DCs included: they buy on a PO at the PO price).
- Online: ONLINE_SOURCES (Shopify, Amazon).
- Any other source (manual orders) is **not a sale**: shown only as the "Not in sales" line of the all-channels strip.
- A sale is an order that counts (sales_measures.counted: not Draft, not Cancelled) and, for a source in
  SALE_ONLY_IN (Amazon: Shipped), is in one of its statuses. An order that counts but is not in them yet is Pending:
  shown by itself, never in the sales.

What is summed — the definitions of Home (sales_overview.py) with the item's Kind (sales41):
- Value: the goods value before shipping (sales_measures.goods_value: online the subtotal less refunded lines, retail
  the lines at the PO price), split over the order's items by their PO amount (else EA, else evenly).
- Retail also: Shipped value — each line's PO amount × its net shipped EA ÷ its EA (at most the EA ordered).
- Cans: EA ordered net of returns of PRODUCT items only; cases: those EA ÷ the item's CASE unit. A MARKETING item is
  counted apart (marketing items sent), an OTHER item never; a line with no item is no can.
- The day an order counts on, the periods and the weeks: sales_overview.py (sale_day, periods, week_start).
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Literal

from sqlalchemy import Date, Integer, Numeric, String, and_, case, cast, column, distinct, extract, func, literal, null, select, union_all, values
from sqlalchemy.orm import aliased

from app.domain.channels import ONLINE_SOURCES, OWN_STORE_SOURCES, RETAIL_SOURCES, SALE_ONLY_IN
from app.domain.status import Fulfillment
from app.models.config import Item, ItemUnit, Partner
from app.models.customers import CustomerNode, Place
from app.models.orders import Order, OrderLine
from app.platform.authorization import requires
from app.platform.clock import clock
from app.platform.errors import InvalidInput
from app.platform.services import Service
from app.platform.timing import step
from app.services.system import sales_measures as measures
from app.services.system.sales_measures import EA_MEASURES, counted, goods_value, line_counts, net_shipped_ea, order_refunds, po_amount
from app.services.system.sales_overview import (
    CENT, DAY_SOURCES, READ, SIZES, TOP_CITIES, UNITS, Span, periods, sale_day, sale_day_between, week_label, week_start,
)

Section = Literal["all", "retail", "online"]
SECTIONS = ("all", "retail", "online")
PRODUCT, MARKETING = "PRODUCT", "MARKETING"
NO_ITEM = ""


def _sale_rule() -> Any:
    """A counted order that is a sale: its source has no SALE_ONLY_IN statuses, or it is in one of them."""
    only = [and_(Order.source_type == src, Order.fulfillment_status.not_in(st)) for src, st in SALE_ONLY_IN.items()]
    return and_(counted(), *(~o for o in only)) if only else counted()


def _section_of(source: Any) -> Any:
    return case((source.in_(RETAIL_SOURCES), literal("retail")), (source.in_(ONLINE_SOURCES), literal("online")),
                else_=literal("other"))


def _rows(lo: date, hi: date, sources: tuple[str, ...] | None) -> Any:
    """One row per order and item of the window (orders with no line: one row, no item): the order's facts, its state
    (sale / pending / cancelled), the item's kind and brand, and the row's share of the order's value."""
    o = (select(Order.id, sale_day().label("day"), Order.source_type, Order.currency, Order.subtotal, Order.customer_id,
                Order.customer_node_id, Order.partner_code, Order.place_id,
                case((_sale_rule(), literal("sale")), (counted(), literal("pending")), else_=literal("cancelled")).label("state"))
         .where(Order.fulfillment_status != Fulfillment.DRAFT.value, sale_day_between(lo, hi),
                *([Order.source_type.in_(sources)] if sources is not None else []))
         .cte("ov_orders"))
    ids = select(o.c.id)
    ordered = EA_MEASURES[UNITS]()
    shipped_share = case((func.coalesce(OrderLine.qty_ea, 0) > 0,
                          po_amount() * func.least(net_shipped_ea(), ordered) / func.nullif(OrderLine.qty_ea, 0)), else_=0)
    li = (select(OrderLine.order_id, func.coalesce(OrderLine.item_code, literal(NO_ITEM)).label("item"),
                 func.sum(ordered).label("ea"), func.coalesce(func.sum(po_amount()), 0).label("po"),
                 func.coalesce(func.sum(shipped_share), 0).label("shipped_po"))
          .join(o, o.c.id == OrderLine.order_id)  # a join, not IN: one hash join over the lines
          .where(line_counts()).group_by(OrderLine.order_id, "item").subquery("ov_items"))
    # Each order's totals beside its items (windows over rows already in order): its PO amount and EA, how many items,
    # its first item (its first row: what an order count adds up; a count by item is a count of rows).
    whole = {"partition_by": li.c.order_id}
    li = select(li, func.sum(li.c.po).over(**whole).label("po_total"), func.sum(li.c.ea).over(**whole).label("ea_total"),
                func.count().over(**whole).label("n"), func.min(li.c.item).over(**whole).label("first_item")).subquery("ov_lines")
    rf = order_refunds(ids)
    case_unit = select(ItemUnit.item_code, ItemUnit.factor_ea).where(ItemUnit.unit == "CASE").subquery("ov_case")  # as Home
    node, account = aliased(CustomerNode), aliased(CustomerNode)
    account_id = cast(func.nullif(func.split_part(node.path, "/", 3), ""), Integer)
    po_total, ea_total = func.coalesce(li.c.po_total, 0), func.coalesce(li.c.ea_total, 0)
    po_order = func.round(po_total, 2)  # an order's lines at the PO price, to the cent (as sales_measures.order_lines)
    n = func.coalesce(li.c.n, 1)
    first = func.coalesce(li.c.item, NO_ITEM) == func.coalesce(li.c.first_item, NO_ITEM)
    value = goods_value(o.c.source_type.in_(measures.ONLINE), o.c.subtotal, po_order, rf.c.refunded)
    weight = case((po_total > 0, func.coalesce(li.c.po, 0) / po_total),
                  (ea_total > 0, cast(func.coalesce(li.c.ea, 0), Numeric) / ea_total), else_=cast(1, Numeric) / n)
    kind = case((func.coalesce(li.c.item, NO_ITEM) == NO_ITEM, literal("NONE")), else_=func.coalesce(Item.kind, PRODUCT))
    ea = func.coalesce(li.c.ea, 0)
    return (select(o.c.id, o.c.day, o.c.source_type, o.c.currency, o.c.customer_id, o.c.place_id, o.c.state,
                   _section_of(o.c.source_type).label("section"),
                   case((account.id.is_not(None), func.concat("node:", account.id)), else_=func.concat("partner:", o.c.partner_code)).label("channel"),
                   func.coalesce(account.name, Partner.name, o.c.partner_code).label("channel_name"),
                   case((node.depth > 2, node.id), else_=None).label("dc"), case((node.depth > 2, node.name), else_=None).label("dc_name"),
                   func.coalesce(li.c.item, NO_ITEM).label("item"), Item.description.label("item_name"), kind.label("kind"),
                   Item.brand.label("brand"),
                   value.label("order_value"), (value * weight).label("value"), case((first, 1), else_=0).label("first"),
                   case((kind == PRODUCT, ea), else_=0).label("cans"),
                   case((kind == PRODUCT, ea / func.nullif(case_unit.c.factor_ea, 0)), else_=0).label("cases"),
                   case((kind == MARKETING, ea), else_=0).label("marketing_ea"), ea.label("ea"),
                   func.coalesce(li.c.shipped_po, 0).label("shipped_value"))
            .select_from(o).outerjoin(li, li.c.order_id == o.c.id).outerjoin(rf, rf.c.order_id == o.c.id)
            .outerjoin(Item, Item.item_code == li.c.item).outerjoin(case_unit, case_unit.c.item_code == li.c.item)
            .outerjoin(node, node.id == o.c.customer_node_id)
            .outerjoin(account, (account.id == account_id) & (account.depth == 2))
            .outerjoin(Partner, Partner.code == o.c.partner_code)
            .cte("ov_rows"))


# The key columns every grouping returns (null where it does not group by them), and the measures.
KEYS = {"span": String, "week": Date, "section": String, "source": String, "state": String, "channel": String,
        "channel_name": String, "dc": Integer, "dc_name": String, "item": String, "item_name": String, "brand": String,
        "currency": String}


# What the cube sums per key set; a grouping adds them up again.
_SUMS = ("value", "cans", "cases", "marketing_ea", "ea", "shipped_value")
_DIMS = ("source_type", "state", "section", "channel", "dc", "item", "brand", "currency")
# A name follows its key (the channel's, the DC's, the item's): carried as max(), never sorted on.
_NAMES = ("channel_name", "dc_name", "item_name")


def _cube(r: Any, when: str, name: str) -> Any:
    """`r` summed by every key a grouping may ask for (and `when`: the span or the week): a few thousand rows that each
    grouping reads instead of the rows. Orders: each order's first row (`first`) and, for a grouping by item, the rows."""
    paid = r.c.order_value > 0
    return (select(r.c[when], *(r.c[d] for d in _DIMS), *(func.max(r.c[n]).label(n) for n in _NAMES),
                   func.sum(r.c.first).label("first"), func.count().label("rows"),
                   func.sum(case((paid, r.c.first), else_=0)).label("paid_first"),
                   func.count(case((paid, 1), else_=None)).label("paid_rows"),
                   *(func.sum(r.c[m]).label(m) for m in _SUMS))
            .group_by(r.c[when], *(r.c[d] for d in _DIMS)).cte(name))


def _measures(r: Any, g: Grouping) -> list[Any]:
    """From the cube: orders and paid orders (rows when grouped by item, else first rows) and the sums. Buyers: from the
    rows themselves (a COUNT(DISTINCT)), only where the grouping asks for them."""
    zero = lambda c: func.coalesce(func.sum(c), 0)  # noqa: E731
    if g.customers:
        return [func.count(distinct(r.c.id)).label("orders"), literal(0).label("paid_orders"),
                *(literal(0).label(m) for m in _SUMS), func.count(distinct(r.c.customer_id)).label("customers"),
                func.count(distinct(case((and_(r.c.first_day >= r.c.span_first, r.c.first_day <= r.c.span_last),
                                          r.c.customer_id), else_=None))).label("new_customers")]
    by_item = "item" in g.keys
    return [zero(r.c.rows if by_item else r.c.first).label("orders"),
            zero(r.c.paid_rows if by_item else r.c.paid_first).label("paid_orders"),
            *(zero(r.c[m]).label(m) for m in _SUMS), literal(0).label("customers"), literal(0).label("new_customers")]


class Grouping:
    """One GROUP BY of the statement: its name, its keys, which rows (a condition), over the periods or the weeks."""

    def __init__(self, name: str, keys: tuple[str, ...], where: Any = None, *, weeks: bool = False,
                 customers: bool = False) -> None:
        self.name, self.keys, self.where, self.weeks, self.customers = name, keys, where, weeks, customers


def _select(g: Grouping, by_span: Any, cube_span: Any, cube_week: Any) -> Any:
    r = cube_week if g.weeks else (by_span if g.customers else cube_span)
    cols = [literal(g.name).label("grouping")]
    group = []
    for k, t in KEYS.items():
        if k in g.keys and k in _NAMES:
            cols.append(func.max(r.c[k]).label(k))
        elif k in g.keys:
            c = r.c.source_type if k == "source" else r.c[k]
            cols.append(c.label(k))
            group.append(c)
        else:
            cols.append(cast(null(), t).label(k))
    q = select(*cols, *_measures(r, g)).group_by(*group)
    return q.where(g.where(r)) if g.where is not None else q


class SalesSections(Service):
    """Home by section: `read(section, period, from, to)` (sales.read)."""

    async def _run(self, groupings: list[Grouping], cur: Span, prev: Span | None, ly: Span, weeks: tuple[date, date],
                   sources: tuple[str, ...] | None, first_days: bool = False) -> dict[str, list[Any]]:
        spans = [("cur", cur), ("prev", prev), ("ly", ly)]
        spans = [(k, s) for k, s in spans if s is not None]
        lo = min(min(s.first for _, s in spans), weeks[0])
        hi = max(max(s.last for _, s in spans), weeks[1] + timedelta(days=6))
        rows = _rows(lo, hi, sources)
        sv = values(column("span", String), column("span_first", Date), column("span_last", Date), name="ov_spans").data(
            [(k, s.first, s.last) for k, s in spans])
        if first_days:  # each Shopify buyer's first counted order day, ever (new customers)
            fd = (select(Order.customer_id, func.min(sale_day()).label("first_day"))
                  .where(counted(), Order.source_type.in_(OWN_STORE_SOURCES),
                         Order.customer_id.in_(select(rows.c.customer_id).where(rows.c.customer_id.is_not(None))))
                  .group_by(Order.customer_id).subquery("ov_first"))
            first = fd.c.first_day
        else:
            fd, first = None, cast(null(), Date)
        q = select(rows, sv.c.span, sv.c.span_first, sv.c.span_last, first.label("first_day")).select_from(rows).join(
            sv, and_(rows.c.day >= sv.c.span_first, rows.c.day <= sv.c.span_last))
        if fd is not None:
            q = q.outerjoin(fd, fd.c.customer_id == rows.c.customer_id)
        by_span = q.cte("ov_by_span")
        wk = (rows.c.day - cast(extract("dow", rows.c.day), Integer)).label("week")  # back to its Sunday
        by_week = select(rows, wk).where(rows.c.day >= weeks[0], rows.c.day <= weeks[1] + timedelta(days=6)).cte("ov_by_week")
        cube_span, cube_week = _cube(by_span, "span", "ov_cube_span"), _cube(by_week, "week", "ov_cube_week")
        stmt = union_all(*(_select(g, by_span, cube_span, cube_week) for g in groupings))
        with step("sections.query"):
            result = (await self.s.execute(stmt)).all()
        out: dict[str, list[Any]] = defaultdict(list)
        for r in result:
            out[r.grouping].append(r)
        return out

    @requires(READ)
    async def read(self, section: str = "all", period: str = "ytd", first: date | None = None, last: date | None = None) -> dict[str, Any]:
        if section not in SECTIONS:
            raise InvalidInput("overview.section", "an unknown section", {"allowed": list(SECTIONS)})
        today = clock().today()
        cur, prev, ly = periods(period, today, first, last)
        weeks = (week_start(min(cur.first, cur.last - timedelta(days=363))), week_start(cur.last))
        head = {"section": section, "period": period, "today": today.isoformat(), "current": cur.as_dict(),
                "previous": prev.as_dict() if prev else None, "last_year": ly.as_dict(),
                "basis": _basis(section, cur)}
        with step(f"sections.{section}"):
            body = await {"all": self._all, "retail": self._retail, "online": self._online}[section](cur, prev, ly, weeks)
        return {**head, **body}

    # --- the sections -------------------------------------------------------------------------------------------------

    async def _all(self, cur: Span, prev: Span | None, ly: Span, weeks: tuple[date, date]) -> dict[str, Any]:
        sale = lambda r: and_(r.c.state == "sale", r.c.section != "other")  # noqa: E731
        other = lambda r: and_(r.c.state == "sale", r.c.section == "other")  # noqa: E731
        g = await self._run([
            Grouping("total", ("span", "currency"), sale),
            Grouping("by_section", ("span", "section", "currency"), sale),
            Grouping("by_brand", ("span", "brand", "currency"), sale),
            Grouping("not_sales", ("span", "source", "currency"), other),
            Grouping("weeks", ("week", "section", "currency"), sale, weeks=True),
        ], cur, prev, ly, weeks, None)
        with step("sections.answer"):
            m = _Money(g)
            return {
                "currencies": m.currencies,
                "kpis": _per_span(prev, lambda k: m.strip(m.one(g["total"], span=k))),
                "sections": [{"section": sec, **_per_span(prev, lambda k, sec=sec: m.strip(m.one(g["by_section"], span=k, section=sec)))}
                             for sec in ("retail", "online")],
                "brands": [{"brand": b, **{s: m.strip(m.one(g["by_brand"], span=k, brand=b)) for k, s in (("cur", "current"), ("ly", "last_year"))}}
                           for b in m.keys(g["by_brand"], "brand", span="cur")],
                "not_in_sales": [{"source": src, "orders": int(sum(r.orders for r in g["not_sales"] if r.span == "cur" and r.source == src)),
                                  "ea": int(sum(r.ea for r in g["not_sales"] if r.span == "cur" and r.source == src))}
                                 for src in m.keys(g["not_sales"], "source", span="cur")],
                "weeks": m.weeks(weeks, cur, g["weeks"], "section", lambda a: m.strip(a)),
            }

    async def _retail(self, cur: Span, prev: Span | None, ly: Span, weeks: tuple[date, date]) -> dict[str, Any]:
        sale = lambda r: r.c.state == "sale"  # noqa: E731
        g = await self._run([
            Grouping("total", ("span", "currency"), sale),
            Grouping("by_channel", ("span", "channel", "channel_name", "currency"), sale),
            Grouping("by_dc", ("span", "channel", "dc", "dc_name", "currency"), sale),
            Grouping("by_item", ("span", "item", "item_name", "brand", "currency"), lambda r: and_(r.c.state == "sale", r.c.item != NO_ITEM)),
            Grouping("weeks", ("week", "channel", "currency"), sale, weeks=True),
        ], cur, prev, ly, weeks, RETAIL_SOURCES)
        with step("sections.answer"):
            m = _Money(g)
            total = {k: m.one(g["total"], span=k) for k, _ in _SPANS}
            channels = m.ranked(g["by_channel"], "channel")
            return {
                "currencies": m.currencies,
                "kpis": _per_span(prev, lambda k: m.retail(total[k])),
                "channels": [{"key": c, "name": m.name(g["by_channel"], "channel", c, "channel_name"),
                              "current": m.retail(m.one(g["by_channel"], span="cur", channel=c)),
                              "last_year": m.retail(m.one(g["by_channel"], span="ly", channel=c)),
                              "share": m.share(m.one(g["by_channel"], span="cur", channel=c), total["cur"]),
                              "dcs": [{"node_id": d, "name": m.name(g["by_dc"], "dc", d, "dc_name"),
                                       "current": m.retail(m.one(g["by_dc"], span="cur", channel=c, dc=d))}
                                      for d in m.ranked(g["by_dc"], "dc", channel=c) if d is not None]}
                             for c in channels],
                "products": [{"item_code": i, "name": m.name(g["by_item"], "item", i, "item_name") or i,
                              "brand": m.name(g["by_item"], "item", i, "brand"),
                              "current": m.retail(m.one(g["by_item"], span="cur", item=i)),
                              "last_year": m.retail(m.one(g["by_item"], span="ly", item=i)),
                              "share": m.share(m.one(g["by_item"], span="cur", item=i), total["cur"])}
                             for i in m.ranked(g["by_item"], "item")],
                "weeks": m.weeks(weeks, cur, g["weeks"], "channel", m.retail),
            }

    async def _online(self, cur: Span, prev: Span | None, ly: Span, weeks: tuple[date, date]) -> dict[str, Any]:
        sale = lambda r: r.c.state == "sale"  # noqa: E731
        g = await self._run([
            Grouping("total", ("span", "currency"), sale),
            Grouping("by_source", ("span", "source", "channel", "channel_name", "currency"), sale),
            Grouping("buyers", ("span", "source"), sale, customers=True),
            Grouping("states", ("span", "source", "state", "currency"), None),
            Grouping("by_item", ("span", "source", "item", "item_name", "brand", "currency"),
                     lambda r: and_(r.c.state == "sale", r.c.item != NO_ITEM)),
            Grouping("weeks", ("week", "source", "currency"), sale, weeks=True),
        ], cur, prev, ly, weeks, ONLINE_SOURCES, first_days=True)
        with step("sections.answer"):
            m = _Money(g)
            total = {k: m.one(g["total"], span=k) for k, _ in _SPANS}
            sources = m.ranked(g["by_source"], "source")
            states = g["states"]

            def channel(src: str, k: str) -> dict[str, Any]:
                st = {s: int(sum(r.orders for r in states if r.span == k and r.source == src and r.state == s))
                      for s in ("sale", "pending", "cancelled")}
                a = m.one(g["by_source"], span=k, source=src)
                b = m.one(g["buyers"], span=k, source=src)
                a["customers"], a["new_customers"] = b["customers"], b["new_customers"]
                return {**m.online(a, customers=src in OWN_STORE_SOURCES), "pending_orders": st["pending"],
                        "cancelled_orders": st["cancelled"],
                        "cancel_rate": round(st["cancelled"] / sum(st.values()), 4) if sum(st.values()) else None}

            items = m.ranked(g["by_item"], "item")
            return {
                "currencies": m.currencies,
                "kpis": _per_span(prev, lambda k: m.online(total[k], customers=False)),
                "channels": [{"source": src, "name": m.name(g["by_source"], "source", src, "channel_name"),
                              **_per_span(prev, lambda k, src=src: channel(src, k))} for src in sources],
                "products": [{"item_code": i, "name": m.name(g["by_item"], "item", i, "item_name") or i,
                              "brand": m.name(g["by_item"], "item", i, "brand"),
                              "cans": {src: int(m.one(g["by_item"], span="cur", item=i, source=src)["cans"]) for src in sources},
                              "current": m.online(m.one(g["by_item"], span="cur", item=i), customers=False)}
                             for i in items if m.one(g["by_item"], span="cur", item=i)["cans"]],
                "marketing_items": [{"item_code": i, "name": m.name(g["by_item"], "item", i, "item_name") or i,
                                     "ea": int(m.one(g["by_item"], span="cur", item=i)["marketing_ea"])}
                                    for i in items if m.one(g["by_item"], span="cur", item=i)["marketing_ea"]],
                "weeks": m.weeks(weeks, cur, g["weeks"], "source", lambda a: m.online(a, customers=False)),
                "own_store": await self._own_store(cur, m),
            }

    async def _own_store(self, cur: Span, m: _Money) -> dict[str, Any]:
        """Our own store's sales of the period (Shopify: Amazon names no buyer and no city), as the old Home: how many
        orders hold 1, 2, … paid cans (a free sample or gift is no paid can), and the top cities by cans."""
        rows = _rows(cur.first, cur.last, OWN_STORE_SOURCES)
        per = (select(rows.c.id, rows.c.place_id, rows.c.currency, func.max(rows.c.order_value).label("value"),
                      func.sum(case((rows.c.value > 0, rows.c.cans), else_=0)).label("paid"), func.sum(rows.c.cans).label("cans"))
               .where(rows.c.state == "sale").group_by(rows.c.id, rows.c.place_id, rows.c.currency).subquery("ov_shop"))
        with step("sections.own_store"):
            by_paid = (await self.s.execute(select(per.c.paid, func.count()).group_by(per.c.paid))).all()
            by_place = (await self.s.execute(
                select(per.c.place_id, per.c.currency, func.count().label("orders"), func.sum(per.c.cans).label("cans"),
                       func.sum(per.c.value).label("value")).where(per.c.place_id.is_not(None))
                .group_by(per.c.place_id, per.c.currency))).all()
        sizes = [0] * len(SIZES)
        for paid, n in by_paid:
            sizes[next(i for i, (_, a, b) in enumerate(SIZES) if int(paid or 0) >= a and (b is None or int(paid or 0) <= b))] += n
        places: dict[int, dict[str, Any]] = defaultdict(lambda: {"orders": 0, "cans": 0, "values": defaultdict(Decimal)})
        for r in by_place:
            p = places[r.place_id]
            p["orders"] += int(r.orders)
            p["cans"] += int(r.cans or 0)
            p["values"][r.currency] += Decimal(r.value or 0)
        top = sorted(places.items(), key=lambda kv: (-kv[1]["cans"], -kv[1]["orders"], kv[0]))[:TOP_CITIES]
        names: dict[int, dict[str, Any]] = {}
        if top:
            parent = aliased(Place)
            names = {r[0]: {"name": r[1], "province": r[2] or r[3]} for r in (await self.s.execute(
                select(Place.id, Place.name, parent.code, parent.name).outerjoin(parent, parent.id == Place.parent_id)
                .where(Place.id.in_([k for k, _ in top])))).all()}

        def city(pid: int, p: dict[str, Any]) -> dict[str, Any]:
            value, values = m.money(p["values"])
            return {"place_id": pid, **names.get(pid, {"name": str(pid), "province": None}), "orders": p["orders"],
                    "cans": p["cans"], "value": value, "values": values}
        return {"sources": list(OWN_STORE_SOURCES),
                "order_sizes": [{"label": lab, "min": a, "max": b, "orders": sizes[i]} for i, (lab, a, b) in enumerate(SIZES)],
                "cities": [city(pid, p) for pid, p in top]}


_SPANS = (("cur", "current"), ("prev", "previous"), ("ly", "last_year"))


def _per_span(prev: Span | None, measure: Any) -> dict[str, Any]:
    """current / previous / last_year; previous is None when the period has none (ytd), as in the old overview."""
    return {s: (measure(k) if k != "prev" or prev is not None else None) for k, s in _SPANS}


class _Money:
    """Folds the grouped rows (one per currency) into measures: values per currency, `value` only with one currency."""

    def __init__(self, g: dict[str, list[Any]]) -> None:
        # The sales' currencies only (the periods' total and the weeks): a currency seen only on a pending, cancelled or
        # not-a-sale order does not split the answer.
        self.currencies = sorted({r.currency for name in ("total", "weeks") for r in g.get(name, []) if r.currency is not None})

    def one(self, rows: list[Any], **keys: Any) -> dict[str, Any]:
        a: dict[str, Any] = {"values": defaultdict(Decimal), "shipped": defaultdict(Decimal), "orders": 0, "paid_orders": 0,
                             "cans": Decimal(0), "cases": Decimal(0), "marketing_ea": Decimal(0), "ea": Decimal(0),
                             "customers": 0, "new_customers": 0, "found": False}
        for r in rows:
            if all(getattr(r, k) == v for k, v in keys.items()):
                a["found"] = True
                a["values"][r.currency] += Decimal(r.value)
                a["shipped"][r.currency] += Decimal(r.shipped_value)
                for k in ("orders", "paid_orders", "customers", "new_customers"):
                    a[k] += int(getattr(r, k))  # an order has one currency: its rows add up
                for k in ("cans", "cases", "marketing_ea", "ea"):
                    a[k] += Decimal(getattr(r, k))
        return a

    def keys(self, rows: list[Any], key: str, **where: Any) -> list[Any]:
        return sorted({getattr(r, key) for r in rows if all(getattr(r, k) == v for k, v in where.items())}, key=lambda x: (x is None, str(x)))

    def ranked(self, rows: list[Any], key: str, **where: Any) -> list[Any]:
        """The key's values by this period's value (then last year's), largest first."""
        total: dict[Any, Decimal] = defaultdict(Decimal)
        for r in rows:
            if all(getattr(r, k) == v for k, v in where.items()):
                total[getattr(r, key)] += Decimal(r.value) * (1 if r.span == "cur" else Decimal("1e-9"))
        return sorted(total, key=lambda k: (-total[k], str(k)))

    def name(self, rows: list[Any], key: str, value: Any, col: str) -> Any:
        return next((getattr(r, col) for r in rows if getattr(r, key) == value and getattr(r, col) is not None), None)

    def money(self, values: dict[str, Decimal]) -> tuple[str | None, dict[str, str]]:
        per = {c: str(Decimal(values.get(c, 0)).quantize(CENT)) for c in self.currencies}
        return (per[self.currencies[0]] if len(self.currencies) == 1 else ("0.00" if not self.currencies else None)), per

    def strip(self, a: dict[str, Any]) -> dict[str, Any]:
        value, values = self.money(a["values"])
        return {"value": value, "values": values, "cans": int(a["cans"]), "cases": float(a["cases"].quantize(Decimal("0.1")))}

    def share(self, part: dict[str, Any], whole: dict[str, Any]) -> float | None:
        if len(self.currencies) != 1:
            return None
        w = whole["values"].get(self.currencies[0], Decimal(0))
        return float(part["values"].get(self.currencies[0], Decimal(0)) / w) if w else None

    def retail(self, a: dict[str, Any]) -> dict[str, Any]:
        shipped, shipped_values = self.money(a["shipped"])
        m = {**self.strip(a), "orders": a["orders"], "shipped_value": shipped, "shipped_values": shipped_values}
        m["average_order"] = str((Decimal(m["value"]) / a["orders"]).quantize(CENT)) if m["value"] is not None and a["orders"] else None
        return m

    def online(self, a: dict[str, Any], *, customers: bool) -> dict[str, Any]:
        m = {**self.strip(a), "orders": a["orders"], "paid_orders": a["paid_orders"]}
        m["aov"] = str((Decimal(m["value"]) / a["paid_orders"]).quantize(CENT)) if m["value"] is not None and a["paid_orders"] else None
        m["cans_per_order"] = float(round(a["cans"] / a["orders"], 2)) if a["orders"] else None
        m["customers"] = a["customers"] if customers else None
        m["new_customers"] = a["new_customers"] if customers else None
        return m

    def weeks(self, weeks: tuple[date, date], cur: Span, rows: list[Any], key: str, fmt: Any) -> list[dict[str, Any]]:
        out = []
        d = weeks[0]
        while d <= weeks[1]:
            here = [r for r in rows if r.week == d]
            out.append({"start": d.isoformat(), "end": (d + timedelta(days=6)).isoformat(), "label": week_label(d),
                        "in_period": d + timedelta(days=6) >= cur.first and d <= cur.last,
                        "by": {str(k): fmt(self.one(here, **{key: k})) for k in self.keys(here, key)}})
            d += timedelta(days=7)
        return out


def _basis(section: str, cur: Span) -> dict[str, Any]:
    """What the section counts, from the same constants its query reads."""
    sources = {"all": (*RETAIL_SOURCES, *ONLINE_SOURCES), "retail": RETAIL_SOURCES, "online": ONLINE_SOURCES}[section]
    return {"sources": list(sources), "sale_only_in": {s: list(v) for s, v in SALE_ONLY_IN.items() if s in sources},
            "unit": "EA", "units": UNITS, "net_of_returns": True, "cans_of_kind": PRODUCT, "day": list(DAY_SOURCES),
            **cur.as_dict(), "excluded_statuses": list(measures.NOT_COUNTED)}
