"""The Sales overview (Sales → Home, app/services/system/sales_overview.py): periods on Sunday weeks, the previous
period and last year, channels from the customer tree (the partner when an order is filed nowhere), products, the
online store's buyers, and the definitions shared with Sales by group. Synthetic data only."""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from sqlalchemy import select as sa_select

from app.models.customers import Customer
from app.models.orders import Order, OrderLine
from app.models.payments import OrderRefund
from app.platform.actors import SYSTEM_ACTOR
from app.platform.clock import FixedClock, use_clock
from app.platform.errors import InvalidInput
from app.services.system.sales_overview import Span, periods, week_label, week_start
from tests.test_orders import env  # noqa: F401 — a fixture
from tests.test_orders_api import api  # noqa: F401 — a fixture
from tests.test_rollup_report import _listed, at, shop, who  # noqa: F401 — shop is a fixture

R = "/api/v1/reports/sales-overview"
D = date.fromisoformat


# --- the period math (no database) ------------------------------------------------------------------------------------

def test_weeks_start_on_sunday_and_week_1_holds_the_first_of_january():
    assert week_start(D("2026-12-15")) == D("2026-12-13")  # a Tuesday → its Sunday
    assert week_start(D("2026-12-13")) == D("2026-12-13") and week_start(D("2026-12-19")) == D("2026-12-13")
    assert week_label(D("2026-11-29")) == "2026 WK49"       # the Power BI report's "week of Nov 29, 2026 (WK 49)"
    assert week_label(D("2025-12-28")) == "2026 WK01"       # holds 1 Jan 2026: the new year's first week
    assert week_label(D("2026-01-04")) == "2026 WK02"
    assert week_label(D("2026-12-20")) == "2026 WK52"
    assert week_label(D("2026-12-27")) == "2027 WK01" and week_label(D("2027-01-03")) == "2027 WK02"


def test_each_period_its_previous_one_and_last_year():
    today = D("2026-12-15")  # a Tuesday
    s = lambda a, b: Span(D(a), D(b))  # noqa: E731
    assert periods("this_week", today) == (s("2026-12-13", "2026-12-15"), s("2026-12-06", "2026-12-08"), s("2025-12-14", "2025-12-16"))
    assert periods("last_week", today) == (s("2026-12-06", "2026-12-12"), s("2026-11-29", "2026-12-05"), s("2025-12-07", "2025-12-13"))
    assert periods("last_4_weeks", today) == (s("2026-11-15", "2026-12-12"), s("2026-10-18", "2026-11-14"), s("2025-11-16", "2025-12-13"))
    assert periods("this_month", today) == (s("2026-12-01", "2026-12-15"), s("2026-11-01", "2026-11-15"), s("2025-12-01", "2025-12-15"))
    assert periods("ytd", today) == (s("2026-01-01", "2026-12-15"), None, s("2025-01-01", "2025-12-15"))
    # last year of a week period is 52 weeks back: the same weekdays
    assert periods("this_week", today)[2].first.weekday() == 6
    # a month whose previous month is shorter; a leap day a year back
    assert periods("this_month", D("2026-03-31"))[1] == s("2026-02-01", "2026-02-28")
    assert periods("custom", today, D("2024-02-28"), D("2024-02-29")) == (
        s("2024-02-28", "2024-02-29"), s("2024-02-26", "2024-02-27"), s("2023-02-28", "2023-02-28"))


def test_the_year_boundary():
    today = D("2027-01-02")  # a Saturday: the week began in 2026 and is 2027's first
    cur, prev, ly = periods("this_week", today)
    assert cur == Span(D("2026-12-27"), today) and week_label(cur.first) == "2027 WK01"
    assert periods("ytd", today)[0] == Span(D("2027-01-01"), today)
    assert periods("last_week", D("2027-01-03"))[0] == Span(D("2026-12-27"), D("2027-01-02"))
    assert prev == Span(D("2026-12-20"), D("2026-12-26")) and ly == Span(D("2025-12-28"), D("2026-01-03"))


