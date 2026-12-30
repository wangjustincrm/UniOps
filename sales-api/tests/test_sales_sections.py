"""Home by section (user 2026-12-29, PLAN.md P2; app/services/system/overview_sections.py): all channels, Retail and
Online in one grouped statement each; manual orders are not sales; Amazon counts once Shipped, Pending by itself;
cans are PRODUCT items only; retail has its shipped value. Synthetic data only."""
from __future__ import annotations

from decimal import Decimal

import sqlalchemy as sa

from app.models.config import Item, Partner
from app.models.orders import OrderLine
from app.platform.actors import SYSTEM_ACTOR
from tests.test_orders import env  # noqa: F401 — a fixture
from tests.test_orders_api import api  # noqa: F401 — a fixture
from tests.test_rollup_report import shop, who  # noqa: F401 — shop is a fixture
from tests.test_sales_overview import _customer, _order, today  # noqa: F401 — today is a fixture

R = "/api/v1/reports/sales-sections"
ON = {"partner": "SHOP", "src": "SHOPIFY"}


async def _read(api, section, role="reader", **params):  # noqa: F811
    return await api.get(R, params={"section": section, "period": "this_week", **params}, headers=who(role))


async def _setup(shop):  # noqa: F811
    """CF0092 NIURISS (CASE 6), the bib MARKETING; Amazon a partner; a week of every kind of order."""
    async with shop.env.factory(SYSTEM_ACTOR) as u:
        s = u.session
        await s.execute(sa.update(Item).where(Item.item_code == "CF0092").values(brand="NIURISS"))
        await s.execute(sa.update(Item).where(Item.item_code == "CRMMARK002").values(kind="MARKETING"))
        s.add(Partner(code="AmazonCA", name="Amazon CA", abbrev="AMZ", channel="AMAZON", settlement_mode="MARKETPLACE",
                      sending_mode="AUTOMATIC", delay_minutes=0, invoice_method="NONE", dc_routing_required=False, version=1))
        await u.commit()
    amz = {"partner": "AmazonCA", "src": "AMAZON"}
    ids = {
        "po": await _order(shop, "po", "DC1", status="Shipped", lines=[("CF0092", 12, "30"), ("CF0010", 24, "10")]),  # 600
        "po2": await _order(shop, "po2", "WMT", lines=[("CF0092", 6, "30")]),                                      # 180, open
        "shp": await _order(shop, "shp", "SHOP", **ON, subtotal=Decimal("50.00"), status="Shipped",
                            customer=await _customer(shop, "ann@example.com"),
                            lines=[("CF0092", 2, "25"), ("CRMMARK002", 1, "0")]),                                  # the bib: no can
        "free": await _order(shop, "free", "SHOP", **ON, subtotal=Decimal("0.00"), status="Shipped", lines=[("CF0092", 1, "0")]),
        "amz": await _order(shop, "amz", None, **amz, subtotal=Decimal("74.98"), status="Shipped", lines=[("CF0092", 2, "37.49")]),
        "amz-p": await _order(shop, "amz-p", None, **amz, subtotal=None, status="Pending", lines=[("CF0092", 1, "0")]),
        "amz-c": await _order(shop, "amz-c", None, **amz, subtotal=Decimal("40.00"), status="Cancelled", lines=[("CF0092", 1, "40")]),
        "gift": await _order(shop, "gift", None, partner="WMT", src="MANUAL", status="Shipped", lines=[("CF0092", 10, "0")]),
    }
    async with shop.env.factory(SYSTEM_ACTOR) as u:  # the PO shipped 10 of its 12 Stage 1, all its CF0010
        await u.session.execute(sa.update(OrderLine).where(OrderLine.order_id == ids["po"], OrderLine.item_code == "CF0092").values(shipped_ea=10))
        await u.session.execute(sa.update(OrderLine).where(OrderLine.order_id == ids["po"], OrderLine.item_code == "CF0010").values(shipped_ea=24))
        await u.commit()
    return ids


async def test_all_channels_value_and_cans_by_section_and_brand_manual_not_a_sale(shop, today):  # noqa: F811
    await _setup(shop)
    body = (await _read(shop, "all")).json()
    k = body["kpis"]["current"]
    assert "orders" not in k  # the strip has no order count (a PO and a one-can order are not alike)
    assert (k["value"], k["cans"]) == ("904.98", 12 + 24 + 6 + 2 + 1 + 2)  # the bib, pending, cancelled and the gift left out
    sec = {s["section"]: s["current"] for s in body["sections"]}
    assert (sec["retail"]["value"], sec["online"]["value"]) == ("780.00", "124.98")
    brands = {b["brand"]: b["current"] for b in body["brands"]}
    assert brands["NIURISS"]["cans"] == 12 + 6 + 2 + 1 + 2 and brands[None]["cans"] == 24
    assert body["not_in_sales"] == [{"source": "MANUAL", "orders": 1, "ea": 10}]
    assert body["weeks"][-1]["in_period"] and body["weeks"][-1]["by"]["retail"]["value"] == "780.00"
    assert body["basis"]["sale_only_in"] == {"AMAZON": ["Shipped"]} and "MANUAL" not in body["basis"]["sources"]


async def test_retail_po_value_shipped_value_retailer_dc_and_products(shop, today):  # noqa: F811
    await _setup(shop)
    body = (await _read(shop, "retail")).json()
    k = body["kpis"]["current"]
    assert (k["orders"], k["value"], k["shipped_value"], k["average_order"]) == (2, "780.00", "540.00", "390.00")  # 300 + 240
    assert (k["cans"], k["cases"]) == (42, round(18 / 6 + 24 / 12, 1))
    walmart = body["channels"][0]
    assert walmart["name"] == "Walmart" and walmart["share"] == 1.0
    assert [(d["name"], d["current"]["value"]) for d in walmart["dcs"]] == [("DC 1", "600.00")]  # the other PO is filed at Walmart
    p = {x["item_code"]: x for x in body["products"]}
    assert (p["CF0092"]["brand"], p["CF0092"]["current"]["value"], p["CF0092"]["current"]["shipped_value"]) == ("NIURISS", "540.00", "300.00")


