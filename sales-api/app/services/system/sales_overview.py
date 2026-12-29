"""The Sales overview (Sales → Home, user 2026-12-15): sell-in by channel and product, the online store's week, against
the previous period and the same period last year, and the weeks around it.

What counts and how much, from app/services/system/sales_measures.py (the definitions Sales by group uses):
- Orders neither Draft nor Cancelled; removed lines left out; historical orders (read from Zoho / Shopify) count.
- Value: the goods value before shipping — online: the Shopify or Amazon subtotal less refunded lines (Amazon refunds: P2); other: the lines at the PO
  price. Per product, an order's value is split over its lines by their amount at the PO price (by their EA when the
  lines have no price), so the products add up to the order.
- Units: EA ordered net of returns (`net_ordered_ea`), not EA shipped: the value is priced on the ordered quantity, an
  order counts from the day it arrives, and the Shopify history has no shipments. Cases: EA ÷ the item's CASE unit
  (items without a CASE unit give no cases).
- Currencies are never added together: every value is given per currency (`values`); `value` only when the whole answer
  holds one currency (`currencies`), as in Sales by group.

Which day an order counts on — its order date (the PO date of a retail order, the day a Shopify order was placed),
else the day it was received (Toronto). Not the Received day alone, as Sales by group uses: the Shopify history was
read into Sales on one day (2026-11-11, ~7.5k orders placed 2024-06 … 2026-10), so by Received every one of those
sales would fall in one week. The Orders list's links filter on the order date (an order without one is not linked).

Channel: the order's account in the customer tree (the node at depth 2 above where the order is filed: Walmart,
Loblaws, Shopify …); an order filed nowhere, or at a channel itself, falls back to its partner. Products: the line's
item (a line without one: "No item").

Periods (the business day, Toronto, from the platform clock): this_week (Sunday … today), last_week, last_4_weeks (the
4 whole weeks before this one), this_month (the 1st … today), ytd (1 Jan … today), custom (from … to, at most about
three years). Previous: the same span just before (this_month: the previous month's same days; ytd: none). Last year:
week periods 364 days back (the same weekdays), the others the same dates a year back (29 Feb → 28 Feb).

Weeks start on Sunday. A week's label is "YYYY WKnn": week 1 is the week holding 1 January, and a week belongs to the
year of its Saturday (2026-11-29 → "2026 WK49"; 2026-12-27 … 2027-01-02 → "2027 WK01"). The weekly series covers the
period's weeks and at least the 52 weeks up to its last day.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Literal

from sqlalchemy import Integer, Numeric, and_, cast, func, literal, or_, select
from sqlalchemy.orm import aliased

from app.models.config import Item, ItemUnit, Partner
from app.models.customers import CustomerNode, Place
from app.models.orders import Order, OrderLine
from app.platform.authorization import requires
from app.platform.clock import business_date_sql, clock
from app.platform.errors import InvalidInput
from app.platform.services import Service
from app.platform.timing import step
from app.services.system import sales_measures as measures
from app.services.system.sales_measures import (
    EA_MEASURES, ONLINE, OWN_STORE, counted, goods_value, line_counts, order_lines, order_refunds, po_amount,
)

READ = "sales.read"
Period = Literal["this_week", "last_week", "last_4_weeks", "this_month", "ytd", "custom"]
PERIODS = ("this_week", "last_week", "last_4_weeks", "this_month", "ytd", "custom")
MAX_DAYS = 3 * 366 + 1
TOP_CITIES = 10
NO_ITEM = ""
# Cans per online order (paid EA: free samples and gifts are not counted): label, low, high (None: no end).
SIZES = (("Free only", 0, 0), ("1", 1, 1), ("2", 2, 2), ("3", 3, 3), ("4", 4, 4), ("5", 5, 5), ("6", 6, 6),
         ("7–11", 7, 11), ("12+", 12, None))
CENT = Decimal("0.01")
# What the overview counts, read by its queries and by the "what is counted" line of each section (`basis`), so the
# line cannot say other than the numbers: the day an order counts on (the first of these it has), the EA counted.
DAY_SOURCES = ("order_date", "received")
UNITS = "ordered"
_DAYS = {"order_date": lambda: Order.order_date, "received": lambda: business_date_sql(Order.first_received_at)}
_CHANNELS_LISTED = 8


def sale_day() -> Any:
    """The day an order counts on: its order date, else its Received day (Toronto) (DAY_SOURCES)."""
    return func.coalesce(*(_DAYS[k]() for k in DAY_SOURCES))


def sale_day_between(lo: date, hi: date) -> Any:
    """`sale_day()` between lo and hi, written so the planner can estimate it: the first DAY_SOURCES day the order has,
    in range (the same orders as `sale_day().between(lo, hi)`)."""
    days = [_DAYS[k]() for k in DAY_SOURCES]
    return or_(*(and_(*(d.is_(None) for d in days[:i]), days[i].between(lo, hi)) for i in range(len(days))))


def basis(cur: Span, sources: tuple[str, ...] | None, channels: list[str]) -> dict[str, Any]:
    """What a section's numbers are, from the constants its query reads: the order sources (None: every one), the
    channels holding its orders in the period (the first few by value, and how many more), the unit, the day, the days
    and the statuses left out."""
    return {"sources": list(sources) if sources is not None else None, "channels": channels[:_CHANNELS_LISTED],
            "more_channels": max(len(channels) - _CHANNELS_LISTED, 0), "unit": "EA", "units": UNITS,
            "net_of_returns": True,  # every EA_MEASURES measure is net of returns
            "day": list(DAY_SOURCES), **cur.as_dict(), "excluded_statuses": list(measures.NOT_COUNTED)}


def week_start(d: date) -> date:
    return d - timedelta(days=(d.weekday() + 1) % 7)  # Monday is 0: back to Sunday


def week_label(start: date) -> str:
    year = (start + timedelta(days=6)).year
    return f"{year} WK{(start - week_start(date(year, 1, 1))).days // 7 + 1:02d}"


def year_back(d: date) -> date:
    try:
        return d.replace(year=d.year - 1)
    except ValueError:  # 29 February
        return d.replace(year=d.year - 1, day=28)


@dataclass(frozen=True)
class Span:
    first: date
    last: date

    def __contains__(self, d: date) -> bool:
        return self.first <= d <= self.last

    def back(self, days: int) -> Span:
        return Span(self.first - timedelta(days=days), self.last - timedelta(days=days))

    def as_dict(self) -> dict[str, str]:
        return {"from": self.first.isoformat(), "to": self.last.isoformat()}


def periods(period: str, today: date, first: date | None = None, last: date | None = None
            ) -> tuple[Span, Span | None, Span]:
    """The period, the previous one (None for ytd) and the same period last year."""
    if period not in PERIODS:
        raise InvalidInput("overview.period", "an unknown period", {"allowed": list(PERIODS)})
    sunday = week_start(today)
    if period in ("this_week", "last_week", "last_4_weeks"):
        cur = {"this_week": Span(sunday, today), "last_week": Span(sunday - timedelta(7), sunday - timedelta(1)),
               "last_4_weeks": Span(sunday - timedelta(28), sunday - timedelta(1))}[period]
        step = 28 if period == "last_4_weeks" else 7
        return cur, cur.back(step), cur.back(364)
    if period == "this_month":
        cur = Span(today.replace(day=1), today)
        end_prev = cur.first - timedelta(1)
        start_prev = end_prev.replace(day=1)
        prev = Span(start_prev, min(end_prev, start_prev + timedelta(days=today.day - 1)))
        return cur, prev, Span(year_back(cur.first), year_back(cur.last))
    if period == "ytd":
        cur = Span(today.replace(month=1, day=1), today)
        return cur, None, Span(year_back(cur.first), year_back(cur.last))
    if first is None or last is None:
        raise InvalidInput("overview.range", "a custom period needs from and to", {})
    if first > last:
        raise InvalidInput("overview.range", "from is after to", {"from": first.isoformat(), "to": last.isoformat()})
    days = (last - first).days + 1
    if days > MAX_DAYS:
        raise InvalidInput("overview.range_too_long", "a range is at most three years", {"max_days": MAX_DAYS})
    if first.year < 2:
        raise InvalidInput("overview.range", "from is before the first day there is", {"from": first.isoformat()})
    cur = Span(first, last)
    return cur, cur.back(days), Span(year_back(first), year_back(last))


@dataclass
class Acc:
    """Measures summed over orders: each order counted once (`ids`), EA, cases, value per currency."""
    ids: set[int] = field(default_factory=set)
    ea: int = 0
    cases: Decimal = Decimal(0)
    values: dict[str, Decimal] = field(default_factory=lambda: defaultdict(Decimal))
    customers: set[int] = field(default_factory=set)
    new: set[int] = field(default_factory=set)

    def add(self, order_id: int, currency: str, value: Decimal, ea: int, cases: Decimal) -> None:
        self.ids.add(order_id)
        self.ea += ea
        self.cases += cases
        self.values[currency] += value


class _Out:
    """Writes measures in the answer's currencies: `value` only when it holds one."""

    def __init__(self, currencies: list[str]) -> None:
        self.currencies = currencies

    def money(self, values: dict[str, Decimal]) -> tuple[str | None, dict[str, str]]:
        per = {c: str(Decimal(values.get(c, 0)).quantize(CENT)) for c in self.currencies}
        one = per[self.currencies[0]] if len(self.currencies) == 1 else ("0.00" if not self.currencies else None)
        return one, per

    def measures(self, a: Acc | None) -> dict[str, Any]:
        a = a or Acc()
        value, values = self.money(a.values)
        return {"orders": len(a.ids), "ea": a.ea, "cases": float(a.cases.quantize(Decimal("0.1"))),
                "value": value, "values": values}

    def online(self, a: Acc | None) -> dict[str, Any]:
        a = a or Acc()
        m = self.measures(a)
        n = len(a.ids)
        m["aov"] = str((Decimal(m["value"]) / n).quantize(CENT)) if m["value"] is not None and n else None
        m["ea_per_order"] = round(a.ea / n, 2) if n else None
        m["customers"] = len(a.customers)
        m["new_customers"] = len(a.new)
        return m