def test_a_bad_period_or_range_is_refused():
    today = D("2026-12-15")
    for args, code in ((("weekly",), "overview.period"), (("custom",), "overview.range"),
                       (("custom", D("2026-05-02"), D("2026-05-01")), "overview.range"),
                       (("custom", D("2023-01-01"), D("2026-12-31")), "overview.range_too_long")):
        with pytest.raises(InvalidInput) as e:
            periods(args[0], today, *args[1:])
        assert e.value.code == code
    assert periods("custom", today, D("2024-01-01"), D("2026-12-31"))[0].last == D("2026-12-31")  # three years: fine


# --- the report -------------------------------------------------------------------------------------------------------

@pytest.fixture
def today():
    use_clock(FixedClock(datetime(2026, 12, 15, 17, 0, tzinfo=timezone.utc)))  # Tuesday 15 Dec, noon in Toronto
    yield D("2026-12-15")
    use_clock(None)


async def _customer(api, email: str) -> int:  # noqa: F811
    async with api.env.factory(SYSTEM_ACTOR) as u:
        c = Customer(email=email, version=1)
        u.session.add(c)
        await u.commit()
        return c.id


async def _order(api, key, node, *, partner="WMT", src="EDI_850", day="2026-12-14", received=None, lines=(),  # noqa: F811
                 subtotal=None, refunded=None, status="Pending", currency="CAD", customer=None, place=None) -> int:
    """An order placed on `day` (its order date), received on `received` (default: the same day), filed at `node` (a
    key of api.ids, or None). Lines: (item, EA, price per EA[, returned EA])."""
    async with api.env.factory(SYSTEM_ACTOR) as u:
        s = u.session
        o = Order(partner_code=partner, source_type=src, source_order_id=key, fulfillment_status=status,
                  invoice_status="Pending", first_received_at=at(received or day), order_date=D(day), version=1,
                  subtotal=subtotal, currency=currency, customer_node_id=api.ids[node] if node else None,
                  customer_id=customer, place_id=place, classified_by="person")
        s.add(o)
        await s.flush()
        for i, (item, ea, price, *ret) in enumerate(lines, 1):
            s.add(OrderLine(order_id=o.id, line_no=i, source={}, item_code=item, ordered_qty=Decimal(ea), qty_ea=ea,
                            unit_price=Decimal(price), returned_ea=ret[0] if ret else 0))
        if refunded is not None:
            s.add(OrderRefund(order_id=o.id, shopify_id=o.id, lines_amount=Decimal(refunded), shipping_amount=Decimal("5.00"),
                              adjustments_amount=0, amount=Decimal(refunded), raw={}))
        await u.commit()
        return o.id


async def _read(api, role="reader", **params):  # noqa: F811
    return await api.get(R, params=params, headers=who(role))


def _by(rows, key, value):
    return next(r for r in rows if r[key] == value)


