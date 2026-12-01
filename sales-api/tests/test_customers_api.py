"""Customers over HTTP (services/customers.py, design step 3 P3a): personal data behind sales.customer.read. Every
/customers route refuses a sales.read caller and admits a key holder; the orders' customer key is a field only key
holders know; nothing a sales.read caller reads carries a buyer's email or phone. Synthetic data only."""
from __future__ import annotations

import json

import pytest_asyncio
import sqlalchemy as sa
from sqlalchemy import select

from app.main import app
from app.models.customers import Customer, Place
from app.models.orders import Order
from app.platform.actors import SYSTEM_ACTOR
from app.platform.auditing.scope import current_scope
from app.services import customers as customers_module
from app.services.customer_tree import seed, wire
from tests.conftest import make_token
from tests.test_orders import env, shopify_order  # noqa: F401 — env is a fixture
from tests.test_orders_api import GRANTS, api  # noqa: F401 — api is a fixture

C = "/api/v1/customers"
ORDERS = "/api/v1/orders"
# Personal data no sales.read answer may carry (the buyer's email and phone).
EMAIL, PHONE = "sentinel.buyer@pii.example.test", "555-0177-99"


def who(role: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {make_token(role)}"}


READER, HOLDER = who("reader"), who("holder")


def _buyer_order(oid: int, number: int, *, email=EMAIL, phone=PHONE, city="Montréal", prov="QC", total="100.00",
                 refunds=None, customer_id=7001):
    o = shopify_order(oid, number, refunds=refunds)
    o.update({"email": email, "phone": phone, "total_price": total, "customer": {"id": customer_id},
              "shipping_address": {"name": "Test Buyer", "address1": f"{number} Test St", "city": city,
                                   "province_code": prov, "country_code": "CA", "zip": "H2X 1Y4"}})
    return o


@pytest_asyncio.fixture
async def shop(api, db_engine, monkeypatch):  # noqa: F811
    async with db_engine.begin() as c:
        await c.execute(sa.text("TRUNCATE sales_customer_nodes, sales_places, sales_customers RESTART IDENTITY CASCADE"))
    wire(api.env.factory)
    async with api.env.factory(SYSTEM_ACTOR) as u:
        await seed(u.session)
        await u.commit()
    monkeypatch.setitem(GRANTS, "reader", {"sales.read"})
    monkeypatch.setitem(GRANTS, "holder", {"sales.read", "sales.customer.read"})
    api.env.shop.orders = [_buyer_order(1, 9401, city="Montréal", prov="QC", total="100.00"),
                           _buyer_order(2, 9402, city="Toronto", prov="ON", total="40.00"),
                           _buyer_order(3, 9403, email="other.buyer@example.test", phone=None, city="Toronto", prov="ON",
                                        total="10.00", customer_id=7002)]
    await api.env.pull()
    return api


async def _customer_id(api, email: str) -> int:  # noqa: F811 — the client, not the fixture
    async with api.env.factory.session_factory() as s:
        return (await s.execute(select(Customer.id).where(Customer.email == email))).scalar_one()


def _customer_routes() -> list[tuple[str, str]]:
    """Every route under /customers (found, not listed: a new one is covered by itself)."""
    return sorted((m, r.path) for r in app.routes if r.path.startswith(C)
                  for m in getattr(r, "methods", ()) if m not in ("HEAD", "OPTIONS"))


async def test_every_customers_route_refuses_sales_read_and_admits_the_key(shop):
    cid = await _customer_id(shop, EMAIL)
    routes = _customer_routes()
    assert {p for _, p in routes} >= {C, f"{C}/meta", f"{C}/export.csv", f"{C}/{{id}}", f"{C}/{{id}}/audit"}
    assert all(m == "GET" for m, _ in routes), routes  # read only: nothing here writes
    for _, path in routes:
        url = path.replace("{id}", str(cid))
        params = {"field": "last_place"} if path.endswith("/suggest") else None
        refused = await shop.get(url, params=params, headers=READER)
        assert refused.status_code == 403, (path, refused.status_code)
        assert EMAIL not in refused.text
        if path.endswith("/suggest"):
            continue  # none of its fields is suggestable (personal data): the admission is the list's
        admitted = await shop.get(url, params=params, headers=HOLDER)
        assert admitted.status_code == 200, (path, admitted.text)


async def test_the_list_shows_each_buyer_with_their_orders_facts(shop):
    r = (await shop.get(C, params={"sort": "email"}, headers=HOLDER)).json()
    rows = {c["email"]: c for c in r["items"]}
    me = rows[EMAIL]
    assert (me["order_count"], me["net_spent"], me["currency"], me["phone"]) == (2, "140.00", "CAD", PHONE)
    assert me["last_place"].endswith("Toronto")  # the latest order's place (9402)
    assert rows["other.buyer@example.test"]["order_count"] == 1
    # sorted and filtered by a fact, searched by email
    by_spent = (await shop.get(C, params={"sort": "-net_spent"}, headers=HOLDER)).json()["items"]
    assert [c["email"] for c in by_spent] == [EMAIL, "other.buyer@example.test"]
    two = (await shop.get(C, params={"filter": "order_count:gte:2"}, headers=HOLDER)).json()["items"]
    assert [c["email"] for c in two] == [EMAIL]
    found = (await shop.get(C, params={"search": "other.buyer"}, headers=HOLDER)).json()["items"]
    assert [c["email"] for c in found] == ["other.buyer@example.test"]
    # ordered to a place: any of their orders, at the node or below (Quebec → only the first buyer)
    async with shop.env.factory.session_factory() as s:
        quebec = (await s.execute(select(Place.id).where(Place.kind == "province", Place.code == "QC"))).scalar_one()
    under = (await shop.get(C, params={"filter": f"ordered_to:under:{quebec}"}, headers=HOLDER)).json()["items"]
    assert [c["email"] for c in under] == [EMAIL]
    meta = (await shop.get(f"{C}/meta", headers=HOLDER)).json()
    fields = {f["name"]: f for f in meta["fields"]}
    assert fields["ordered_to"]["type"] == "tree" and fields["net_spent"]["label"] == "Net spent"
    assert not any(f.get("suggestable") for f in meta["fields"])  # never letter by letter


async def test_net_spent_is_after_refunds(shop):
    shop.env.shop.orders = [_buyer_order(1, 9401, total="100.00", refunds=[{"id": 1, "transactions": [
        {"kind": "refund", "status": "success", "amount": "30.00"}]}])]
    await shop.env.pull()
    async with shop.env.factory.session_factory() as s:
        net = (await s.execute(select(Order.net_amount).where(Order.source_order_id == "1"))).scalar_one()
    me = next(c for c in (await shop.get(C, headers=HOLDER)).json()["items"] if c["email"] == EMAIL)
    assert net is not None and me["net_spent"] == f"{net + 40:.2f}"


async def test_a_customer_s_detail_lists_the_addresses_their_orders_went_to(shop):
    cid = await _customer_id(shop, EMAIL)
    d = (await shop.get(f"{C}/{cid}", headers=HOLDER)).json()
    assert d["email"] == EMAIL and d["order_count"] == 2
    assert [(a["address"]["city"], a["orders"]) for a in d["addresses"]] == [("Toronto", 1), ("Montréal", 1)]
    assert (await shop.get(f"{C}/999999", headers=HOLDER)).status_code == 404


async def test_the_orders_customer_key_is_a_field_only_key_holders_know(shop):
    cid = await _customer_id(shop, EMAIL)
    q = {"filter": f"customer_id:eq:{cid}"}
    # a holder lists one customer's orders, and /meta offers the field
    mine = (await shop.get(ORDERS, params={**q, "sort": "source_order_number"}, headers=HOLDER)).json()
    assert [o["source_order_number"] for o in mine["items"]] == ["9401", "9402"]
    assert "customer_id" in {f["name"] for f in (await shop.get(f"{ORDERS}/meta", headers=HOLDER)).json()["fields"]}
    assert (await shop.get(f"{ORDERS}/count", params=q, headers=HOLDER)).json() == {"total": 2}
    # to sales.read alone the field does not exist: not in /meta, refused as unknown wherever it is named
    assert "customer_id" not in {f["name"] for f in (await shop.get(f"{ORDERS}/meta", headers=READER)).json()["fields"]}
    for params in (q, {"sort": "customer_id"}, {"filter": f"customer_id:in:{cid}"}):
        r = await shop.get(ORDERS, params=params, headers=READER)
        assert r.status_code == 422 and r.json()["error"]["code"] == "query.unknown_field", (params, r.text)
        assert "customer_id" not in json.dumps(r.json()["error"].get("details", {}).get("allowed", []))
    for url in (f"{ORDERS}/count", f"{ORDERS}/export.csv"):
        r = await shop.get(url, params=q, headers=READER)
        assert r.status_code == 422 and r.json()["error"]["code"] == "query.unknown_field", url
    # a field that is not there at all answers the same way (nothing tells the two apart)
    assert (await shop.get(ORDERS, params={"filter": "no_such_field:eq:1"}, headers=READER)).json()["error"]["code"] == \
        "query.unknown_field"


async def test_an_order_names_its_customer_only_to_a_key_holder(shop):
    oid = (await shop.get(ORDERS, params={"filter": "source_order_number:eq:9401"}, headers=READER)).json()["items"][0]["id"]
    cid = await _customer_id(shop, EMAIL)
    assert (await shop.get(f"{ORDERS}/{oid}", headers=HOLDER)).json()["customer"] == {"id": cid}
    assert (await shop.get(f"{ORDERS}/{oid}", headers=READER)).json()["customer"] is None


async def test_nothing_a_sales_read_caller_reads_carries_a_buyer_s_email_or_phone(shop):
    oid = (await shop.get(ORDERS, params={"filter": "source_order_number:eq:9401"}, headers=READER)).json()["items"][0]["id"]
    canada = (await shop.get("/api/v1/trees/places/children", headers=READER)).json()[0]["id"]
    reads = {
        "orders list": (ORDERS, {"page_size": 200}),
        "orders searched by the email": (ORDERS, {"search": EMAIL}),
        "orders searched by the phone": (ORDERS, {"search": PHONE}),
        "orders meta": (f"{ORDERS}/meta", None),
        "orders export": (f"{ORDERS}/export.csv", None),
        "orders suggest": (f"{ORDERS}/suggest", {"field": "source_reference", "q": ""}),
        "record types": ("/api/v1/record-types", None),
        "customer groups search": ("/api/v1/trees/customer-groups/search", {"q": "sentinel"}),
        "places search": ("/api/v1/trees/places/search", {"q": "sentinel"}),
        "places children": ("/api/v1/trees/places/children", {"parent": canada}),
    }
    for name, (url, params) in reads.items():
        r = await shop.get(url, params=params, headers=READER)
        assert r.status_code == 200, (name, r.status_code, r.text[:200])
        assert EMAIL not in r.text and PHONE not in r.text, name
    assert (await shop.get(ORDERS, params={"search": EMAIL}, headers=READER)).json()["total"] == 0
    # The known exceptions (reported 2026-12-01, the user's decision awaited): an order's detail carries to every
    # sales.read caller its `contact` (email, phone), its `bill_to`, and its `notes` (a Shopify order's note, email,
    # phone and shipping method: as the 940 carries them, Zoho's format) — and so does its Activity (the detail's
    # timeline: the audit trail's before / after). When that changes, this fails: update it.
    personal = ("contact", "bill_to", "notes")
    detail = (await shop.get(f"{ORDERS}/{oid}", headers=READER)).json()
    assert detail["contact"]["email"] == EMAIL and detail["contact"]["phone"] == PHONE
    assert EMAIL in detail["notes"] and PHONE in detail["notes"]
    assert any(EMAIL in json.dumps(e.get("after")) for e in detail["timeline"])

    def without(entry: dict) -> dict:
        return {k: ({f: x for f, x in v.items() if f not in personal} if k in ("before", "after") and v else v)
                for k, v in entry.items()}
    rest = {k: v for k, v in detail.items() if k not in personal}
    rest["timeline"] = [without(e) for e in detail["timeline"]]
    assert [k for k, v in rest.items() if EMAIL in json.dumps(v) or PHONE in json.dumps(v)] == []


async def test_an_export_notes_its_rows_and_filter_fields_never_their_values(shop, monkeypatch):
    noted: list[dict] = []
    real = customers_module.CustomerService._note_export

    async def spy(self, spec):
        await real(self, spec)
        scope = current_scope()
        noted.append(dict(scope.log.extra.get("export", {})) if scope else {"no scope": True})
    monkeypatch.setattr(customers_module.CustomerService, "_note_export", spy)
    r = await shop.get(f"{C}/export.csv", params={"filter": "order_count:gte:2", "search": "sentinel"}, headers=HOLDER)
    assert r.status_code == 200 and EMAIL in r.text
    assert noted == [{"rows": 1, "filters": ["order_count"], "searched": True}]
    assert "sentinel" not in json.dumps(noted)
    assert (await shop.get(f"{C}/export.csv", headers=READER)).status_code == 403
    assert len(noted) == 1  # a refused export notes nothing (it took nothing)
