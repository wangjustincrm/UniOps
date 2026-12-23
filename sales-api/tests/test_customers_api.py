"""Customers over HTTP (services/customers.py, design step 3 P3a): personal data behind sales.customer.read. Every
/customers route refuses a sales.read caller and admits a key holder; the orders' customer key is a field only key
holders know; nothing anyone reads carries a buyer's email or phone whole — masked everywhere, whole only by a
reveal (the eye) to a key holder, logged without the value; a masked value never gets stored. Synthetic data only."""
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
from app.platform.sensitive import mask
from app.services.config import customers as customers_module
from app.services.config.customer_tree import seed, wire
from tests.conftest import make_token
from tests.test_orders import env, shopify_order  # noqa: F401 — env is a fixture
from tests.test_orders_api import GRANTS, api  # noqa: F401 — api is a fixture

C = "/api/v1/customers"
ORDERS = "/api/v1/orders"
# Personal data no sales.read answer may carry (the buyer's email and phone).
EMAIL, PHONE = "sentinel.buyer@pii.example.test", "416-555-0177"
M_EMAIL, M_PHONE = mask("email", EMAIL), mask("phone", PHONE)  # as every answer shows them
OTHER = "other.buyer@example.test"


def who(role: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {make_token(role)}"}


READER, HOLDER = who("reader"), who("holder")


def _buyer_order(oid: int, number: int, *, email=EMAIL, phone=PHONE, city="Montréal", prov="QC", total="100.00",
                 refunds=None, customer_id=7001):
    o = shopify_order(oid, number, refunds=refunds)
    o.update({"email": email, "phone": phone, "total_price": total, "customer": {"id": customer_id},
              "shipping_address": {"name": "Test Buyer", "address1": f"{number} Test St", "city": city,
                                   "province_code": prov, "country_code": "CA", "zip": "H2X 1Y4", "phone": phone}})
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
                           _buyer_order(3, 9403, email=OTHER, phone=None, city="Toronto", prov="ON",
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
    assert {p for _, p in routes} >= {C, f"{C}/meta", f"{C}/export.csv", f"{C}/{{id}}", f"{C}/{{id}}/audit", f"{C}/{{id}}/reveal"}
    assert all(m == "GET" for m, _ in routes), routes  # read only: nothing here writes
    for _, path in routes:
        url = path.replace("{id}", str(cid))
        params = {"field": "last_place"} if path.endswith("/suggest") else {"field": "email"} if path.endswith("/reveal") else None
        refused = await shop.get(url, params=params, headers=READER)
        assert refused.status_code == 403, (path, refused.status_code)
        assert EMAIL not in refused.text
        if path.endswith("/suggest"):
            continue  # none of its fields is suggestable (personal data): the admission is the list's
        admitted = await shop.get(url, params=params, headers=HOLDER)
        assert admitted.status_code == 200, (path, admitted.text)


async def test_the_list_shows_each_buyer_with_their_orders_facts(shop):
    r = (await shop.get(C, params={"sort": "email"}, headers=HOLDER)).json()
    rows = {c["email"]: c for c in r["items"]}  # masked, for the key's holders too: whole only by the eye
    me = rows[M_EMAIL]
    assert (me["order_count"], me["net_spent"], me["currency"], me["phone"]) == (2, "140.00", "CAD", M_PHONE)
    assert me["last_place"].endswith("Toronto")  # the latest order's place (9402)
    assert rows[mask("email", OTHER)]["order_count"] == 1
    assert EMAIL not in json.dumps(r) and PHONE not in json.dumps(r)
    # sorted and filtered by a fact, searched by email
    by_spent = (await shop.get(C, params={"sort": "-net_spent"}, headers=HOLDER)).json()["items"]
    assert [c["email"] for c in by_spent] == [M_EMAIL, mask("email", OTHER)]
    two = (await shop.get(C, params={"filter": "order_count:gte:2"}, headers=HOLDER)).json()["items"]
    assert [c["email"] for c in two] == [M_EMAIL]
    found = (await shop.get(C, params={"search": "other.buyer"}, headers=HOLDER)).json()["items"]  # matched whole
    assert [c["email"] for c in found] == [mask("email", OTHER)]
    assert [c["email"] for c in (await shop.get(C, params={"search": "0177"}, headers=HOLDER)).json()["items"]] == [M_EMAIL]
    # ordered to a place: any of their orders, at the node or below (Quebec → only the first buyer)
    async with shop.env.factory.session_factory() as s:
        quebec = (await s.execute(select(Place.id).where(Place.kind == "province", Place.code == "QC"))).scalar_one()
    under = (await shop.get(C, params={"filter": f"ordered_to:under:{quebec}"}, headers=HOLDER)).json()["items"]
    assert [c["email"] for c in under] == [M_EMAIL]
    meta = (await shop.get(f"{C}/meta", headers=HOLDER)).json()
    fields = {f["name"]: f for f in meta["fields"]}
    assert fields["ordered_to"]["type"] == "tree" and fields["net_spent"]["label"] == "Net spent"
    assert not any(f.get("suggestable") for f in meta["fields"])  # never letter by letter
    assert meta["sensitive"] == [{"path": "email", "kind": "email", "revealable": True},
                                 {"path": "phone", "kind": "phone", "revealable": True}]


async def test_net_spent_is_after_refunds(shop):
    shop.env.shop.orders = [_buyer_order(1, 9401, total="100.00", refunds=[{"id": 1, "transactions": [
        {"kind": "refund", "status": "success", "amount": "30.00"}]}])]
    await shop.env.pull()
    async with shop.env.factory.session_factory() as s:
        net = (await s.execute(select(Order.net_amount).where(Order.source_order_id == "1"))).scalar_one()
    me = next(c for c in (await shop.get(C, headers=HOLDER)).json()["items"] if c["email"] == M_EMAIL)
    assert net is not None and me["net_spent"] == f"{net + 40:.2f}"


async def _set(shop, number: str, **values) -> None:
    async with shop.env.factory.session_factory() as s:
        await s.execute(sa.update(Order).where(Order.source_order_number == number).values(**values))
        await s.commit()


async def _me(shop) -> dict:
    return next(c for c in (await shop.get(C, headers=HOLDER)).json()["items"] if c["email"] == M_EMAIL)


async def test_the_facts_count_as_the_roll_up_does_draft_and_cancelled_left_out(shop):
    assert ((await _me(shop))["order_count"], (await _me(shop))["net_spent"]) == (2, "140.00")
    async with shop.env.factory.session_factory() as s:
        was = (await s.execute(select(Order.fulfillment_status).where(Order.source_order_number == "9402"))).scalar_one()
    await _set(shop, "9402", fulfillment_status="Cancelled")
    assert ((await _me(shop))["order_count"], (await _me(shop))["net_spent"]) == (1, "100.00")
    await _set(shop, "9402", fulfillment_status="Draft")
    assert (await _me(shop))["order_count"] == 1
    await _set(shop, "9402", fulfillment_status=was)  # counted again
    await _set(shop, "9401", source_cancelled_at=sa.func.now())  # cancelled at the source: cancelled
    assert ((await _me(shop))["order_count"], (await _me(shop))["net_spent"]) == (1, "40.00")


async def test_net_spent_is_never_added_across_currencies(shop):
    await _set(shop, "9402", currency="USD")
    me = await _me(shop)
    assert (me["net_spent"], me["currency"], me["mixed_currency"], me["order_count"]) == (None, None, True, 2)
    assert [c["email"] for c in (await shop.get(C, params={"filter": "mixed_currency:eq:true"}, headers=HOLDER)).json()["items"]] == [M_EMAIL]
    await _set(shop, "9401", currency="USD")
    me = await _me(shop)
    assert (me["net_spent"], me["currency"], me["mixed_currency"]) == ("140.00", "USD", False)


async def test_the_last_place_is_the_last_order_s(shop):
    assert (await _me(shop))["last_place"].endswith("Toronto")  # 9402, received last
    await _set(shop, "9402", place_id=None)  # the last order has no place: none, not an older order's
    assert (await _me(shop))["last_place"] is None


async def test_a_customer_s_detail_lists_the_addresses_their_orders_went_to(shop):
    cid = await _customer_id(shop, EMAIL)
    d = (await shop.get(f"{C}/{cid}", headers=HOLDER)).json()
    assert (d["email"], d["phone"], d["order_count"]) == (M_EMAIL, M_PHONE, 2)
    assert [(a["address"]["city"], a["address"]["phone"], a["orders"]) for a in d["addresses"]] == [
        ("Toronto", M_PHONE, 1), ("Montréal", M_PHONE, 1)]  # an order's ship-to phone: masked as the order masks it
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
        assert "customer_id" not in json.dumps(r.json()["error"]["details"]["allowed"])
        # the whole answer is the one a field the list does not have gets, the name aside (allowed included)
        missing = await shop.get(ORDERS, params={k: v.replace("customer_id", "no_such_field") for k, v in params.items()},
                                 headers=READER)
        assert missing.status_code == 422 and r.json() == json.loads(missing.text.replace("no_such_field", "customer_id"))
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
    # The order's own detail and its Activity (the audit trail, old rows too): the buyer's contact and bill-to are not
    # sent at all; the ship-to phone and the notes (note, email, phone: as the 940 carries them) only masked.
    detail = await shop.get(f"{ORDERS}/{oid}", headers=READER)
    assert detail.status_code == 200 and EMAIL not in detail.text and PHONE not in detail.text
    d = detail.json()
    assert (d["contact"], d["bill_to"], d["ship_to"]["phone"]) == (None, None, M_PHONE)
    assert M_EMAIL in d["notes"] and M_PHONE in d["notes"]
    assert any(M_EMAIL in json.dumps(e.get("after"), ensure_ascii=False) for e in d["timeline"])  # the change is there, masked
    # an order's answers to an operation too (the schema masks every answer): the order's list row as read
    row = (await shop.get(ORDERS, params={"filter": "source_order_number:eq:9401"}, headers=READER)).json()["items"][0]
    assert row["ship_to"]["phone"] == M_PHONE and row["ship_to"]["name"] == "Test Buyer"  # the name stays (operations)


async def test_a_key_holder_gets_the_masks_too_and_the_contact_masked(shop):
    oid = (await shop.get(ORDERS, params={"filter": "source_order_number:eq:9401"}, headers=HOLDER)).json()["items"][0]["id"]
    d = await shop.get(f"{ORDERS}/{oid}", headers=HOLDER)
    assert EMAIL not in d.text and PHONE not in d.text
    assert (d.json()["contact"]["email"], d.json()["contact"]["phone"], d.json()["ship_to"]["phone"]) == (M_EMAIL, M_PHONE, M_PHONE)
    assert d.json()["bill_to"]["city"] == "Montréal" and d.json()["bill_to"]["address1"] == mask("text", "9401 Test St")
    meta = (await shop.get(f"{ORDERS}/meta", headers=READER)).json()["sensitive"]
    assert {(m["path"], m["revealable"]) for m in meta} == {("ship_to.phone", False), ("contact.email", False), ("contact.phone", False),
                                                            ("bill_to", False), ("notes", False)}
    assert all(m["revealable"] for m in (await shop.get(f"{ORDERS}/meta", headers=HOLDER)).json()["sensitive"])


async def test_a_reveal_is_the_key_s_logged_without_the_value_and_only_for_a_sensitive_field(shop, monkeypatch):
    oid = (await shop.get(ORDERS, params={"filter": "source_order_number:eq:9401"}, headers=HOLDER)).json()["items"][0]["id"]
    cid = await _customer_id(shop, EMAIL)
    noted: list[dict] = []
    from app.platform import services as platform_services
    real = platform_services.ReadOnlyService.reveal

    async def spy(self, id, field):
        out = await real(self, id, field)
        scope = current_scope()
        noted.append(dict(scope.log.extra.get("reveal", {})) if scope else {"no scope": True})
        return out
    monkeypatch.setattr(platform_services.ReadOnlyService, "reveal", spy)
    # refused without the key (the pair), admitted with it
    assert (await shop.get(f"{ORDERS}/{oid}/reveal", params={"field": "ship_to.phone"}, headers=READER)).status_code == 403
    r = await shop.get(f"{ORDERS}/{oid}/reveal", params={"field": "ship_to.phone"}, headers=HOLDER)
    assert r.status_code == 200 and r.json() == {"field": "ship_to.phone", "value": PHONE}
    assert (await shop.get(f"{ORDERS}/{oid}/reveal", params={"field": "contact.email"}, headers=HOLDER)).json()["value"] == EMAIL
    assert EMAIL in (await shop.get(f"{ORDERS}/{oid}/reveal", params={"field": "notes"}, headers=HOLDER)).json()["value"]
    assert (await shop.get(f"{C}/{cid}/reveal", params={"field": "phone"}, headers=HOLDER)).json()["value"] == PHONE
    # logged: who (the request's log), which record, which field — never the value
    assert noted == [{"record_type": "sales.order", "id": oid, "field": "ship_to.phone"},
                     {"record_type": "sales.order", "id": oid, "field": "contact.email"},
                     {"record_type": "sales.order", "id": oid, "field": "notes"},
                     {"record_type": "sales.customer", "id": cid, "field": "phone"}]
    assert EMAIL not in json.dumps(noted) and PHONE not in json.dumps(noted)
    endpoint = next(r for r in app.routes if getattr(r, "path", "") == f"{ORDERS}/{{id}}/reveal").endpoint
    assert getattr(endpoint, "__auditing__", None) is True  # its request log is always kept
    # not a sensitive field: 422; no such record: 404
    r = await shop.get(f"{ORDERS}/{oid}/reveal", params={"field": "source_reference"}, headers=HOLDER)
    assert r.status_code == 422 and r.json()["error"]["code"] == "sensitive.not_sensitive"
    assert (await shop.get(f"{ORDERS}/999999/reveal", params={"field": "ship_to.phone"}, headers=HOLDER)).status_code == 404
    assert len(noted) == 4  # the refused ones revealed nothing


MANUAL = {"partner_code": "MAN", "carrier": "Purolator", "reason": "Phone order", "notes": "call 416-555-0123 first",
          "ship_to": {"name": "A B", "phone": "514-555-0100", "address1": "1 rue", "city": "Montréal", "province": "QC", "zip": "h2x1y4"},
          "lines": [{"item_code": "CF0092", "quantity": 2, "unit": "case"}]}
OPERATOR = who("op")


async def test_a_masked_value_sent_back_keeps_the_stored_one_and_bullets_are_never_stored(shop):
    o = (await shop.post(f"{ORDERS}/manual", json=MANUAL, headers=OPERATOR)).json()
    assert o["ship_to"]["phone"] == "••• ••• 0100"  # the answer masked; the row whole (below)
    # the form sends back what it read: the masks keep the stored values; a changed word is taken
    back = {**MANUAL, "ship_to": {**MANUAL["ship_to"], "phone": "••• ••• 0100", "name": "A C"}, "notes": "please call ••• ••• 0123 first"}
    r = await shop.put(f"{ORDERS}/manual/{o['id']}", params={"version": o["version"]}, json=back, headers=OPERATOR)
    assert r.status_code == 200, r.text
    async with shop.env.factory.session_factory() as s:
        row = await s.get(Order, o["id"])
        assert (row.ship_to["phone"], row.ship_to["name"], row.notes) == ("514-555-0100", "A C", "please call 416-555-0123 first")
        version = row.version
    # a masked-looking value that is not the stored one's mask: refused, nothing stored
    for bad in ({**back, "ship_to": {**back["ship_to"], "phone": "••• ••• 9999"}}, {**back, "notes": "call j•••@x•••.com"}):
        r = await shop.put(f"{ORDERS}/manual/{o['id']}", params={"version": version}, json=bad, headers=OPERATOR)
        assert r.status_code == 422 and r.json()["error"]["code"] == "sensitive.masked_value", r.text
    r = await shop.post(f"{ORDERS}/manual", json={**MANUAL, "ship_to": {**MANUAL["ship_to"], "phone": "••• ••• 0100"}}, headers=OPERATOR)
    assert r.status_code == 422 and r.json()["error"]["details"]["field"] == "ship_to.phone"  # a new order has nothing stored
    async with shop.env.factory.session_factory() as s:
        assert (await s.get(Order, o["id"])).ship_to["phone"] == "514-555-0100"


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


def test_a_945_ship_to_is_masked_as_an_order_s_its_name_and_address_kept():
    from app.schemas.orders import ShipmentRead
    s = ShipmentRead.model_validate({
        "id": 1, "document_id": 1, "order_key_received": "9401", "ship_date": None, "ship_date_source": None, "carrier": None,
        "mode": None, "tracking": None, "bol": None, "applied": True, "shadow": False, "checks": None, "shopify_status": "none",
        "shopify_error": None, "ship_to": {"name": "Test Buyer", "address1": "1 Test St", "phone": PHONE}})
    j = s.model_dump(mode="json")
    assert j["ship_to"] == {"name": "Test Buyer", "address1": "1 Test St", "phone": M_PHONE}
    assert PHONE not in s.model_dump_json() and s.model_dump()["ship_to"]["phone"] == PHONE  # the server keeps it whole


async def test_a_saved_view_on_the_customer_key_is_refused_as_unknown_to_whom_may_not_use_it(shop):
    from app.platform.views import VIEW_STATE_VERSION
    # (the key is a filter only: sorting on it is unknown to everyone)
    for i, part in enumerate(({"filters": [{"field": "customer_id", "op": "eq", "value": "1"}]},
                              {"filters": [{"field": "customer_id", "op": "in", "value": "1|2"}]})):
        body = {"resource": "orders", "name": f"Theirs {i}", "state": {"version": VIEW_STATE_VERSION, **part}}
        r = await shop.post("/api/v1/views", json=body, headers=READER)
        missing = await shop.post("/api/v1/views", json={**body, "state": {"version": VIEW_STATE_VERSION, **json.loads(
            json.dumps(part).replace("customer_id", "no_such_field"))}}, headers=READER)
        # the refusal of a field the list does not have, the field's name aside
        assert r.status_code == missing.status_code == 422, r.text
        assert r.json()["error"] == json.loads(missing.text.replace("no_such_field", "customer_id"))["error"]
        assert (await shop.post("/api/v1/views", json=body, headers=HOLDER)).status_code in (200, 201)  # the key's holder saves it


async def test_the_audit_log_keeps_a_customers_query_s_names_never_its_values(shop):
    from app.platform.auditing import InMemoryAuditingStore, NullAuditingStore, use_store
    store = InMemoryAuditingStore()
    use_store(store)
    try:
        cid = await _customer_id(shop, EMAIL)
        r = await shop.get(f"{C}/export.csv", params={"search": "jane@x.com", "filter": "email:eq:jane@x.com"}, headers=HOLDER)
        assert r.status_code == 200
        await shop.get(f"{C}/{cid}/reveal", params={"field": "email"}, headers=HOLDER)
        await shop.get(f"{ORDERS}/export.csv", params={"search": "9401"}, headers=HOLDER)  # any other route: whole, as before
    finally:
        use_store(NullAuditingStore())
    by_route = {log.route: log for log in store.logs}
    exported = by_route[f"{C}/export.csv"]
    assert exported.extra["query"] == "search=***&filter=email:eq:***"
    assert "jane" not in json.dumps(exported.extra, default=str) and "jane" not in (exported.url or "")
    assert by_route[f"{C}/{{id}}/reveal"].extra["query"] == "field=***"
    assert by_route[f"{ORDERS}/export.csv"].extra["query"] == "search=9401"


def test_a_masked_query_keeps_the_names_and_a_filter_s_field_and_operator():
    from app.platform.auditing.middleware import masked_query
    assert masked_query("search=jane%40x.com&filter=email:eq:jane@x.com&scope=customer_id:in:1|2&page=2&filter=bad") == \
        "search=***&filter=email:eq:***&scope=customer_id:in:***&page=***&filter=***"
    assert masked_query("") == ""


async def test_a_stored_shopify_page_s_bytes_are_for_the_customers_key_its_row_for_every_reader(shop):
    import io
    import zipfile
    q = {"filter": "kind:eq:SHOPIFY_ORDER_JSON", "page_size": 200}
    rows = (await shop.get("/api/v1/documents", params=q, headers=READER)).json()["items"]
    doc = next(d for d in rows if d["has_content"])  # the row is listed to sales.read
    assert doc["content_readable"] is False
    assert next(d for d in (await shop.get("/api/v1/documents", params=q, headers=HOLDER)).json()["items"]
                if d["id"] == doc["id"])["content_readable"] is True
    assert (await shop.get(f"/api/v1/documents/{doc['id']}", headers=READER)).json()["content_readable"] is False
    # the bytes: refused to sales.read, given to the key's holder (the pair)
    r = await shop.get(f"/api/v1/documents/{doc['id']}/raw", headers=READER)
    assert r.status_code == 403 and r.json()["error"]["details"] == {"permission": "sales.customer.read"}
    held = [await shop.get(f"/api/v1/documents/{d['id']}/raw", headers=HOLDER) for d in rows if d["has_content"]]
    assert all(r.status_code == 200 for r in held) and any(EMAIL in r.text for r in held)
    # an order's audit packet leaves the page out for sales.read (named, not given), keeps it for the holder
    oid = (await shop.get(ORDERS, params={"filter": "source_order_number:eq:9401"}, headers=READER)).json()["items"][0]["id"]

    def files(resp) -> dict[str, bytes]:
        assert resp.status_code == 200, resp.text[:200]
        with zipfile.ZipFile(io.BytesIO(resp.content)) as z:
            return {n: z.read(n) for n in z.namelist()}
    mine = files(await shop.get(f"{ORDERS}/{oid}/packet.zip", headers=READER))
    assert "files/WITHHELD.txt" in mine and not any(EMAIL.encode() in b or PHONE.encode() in b
                                                     for n, b in mine.items() if n.startswith("files/"))
    theirs = files(await shop.get(f"{ORDERS}/{oid}/packet.zip", headers=HOLDER))
    assert "files/WITHHELD.txt" not in theirs and any(EMAIL.encode() in b for b in theirs.values())


async def test_an_action_s_parameters_keep_the_body_with_its_sensitive_paths_masked_stored_and_read(shop, monkeypatch):
    from app.models.records import AuditLog, AuditLogAction
    from app.platform.auditing import NullAuditingStore, use_store
    from app.services.system.audit_logs import SqlAuditingStore
    monkeypatch.setitem(GRANTS, "ops", {"sales.read", "sales.operations.read"})  # the Audit log's key (user 2026-12-23)
    CFG = who("ops")
    use_store(SqlAuditingStore(shop.env.factory.session_factory))
    try:
        r = await shop.post(f"{ORDERS}/manual", json={**MANUAL, "ship_to": {**MANUAL["ship_to"], "phone": PHONE},
                                                      "notes": f"call {PHONE} or {EMAIL}"},
                            headers={**OPERATOR, "X-Correlation-Id": "params-mask-1"})
        assert r.status_code in (200, 201), r.text
    finally:
        use_store(NullAuditingStore())
    async with shop.env.factory.session_factory() as s:
        log_id = (await s.execute(select(AuditLog.id).where(AuditLog.correlation_id == "params-mask-1"))).scalar_one()
        [stored] = (await s.execute(select(AuditLogAction.parameters).where(AuditLogAction.audit_log_id == log_id))).scalars().all()
    # stored masked: the sensitive paths only; the rest of the body whole
    assert stored["ship_to"]["phone"] == M_PHONE and stored["ship_to"]["name"] == "A B" and stored["reason"] == "Phone order"
    assert M_PHONE in stored["notes"] and M_EMAIL in stored["notes"] and stored["lines"] == MANUAL["lines"]
    assert PHONE not in json.dumps(stored) and EMAIL not in json.dumps(stored)
    d = await shop.get(f"/api/v1/audit-logs/{log_id}/detail", headers=CFG)
    assert d.status_code == 200 and PHONE not in d.text and EMAIL not in d.text
    assert d.json()["actions"][0]["parameters"]["ship_to"]["phone"] == M_PHONE
    # an old row (written whole, before 2026-12-02) is masked when read
    async with shop.env.factory.session_factory() as s:
        await s.execute(sa.update(AuditLogAction).where(AuditLogAction.audit_log_id == log_id)
                        .values(parameters={**stored, "ship_to": {**stored["ship_to"], "phone": PHONE}}))
        await s.commit()
    d = await shop.get(f"/api/v1/audit-logs/{log_id}/detail", headers=CFG)
    assert PHONE not in d.text and d.json()["actions"][0]["parameters"]["ship_to"]["phone"] == M_PHONE
    # its entity changes too (the detail and the entity-changes list)
    assert all(PHONE not in json.dumps(c, ensure_ascii=False) for c in d.json()["changes"])
    ch = await shop.get("/api/v1/entity-changes", params={"filter": "entity:eq:sales_orders", "page_size": 200}, headers=CFG)
    assert ch.status_code == 200 and ch.json()["items"] and PHONE not in ch.text


def _940(email: str, phone: str) -> bytes:
    isa = "*".join(["ISA", "00", " " * 10, "00", " " * 10, "ZZ", "CRM".ljust(15), "ZZ", "RADIANT".ljust(15),
                    "261029", "1200", "U", "00401", "000000777", "0", "P", ">"])
    body = (f"GS*OW*CRM*RADIANT*20261029*1200*777*X*004010~ST*940*0001~W05*N*9401~N1*ST*Test Buyer~"
            f"PER*CN*Test Buyer*EM*{email}*TE*{phone}~SE*5*0001~GE*1*777~IEA*1*000000777~")
    return (isa + "~\r\n" + body).encode()


async def test_a_940_s_contact_is_masked_on_display_for_sales_read_and_whole_for_a_holder(shop):
    """User 2026-12-02 ("mask on display"): the stored 940 and what the warehouse got stay whole; a reader without the
    Customers permission downloads it (raw, and in the order's packet) with the PER email and phone masked."""
    import hashlib
    import io
    import zipfile

    from app.models.documents import Document, DocumentLink
    oid = (await shop.get(ORDERS, params={"filter": "source_order_number:eq:9401"}, headers=READER)).json()["items"][0]["id"]
    data = _940(EMAIL, PHONE)
    async with shop.env.factory.session_factory() as s:
        doc = Document(direction="OUT", origin="UNIOPS", system="RADIANT", kind="940_EDI", remote_name="9401.940",
                       sha256=hashlib.sha256(data).hexdigest(), content=data, size=len(data), created_by_name="SYSTEM")
        s.add(doc)
        await s.flush()
        did = doc.id
        s.add(DocumentLink(document_id=did, entity_type="order", entity_id=oid))
        await s.commit()
    r = await shop.get(f"/api/v1/documents/{did}/raw", headers=READER)
    assert r.status_code == 200 and EMAIL not in r.text and PHONE not in r.text
    assert f"EM*{M_EMAIL}*TE*{M_PHONE}~" in r.content.decode("utf-8") and "masked-9401.940" in r.headers["content-disposition"]
    assert r.content.replace(M_EMAIL.encode(), EMAIL.encode()).replace(M_PHONE.encode(), PHONE.encode()) == data  # nothing else touched
    r = await shop.get(f"/api/v1/documents/{did}/raw", headers=HOLDER)
    assert r.status_code == 200 and r.content == data and "masked" not in r.headers["content-disposition"]
    async with shop.env.factory.session_factory() as s:
        assert (await s.execute(sa.select(Document.content).where(Document.id == did))).scalar_one() == data  # stored whole

    def files(resp) -> dict[str, bytes]:
        with zipfile.ZipFile(io.BytesIO(resp.content)) as z:
            return {n: z.read(n) for n in z.namelist() if n.startswith("files/")}
    mine = files(await shop.get(f"{ORDERS}/{oid}/packet.zip", headers=READER))
    [(name, body)] = [(n, b) for n, b in mine.items() if n.endswith("9401.940")]
    assert name.startswith("files/masked-") and EMAIL.encode() not in body and PHONE.encode() not in body
    theirs = files(await shop.get(f"{ORDERS}/{oid}/packet.zip", headers=HOLDER))
    assert [b for n, b in theirs.items() if n.endswith("9401.940")] == [data]


async def test_the_po_pdf_route_masks_the_bill_to_for_sales_read_and_not_for_a_holder(shop):
    from tests.test_order_ref import pdf_text
    oid = (await shop.get(ORDERS, params={"filter": "source_order_number:eq:9401"}, headers=READER)).json()["items"][0]["id"]
    await _set(shop, "9401", bill_to={"name": "Sentinel Billname", "address1": "77 Secretive Rd", "city": "Ottawa", "zip": "K1A 0B1"})
    mine = pdf_text((await shop.get(f"{ORDERS}/{oid}/po.pdf", headers=READER)).content).decode("latin-1")
    theirs = pdf_text((await shop.get(f"{ORDERS}/{oid}/po.pdf", headers=HOLDER)).content).decode("latin-1")
    assert "Sentinel" not in mine and "Secretive" not in mine and "Ottawa" in mine
    assert "Sentinel Billname" in theirs and "77 Secretive Rd" in theirs


async def test_the_payments_customer_is_masked_when_it_is_the_bill_to_s_name_and_kept_when_the_ship_to_s(shop, monkeypatch):
    # The Payments list is Finance's (sales.settle, user 2026-12-23): both read it; only one holds the customers' key.
    monkeypatch.setitem(GRANTS, "reader", {"sales.read", "sales.settle"})
    monkeypatch.setitem(GRANTS, "holder", {"sales.read", "sales.settle", "sales.customer.read"})
    await _set(shop, "9401", bill_to={"name": "Sentinel Billname", "city": "Ottawa"})
    await _set(shop, "9402", bill_to=None)  # its customer column: the ship-to's name

    async def rows(headers) -> dict[str, str]:
        items = (await shop.get("/api/v1/payments", params={"page_size": 200}, headers=headers)).json()["items"]
        return {i["order_ref"]: i["customer"] for i in items if i["order_ref"]}
    mine, theirs = await rows(READER), await rows(HOLDER)
    ref1 = next(k for k in theirs if k.endswith("9401"))
    ref2 = next(k for k in theirs if k.endswith("9402"))
    assert (theirs[ref1], mine[ref1]) == ("Sentinel Billname", mask("text", "Sentinel Billname"))
    assert mine[ref2] == theirs[ref2] == "Test Buyer"  # a ship-to name stays visible
    # search still matches the whole name server-side; the export is masked for sales.read
    found = (await shop.get("/api/v1/payments", params={"search": "Sentinel"}, headers=READER)).json()["items"]
    assert found and all(i["customer"] == mask("text", "Sentinel Billname") for i in found)
    for params in ({}, {"columns": "order_ref,customer"}):
        csv = await shop.get("/api/v1/payments/export.csv", params=params, headers=READER)
        assert csv.status_code == 200 and "Sentinel Billname" not in csv.text and "Test Buyer" in csv.text, params
        assert "Sentinel Billname" in (await shop.get("/api/v1/payments/export.csv", params=params, headers=HOLDER)).text


async def test_a_note_with_bullets_saves_and_only_a_mask_it_did_not_have_is_refused(shop):
    listed = "Deliver:\n• side door\n• after 5 pm"
    r = await shop.post(f"{ORDERS}/manual", json={**MANUAL, "notes": listed}, headers=OPERATOR)
    assert r.status_code in (200, 201), r.text
    o = r.json()
    r = await shop.put(f"{ORDERS}/manual/{o['id']}", params={"version": o["version"]}, json={**MANUAL, "notes": listed},
                       headers=OPERATOR)  # saved back unchanged
    assert r.status_code == 200, r.text
    o = r.json()
    r = await shop.put(f"{ORDERS}/manual/{o['id']}", params={"version": o["version"]},
                       json={**MANUAL, "notes": listed + "\ncall ••• ••• 9999"}, headers=OPERATOR)  # a made-up phone mask
    assert r.status_code == 422 and r.json()["error"]["code"] == "sensitive.masked_value"
    r = await shop.post(f"{ORDERS}/manual", json={**MANUAL, "notes": "write to j•••@x•••.com"}, headers=OPERATOR)
    assert r.status_code == 422 and r.json()["error"]["code"] == "sensitive.masked_value"  # a new note: no mask to bring


def test_a_stored_error_quoting_an_email_or_phone_keeps_them_masked():
    from app.platform.auditing.scope import AuditScope
    from app.schemas.audit_logs import AuditLogDetail
    err = f'duplicate key value violates unique constraint "uq_sales_customers_email" DETAIL: Key (email)=({EMAIL}) {PHONE}'
    scope = AuditScope.__new__(AuditScope)
    scope.log = type("Log", (), {"exceptions": [], "error_code": None})()
    AuditScope.add_exception(scope, err)
    assert EMAIL not in scope.log.exceptions[0] and M_EMAIL in scope.log.exceptions[0] and M_PHONE in scope.log.exceptions[0]
    assert "uq_sales_customers_email" in scope.log.exceptions[0]  # the rest of the message kept
    shown = AuditLogDetail._masked_exceptions(AuditLogDetail.model_construct(exceptions=err), err)  # an old row, written whole
    assert EMAIL not in shown and PHONE not in shown and M_EMAIL in shown