async def test_sell_in_by_channel_product_and_week_against_last_year(shop, today):  # noqa: F811
    ids = shop.ids
    await _order(shop, "w1", "DC1", lines=[("CF0092", 12, "30"), ("CF0010", 24, "10", 4)])  # 360 + 240; 20 EA net of returns
    await _order(shop, "w2", "WMT", day="2026-12-08", lines=[("CF0092", 6, "30")])  # last week
    await _order(shop, "w-ly", "OTT", day="2025-12-15", lines=[("CF0092", 6, "25")])  # last year, same weekdays
    await _order(shop, "lbl", None, partner="LBL", lines=[("CF0092", 6, "20")])      # filed nowhere: its partner
    await _order(shop, "draft", "DC1", lines=[("CF0092", 600, "30")], status="Draft")  # never counted
    await _order(shop, "cancelled", None, partner="LBL", lines=[("CF0092", 600, "30")], status="Cancelled")
    body = (await _read(shop, period="this_week")).json()
    assert body["current"] == {"from": "2026-12-13", "to": "2026-12-15"} and body["currencies"] == ["CAD"]
    k = body["kpis"]
    assert (k["current"]["sell_in"]["orders"], k["current"]["sell_in"]["ea"], k["current"]["sell_in"]["value"]) == (2, 38, "720.00")
    assert k["current"]["sell_in"]["cases"] == round(18 / 6 + 20 / 12, 1)  # each item's own CASE unit
    assert k["previous"]["sell_in"]["value"] == "180.00" and k["last_year"]["sell_in"]["value"] == "150.00"
    walmart = _by(body["channels"], "key", f"node:{ids['WMT']}")
    assert walmart["name"] == "Walmart" and walmart["current"]["value"] == "600.00" and walmart["last_year"]["value"] == "150.00"
    assert walmart["share"] == pytest.approx(600 / 720)
    loblaws = _by(body["channels"], "key", "partner:LBL")
    assert loblaws["name"] == "Loblaws" and loblaws["node_id"] is None and loblaws["current"]["orders"] == 1
    assert [c["key"] for c in body["channels"]] == [walmart["key"], "partner:LBL"]  # by value
    p = _by(body["products"], "item_code", "CF0092")
    assert (p["current"]["orders"], p["current"]["ea"], p["current"]["value"]) == (2, 18, "480.00")
    assert p["last_year"]["value"] == "150.00"
    # the weekly series: Sunday weeks, labelled, by channel; the period's week is marked
    weeks = body["weeks"]
    assert len(weeks) == 53 and weeks[-1]["label"] == "2026 WK51" and weeks[-1]["start"] == "2026-12-13"
    assert weeks[-1]["in_period"] and not weeks[-2]["in_period"]
    assert weeks[-2]["channels"][walmart["key"]]["value"] == "180.00" and weeks[-1]["channels"]["partner:LBL"]["ea"] == 6
    assert body["channel_order"][0] == {k: walmart[k] for k in ("key", "name", "node_id", "partner_code")}
    # ytd has no previous period; its last year is 1 Jan … 15 Dec 2025
    ytd = (await _read(shop)).json()
    assert ytd["previous"] is None and ytd["kpis"]["previous"] is None
    assert ytd["last_year"] == {"from": "2025-01-01", "to": "2025-12-15"} and ytd["kpis"]["last_year"]["sell_in"]["orders"] == 1
    # the weeks: at least the 52 up to the period's last day (here more than the year's own)
    assert ytd["weeks"][0]["start"] == "2025-12-14" and _by(ytd["weeks"], "start", "2025-12-28")["label"] == "2026 WK01"


async def test_the_order_date_decides_the_day_not_the_day_it_was_read_in(shop, today):  # noqa: F811
    # the Shopify history: read into Sales on one day, placed long before
    await _order(shop, "old", "SHOP", partner="SHOP", src="SHOPIFY", day="2025-06-01", received="2026-12-14",
                 subtotal=Decimal("50.00"), lines=[("CF0092", 2, "25")])
    week = (await _read(shop, period="this_week")).json()
    assert week["kpis"]["current"]["sell_in"]["orders"] == 0
    june = (await _read(shop, period="custom", **{"from": "2025-06-01", "to": "2025-06-07"})).json()
    assert june["kpis"]["current"]["online"]["orders"] == 1 and june["kpis"]["current"]["online"]["value"] == "50.00"
    # the link the page sends lists the same order: its order date in the days, Draft and Cancelled out
    listed = await _listed(shop, ["order_date:between:2025-06-01..2025-06-07", "order_status:not_in:Draft|Cancelled"])
    assert listed == ["old"]


