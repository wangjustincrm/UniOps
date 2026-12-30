"""P3 endpoints over HTTP, each permission denied and admitted: orders (list,
detail with lines / documents / timeline, the review worklist's filter and
re-check), manual orders (preview, create, submit) and the audited cursor
reset of a Shopify connection."""
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.core.config import settings
from app.core.permissions import SALES_PERMISSION_DEFINITIONS
from app.core.deps import get_uow_factory
from app.main import app
from app.runtime import build_runtime, get_runtime
from tests.conftest import make_token
from tests.test_orders import env, shopify_order  # noqa: F401 — env is a fixture

def holds(keys: set[str], key: str) -> bool:
    """A key granted, or held through a broader key that includes it (check_permission's included_in, user 2026-12-14:
    an operator holds sales.order.create through sales.order.operate). The parent chain is not applied here."""
    d = SALES_PERMISSION_DEFINITIONS.get(key)
    return key in keys or any(b in keys for b in (d.included_in if d else ()))


GRANTS = {"op": {"sales.read", "sales.order.operate"}, "cfg": {"sales.read", "sales.config"}, "reader": {"sales.read"},
          "ops": {"sales.read", "sales.operations.read"}}  # the technical pages' reader (user 2026-12-23)


def as_(role):
    return {"Authorization": f"Bearer {make_token(role)}"}


OPERATOR, CONFIG, READER, NOBODY = as_("op"), as_("cfg"), as_("reader"), as_("requester")
OPS = as_("ops")


@pytest_asyncio.fixture
async def api(env):  # noqa: F811
    async def matrix(session, actor, key):  # noqa: ARG001
        return holds(GRANTS.get(actor.role or "", set()), key)
    env.factory.permissions = matrix
    runtime = build_runtime(settings, env.factory, shopify=env.shop)
    app.dependency_overrides[get_uow_factory] = lambda: env.factory
    app.dependency_overrides[get_runtime] = lambda: runtime
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        c.env = env
        yield c
    app.dependency_overrides.clear()


async def test_orders_list_detail_and_the_review_worklist(api):
    api.env.shop.orders = [shopify_order(1, 9301), shopify_order(2, 9302, lines=[
        {"id": 5, "sku": "NOPE", "variant_title": "Case", "quantity": 1, "price": "1", "requires_shipping": True}])]
    await api.env.pull()
    assert (await api.get("/api/v1/orders", headers=NOBODY)).status_code == 403
    r = (await api.get("/api/v1/orders?sort=order_number", headers=READER)).json()
    assert [(o["source_order_number"], o["fulfillment_status"], o["order_state"]) for o in r["items"]] == [
        ("9301", "Pending", "Active"), ("9302", "Review", "On Hold")]
    g = (await api.get("/api/v1/orders?group=fulfillment_status,partner_code&page_size=1", headers=READER)).json()
    assert [(x["key"], x["count"]) for x in g["groups"]] == [(["Pending", "SHOP"], 1), (["Review", "SHOP"], 1)]
    assert g["groups_truncated"] is False and len(g["items"]) == 1 and g["total"] == 2
    # the Total column's sums: over the whole result (not the page), per currency, and per group
    assert [(t["currency"], t["count"], t["sums"]["total_amount"]) for t in g["totals"]] == [("CAD", 2, "200.00")]
    assert [(t["count"], t["sums"]["total_amount"]) for t in g["groups"][0]["totals"]] == [(1, "100.00")]
    # a computed field alone, with no filter: the grouping keeps FROM sales_orders (it once read every row)
    g = (await api.get("/api/v1/orders?group=partner_name,order_status", headers=READER)).json()
    assert sum(x["count"] for x in g["groups"]) == 2 and g["total"] == 2
    r = await api.get("/api/v1/orders?group=review_reason", headers=READER)
    assert r.status_code == 422 and r.json()["error"]["code"] == "query.not_groupable"
    assert "groups" not in (await api.get("/api/v1/orders", headers=READER)).json()  # only when asked
    review = (await api.get("/api/v1/orders?filter=fulfillment_status:eq:Review", headers=READER)).json()
    assert [o["source_order_number"] for o in review["items"]] == ["9302"]
    d = (await api.get(f"/api/v1/orders/{review['items'][0]['id']}", headers=READER)).json()
    assert d["lines"][0]["problem"] == "item not in the Item Master"
    assert [doc["kind"] for doc in d["documents"]] == ["SHOPIFY_ORDER_JSON"]
    oid = d["id"]
    recheck = {"ids": {str(oid): d["version"]}}
    assert (await api.post("/api/v1/orders/actions/recheck", json=recheck, headers=READER)).status_code == 403
    r = await api.post("/api/v1/orders/actions/recheck", json=recheck, headers=OPERATOR)
    assert r.status_code == 200 and r.json()["results"][0]["note"].startswith("still in review: ")
    assert (await api.get(f"/api/v1/orders/{oid}", headers=READER)).json()["fulfillment_status"] == "Review"