def _share(part: Acc, whole: Acc, currencies: list[str]) -> float | None:
    """A value's share of the whole (one currency only); null when there is no one value or the whole is 0."""
    if len(currencies) != 1:
        return None
    w = whole.values.get(currencies[0], Decimal(0))
    return float(part.values.get(currencies[0], Decimal(0)) / w) if w else None


class SalesOverview(Service):
    """The Sales overview: `read(period, from, to)` (sales.read)."""

    async def _orders(self, lo: date, hi: date) -> list[Any]:
        day = sale_day().label("day")
        base = (select(Order.id, day, Order.currency, Order.source_type, Order.subtotal, Order.customer_id,
                       Order.place_id, Order.customer_node_id, Order.partner_code)
                .where(counted(), sale_day() >= lo, sale_day() <= hi).cte("overview_orders"))
        ids = select(base.c.id)
        lines = order_lines(ids)
        refunds = order_refunds(ids)
        online = base.c.source_type.in_(OWN_STORE)  # the Online store section: our own store only (Amazon is not)
        node = aliased(CustomerNode)
        account = aliased(CustomerNode)
        account_id = cast(func.nullif(func.split_part(node.path, "/", 3), ""), Integer)
        value = goods_value(base.c.source_type.in_(ONLINE), base.c.subtotal, lines.c.po, refunds.c.refunded).cast(Numeric(16, 2))
        q = (select(base.c.id, base.c.day, base.c.currency, online.label("online"), base.c.customer_id, base.c.place_id,
                    base.c.partner_code, account.id.label("account_id"), account.name.label("account_name"),
                    Partner.name.label("partner_name"), value.label("value"), func.coalesce(lines.c.po, 0).label("po"))
             .select_from(base).outerjoin(lines, lines.c.order_id == base.c.id)
             .outerjoin(refunds, refunds.c.order_id == base.c.id)
             .outerjoin(node, node.id == base.c.customer_node_id)
             .outerjoin(account, (account.id == account_id) & (account.depth == 2))
             .outerjoin(Partner, Partner.code == base.c.partner_code))
        return list((await self.s.execute(q)).all())

    async def _lines(self, lo: date, hi: date) -> dict[int, list[tuple[str, int, Decimal]]]:
        """Per order: (item, net ordered EA, amount at the PO price) for each of its items."""
        ids = select(Order.id).where(counted(), sale_day() >= lo, sale_day() <= hi)
        q = (select(OrderLine.order_id, func.coalesce(OrderLine.item_code, literal(NO_ITEM)).label("item"),
                    func.sum(EA_MEASURES[UNITS]()).label("ea"), func.coalesce(func.sum(po_amount()), 0).label("po"))
             .where(line_counts(), OrderLine.order_id.in_(ids)).group_by(OrderLine.order_id, "item"))
        out: dict[int, list[tuple[str, int, Decimal]]] = defaultdict(list)
        for r in (await self.s.execute(q)).all():
            out[r.order_id].append((r.item, int(r.ea or 0), Decimal(r.po or 0)))
        return out

    async def _first_online_days(self, customers: set[int]) -> dict[int, date]:
        """Each buyer's first counted online order day, ever."""
        if not customers:
            return {}
        q = (select(Order.customer_id, func.min(sale_day())).where(counted(), Order.source_type.in_(OWN_STORE),
                                                                     Order.customer_id.in_(customers))
             .group_by(Order.customer_id))
        return dict((await self.s.execute(q)).all())

    @requires(READ)
    async def read(self, period: str = "ytd", first: date | None = None, last: date | None = None) -> dict[str, Any]:
        today = clock().today()
        cur, prev, ly = periods(period, today, first, last)
        weeks_from = week_start(min(cur.first, cur.last - timedelta(days=363)))
        weeks_to = week_start(cur.last)
        spans = [s for s in (cur, prev, ly) if s is not None]
        lo = min(min(s.first for s in spans), weeks_from)
        hi = max(cur.last, weeks_to + timedelta(days=6))
        with step("overview.orders"):
            orders = await self._orders(lo, hi)
        with step("overview.lines"):
            lines = await self._lines(lo, hi)
        with step("overview.cases"):
            cases_per = dict((await self.s.execute(select(ItemUnit.item_code, ItemUnit.factor_ea)
                                                   .where(ItemUnit.unit == "CASE"))).all())
        with step("overview.first_online"):
            firsts = await self._first_online_days({o.customer_id for o in orders if o.online and o.customer_id})
        currencies = sorted({o.currency for o in orders})
        out = _Out(currencies)

        total = {k: Acc() for k in ("cur", "prev", "ly")}
        online = {k: Acc() for k in ("cur", "prev", "ly")}
        channels: dict[str, dict[str, Acc]] = defaultdict(lambda: defaultdict(Acc))
        channel_info: dict[str, dict[str, Any]] = {}
        products: dict[str, dict[str, Acc]] = defaultdict(lambda: defaultdict(Acc))
        online_products: dict[str, Acc] = defaultdict(Acc)
        weeks: dict[date, dict[str, Acc]] = defaultdict(lambda: defaultdict(Acc))
        online_weeks: dict[date, Acc] = defaultdict(Acc)
        online_week_items: dict[date, dict[str, int]] = defaultdict(lambda: defaultdict(int))
        sizes = [0] * len(SIZES)
        cities: dict[int, Acc] = defaultdict(Acc)
        online_channels: set[str] = set()  # the channels the online store's orders of the period are filed under

        with step("overview.pass"):
            for o in orders:
                its = lines.get(o.id, [])
                po = sum((p for _, _, p in its), Decimal(0))
                ea_all = sum(e for _, e, _ in its)
                # The order's value split over its items: by amount, else by EA, else all on "No item".
                parts: list[tuple[str, int, Decimal, Decimal]] = []
                for item, ea, p in its:
                    weight = (p / po) if po else (Decimal(ea) / ea_all if ea_all else None)
                    share = Decimal(o.value) * weight if weight is not None else Decimal(0)
                    factor = cases_per.get(item)
                    parts.append((item, ea, share, Decimal(ea) / factor if factor else Decimal(0)))
                if not its or (not po and not ea_all):
                    parts.append((NO_ITEM, 0, Decimal(o.value) - sum((s for _, _, s, _ in parts), Decimal(0)), Decimal(0)))
                ea = sum(p[1] for p in parts)
                cases = sum((p[3] for p in parts), Decimal(0))
                value = Decimal(o.value)
                if o.account_id is not None:
                    key = f"node:{o.account_id}"
                    channel_info.setdefault(key, {"key": key, "name": o.account_name, "node_id": o.account_id, "partner_code": None})
                else:
                    key = f"partner:{o.partner_code}"
                    channel_info.setdefault(key, {"key": key, "name": o.partner_name or o.partner_code, "node_id": None,
                                                  "partner_code": o.partner_code})
                ws = week_start(o.day)
                if weeks_from <= ws <= weeks_to:
                    weeks[ws][key].add(o.id, o.currency, value, ea, cases)
                    if o.online:
                        online_weeks[ws].add(o.id, o.currency, value, ea, cases)
                        if o.customer_id:
                            online_weeks[ws].customers.add(o.customer_id)
                            if firsts.get(o.customer_id) == o.day:
                                online_weeks[ws].new.add(o.customer_id)
                        for item, e, _, _ in parts:
                            online_week_items[ws][item] += e
                for k, span in (("cur", cur), ("prev", prev), ("ly", ly)):
                    if span is None or o.day not in span:
                        continue
                    total[k].add(o.id, o.currency, value, ea, cases)
                    channels[key][k].add(o.id, o.currency, value, ea, cases)
                    for item, e, s, c in parts:
                        products[item][k].add(o.id, o.currency, s, e, c)
                    if o.online:
                        online[k].add(o.id, o.currency, value, ea, cases)
                        if o.customer_id:
                            online[k].customers.add(o.customer_id)
                            first_day = firsts.get(o.customer_id)
                            if first_day is not None and first_day in span:
                                online[k].new.add(o.customer_id)
                        if k == "cur":
                            online_channels.add(key)
                            for item, e, s, c in parts:
                                online_products[item].add(o.id, o.currency, s, e, c)
                            paid = sum(e for item, e, s, _ in parts if s > 0)
                            sizes[next(i for i, (_, a, b) in enumerate(SIZES) if paid >= a and (b is None or paid <= b))] += 1
                            if o.place_id is not None:
                                cities[o.place_id].add(o.id, o.currency, value, ea, cases)

        with step("overview.names"):
            names = dict((await self.s.execute(select(Item.item_code, Item.description))).all())
        top = sorted(cities.items(), key=lambda kv: (-kv[1].ea, -len(kv[1].ids), kv[0]))[:TOP_CITIES]
        with step("overview.places"):
            place_names = await self._place_names([p for p, _ in top])

        with step("overview.answer"):
            def rank(acc: dict[str, Acc]) -> tuple:
                a = acc.get("cur") or Acc()
                return (-sum(a.values.values(), Decimal(0)), -a.ea)

            # A fixed channel order (the weekly chart's colours follow the channel, not its rank this period): by value over
            # the whole window read.
            window = {k: sum((w[k].values.get(c, Decimal(0)) for w in weeks.values() for c in currencies), Decimal(0))
                      for k in channel_info}
            order = sorted(channel_info, key=lambda k: (-window.get(k, Decimal(0)), channel_info[k]["name"] or ""))
            ranked = sorted(channel_info, key=lambda k: (*rank(channels[k]), order.index(k)))
            week_rows = []
            d = weeks_from
            while d <= weeks_to:
                week_rows.append({"start": d.isoformat(), "end": (d + timedelta(days=6)).isoformat(), "label": week_label(d),
                                  "in_period": d + timedelta(days=6) >= cur.first and d <= cur.last,
                                  "channels": {k: out.measures(a) for k, a in weeks[d].items()},
                                  "online": {**out.online(online_weeks[d]), "items": dict(online_week_items[d])}})
                d += timedelta(days=7)

            answer = {
                "period": period, "today": today.isoformat(), "current": cur.as_dict(),
                "previous": prev.as_dict() if prev else None, "last_year": ly.as_dict(), "currencies": currencies,
                "excluded_statuses": list(measures.NOT_COUNTED),
                "basis": {"sell_in": basis(cur, None, [channel_info[k]["name"] for k in ranked if channels[k]["cur"].ids]),
                          "online": basis(cur, OWN_STORE, [channel_info[k]["name"] for k in ranked if k in online_channels])},
                "kpis": {name: {"sell_in": out.measures(total[k]), "online": out.online(online[k])} if (k != "prev" or prev) else None
                         for k, name in (("cur", "current"), ("prev", "previous"), ("ly", "last_year"))},
                "channel_order": [channel_info[k] for k in order],
                "channels": [{**channel_info[k], "current": out.measures(channels[k]["cur"]), "last_year": out.measures(channels[k]["ly"]),
                              "share": _share(channels[k]["cur"], total["cur"], currencies)}
                             for k in ranked if channels[k]["cur"].ids or channels[k]["ly"].ids],
                "products": [{"item_code": i or None, "name": names.get(i) or i or "No item",
                              "current": out.measures(products[i]["cur"]), "last_year": out.measures(products[i]["ly"]),
                              "share": _share(products[i]["cur"], total["cur"], currencies)}
                             for i in sorted(products, key=lambda i: (*rank(products[i]), i))],
                "weeks": week_rows,
                "online": {
                    "products": [{"item_code": i or None, "name": names.get(i) or i or "No item", **out.online(a),
                                  "share": _share(a, online["cur"], currencies)}
                                 for i, a in sorted(online_products.items(), key=lambda kv: (-sum(kv[1].values.values(), Decimal(0)), kv[0]))],
                    "order_sizes": [{"label": lab, "min": a, "max": b, "orders": sizes[i]} for i, (lab, a, b) in enumerate(SIZES)],
                    "cities": [{"place_id": p, **place_names.get(p, {"name": str(p), "province": None}), **out.measures(a)} for p, a in top],
                },
            }
        return answer

    async def _place_names(self, ids: list[int]) -> dict[int, dict[str, Any]]:
        if not ids:
            return {}
        parent = aliased(Place)
        rows = (await self.s.execute(select(Place.id, Place.name, parent.code, parent.name)
                                     .outerjoin(parent, parent.id == Place.parent_id).where(Place.id.in_(ids)))).all()
        return {r[0]: {"name": r[1], "province": r[2] or r[3]} for r in rows}