async def test_online_value_net_of_refunds_aov_buyers_and_new_buyers(shop, today):  # noqa: F811
    ann, bob = await _customer(shop, "ann@example.com"), await _customer(shop, "bob@example.com")
    on = {"partner": "SHOP", "src": "SHOPIFY"}
    await _order(shop, "ann-old", "SHOP", **on, day="2026-11-01", subtotal=Decimal("40.00"), customer=ann, lines=[("CF0092", 1, "40")])
    await _order(shop, "ann", "SHOP", **on, subtotal=Decimal("100.00"), refunded="20.00", customer=ann,
                 lines=[("CF0092", 2, "50"), ("CRMMARK002", 1, "0")])          # the bib is free: not a can
    await _order(shop, "bob", "SHOP", **on, subtotal=Decimal("60.00"), customer=bob, lines=[("CF0092", 3, "25")])  # discounted
    await _order(shop, "bob-draft", "SHOP", **on, subtotal=Decimal("9.00"), customer=bob, status="Draft", lines=[("CF0092", 1, "9")])
    body = (await _read(shop, period="this_week")).json()
    o = body["kpis"]["current"]["online"]
    assert (o["orders"], o["value"], o["aov"], o["ea"]) == (2, "140.00", "70.00", 6)  # 80 + 60; shipping not goods
    assert (o["customers"], o["new_customers"]) == (2, 1)  # Ann bought before: only Bob is new
    assert body["kpis"]["current"]["sell_in"]["value"] == "140.00"  # the store is a channel of the sell-in too
    sizes = {s["label"]: s["orders"] for s in body["online"]["order_sizes"]}
    assert sizes["2"] == 1 and sizes["3"] == 1 and sizes["Free only"] == 0
    # per product, an order's value is split over its lines by their amount: the bib gets none of it
    prod = {p["item_code"]: p for p in body["online"]["products"]}
    assert prod["CF0092"]["value"] == "140.00" and prod["CRMMARK002"]["value"] == "0.00" and prod["CRMMARK002"]["ea"] == 1
    w = body["weeks"][-1]["online"]
    assert (w["orders"], w["customers"], w["new_customers"], w["items"]["CF0092"]) == (2, 2, 1, 5)
    nov = (await _read(shop, period="custom", **{"from": "2026-11-01", "to": "2026-11-01"})).json()["kpis"]["current"]["online"]
    assert (nov["customers"], nov["new_customers"]) == (1, 1)


async def test_currencies_are_never_added_together(shop, today):  # noqa: F811
    await _order(shop, "cad", "DC1", lines=[("CF0092", 1, "10")])
    await _order(shop, "usd", "OTT", lines=[("CF0092", 1, "7")], currency="USD")
    body = (await _read(shop, period="this_week")).json()
    s = body["kpis"]["current"]["sell_in"]
    assert body["currencies"] == ["CAD", "USD"] and s["value"] is None and s["values"] == {"CAD": "10.00", "USD": "7.00"}
    assert body["channels"][0]["share"] is None and body["kpis"]["current"]["online"]["aov"] is None
    # the admission half: one currency in the answer gives one value
    last = (await _read(shop, period="last_week")).json()
    assert last["currencies"] == [] and last["kpis"]["current"]["sell_in"]["value"] == "0.00"
    await _order(shop, "cad-ly", "OTT", day="2025-12-15", lines=[("CF0092", 1, "3")])
    one = (await _read(shop, period="custom", **{"from": "2025-12-15", "to": "2025-12-15"})).json()
    assert one["currencies"] == ["CAD"] and one["kpis"]["current"]["sell_in"]["value"] == "3.00"


