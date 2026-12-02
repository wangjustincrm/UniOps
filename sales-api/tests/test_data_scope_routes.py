"""Data scope on every route that names a record by id (design F0.3 3b/3c). The routes are found by walking the app — every
GET or write with a path parameter — and each is classified: the record type it reads or writes (its row is loaded
through the filtered session, a child's parents walked by RecordAccess.may_see), or why it is not a record's.

Behaviour, with a test-only policy that hides one record type: a hidden record answers the same 404 as a missing one,
and with nothing hidden the same call is admitted. The route's own permission is untouched (no 403 changes: see
test_route_permissions_unchanged.py)."""
from __future__ import annotations

import re

import pytest
import sqlalchemy as sa

from app.main import app
from app.platform import data_filter as df
from tests.conftest import make_token
from tests.test_orders import env, shopify_order  # noqa: F401 — a fixture
from tests.test_orders_api import GRANTS, api  # noqa: F401 — api is a fixture

ALL = {"sales.read", "sales.order.operate", "sales.invoice.manage", "sales.transfer.manage", "sales.inventory.adjust",
       "sales.file.retry", "sales.config", "sales.customer.read", "sales.settle"}
GONE = 99_999

ROW = "row"  # (ROW, record type): the route loads that record by its id through the filtered session
# method path → (ROW, type) | (why it is not one record's, …)
ROUTES: dict[str, tuple[str, str]] = {
    # config (crud): a root's row is filtered by the session; a child (partner code, DC routing) walks its parent
    **{f"{m} /config/{p}/{{id}}{s}": (ROW, t) for p, t in (
        ("carriers", "sales.carrier"), ("connections", "sales.connection"), ("dc-routing", "sales.dc_routing"),
        ("items", "sales.item"), ("notification-rules", "sales.notification_rule"),
        ("partner-codes", "sales.item_partner_code"), ("partners", "sales.partner"), ("warehouses", "sales.warehouse"))
       for m, s in (("GET", ""), ("PUT", ""), ("POST", "/deactivate"))
       if not (p == "partner-codes" and s == "/deactivate")},
    **{f"POST /config/connections/{{id}}/{a}": (ROW, "sales.connection")
       for a in ("clear-auth-latch", "reset-cursor", "run-now", "test")},
    "POST /config/notification-rules/{id}/test": (ROW, "sales.notification_rule"),
    "GET /customers/{id}": (ROW, "sales.customer"),
    "GET /customers/{id}/reveal": (ROW, "sales.customer"),
    "GET /documents/{id}": (ROW, "sales.document"),
    "GET /documents/{id}/raw": (ROW, "sales.document"),
    "GET /orders/{id}": (ROW, "sales.order"),
    "GET /orders/{id}/reveal": (ROW, "sales.order"),
    "GET /orders/{id}/po.pdf": (ROW, "sales.order"),
    "GET /orders/{id}/packet.zip": (ROW, "sales.order"),
    "GET /orders/{id}/shipments/{shipment_id}/packing-list.pdf": (ROW, "sales.order"),
    "POST /orders/{id}/amend": (ROW, "sales.order"),
    "POST /orders/{id}/filing": (ROW, "sales.order"),
    "POST /orders/{id}/filing/automatic": (ROW, "sales.order"),
    "PUT /orders/{id}/invoice-prices": (ROW, "sales.order"),
    "POST /orders/{id}/reorder": (ROW, "sales.order"),
    "PUT /orders/{id}/returned": (ROW, "sales.order"),
    "PUT /orders/manual/{id}": (ROW, "sales.order"),
    "POST /orders/shipments/{shipment_id}/rows/{row_id}/resolve": (ROW, "sales.shipment"),
    "POST /orders/shipments/{shipment_id}/shopify-retry": (ROW, "sales.shipment"),
    "GET /invoices/{id}": (ROW, "sales.invoice"),
    "GET /invoices/{id}/invoice.pdf": (ROW, "sales.invoice"),
    "PUT /invoices/{id}": (ROW, "sales.invoice"),
    "GET /inventory/counts/{count_id}": (ROW, "sales.stock_count"),
    "PUT /inventory/counts/{count_id}": (ROW, "sales.stock_count"),
    "GET /inventory/counts/{count_id}/lines": (ROW, "sales.stock_count"),
    "GET /inventory/counts/{count_id}/compare": (ROW, "sales.stock_count"),
    "GET /transfers/{id}": (ROW, "sales.transfer"),
    "GET /transfers/{id}/print.pdf": (ROW, "sales.transfer"),
    "PUT /transfers/{id}": (ROW, "sales.transfer"),
    "POST /transfers/{id}/amend": (ROW, "sales.transfer"),
    "POST /transfers/{id}/resolve": (ROW, "sales.transfer"),
    **{f"{m} /trees/{p}/{{id}}{s}": (ROW, t) for p, t in (("customer-groups", "sales.customer_node"), ("places", "sales.place"))
       for m, s in (("PUT", ""), ("POST", "/activate"), ("POST", "/deactivate"), ("POST", "/move"), ("POST", "/reviewed"))},
    # record histories and attachments: the read contract (test_record_access_routes.py)
    **{f"GET /config/{p}/{{id}}/audit": ("contract", "may_read (test_record_access_routes.py)") for p in (
        "carriers", "connections", "dc-routing", "items", "notification-rules", "partner-codes", "partners", "warehouses")},
    "GET /customers/{id}/audit": ("contract", "may_read (test_record_access_routes.py)"),
    "GET /attachments/{entity_type}/{entity_id}": ("contract", "may_read (test_record_access_routes.py)"),
    "POST /attachments/{entity_type}/{entity_id}": ("contract", "the record is loaded by id through the filtered session "
                                                               "(an order or a transfer: roots); the permission is its own"),
    "POST /attachments/{entity_type}/{entity_id}/{document_id}/remove": ("contract", "as attaching: the record through the "
                                                                                    "filtered session, its own permission"),
    # not one record's, and why
    "GET /audit-logs/{id}": ("exempt", "the Admin audit log (sales.config): every request's record, seen whole"),
    "GET /audit-logs/{id}/detail": ("exempt", "the Admin audit log (sales.config): every request's record, seen whole"),
    "GET /entity-changes/{id}": ("exempt", "the Admin audit log's entity changes (sales.config)"),
    "GET /runs/{id}": ("exempt", "a job run (operational log); scope through its order ref in F5.2"),
    "GET /log/{id}": ("exempt", "an operational log line; scope through its order ref in F5.2"),
    "GET /payments/{id}": ("exempt", "a union over payment kinds, not a record type; scope through its order ref in F5.2"),
    "GET /settlements/{id}": ("exempt", "a union over settlement kinds, not a record type; scope through its order ref in F5.2"),
    "GET /settlements/{id}/statement.pdf": ("exempt", "as /settlements/{id}"),
    "GET /inbox/{key}": ("exempt", "a task key → the page it opens; the page reads the record (scoped there)"),
    "DELETE /views/{id}": ("exempt", "a person's own saved view, not a record"),
    "PUT /views/{id}": ("exempt", "a person's own saved view, not a record"),
    "POST /views/{id}/default": ("exempt", "a person's own saved view, not a record"),
    **{f"POST /{p}/actions/{{action_id}}": ("exempt", "a bulk action: its ids are rows of the filtered list (outside_scope), "
                                                     "each one loaded through the filtered session")
       for p in ("documents", "inventory/counts", "invoices", "orders", "transfers")},
}


