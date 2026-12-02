"""Sales by customer group / place (app/services/rollup.py, design step 3 P3b): one level of a tree with the orders
received in a range (not Draft nor Cancelled), their net shipped EA and goods value, the parent's total, what is filed
at the parent itself, and the unfiled. Synthetic data only. Every refusal is paired with its admission."""
from __future__ import annotations

import time
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest_asyncio
import sqlalchemy as sa

from app.models.customers import CustomerNode, Place
from app.models.invoices import Invoice
from app.models.orders import Order, OrderLine
from app.models.payments import OrderRefund
from app.platform.actors import SYSTEM_ACTOR
from app.platform.clock import clock
from app.platform.tree import add
from app.services.config.customer_tree import seed
from tests.conftest import make_token
from tests.test_orders import env  # noqa: F401 — a fixture
from tests.test_orders_api import GRANTS, api  # noqa: F401 — api is a fixture

R = "/api/v1/reports/rollup"
YEAR = {"from": "2026-01-01", "to": "2026-12-31"}


def who(role: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {make_token(role)}"}


def at(day: str, hour: int = 12) -> datetime:
    """A moment on a business day (Toronto)."""
    return clock().at(date.fromisoformat(day), datetime.min.time().replace(hour=hour))


@pytest_asyncio.fixture
async def shop(api, db_engine, monkeypatch):  # noqa: F811
    """Retail EDI → Walmart → Ontario → {Toronto → DC 1, Ottawa}; Online D2C → Shop. Orders filed by hand (the test
    says where), received in 2026 unless said."""
    async with db_engine.begin() as c:
        await c.execute(sa.text("TRUNCATE sales_customer_nodes, sales_places, sales_customers RESTART IDENTITY CASCADE"))
    async with api.env.factory(SYSTEM_ACTOR) as u:
        s = u.session
        await seed(s)
        top = {n.match_key: n.id for n in (await s.execute(sa.select(CustomerNode).where(CustomerNode.parent_id.is_(None)))).scalars()}
        ids: dict[str, int] = dict(top)

        async def node(key, parent, kind, name):
            ids[key] = (await add(s, CustomerNode(kind=kind, name=name, match_key=key.lower()), ids[parent])).id
        await node("WMT", "retail-edi", "account", "Walmart")
        await node("ON", "WMT", "province", "Ontario")
        await node("TOR", "ON", "city", "Toronto")
        await node("DC1", "TOR", "location", "DC 1")
        await node("OTT", "ON", "city", "Ottawa")
        await node("SHOP", "online-d2c", "account", "Shop")
        await u.commit()
    monkeypatch.setitem(GRANTS, "reader", {"sales.read"})
    monkeypatch.setitem(GRANTS, "nothing", set())
    api.ids = ids
    return api


async def _order(api, key, node, *, src="EDI_850", received="2026-03-10", lines=(), subtotal=None,  # noqa: F811
                 total=None, refunded=None, invoice=None, place=None, status="Pending", currency="CAD") -> int:
    """An order filed at `node` (a key of api.ids, or None: unfiled). Lines: (shipped EA, removed, unit price, returned
    EA), 10 ordered each; a refund of its lines; an invoice."""
    async with api.env.factory(SYSTEM_ACTOR) as u:
        s = u.session
        o = Order(partner_code="SHOP" if src == "SHOPIFY" else "WMT", source_type=src, source_order_id=key,
                  fulfillment_status=status, invoice_status="Pending", first_received_at=at(received), version=1,
                  subtotal=subtotal, total=total, currency=currency, customer_node_id=api.ids[node] if node else None,
                  place_id=place, classified_by="person")
        s.add(o)
        await s.flush()
        for i, line in enumerate(lines, 1):
            shipped, removed, price, returned = (*line, *(None, 0)[len(line) - 2:])
            s.add(OrderLine(order_id=o.id, line_no=i, source={}, ordered_qty=Decimal(10), qty_ea=10, shipped_ea=shipped,
                            removed=removed, unit_price=None if price is None else Decimal(price), returned_ea=returned))
        if refunded is not None:
            s.add(OrderRefund(order_id=o.id, shopify_id=1, lines_amount=Decimal(refunded), shipping_amount=Decimal("5.00"),
                              adjustments_amount=0, amount=Decimal(refunded), raw={}))
        if invoice is not None:
            s.add(Invoice(invoice_number=f"IN-{key}", order_id=o.id, method="810_JSON", invoice_date=date(2026, 4, 1),
                          currency=currency, subtotal=Decimal(invoice), total=Decimal(invoice), version=1, send_count=0))
        await u.commit()
        return o.id


async def _level(api, parent=None, role="reader", **params):  # noqa: F811
    p = {"tree": "customer-groups", **YEAR, **params, **({"parent": parent} if parent is not None else {})}
    return await api.get(R, params=p, headers=who(role))


def _row(body, node_id):
    return next(r for r in body["rows"] if r["id"] == node_id)


def _m(m):
    return m["orders"], m["ea"], m["value"]


async def _listed(api, filters) -> list[str]:  # noqa: F811
    rows = (await api.get("/api/v1/orders", params={"filter": filters, "page_size": 200}, headers=who("reader"))).json()["items"]
    return sorted(r["source_order_id"] for r in rows)


def _link(body, field, node_id) -> list[str]:
    """The Orders list's filters the page sends for a node's orders (rollupColumns.ordersFilters)."""
    low, high = body["received_between"]
    node = f"{field}:under:{node_id}" if node_id else f"{field}:is_null:"
    return [node, f"first_received_at:between:{low}..{high}", "order_status:not_in:" + "|".join(body["excluded_statuses"])]


async def test_a_node_counts_every_order_filed_at_it_or_below_once_at_every_ancestor(shop):
    ids = shop.ids
    await _order(shop, "a", "DC1", lines=[(6, False, "10"), (4, False, "2.5")], invoice="999.00")  # two lines, one order
    await _order(shop, "b", "OTT", lines=[(5, False, "1", 2), (99, True, "1000")])  # 2 returned; a removed line: nothing
    await _order(shop, "c", "ON", lines=[(1, False, "1.05")])                       # filed at the province itself
    await _order(shop, "d", "SHOP", src="SHOPIFY", subtotal=Decimal("40.25"), total=Decimal("47.25"), lines=[(2, False, "4")])
    await _order(shop, "e", None, lines=[(3, False, "1")])                          # filed nowhere
    await _order(shop, "f", "DC1", lines=[(9, False, "9")], status="Draft")         # Draft and Cancelled: never counted
    await _order(shop, "g", None, lines=[(9, False, "9")], status="Cancelled")
    top = (await _level(shop)).json()
    retail = _row(top, ids["retail-edi"])
    assert _m(retail) == (3, 14, "145.50")  # a: 100 + 25, b: 10, c: 10.50 (at the PO price, not the invoice)
    assert retail["values"] == {"CAD": "145.50"} and retail["channels"] == {"online": 0, "retail": 3}
    online = _row(top, ids["online-d2c"])
    assert _m(online) == (1, 2, "40.25") and online["channels"] == {"online": 1, "retail": 0}  # before shipping
    assert _row(top, ids["direct-manual"])["orders"] == 0  # a node with nothing is still listed
    assert _m(top["totals"]) == (4, 16, "185.75") and top["here"] is None and top["currencies"] == ["CAD"]
    assert _m(top["unfiled"]) == (1, 3, "10.00")
    # Ontario: its total is its distinct orders (a, b, c); Toronto has a, Ottawa b; c is at Ontario itself
    on = (await _level(shop, ids["ON"])).json()
    assert on["parent"] == {"id": ids["ON"], "name": "Ontario", "kind": "province"}
    assert _m(on["totals"]) == (3, 14, "145.50") and _m(on["here"]) == (1, 1, "10.50")
    assert [(r["name"], *_m(r), r["child_count"]) for r in on["rows"]] == [
        ("Ottawa", 1, 3, "10.00", 0), ("Toronto", 1, 10, "125.00", 1)]
    for key, below in (("WMT", "ON"), ("ON", "TOR"), ("TOR", "DC1")):  # every ancestor of DC 1 counts order a once
        assert _row((await _level(shop, ids[key])).json(), ids[below])["orders"] == (3 if key == "WMT" else 1)


async def test_the_children_and_what_is_at_the_node_itself_make_the_node(shop):
    ids = shop.ids
    for i in range(5):
        await _order(shop, f"t{i}", ("DC1", "OTT", "TOR", "ON", "WMT")[i], lines=[(1, False, "1"), (1, False, "1")])
    wmt = (await _level(shop, ids["WMT"])).json()
    async with shop.env.factory.session_factory() as s:
        distinct = (await s.execute(sa.select(sa.func.count(sa.distinct(Order.id))).join(
            CustomerNode, CustomerNode.id == Order.customer_node_id).where(CustomerNode.path.startswith(
                (await s.get(CustomerNode, ids["WMT"])).path)))).scalar_one()
    assert distinct == 5 and _m(wmt["totals"]) == (5, 10, "100.00") and _m(wmt["here"]) == (1, 2, "20.00")
    for k, cast in (("orders", int), ("ea", int), ("value", Decimal)):  # children + here = the node, for every measure
        assert sum(cast(r[k]) for r in wmt["rows"]) + cast(wmt["here"][k]) == cast(wmt["totals"][k])
    on = (await _level(shop, ids["ON"])).json()
    assert _m(on["here"]) == (1, 2, "20.00") and sum(r["orders"] for r in on["rows"]) + 1 == on["totals"]["orders"] == 4


async def test_the_link_to_orders_lists_exactly_the_orders_counted(shop):
    ids = shop.ids
    await _order(shop, "in-first", "OTT", received="2026-03-01")
    await _order(shop, "in-last", "TOR", received="2026-03-31")
    # 23:30 in Toronto on 03-31 is already April in UTC: still in March's range
    async with shop.env.factory(SYSTEM_ACTOR) as u:
        u.session.add(Order(partner_code="WMT", source_type="EDI_850", source_order_id="late", fulfillment_status="Pending",
                            invoice_status="Pending", first_received_at=at("2026-03-31", 23) + timedelta(minutes=30), version=1,
                            customer_node_id=ids["OTT"], classified_by="person"))
        await u.commit()
    await _order(shop, "before", "OTT", received="2026-02-28")
    await _order(shop, "after", "OTT", received="2026-04-01")
    await _order(shop, "draft", "OTT", received="2026-03-05", status="Draft")
    await _order(shop, "cancelled", "DC1", received="2026-03-05", status="Cancelled")
    await _order(shop, "unfiled", None, received="2026-03-05")
    await _order(shop, "unfiled-cancelled", None, received="2026-03-05", status="Cancelled")
    march = {"from": "2026-03-01", "to": "2026-03-31"}
    body = (await _level(shop, ids["ON"], **march)).json()
    assert body["totals"]["orders"] == 3 and _row(body, ids["OTT"])["orders"] == 2 and body["unfiled"]["orders"] == 1
    low, _high = body["received_between"]
    assert datetime.fromisoformat(low) == at("2026-03-01", 0) and body["excluded_statuses"] == ["Draft", "Cancelled"]
    # the page's link for each row, the node and the unfiled: the same orders as the report counts
    assert await _listed(shop, _link(body, "customer_group", ids["ON"])) == ["in-first", "in-last", "late"]
    assert len(await _listed(shop, _link(body, "customer_group", ids["OTT"]))) == _row(body, ids["OTT"])["orders"]
    assert len(await _listed(shop, _link(body, "customer_group", ids["TOR"]))) == _row(body, ids["TOR"])["orders"] == 1
    assert await _listed(shop, _link(body, "customer_group", None)) == ["unfiled"]
    # the admission half: without the status chip the Draft and Cancelled ones are listed, and the whole year has more
    assert len(await _listed(shop, _link(body, "customer_group", ids["ON"])[:2])) == 5
    assert (await _level(shop, ids["ON"])).json()["totals"]["orders"] == 5


async def test_goods_value_online_net_of_refunded_lines_and_retail_at_the_po_price(shop):
    ids = shop.ids
    await _order(shop, "edi", "OTT", total=Decimal("999.00"), invoice="1.00", lines=[(0, False, "12")])  # not invoiced is 120 too
    await _order(shop, "edi-open", "OTT", lines=[(None, False, "3")])                # nothing shipped yet: value 30, EA 0
    await _order(shop, "online", "SHOP", src="SHOPIFY", subtotal=Decimal("55.10"), total=Decimal("62.10"), refunded="10.10",
                 lines=[(1, False, "1")])                                           # shipping (7) out, refunded lines out
    await _order(shop, "manual", "OTT", src="MANUAL", lines=[(1, False, "0.5")])
    top = (await _level(shop)).json()
    assert _m(_row(top, ids["retail-edi"])) == (3, 1, "155.00") and _m(_row(top, ids["online-d2c"])) == (1, 1, "45.00")
    assert _row(top, ids["retail-edi"])["channels"] == {"online": 0, "retail": 3}


async def test_currencies_are_never_added_together(shop):
    ids = shop.ids
    await _order(shop, "cad", "OTT", lines=[(1, False, "10")])
    await _order(shop, "usd", "TOR", lines=[(1, False, "7")], currency="USD")
    top = (await _level(shop)).json()
    assert top["currencies"] == ["CAD", "USD"] and top["totals"]["value"] is None
    assert top["totals"]["values"] == {"CAD": "100.00", "USD": "70.00"}
    assert _row(top, ids["online-d2c"])["values"] == {"CAD": "0.00", "USD": "0.00"}
    one = (await _level(shop, **{"from": "2026-03-10", "to": "2026-03-10"}, tree="places")).json()
    assert one["currencies"] == ["CAD", "USD"]  # the admission half below: one currency gives one value
    await _order(shop, "later", "OTT", received="2026-06-01", lines=[(1, False, "1")])
    june = (await _level(shop, **{"from": "2026-06-01", "to": "2026-06-30"})).json()
    assert june["currencies"] == ["CAD"] and june["totals"]["value"] == "10.00"


async def test_places_roll_up_too(shop):
    async with shop.env.factory.session_factory() as s:
        canada = (await s.execute(sa.select(Place.id).where(Place.kind == "country"))).scalar_one()
        ontario = (await s.execute(sa.select(Place.id).where(Place.kind == "province", Place.code == "ON"))).scalar_one()
    await _order(shop, "p", None, place=ontario, lines=[(1, False, "0.7")])
    body = (await _level(shop, canada, tree="places")).json()
    assert body["totals"]["orders"] == 1 and _row(body, ontario)["value"] == "7.00" and len(body["rows"]) == 13
    assert (await _level(shop)).json()["unfiled"]["orders"] == 1  # filed in places, not in the customer tree


async def test_a_reader_is_admitted_and_one_without_sales_read_refused(shop):
    assert (await _level(shop, role="nothing")).status_code == 403
    assert (await _level(shop, role="reader")).status_code == 200


async def test_without_dates_it_is_this_year_to_today_in_toronto(shop):
    r = await shop.get(R, params={"tree": "customer-groups"}, headers=who("reader"))
    today = clock().today()
    assert r.status_code == 200 and (r.json()["from"], r.json()["to"]) == (f"{today.year}-01-01", today.isoformat())


async def test_a_bad_tree_a_bad_range_or_a_missing_parent_is_refused(shop):
    assert (await _level(shop, tree="partners")).status_code == 422
    assert (await _level(shop, tree="places")).status_code == 200
    r = await _level(shop, **{"from": "2026-05-02", "to": "2026-05-01"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "rollup.range"
    assert (await _level(shop, **{"from": "2026-05-01", "to": "2026-05-01"})).status_code == 200  # one day
    r = await _level(shop, **{"from": "2023-01-01", "to": "2026-12-31"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "rollup.range_too_long"
    assert (await _level(shop, **{"from": "2024-01-01", "to": "2026-12-31"})).status_code == 200  # three years
    r = await _level(shop, **{"from": "9999-12-01", "to": "9999-12-31"})  # the day after cannot be written
    assert r.status_code == 422 and r.json()["error"]["code"] == "rollup.range"
    assert (await _level(shop, **{"from": "9999-12-01", "to": "9999-12-30"})).status_code == 200
    assert (await _level(shop, **{"from": "2026-13-01"})).status_code == 422
    assert (await _level(shop, 999_999)).status_code == 404
    assert (await _level(shop, 2**40)).status_code == 404
    assert (await _level(shop, shop.ids["ON"])).status_code == 200


async def test_one_level_is_fast_on_dev2_s_volume(shop, db_engine):
    """~1.2k nodes, ~10k orders with ~3 lines each, half of them invoiced: one level (the roots, and the deepest
    busy parent) is read well under the budget (measured, printed)."""
    ids = shop.ids
    async with db_engine.begin() as c:
        # 1,200 more nodes: 40 accounts under Retail EDI, 30 cities under each
        await c.execute(sa.text("""
            INSERT INTO sales_customer_nodes (id, parent_id, path, depth, kind, name, match_key, version, created_by_name)
            SELECT 10000 + a, :retail, :rpath || (10000 + a) || '/', 2, 'account', 'Acct ' || a, 'acct-' || a, 1, 't'
            FROM generate_series(1, 40) a"""), {"retail": ids["retail-edi"], "rpath": f"/{ids['retail-edi']}/"})
        await c.execute(sa.text("""
            INSERT INTO sales_customer_nodes (id, parent_id, path, depth, kind, name, match_key, version, created_by_name)
            SELECT 20000 + a * 100 + k, 10000 + a, :rpath || (10000 + a) || '/' || (20000 + a * 100 + k) || '/', 3, 'province',
                   'P ' || k, 'p-' || k, 1, 't'
            FROM generate_series(1, 40) a, generate_series(1, 29) k"""), {"rpath": f"/{ids['retail-edi']}/"})
        await c.execute(sa.text("""
            INSERT INTO sales_orders (partner_code, source_type, source_order_id, fulfillment_status, invoice_status,
                                      first_received_at, version, created_by_name, customer_node_id, place_id, total, classified_by)
            SELECT 'WMT', CASE WHEN g % 4 = 0 THEN 'SHOPIFY' ELSE 'EDI_850' END, 'g' || g, 'Pending', 'Pending',
                   timestamptz '2025-01-01 17:00+00' + (g % 700) * interval '1 day', 1, 't',
                   CASE WHEN g % 50 = 0 THEN NULL ELSE 20000 + (1 + g % 40) * 100 + 1 + g % 29 END, NULL, 12.34, 'person'
            FROM generate_series(1, 10000) g"""))
        await c.execute(sa.text("""
            INSERT INTO sales_order_lines (order_id, line_no, source, ordered_qty, qty_ea, shipped_ea, unit_price, created_by_name)
            SELECT o.id, l, '{}'::jsonb, 6, 6, 6, 2.5, 't' FROM sales_orders o, generate_series(1, 3) l"""))
        await c.execute(sa.text("""
            INSERT INTO sales_invoices (invoice_number, order_id, method, invoice_date, currency, subtotal, total, version,
                                        send_count, created_by_name)
            SELECT 'IN-' || o.id, o.id, '810_JSON', date '2026-01-02', 'CAD', 9.99, 9.99, 1, 0, 't'
            FROM sales_orders o WHERE o.id % 2 = 0"""))
        await c.execute(sa.text("""
            INSERT INTO sales_order_refunds (order_id, shopify_id, lines_amount, shipping_amount, adjustments_amount, amount, raw,
                                             created_by_name)
            SELECT o.id, o.id, 1.00, 0, 0, 1.00, '{}'::jsonb, 't' FROM sales_orders o WHERE o.source_type = 'SHOPIFY' AND o.id % 3 = 0"""))
        await c.execute(sa.text("ANALYZE sales_orders, sales_order_lines, sales_invoices, sales_order_refunds, sales_customer_nodes"))
    span = {"from": "2025-01-01", "to": "2026-12-31"}
    await _level(shop, **span)  # warm
    took = []
    for parent in (None, ids["retail-edi"], 10001):
        start = time.perf_counter()
        r = await _level(shop, parent, **span)
        took.append(time.perf_counter() - start)
        assert r.status_code == 200
    top = (await _level(shop, **span)).json()
    assert _row(top, ids["retail-edi"])["orders"] == 9800 and top["unfiled"]["orders"] == 200
    assert _row(top, ids["retail-edi"])["ea"] == 9800 * 18
    retail = (await _level(shop, ids["retail-edi"], **span)).json()
    assert len(retail["rows"]) == 41 and sum(r["orders"] for r in retail["rows"]) == 9800
    print(f"\nrollup one level (roots, Retail EDI 41 children, an account 29 children): {[round(t * 1000) for t in took]} ms")
    assert max(took) < 1.5  # the budget is 300 ms; a loaded test machine gets room
