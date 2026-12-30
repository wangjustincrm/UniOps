"""The 403 snapshot's existing-row variant for child record types (F0.3): a child's routes walk its parent (`_see`,
RecordAccess.may_see), so they are called here for a record that is there — by every principal of
test_route_permissions_unchanged.py — and answer what they answered at 21a8c28c (before the filter), recorded in
tests/fixtures/route_permissions_children.json (this test, run there with ROUTE_PERMISSIONS_CHILDREN_WRITE)."""
from __future__ import annotations

import json
import os
from pathlib import Path

import sqlalchemy as sa

from tests.conftest import make_token
from tests.test_orders import env, shopify_order  # noqa: F401 — a fixture
from tests.test_orders_api import GRANTS, api  # noqa: F401 — api is a fixture
from tests.test_route_permissions_unchanged import WHO

FIXTURE = Path(__file__).parent / "fixtures" / "route_permissions_children.json"
# method path → its table (a child record type's): the routes of ROUTES whose type has a parent (checked below)
CHILD_ROUTES = {
    "GET /config/partner-codes/{id}": "sales_item_partner_codes", "PUT /config/partner-codes/{id}": "sales_item_partner_codes",
    "GET /config/dc-routing/{id}": "sales_dc_routing", "PUT /config/dc-routing/{id}": "sales_dc_routing",
    "POST /config/dc-routing/{id}/deactivate": "sales_dc_routing",
}


def test_the_list_is_every_child_type_route():
    from app.platform.records import RECORD_TYPES
    from tests.test_data_scope_routes import ROUTES, ROW
    want = {k for k, (how, t) in ROUTES.items() if how == ROW and RECORD_TYPES.get(t).parent is not None}
    assert set(CHILD_ROUTES) == want


async def test_a_child_s_routes_answer_for_a_record_that_is_there_as_they_did(api, monkeypatch):  # noqa: F811
    api.env.shop.orders = [shopify_order(1, 9301)]
    await api.env.pull()
    for name, keys in WHO.items():
        monkeypatch.setitem(GRANTS, name, keys)
    got: dict[str, dict[str, int]] = {}
    for call, table in sorted(CHILD_ROUTES.items()):
        method, path = call.split(" ", 1)
        async with api.env.factory.session_factory() as s:
            rid = (await s.execute(sa.text(f"SELECT min(id) FROM {table}"))).scalar_one()  # noqa: S608 — a table name
        assert rid is not None, table
        got[call] = {name: (await api.request(method, "/api/v1" + path.replace("{id}", str(rid)),
                                              headers={"Authorization": f"Bearer {make_token(name)}"},
                                              **({"json": {}} if method in ("POST", "PUT") else {}))).status_code
                     for name in WHO}
    if out := os.environ.get("ROUTE_PERMISSIONS_CHILDREN_WRITE"):
        Path(out).write_text(json.dumps(got, indent=1, sort_keys=True) + "\n")
        return
    want = json.loads(FIXTURE.read_text())
    assert {k: (want.get(k), got.get(k)) for k in set(want) | set(got) if want.get(k) != got.get(k)} == {}
