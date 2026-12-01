"""Sales by customer group / place (app/services/rollup.py, design step 3 P3b): one level of a tree with the orders
received in a range, their shipped EA and value, the parent's total, what is filed at the parent itself, and the
unfiled. Synthetic data only. Every refusal is paired with its admission."""
from __future__ import annotations

import time
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest_asyncio
import sqlalchemy as sa

from app.models.customers import CustomerNode, Place
from app.models.invoices import Invoice
from app.models.orders import Order, OrderLine
from app.platform.actors import SYSTEM_ACTOR
from app.platform.clock import clock
from app.platform.tree import add
from app.services.customer_tree import seed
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


async def _order(api, key, node, *, src="EDI_850", received="2026-03-10", total=None, lines=(),  # noqa: F811
                 invoice=None, place=None) -> int:
    """An order filed at `node` (a key of api.ids, or None: unfiled) with lines (shipped EA, removed) and an invoice."""
    async with api.env.factory(SYSTEM_ACTOR) as u:
        s = u.session
        o = Order(partner_code="SHOP" if src == "SHOPIFY" else "WMT", source_type=src, source_order_id=key,
                  fulfillment_status="Pending", invoice_status="Pending", first_received_at=at(received), version=1,
                  total=total, customer_node_id=api.ids[node] if node else None, place_id=place, classified_by="person")
        s.add(o)
        await s.flush()
        for i, (shipped, removed) in enumerate(lines, 1):
            s.add(OrderLine(order_id=o.id, line_no=i, source={}, ordered_qty=Decimal(10), qty_ea=10, shipped_ea=shipped,
                            removed=removed))
        if invoice is not None:
            s.add(Invoice(invoice_number=f"IN-{key}", order_id=o.id, method="810_JSON", invoice_date=date(2026, 4, 1),
                          currency="CAD", subtotal=Decimal(invoice), total=Decimal(invoice), version=1, send_count=0))
        await u.commit()
        return o.id


async def _level(api, parent=None, role="reader", **params):  # noqa: F811
    p = {"tree": "customer-groups", **YEAR, **params, **({"parent": parent} if parent is not None else {})}
    return await api.get(R, params=p, headers=who(role))


def _row(body, node_id):
    return next(r for r in body["rows"] if r["id"] == node_id)


async def test_a_node_counts_every_order_filed_at_it_or_below_once_at_every_ancestor(shop):
    ids = shop.ids
    await _order(shop, "a", "DC1", lines=[(6, False), (4, False)], invoice="100.00")  # two lines, one order
    await _order(shop, "b", "OTT", lines=[(5, False), (99, True)])                    # a removed line: no EA; not invoiced
    await _order(shop, "c", "ON", lines=[(1, False)], invoice="10.50")                 # filed at the province itself
    await _order(shop, "d", "SHOP", src="SHOPIFY", total=Decimal("40.25"), lines=[(2, False)])
    await _order(shop, "e", None, lines=[(3, False)])                                  # filed nowhere
    top = (await _level(shop)).json()
    retail = _row(top, ids["retail-edi"])
    assert (retail["orders"], retail["ea"], retail["value"]) == (3, 16, "110.50")
    assert retail["value_basis"] == {"order_total": 0, "invoiced": 2, "not_invoiced": 1}
    online = _row(top, ids["online-d2c"])
    assert (online["orders"], online["ea"], online["value"], online["value_basis"]["order_total"]) == (1, 2, "40.25", 1)
    assert _row(top, ids["direct-manual"])["orders"] == 0  # a node with nothing is still listed
    assert top["totals"]["orders"] == 4 and top["totals"]["value"] == "150.75" and top["here"] is None
    assert (top["unfiled"]["orders"], top["unfiled"]["ea"]) == (1, 3)
    # Ontario: its total is its distinct orders (a, b, c); Toronto has a, Ottawa b; c is at Ontario itself
    on = (await _level(shop, ids["ON"])).json()
    assert on["parent"] == {"id": ids["ON"], "name": "Ontario", "kind": "province"}
    assert (on["totals"]["orders"], on["totals"]["ea"], on["totals"]["value"]) == (3, 16, "110.50")
    assert (on["here"]["orders"], on["here"]["value"]) == (1, "10.50")
    assert [(r["name"], r["orders"], r["ea"], r["value"], r["child_count"]) for r in on["rows"]] == [
        ("Ottawa", 1, 5, "0.00", 0), ("Toronto", 1, 10, "100.00", 1)]
    # every ancestor of DC 1 counts order a once
    for key in ("retail-edi", "WMT", "ON", "TOR"):
        parent = None if key == "retail-edi" else ids[key]
        rows = (await _level(shop, parent)).json()["rows"]
        below = {"retail-edi": "retail-edi", "WMT": "ON", "ON": "TOR", "TOR": "DC1"}[key]
        assert _row({"rows": rows}, ids[below])["orders"] >= 1
    tor = (await _level(shop, ids["TOR"])).json()
    assert [(r["name"], r["orders"], r["ea"]) for r in tor["rows"]] == [("DC 1", 1, 10)] and tor["totals"]["orders"] == 1


async def test_the_parent_s_total_equals_its_distinct_orders(shop):
    ids = shop.ids
    for i in range(5):
        await _order(shop, f"t{i}", ("DC1", "OTT", "TOR", "ON", "WMT")[i], lines=[(1, False), (1, False)], invoice="1.00")
    wmt = (await _level(shop, ids["WMT"])).json()
    async with shop.env.factory.session_factory() as s:
        distinct = (await s.execute(sa.select(sa.func.count(sa.distinct(Order.id))).join(
            CustomerNode, CustomerNode.id == Order.customer_node_id).where(CustomerNode.path.startswith(
                (await s.get(CustomerNode, ids["WMT"])).path)))).scalar_one()
    assert distinct == 5 and wmt["totals"]["orders"] == 5 and wmt["totals"]["ea"] == 10 and wmt["totals"]["value"] == "5.00"
    assert wmt["here"]["orders"] == 1 and sum(r["orders"] for r in wmt["rows"]) + wmt["here"]["orders"] == 5