def parametrised(routes) -> set[str]:
    out = set()
    for r in routes:
        for m in sorted((getattr(r, "methods", None) or set()) - {"HEAD"}):
            if "{" in r.path and r.path.startswith("/api/v1/"):
                out.add(f"{m} {r.path.removeprefix('/api/v1')}")
    return out


def test_every_route_with_a_path_parameter_is_classified():
    found = parametrised(app.routes)
    assert found == set(ROUTES), (sorted(found - set(ROUTES)), sorted(set(ROUTES) - found))
    assert all(why.strip() for _, why in ROUTES.values())


def test_the_walk_finds_a_new_one():
    class R:
        def __init__(self, path, methods):
            self.path, self.methods = path, set(methods)
    assert parametrised([R("/api/v1/x/{id}", ("GET", "HEAD")), R("/api/v1/x", ("GET",)), R("/api/v1/y/{id}/go", ("POST",))]) \
        == {"GET /x/{id}", "POST /y/{id}/go"}


class HideOne:
    """Test only: a person sees no record of one type."""
    name = "test-hide-one"

    def __init__(self, key):
        self.key = key

    def grant(self, actor):  # noqa: ARG002
        return df.POLICY

    def spec(self, ctx, record_type):  # noqa: ARG002
        if record_type == self.key:
            return df.Specification("hidden", lambda c: sa.false(), lambda r: False)
        return None