async def test_online_amazon_counts_once_shipped_pending_and_cancel_rate_shopify_buyers(shop, today):  # noqa: F811
    await _setup(shop)
    body = (await _read(shop, "online")).json()
    ch = {c["source"]: c["current"] for c in body["channels"]}
    amz, shp = ch["AMAZON"], ch["SHOPIFY"]
    assert (amz["orders"], amz["value"], amz["pending_orders"], amz["cancelled_orders"], amz["cancel_rate"]) == (1, "74.98", 1, 1, round(1 / 3, 4))
    assert amz["customers"] is None  # Amazon names no buyer
    assert (shp["orders"], shp["paid_orders"], shp["aov"], shp["cans"]) == (2, 1, "50.00", 3)  # the $0 order is no paid order
    assert (shp["customers"], shp["new_customers"]) == (1, 1)
    assert body["kpis"]["current"]["value"] == "124.98"
    assert body["marketing_items"] == [{"item_code": "CRMMARK002", "name": body["marketing_items"][0]["name"], "ea": 1}]
    assert {p["item_code"]: p["cans"] for p in body["products"]} == {"CF0092": {"SHOPIFY": 3, "AMAZON": 2}}


async def test_a_section_needs_sales_read_and_an_unknown_one_is_refused(shop, today):  # noqa: F811
    assert (await _read(shop, "all", role="nothing")).status_code == 403
    assert (await _read(shop, "wholesale")).status_code == 422
    r = await _read(shop, "online", period="custom", **{"from": "2026-12-01", "to": "2026-12-15"})
    assert r.status_code == 200 and r.json()["current"] == {"from": "2026-12-01", "to": "2026-12-15"}


async def test_ytd_has_no_previous_period_in_any_section(shop, today):  # noqa: F811
    await _setup(shop)
    for section in ("all", "retail", "online"):
        body = (await _read(shop, section, period="ytd")).json()
        assert body["previous"] is None and body["kpis"]["previous"] is None, section
        rows = body["sections"] if section == "all" else body["channels"]
        assert rows and all(r.get("previous") is None for r in rows), section  # retail channels carry no previous
    body = (await _read(shop, "online", period="this_month")).json()
    assert body["kpis"]["previous"] is not None and body["channels"][0]["previous"] is not None


async def test_a_currency_only_on_orders_that_are_not_sales_does_not_split_the_value(shop, today):  # noqa: F811
    await _setup(shop)
    amz = {"partner": "AmazonCA", "src": "AMAZON"}
    await _order(shop, "usd-c", None, **amz, subtotal=Decimal("9.00"), status="Cancelled", currency="USD", lines=[("CF0092", 1, "9")])
    await _order(shop, "usd-p", None, **amz, subtotal=None, status="Pending", currency="USD", lines=[("CF0092", 1, "0")])
    await _order(shop, "usd-m", None, partner="WMT", src="MANUAL", status="Shipped", currency="USD", lines=[("CF0092", 1, "0")])
    for section, value in (("all", "904.98"), ("online", "124.98")):
        body = (await _read(shop, section)).json()
        assert body["currencies"] == ["CAD"] and body["kpis"]["current"]["value"] == value, section


async def test_retail_value_is_rounded_per_order_and_cases_use_any_case_unit(shop, today):  # noqa: F811
    from app.models.config import ItemUnit
    await _order(shop, "half1", "DC1", status="Shipped", lines=[("CF0092", 1, "0.005")])
    await _order(shop, "half2", "WMT", status="Shipped", lines=[("CF0092", 5, "0.001")])
    async with shop.env.factory(SYSTEM_ACTOR) as u:  # an inactive CASE unit still sizes the case (as the old Home)
        await u.session.execute(sa.update(ItemUnit).where(ItemUnit.item_code == "CF0092", ItemUnit.unit == "CASE").values(active=False))
        await u.commit()
    k = (await _read(shop, "retail")).json()["kpis"]["current"]
    assert k["value"] == "0.02"  # 0.01 + 0.01, each order to the cent (sales_measures.order_lines), not round(0.010)
    assert k["cases"] == 1.0  # 6 EA, CASE = 6
    old = (await shop.get("/api/v1/reports/sales-overview", params={"period": "this_week"}, headers=who("reader"))).json()
    assert old["kpis"]["current"]["sell_in"]["value"] == k["value"]  # the old Home agrees


async def test_online_keeps_the_own_store_order_sizes_and_top_cities(shop, today):  # noqa: F811
    from app.models.customers import Place
    async with shop.env.factory(SYSTEM_ACTOR) as u:
        on_id = (await u.session.execute(sa.select(Place.id).where(Place.kind == "province", Place.code == "ON"))).scalar_one()
    await _setup(shop)
    await _order(shop, "shp-on", "SHOP", **ON, subtotal=Decimal("75.00"), status="Shipped", place=on_id, lines=[("CF0092", 3, "25")])
    own = (await _read(shop, "online")).json()["own_store"]
    sizes = {s["label"]: s["orders"] for s in own["order_sizes"]}
    assert own["sources"] == ["SHOPIFY"] and (sizes["Free only"], sizes["2"], sizes["3"]) == (1, 1, 1)  # Amazon not in it
    assert [(c["place_id"], c["orders"], c["cans"], c["value"]) for c in own["cities"]] == [(on_id, 1, 3, "75.00")]