async def test_manual_order_preview_create_submit(api):
    body = {"partner_code": "MAN", "customer_reference": "phone-1", "carrier": "Purolator", "reason": "Phone order",
            "ship_to": {"name": "A B", "phone": "514-555-0100", "address1": "1 rue", "city": "Montréal", "province": "QC", "zip": "h2x1y4"},
            "lines": [{"item_code": "CF0092", "quantity": 2, "unit": "case"}]}
    assert (await api.post("/api/v1/orders/manual/preview", json=body["lines"], headers=READER)).status_code == 403
    r = await api.post("/api/v1/orders/manual/preview", json=body["lines"], headers=OPERATOR)
    assert r.json() == [{"item_code": "CF0092", "quantity": "2", "unit": "CASE", "qty_ea": 12, "problem": None, "weight_lb": None}]  # the test item has no weight
    assert (await api.post("/api/v1/orders/manual", json=body, headers=READER)).status_code == 403
    o = (await api.post("/api/v1/orders/manual", json=body, headers=OPERATOR)).json()
    assert (o["fulfillment_status"], o["order_state"]) == ("Draft", "Draft")
    # the answer is the order as stored (review 2026-11-10): its partner and total, not the flushed row's gaps
    listed = (await api.get(f"/api/v1/orders/{o['id']}", headers=READER)).json()
    assert o["partner_name"] and o["partner_name"] == listed["partner_name"]
    assert (o["order_status"], o["total_amount"]) == (listed["order_status"], listed["total_amount"])
    submit = {"ids": {str(o["id"]): o["version"]}}
    assert (await api.post("/api/v1/orders/actions/submit_draft", json=submit, headers=READER)).status_code == 403
    r = await api.post("/api/v1/orders/actions/submit_draft", json=submit, headers=OPERATOR)
    assert r.status_code == 200 and r.json()["results"][0]["status"] == "done"
    assert (await api.get(f"/api/v1/orders/{o['id']}", headers=READER)).json()["fulfillment_status"] == "Pending"
    [x] = (await api.post("/api/v1/orders/actions/submit_draft", json=submit, headers=OPERATOR)).json()["results"]
    assert (x["status"], x["code"]) == ("skipped", "order.not_draft")
    trail = (await api.get(f"/api/v1/orders/{o['id']}", headers=READER)).json()["timeline"]
    assert {e["reason"] for e in trail} >= {"manual order: create draft", "manual order: submit"}


async def test_the_cursor_is_read_only_and_reset_by_an_audited_action(api):
    cid = api.env.conn_id
    c = (await api.get(f"/api/v1/config/connections/{cid}", headers=READER)).json()
    assert c["cursor_updated_at"] and c["partner_code"] == "SHOP" and c["api_version"] == "2026-04"
    r = await api.put(f"/api/v1/config/connections/{cid}?version={c['version']}",
                      json={"cursor_updated_at": None}, headers=CONFIG)
    assert r.status_code == 422 and r.json()["error"]["details"]["field"] == "cursor_updated_at"  # not editable
    body = {"cursor_updated_at": "2026-10-01T00:00:00+00:00"}
    assert (await api.post(f"/api/v1/config/connections/{cid}/reset-cursor", json=body, headers=READER)).status_code == 403
    r = await api.post(f"/api/v1/config/connections/{cid}/reset-cursor", json=body, headers=CONFIG)
    assert r.status_code == 200 and r.json()["cursor_updated_at"].startswith("2026-10-01")
    trail = (await api.get(f"/api/v1/config/connections/{cid}/audit", headers=READER)).json()
    assert trail[0]["reason"] == "reset cursor" and "cursor_updated_at" in trail[0]["after"]


async def test_a_manual_order_needs_the_ship_to_the_940_needs_field_by_field(api):
    base = {"partner_code": "MAN", "lines": [{"item_code": "CF0092", "quantity": 1, "unit": "EA"}]}
    r = await api.post("/api/v1/orders/manual", json=base, headers=OPERATOR)
    assert r.status_code == 422 and {e["field"] for e in r.json()["error"]["details"]["errors"]} == {"ship_to"}
    r = await api.post("/api/v1/orders/manual", json=base | {"ship_to": {"name": "A B", "city": "Laval", "province": "XX", "zip": "123"}},
                       headers=OPERATOR)
    errs = {e["field"]: e["message"] for e in r.json()["error"]["details"]["errors"]}
    assert r.status_code == 422 and set(errs) == {"ship_to.address1", "ship_to.phone", "ship_to.province", "ship_to.zip"}
    assert "A1A 1A1" in errs["ship_to.zip"] and "province code" in errs["ship_to.province"]
    r = await api.post("/api/v1/orders/manual", json=base | {"ship_to": {"name": "A B", "phone": "450-555-0100", "address1": "1 rue", "city": "Laval",
                                                                         "province": "qc", "zip": "h7n1a1"}}, headers=OPERATOR)
    assert r.status_code == 201 or r.status_code == 200, r.text
    assert r.json()["ship_to"] == {"country": "CA", "name": "A B", "phone": "••• ••• 0100", "address1": "1 rue", "city": "Laval",  # masked (sensitive.py)
                                   "province": "QC", "zip": "H7N 1A1"}
    r = await api.post("/api/v1/orders/manual", json=base | {"ship_to": {"country": "US", "name": "A B", "phone": "716-555-0100", "address1": "1 Main St",
                                                                         "city": "Buffalo", "province": "NY", "zip": "14201"}}, headers=OPERATOR)
    assert r.status_code in (200, 201)  # outside Canada: no Canadian rules