# Calls with a record the env has: method path → (ids, body). GET only where the body would be validated first.
CALLS = {
    "GET /orders/{id}": None, "GET /orders/{id}/po.pdf": None, "GET /orders/{id}/packet.zip": None,
    "GET /config/items/{id}": None, "GET /config/partners/{id}": None, "GET /config/connections/{id}": None,
    "GET /config/partner-codes/{id}": None, "GET /config/dc-routing/{id}": None,
    "POST /config/items/{id}/deactivate": None, "POST /config/partners/{id}/deactivate": None,
    "POST /config/dc-routing/{id}/deactivate": None, "PUT /config/partner-codes/{id}": {},
    "PUT /config/items/{id}": {}, "POST /orders/{id}/filing/automatic": None,
}


async def _id_of(api, key):  # noqa: F811
    from app.platform.records import RECORD_TYPES
    table = RECORD_TYPES.get(key).model.__tablename__
    async with api.env.factory.session_factory() as s:
        return (await s.execute(sa.text(f"SELECT min(id) FROM {table}"))).scalar_one()  # noqa: S608 — a table name


def _same_but_the_id(a, b, rid):
    return re.sub(rf"\b{rid}\b", "ID", a) == re.sub(rf"\b{GONE}\b", "ID", b)


@pytest.mark.parametrize("call", sorted(CALLS))
async def test_a_hidden_record_is_the_same_404_as_a_missing_one_and_an_admitted_one_is_not(api, monkeypatch, call):  # noqa: F811
    api.env.shop.orders = [shopify_order(1, 9301)]
    await api.env.pull()
    monkeypatch.setitem(GRANTS, "everything", ALL)
    who = {"Authorization": f"Bearer {make_token('everything')}"}
    method, path = call.split(" ", 1)
    key = ROUTES[call][1]
    rid = await _id_of(api, key)
    assert rid is not None, f"the env has no {key}"
    body = CALLS[call]

    async def ask(i):
        url = "/api/v1" + path.replace("{id}", str(i))
        return await api.request(method, url, headers=who, **({"json": body} if body is not None else {}))

    old = df.use_scope_policy(HideOne(key))
    try:
        hidden, gone = await ask(rid), await ask(GONE)
    finally:
        df.use_scope_policy(old)
    assert hidden.status_code == gone.status_code == 404, (hidden.text, gone.text)
    assert hidden.json()["error"]["code"] == "entity.not_found"
    assert _same_but_the_id(hidden.text, gone.text, rid), (hidden.text, gone.text)
    old = df.use_scope_policy(HideOne("sales.nothing"))  # the admission half: the same policy, hiding another type
    try:
        admitted = await ask(rid)
    finally:
        df.use_scope_policy(old)
    assert admitted.status_code != 404, admitted.text
