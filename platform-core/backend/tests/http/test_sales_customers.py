"""Today's Sales customer list on the core (DELIVERY_PLAN §2 (4), rows 9a and 9d): personal fields masked with an
audited reveal; the order facts computed from the orders, sorted and filtered like columns; ranges and days."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest

from .test_auth import BASE, client, clock, create_user, idp, sign_in, users  # noqa: F401
from .test_catalog_api import assert_problem, rows, write_headers

pytestmark = pytest.mark.db
RT = "/api/v1/sales.customer"
OPERATOR, VIEWER = (f"{n}-{uuid.uuid4().hex[:8]}" for n in ("op", "viewer"))
TAG = uuid.uuid4().hex[:8]  # this run's customers, so filters see only them


@pytest.fixture(scope="module", autouse=True)
def sales_users(users):  # noqa: F811
    create_user(OPERATOR, "sales.operator")
    create_user(VIEWER, "sales.viewer")  # orders, not customers (today's identity 0029)


async def insert(engine, sql: str, **params) -> None:
    from sqlalchemy import text
    async with engine.begin() as conn:
        await conn.execute(text(sql), params)


AUDIT = "now(), 'system', 1"


async def customer(engine, name: str, email: str, phone: str | None = None) -> str:
    cid = str(uuid.uuid4())
    await insert(engine, f"INSERT INTO sales.sales_customer (id, email, name, phone, created_at, created_by_kind, version)"
                         f" VALUES (:i, :e, :n, :p, {AUDIT})", i=cid, e=email, n=f"{name} {TAG}", p=phone)
    return cid


async def order(engine, cid: str, at: datetime, net: str, currency: str = "CAD", city: str | None = None) -> None:
    await insert(engine, f"INSERT INTO sales.sales_order (id, number, customer_id, received_at, net, currency, ship_city,"
                         f" created_at, created_by_kind, version) VALUES (:i, :no, :c, :at, CAST(:net AS numeric), :cur,"
                         f" :city, {AUDIT})", i=str(uuid.uuid4()), no=f"N{uuid.uuid4().hex[:10]}", c=cid, at=at,
                 net=net, cur=currency, city=city)


@pytest.fixture
async def people(engine):
    # module tables are not emptied between tests: start from none of this run's customers
    mine = "SELECT id FROM sales.sales_customer WHERE name LIKE :t"
    await insert(engine, f"DELETE FROM sales.sales_order WHERE customer_id IN ({mine})", t=f"% {TAG}")
    await insert(engine, f"DELETE FROM sales.sales_customer WHERE id IN ({mine})", t=f"% {TAG}")
    ana = await customer(engine, "Ana", "ana@example.test", "+1 416 555 0101")
    await order(engine, ana, datetime(2026, 11, 1, 12, tzinfo=UTC), "100", city="Toronto")
    await order(engine, ana, datetime(2026, 11, 20, 3, 30, tzinfo=UTC), "50.25", city="Ottawa")  # Nov 19 in Toronto
    ben = await customer(engine, "Ben", "ben@example.test")
    await order(engine, ben, datetime(2026, 12, 1, 15, tzinfo=UTC), "10", city="Montreal")
    await order(engine, ben, datetime(2026, 12, 2, 15, tzinfo=UTC), "20", currency="USD", city="Boston")
    cy = await customer(engine, "Cy", "cy@example.test")  # no orders yet
    return {"ana": ana, "ben": ben, "cy": cy}


async def listed(c, **params) -> list[dict]:
    r = await c.get(RT, params=[("q", TAG), *[(k, v) for k, vs in params.items() for v in (vs if isinstance(vs, list) else [vs])]])
    assert r.status_code == 200, r.text
    return r.json()["items"]


def names(items: list[dict]) -> list[str]:
    return [i["name"].split()[0] for i in items]


async def test_the_list_masks_personal_fields_and_computes_the_order_facts(client, idp, people):  # noqa: F811
    await sign_in(client, idp, OPERATOR)
    items = await listed(client)
    assert names(items) == ["Ben", "Ana", "Cy"]  # default: the latest order first, a customer without one last
    ana = next(i for i in items if i["name"].startswith("Ana"))
    assert ana["email"] is None and ana["phone"] is None and ana["_masked"] == ["email", "phone"]
    assert (ana["orderCount"], ana["netSpent"], ana["currency"], ana["mixedCurrency"]) == (2, "150.25", "CAD", False)
    assert ana["lastPlace"] == "Ottawa" and ana["firstOrderAt"].startswith("2026-11-01T12:00")
    ben = next(i for i in items if i["name"].startswith("Ben"))
    # two currencies: no total, no currency (amounts are never added across currencies)
    assert (ben["orderCount"], ben["netSpent"], ben["currency"], ben["mixedCurrency"]) == (2, None, None, True)
    cy = next(i for i in items if i["name"].startswith("Cy"))
    assert (cy["orderCount"], cy["netSpent"], cy["lastOrderAt"], cy["lastPlace"]) == (0, None, None, None)
    single = (await client.get(f"{RT}/{people['ana']}")).json()
    assert single["email"] is None and single["_masked"] == ["email", "phone"] and single["orderCount"] == 2


async def test_sort_and_filter_by_the_computed_facts(client, idp, people):  # noqa: F811
    await sign_in(client, idp, OPERATOR)
    assert names(await listed(client, sort="-orderCount,name")) == ["Ana", "Ben", "Cy"]
    assert names(await listed(client, sort="netSpent")) == ["Ana", "Ben", "Cy"]  # an empty value sorts last
    assert names(await listed(client, filter='orderCount:between:[1,5]', sort="name")) == ["Ana", "Ben"]
    assert names(await listed(client, filter='orderCount:=:0')) == ["Cy"]
    assert names(await listed(client, filter='netSpent:>:"100"')) == ["Ana"]
    assert names(await listed(client, filter="mixedCurrency:=:true")) == ["Ben"]
    assert names(await listed(client, filter='currency:in:["CAD"]')) == ["Ana"]
    assert names(await listed(client, filter="lastPlace:empty:true")) == ["Cy"]
    # a business day: Ana's last order was at 03:30 UTC on Nov 20, which is Nov 19 in Toronto
    assert names(await listed(client, filter='lastOrderAt:=:{"day":"2026-11-19"}')) == ["Ana"]
    assert names(await listed(client, filter='lastOrderAt:=:{"day":"2026-11-20"}')) == []
    assert names(await listed(client, filter=['firstOrderAt:>=:{"day":"2026-11-01"}',
                                              'firstOrderAt:<:{"day":"2026-12-01"}'])) == ["Ana"]
    assert names(await listed(client, filter='lastOrderAt:between:[{"day":"2026-11-19"},{"day":"2026-12-02"}]',
                              sort="name")) == ["Ana", "Ben"]


async def test_wrong_filters_are_refused_by_name(client, idp, people):  # noqa: F811
    await sign_in(client, idp, OPERATOR)
    for bad, code in [('orderCount:>:"x"', "query.value_invalid"), ('lastOrderAt:=:"2026-11-19"', "query.value_invalid"),
                      ('mixedCurrency:<:true', "query.op_not_allowed"), ('email:=:"ana@example.test"', "query.field_not_queryable"),
                      ('phone:empty:true', "query.field_not_queryable")]:
        assert_problem(await client.get(RT, params={"filter": bad}), 422, code)
    assert_problem(await client.get(RT, params={"sort": "email"}), 422, "query.field_not_queryable")


async def test_q_searches_the_name_never_a_personal_field(client, idp, people):  # noqa: F811
    await sign_in(client, idp, OPERATOR)
    r = await client.get(RT, params={"q": f"Ana {TAG}"})
    assert [i["id"] for i in r.json()["items"]] == [people["ana"]]  # the admission: q does search
    assert (await client.get(RT, params={"q": "ana@example.test"})).json()["items"] == []


async def test_a_reveal_gives_one_value_to_a_key_holder_and_leaves_an_audit_row(client, idp, engine, people):  # noqa: F811
    await sign_in(client, idp, OPERATOR)
    path = f"{RT}/{people['ana']}/reveal"
    r = await client.post(path, json={"field": "email"}, headers=write_headers(client))
    assert r.status_code == 200, r.text
    assert r.json() == {"field": "email", "value": "ana@example.test", "version": 1}
    assert r.headers["cache-control"] == "no-store"
    audit = await rows(engine, "SELECT result, safe_meta FROM platform.audit_log WHERE action = 'sales.customer.reveal'"
                               " AND ref_id = :i", i=people["ana"])
    assert audit == [("success", {"field": "email"})]  # the field, never the value
    assert (await client.post(path, json={"field": "phone"}, headers=write_headers(client))).json()["value"] == \
        "+1 416 555 0101"
    for body in ({"field": "name"}, {"field": "nope"}):  # not masked, or not a field: nothing to reveal
        assert_problem(await client.post(path, json=body, headers=write_headers(client)), 422, "field.unknown",
                       [(["field"], "field.unknown")])
    assert_problem(await client.post(path, json={"field": "email", "extra": 1}, headers=write_headers(client)), 422,
                   "field.unknown")
    keyed = {**write_headers(client), "Idempotency-Key": "k1"}
    assert_problem(await client.post(path, json={"field": "email"}, headers=keyed), 422, "idempotency.unsupported")
    assert_problem(await client.post(f"{RT}/{uuid.uuid4()}/reveal", json={"field": "email"},
                                     headers=write_headers(client)), 404, "record.not_found")


async def test_without_the_customer_key_there_is_no_list_and_no_reveal(client, idp, engine, people):  # noqa: F811
    await sign_in(client, idp, VIEWER)
    assert_problem(await client.get(RT), 403, "permission.denied")
    r = await client.post(f"{RT}/{people['ana']}/reveal", json={"field": "email"}, headers=write_headers(client))
    assert_problem(r, 403, "permission.denied")  # the record itself is not readable: the read key is asked first
    assert "ana@example.test" not in r.text


async def test_history_never_holds_a_personal_value(client, idp, engine, people):  # noqa: F811
    await sign_in(client, idp, OPERATOR)
    r = await client.get(f"{RT}/{people['ana']}/history")
    assert r.status_code == 200 and r.json()["items"] == []  # written by SQL here: no change set; the route is there