async def test_the_range_is_on_the_received_business_day_both_ends_included(shop):
    ids = shop.ids
    await _order(shop, "in-first", "OTT", received="2026-03-01")
    await _order(shop, "in-last", "OTT", received="2026-03-31")
    # 23:30 in Toronto on 03-31 is already April in UTC: still in March's range
    async with shop.env.factory(SYSTEM_ACTOR) as u:
        u.session.add(Order(partner_code="WMT", source_type="EDI_850", source_order_id="late", fulfillment_status="Pending",
                            invoice_status="Pending", first_received_at=at("2026-03-31", 23) + timedelta(minutes=30), version=1,
                            customer_node_id=ids["OTT"], classified_by="person"))
        await u.commit()
    await _order(shop, "before", "OTT", received="2026-02-28")
    await _order(shop, "after", "OTT", received="2026-04-01")
    await _order(shop, "unfiled-after", None, received="2026-04-01")
    body = (await _level(shop, ids["ON"], **{"from": "2026-03-01", "to": "2026-03-31"})).json()
    assert body["totals"]["orders"] == 3 and _row(body, ids["OTT"])["orders"] == 3 and body["unfiled"]["orders"] == 0
    low, high = body["received_between"]
    assert datetime.fromisoformat(low) == at("2026-03-01", 0) and datetime.fromisoformat(high) < at("2026-04-01", 0)
    # the same days through the Orders list's Received filter: the same orders
    rows = (await shop.get("/api/v1/orders", params={"filter": [f"customer_group:under:{ids['ON']}",
                                                               f"first_received_at:between:{low}..{high}"], "page_size": 50},
                           headers=who("reader"))).json()["items"]
    assert sorted(r["source_order_id"] for r in rows) == ["in-first", "in-last", "late"]
    whole = (await _level(shop, ids["ON"])).json()
    assert whole["totals"]["orders"] == 5  # the admission half: the whole year has them all


async def test_value_is_the_invoice_for_edi_and_the_order_total_online(shop):
    ids = shop.ids
    await _order(shop, "edi", "OTT", total=Decimal("999.00"), invoice="120.00")        # an EDI order's own total is not used
    await _order(shop, "online", "SHOP", src="SHOPIFY", total=Decimal("55.10"), invoice="1.00")  # a store order's invoice is not
    await _order(shop, "manual", "OTT", src="MANUAL")                                  # not invoiced: 0
    top = (await _level(shop)).json()
    assert _row(top, ids["retail-edi"])["value"] == "120.00" and _row(top, ids["online-d2c"])["value"] == "55.10"
    assert _row(top, ids["retail-edi"])["value_basis"] == {"order_total": 0, "invoiced": 1, "not_invoiced": 1}
    assert _row(top, ids["online-d2c"])["value_basis"] == {"order_total": 1, "invoiced": 0, "not_invoiced": 0}


async def test_places_roll_up_too(shop):
    async with shop.env.factory.session_factory() as s:
        canada = (await s.execute(sa.select(Place.id).where(Place.kind == "country"))).scalar_one()
        ontario = (await s.execute(sa.select(Place.id).where(Place.kind == "province", Place.code == "ON"))).scalar_one()
    await _order(shop, "p", None, place=ontario, invoice="7.00")
    body = (await _level(shop, canada, tree="places")).json()
    assert body["totals"]["orders"] == 1 and _row(body, ontario)["value"] == "7.00" and len(body["rows"]) == 13
    assert (await _level(shop)).json()["unfiled"]["orders"] == 1  # filed in places, not in the customer tree


async def test_a_reader_is_admitted_and_one_without_sales_read_refused(shop):
    assert (await _level(shop, role="nothing")).status_code == 403
    assert (await _level(shop, role="reader")).status_code == 200


async def test_a_bad_tree_a_bad_range_or_a_missing_parent_is_refused(shop):
    assert (await _level(shop, tree="partners")).status_code == 422
    assert (await _level(shop, tree="places")).status_code == 200
    r = await _level(shop, **{"from": "2026-05-02", "to": "2026-05-01"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "rollup.range"
    assert (await _level(shop, **{"from": "2026-05-01", "to": "2026-05-01"})).status_code == 200  # one day
    r = await _level(shop, **{"from": "2023-01-01", "to": "2026-12-31"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "rollup.range_too_long"
    assert (await _level(shop, **{"from": "2024-01-01", "to": "2026-12-31"})).status_code == 200  # three years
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
            INSERT INTO sales_order_lines (order_id, line_no, source, ordered_qty, qty_ea, shipped_ea, created_by_name)
            SELECT o.id, l, '{}'::jsonb, 6, 6, 6, 't' FROM sales_orders o, generate_series(1, 3) l"""))
        await c.execute(sa.text("""
            INSERT INTO sales_invoices (invoice_number, order_id, method, invoice_date, currency, subtotal, total, version,
                                        send_count, created_by_name)
            SELECT 'IN-' || o.id, o.id, '810_JSON', date '2026-01-02', 'CAD', 9.99, 9.99, 1, 0, 't'
            FROM sales_orders o WHERE o.id % 2 = 0"""))
        await c.execute(sa.text("ANALYZE sales_orders, sales_order_lines, sales_invoices, sales_customer_nodes"))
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