async def test_a_reader_is_admitted_one_without_sales_read_refused_and_a_bad_period_refused(shop, today):  # noqa: F811
    assert (await _read(shop, role="nothing")).status_code == 403
    assert (await _read(shop, role="reader")).status_code == 200
    r = await _read(shop, period="custom", **{"from": "2026-05-02", "to": "2026-05-01"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "overview.range"
    assert (await _read(shop, period="weekly")).status_code == 422
    assert (await _read(shop, period="custom", **{"from": "2026-05-01", "to": "2026-05-01"})).status_code == 200


async def test_amazon_and_shopify_are_separate_channel_rows_and_amazon_is_not_the_online_store(shop, today):  # noqa: F811
    """Amazon CA is filed by itself under Online D2C (core/customer_tree.CHANNELS): its own account node, so Home's
    channel (the depth-2 node) shows it beside the Shopify store; its value is its subtotal; the Online store section
    is our own store only (user 2026-12-17)."""
    from app.models.config import Partner
    from app.models.customers import CustomerNode
    from app.services.config.customer_tree import file_order
    await _order(shop, "shp", "SHOP", partner="SHOP", src="SHOPIFY", subtotal=Decimal("50.00"), lines=[("CF0092", 2, "25")])
    async with shop.env.factory(SYSTEM_ACTOR) as u:
        s = u.session
        s.add(Partner(code="AmazonCA", name="Amazon CA", abbrev="AMZ", channel="AMAZON", settlement_mode="MARKETPLACE",
                      sending_mode="AUTOMATIC", delay_minutes=0, invoice_method="NONE", dc_routing_required=False, version=1))
        await s.flush()
        o = Order(partner_code="AmazonCA", source_type="AMAZON", source_order_id="702-0000000-0000001", fulfillment_status="Shipped",
                  invoice_status="Not Required", first_received_at=at("2026-12-14"), order_date=D("2026-12-14"), version=1,
                  subtotal=Decimal("74.98"), currency="CAD", fulfilled_by="AMAZON",
                  ship_to={"city": "Testville", "province": "ON", "zip": "A1A 1A1", "country": "CA"})
        s.add(o)
        await s.flush()
        s.add(OrderLine(order_id=o.id, line_no=1, source={}, item_code="CF0092", ordered_qty=Decimal(2), qty_ea=2,
                        unit_price=Decimal("39.99")))
        filing = await file_order(s, o)
        account = (await s.execute(sa_select(CustomerNode).where(CustomerNode.partner_code == "AmazonCA"))).scalar_one()
        await u.commit()
    assert account.kind == "account" and account.depth == 2 and account.parent_id == shop.ids["online-d2c"]
    assert filing.customer_node_id != account.id  # filed deeper (province → city), counted at its account
    body = (await _read(shop, period="this_week")).json()
    amazon = _by(body["channels"], "key", f"node:{account.id}")
    store = _by(body["channels"], "key", f"node:{shop.ids['SHOP']}")
    assert amazon["name"] == "Amazon CA" and amazon["current"]["value"] == "74.98" and amazon["current"]["orders"] == 1
    assert store["name"] == "Shop" and store["current"]["value"] == "50.00" and store["current"]["orders"] == 1
    k = body["kpis"]["current"]
    assert (k["sell_in"]["orders"], k["sell_in"]["value"]) == (2, "124.98")
    assert (k["online"]["orders"], k["online"]["value"]) == (1, "50.00")  # the Online store: Shopify only


async def test_each_sections_basis_says_what_its_query_counts_and_follows_the_constants(shop, today, monkeypatch):  # noqa: F811
    """The "what is counted" line is data from the constants the query reads (user 2026-12-29): change one, and the
    numbers and the line change together."""
    from app.services.system import sales_measures, sales_overview
    on = {"partner": "SHOP", "src": "SHOPIFY"}
    await _order(shop, "w", "DC1", lines=[("CF0092", 12, "30", 2)])                       # 10 EA net of returns
    await _order(shop, "s", "SHOP", **on, subtotal=Decimal("50.00"), lines=[("CF0092", 2, "25")])
    await _order(shop, "late", "DC1", day="2026-11-02", received="2026-12-14", lines=[("CF0092", 6, "30")])  # placed before
    await _order(shop, "c", "DC1", lines=[("CF0092", 600, "30")], status="Cancelled")
    body = (await _read(shop, period="this_week")).json()
    sell, online = body["basis"]["sell_in"], body["basis"]["online"]
    assert sell == {"sources": None, "channels": ["Walmart", "Shop"], "more_channels": 0, "unit": "EA", "units": "ordered",
                    "net_of_returns": True, "day": ["order_date", "received"], "from": "2026-12-13", "to": "2026-12-15",
                    "excluded_statuses": ["Draft", "Cancelled"]}
    assert online["sources"] == ["SHOPIFY"] and online["channels"] == ["Shop"]  # the store only; its own channel
    assert body["kpis"]["current"]["sell_in"]["ea"] == 12

    monkeypatch.setattr(sales_overview, "DAY_SOURCES", ("received",))        # count on the day received
    monkeypatch.setattr(sales_overview, "UNITS", "shipped")                  # nothing shipped yet
    monkeypatch.setattr(sales_measures, "NOT_COUNTED", ("Draft",))           # Cancelled counts
    body = (await _read(shop, period="this_week")).json()
    sell = body["basis"]["sell_in"]
    assert (sell["day"], sell["units"], sell["excluded_statuses"]) == (["received"], "shipped", ["Draft"])
    assert body["basis"]["online"]["excluded_statuses"] == ["Draft"]
    k = body["kpis"]["current"]["sell_in"]
    assert (k["orders"], k["ea"]) == (4, 0)  # the late one by its Received day, the Cancelled one; EA shipped: none