async def test_a_manual_order_postal_code_must_be_in_its_province_and_a_po_box_is_accepted(api):
    base = {"partner_code": "MAN", "lines": [{"item_code": "CF0092", "quantity": 1, "unit": "EA"}]}
    addr = {"name": "A B", "phone": "613-555-0100", "address1": "1 Main St", "city": "Ottawa", "province": "QC", "zip": "K1A 0B1"}
    r = await api.post("/api/v1/orders/manual", json=base | {"ship_to": addr}, headers=OPERATOR)
    errs = {e["field"]: e["message"] for e in r.json()["error"]["details"]["errors"]}
    assert r.status_code == 422 and set(errs) == {"ship_to.zip"} and "is in ON, not QC" in errs["ship_to.zip"]
    r = await api.post("/api/v1/orders/manual", json=base | {"ship_to": addr | {"province": "ON", "address2": "PO Box 12"}},
                       headers=OPERATOR)
    assert r.status_code in (200, 201), r.text  # a PO box is a warning on the form, never a refusal
    detail = (await api.get(f"/api/v1/orders/{r.json()['id']}", headers=READER)).json()
    assert detail["ship_to_flags"] == ["PO box: the carrier may not deliver there"]


async def test_the_open_view_over_http_filter_sort_and_count(api):
    """The Open preset as the client sends it: one filter, several values, on the derived Status."""
    api.env.shop.orders = [shopify_order(1, 9301), shopify_order(2, 9302, lines=[
        {"id": 5, "sku": "NOPE", "variant_title": "Case", "quantity": 1, "price": "1", "requires_shipping": True}]),
        shopify_order(3, 9303, cancelled_at="2026-10-29T12:00:00+00:00")]
    await api.env.pull()
    meta = (await api.get("/api/v1/orders/meta", headers=READER)).json()
    f, _amazon = meta["views"][0]["state"]["filters"]  # the second leaves Amazon's orders to Open Amazon (test_views.py)
    assert meta["views"][0]["key"] == "open" and f["op"] in next(x for x in meta["fields"] if x["name"] == "order_status")["operators"]
    r = await api.get("/api/v1/orders", params={"filter": f"{f['field']}:{f['op']}:{'|'.join(f['value'])}", "sort": "-order_status"}, headers=READER)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["total"] == 2 and [o["order_status_label"] for o in body["items"]] == ["To Fulfill", "On Hold: Needs Review"]



async def test_a_cancel_without_the_version_seen_is_refused(api):  # review 2026-11-10
    body = {"partner_code": "MAN", "customer_reference": "phone-v",
            "ship_to": {"name": "A B", "phone": "514-555-0100", "address1": "1 rue", "city": "Montréal", "province": "QC", "zip": "h2x1y4"},
            "lines": [{"item_code": "CF0092", "quantity": 2, "unit": "case"}]}
    o = (await api.post("/api/v1/orders/manual", json=body, headers=OPERATOR)).json()
    r = await api.post("/api/v1/orders/actions/cancel_draft", json={"ids": {str(o["id"]): None}}, headers=OPERATOR)
    assert r.status_code == 422 and r.json()["error"]["code"] == "entity.version_required"
    r = await api.post("/api/v1/orders/actions/cancel_draft", json={"ids": {str(o["id"]): o["version"] + 5}}, headers=OPERATOR)
    assert [(x["status"], x["code"]) for x in r.json()["results"]] == [("failed", "entity.stale")]
    assert (await api.get(f"/api/v1/orders/{o['id']}", headers=READER)).json()["fulfillment_status"] == "Draft"


async def test_print_documents_need_sales_read(api):  # packing_list had no check (coverage test, 2026-11-10)
    for path in ("/api/v1/orders/1/po.pdf", "/api/v1/orders/1/packet.zip", "/api/v1/orders/1/shipments/1/packing-list.pdf"):
        assert (await api.get(path, headers=NOBODY)).status_code == 403, path
    assert (await api.get("/api/v1/orders/1/shipments/1/packing-list.pdf", headers=READER)).status_code == 404  # admitted: no such order
