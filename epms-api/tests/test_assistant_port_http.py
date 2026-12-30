"""services/assistant_port over HTTP: the same answers and the same errors as in process."""
import asyncio
import uuid

import httpx
import pytest
from httpx import ASGITransport

from app.core.access_scope import build_scope
from app.core.config import settings
from app.core.ontology import REGISTRY
from app.core.security import create_access_token
from app.services import assistant_port
from app.services import controlled_query as cq


def test_every_entity_has_one_owner_and_the_switch_is_off():
    assert set(assistant_port.owners()) == set(REGISTRY)
    assert settings.ASSISTANT_DATA_OVER_HTTP is False
    assert type(assistant_port.of(None)) is assistant_port.DirectPort


def test_the_switch_picks_http(monkeypatch):
    monkeypatch.setattr(settings, "ASSISTANT_DATA_OVER_HTTP", True)
    assert type(assistant_port.of(None)) is assistant_port.HttpPort


def _answering(monkeypatch, handler):
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(assistant_port, "client", lambda: client)


def _port(token="tok"):
    return assistant_port.HttpPort(None, None, None, token)


@pytest.mark.parametrize("entity,base", [
    ("purchase_order", "http://localhost:8000/api/v1"), ("cost_center", "http://localhost:8000/api/v1"),
    ("budget_plan", f"{settings.BUDGET_API_URL}/api/v1"),
    ("payment_record", f"{settings.FINANCE_API_URL}/finance/v1"),
])
async def test_a_query_goes_to_the_owner_under_the_callers_token(monkeypatch, entity, base):
    seen = []

    def handler(request):
        seen.append((str(request.url), request.headers["authorization"]))
        return httpx.Response(200, json={"rows": []})
    _answering(monkeypatch, handler)
    assert await _port("abc").query({"entity": entity}) == {"rows": []}
    assert seen == [(f"{base}/assistant-data/query", "Bearer abc")]


async def test_without_a_token_nothing_is_sent(monkeypatch):
    _answering(monkeypatch, lambda request: pytest.fail("sent"))
    with pytest.raises(assistant_port.DataUnavailable):
        await _port(None).query({"entity": "purchase_order"})


async def test_the_scope_is_worked_out_once_and_only_when_needed(monkeypatch):
    from app.core import access_scope
    from app.services import assistant_answers

    built = []

    async def build_scope(db, user):
        built.append(user)
        return {"perms": {}}

    async def execute(db, request, scope):
        return {"rows": [], "perms": scope["perms"]}
    monkeypatch.setattr(access_scope, "build_scope", build_scope)
    monkeypatch.setattr(cq, "execute", execute)
    port = assistant_port.of(None, user={"sub": None, "role": "x"}, token="t")
    await port.ask("modules")
    assert built == []
    await port.query({"entity": "purchase_order"})
    await port.query({"entity": "purchase_order"})
    assert built == [{"sub": None, "role": "x"}]
    assert assistant_answers.SERVED["gate"].scoped and not assistant_answers.SERVED["modules"].scoped


@pytest.mark.parametrize("response,error", [
    (httpx.Response(422, json={"detail": "no such field"}), assistant_port.QueryRejected),
    (httpx.Response(422, json={"detail": [{"loc": ["body"]}]}), assistant_port.QueryRejected),
    (httpx.Response(504, json={"detail": "query timed out"}), assistant_port.QueryTimedOut),
    (httpx.Response(500), assistant_port.DataUnavailable),
    (httpx.Response(401), assistant_port.DataUnavailable),
    (httpx.ReadTimeout("slow"), assistant_port.QueryTimedOut),
    (httpx.ConnectError("down"), assistant_port.DataUnavailable),
])
async def test_the_errors(monkeypatch, response, error):
    def handler(request):
        if isinstance(response, Exception):
            raise response
        return response
    _answering(monkeypatch, handler)
    with pytest.raises(error) as got:
        await _port().query({"entity": "purchase_order"})
    if error is assistant_port.QueryRejected:
        assert "no such field" in str(got.value) or "loc" in str(got.value)
    if error is assistant_port.DataUnavailable:
        assert got.value.status_code == 503


@pytest.mark.parametrize("failures,ok", [(1, True), (2, False)])
async def test_a_connection_closed_under_us_is_tried_once_more(monkeypatch, failures, ok):
    calls = []

    def handler(request):
        calls.append(1)
        if len(calls) <= failures:
            raise httpx.ReadError("closed")
        return httpx.Response(200, json={"rows": [1]})
    _answering(monkeypatch, handler)
    if ok:
        assert await _port().query({"entity": "purchase_order"}) == {"rows": [1]}
    else:
        with pytest.raises(assistant_port.DataUnavailable):
            await _port().query({"entity": "purchase_order"})
    assert len(calls) == 2


async def test_an_unknown_entity_is_rejected_without_a_request(monkeypatch):
    _answering(monkeypatch, lambda request: pytest.fail("sent"))
    with pytest.raises(assistant_port.QueryRejected):
        await _port().query({"entity": "nope"})


async def test_many_keep_their_order_and_at_most_eight_run_at_once(monkeypatch):
    running = peak = 0

    async def query(self, request):
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        await asyncio.sleep(0.01 * (3 - request["n"] % 3))
        running -= 1
        return request["n"]
    monkeypatch.setattr(assistant_port.HttpPort, "query", query)
    assert await _port().query_many([{"n": n} for n in range(20)]) == list(range(20))
    assert peak == 8


async def test_near_numbers_never_costs_the_answer(monkeypatch):
    _answering(monkeypatch, lambda request: httpx.Response(500))
    assert await _port().near_numbers("purchase_order", "number", "PO-1") == []
    assert await _port().near_numbers("nope", "number", "PO-1") == []
    _answering(monkeypatch, lambda request: httpx.Response(200, json=["PO-2"]))
    assert await _port().near_numbers("purchase_order", "number", "PO-1") == ["PO-2"]


# ── Against EPMS's own endpoints, on the test database ───────────────────────

QUERIES = [
    {"entity": "purchase_order", "select": ["number", "status", "created_at"], "limit": 5},
    {"entity": "purchase_request", "group_by": ["status"], "metrics": ["count"]},
    {"entity": "invoice", "metrics": ["total", "count"]},
    {"entity": "vendor", "select": ["name"], "where": [{"field": "name", "op": "like", "value": "a"}], "limit": 3},
    {"entity": "purchase_order", "metrics": ["count"], "period": {"calendar": "this_year"}},
    {"entity": "cost_center", "select": ["code", "name"], "limit": 3},
    {"entity": "purchase_order", "select": ["number"], "order_by": {"field": "number", "desc": True}, "limit": 2},
]


@pytest.fixture
async def both(test_engine, monkeypatch):
    import sqlalchemy as sa
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from app.main import create_app

    factory = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)
    app = create_app()
    from app.db.session import get_session

    async def session():
        async with factory() as s:
            yield s
    app.dependency_overrides[get_session] = session
    client = httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    monkeypatch.setattr(assistant_port, "client", lambda: client)
    async with factory() as db:
        uid = (await db.execute(sa.text(
            "SELECT id FROM users WHERE role='system_admin' AND is_active LIMIT 1"))).scalar()
        uid = uid or uuid.uuid4()
        user = {"sub": str(uid), "role": "system_admin"}
        yield (assistant_port.DirectPort(db, await build_scope(db, user), user),
               assistant_port.HttpPort(None, None, user, create_access_token(str(uid), "system_admin")))
    await client.aclose()


@pytest.mark.parametrize("query", QUERIES, ids=lambda q: q["entity"])
async def test_the_same_answer_both_ways(admin_client, both, query):
    direct, http = both
    assert await http.query(query) == await direct.query(query)


async def test_the_same_rejection_both_ways(admin_client, both):
    direct, http = both
    for query in ({"entity": "purchase_order", "select": ["no_such"]},
                  {"entity": "purchase_order", "metrics": ["no_such"]}):
        errors = []
        for port in (direct, http):
            with pytest.raises(assistant_port.QueryRejected) as got:
                await port.query(query)
            errors.append(str(got.value))
        assert errors[0] == errors[1]


async def test_the_same_near_numbers_both_ways(admin_client, both):
    direct, http = both
    args = ("purchase_order", "number", "PO-20260101-0001")
    assert await http.near_numbers(*args) == await direct.near_numbers(*args)


async def test_a_timeout_both_ways(admin_client, both, monkeypatch):
    async def slow(*_, **__):
        raise cq.QueryTimedOut("57014")
    monkeypatch.setattr(cq, "execute", slow)
    for port in both:
        with pytest.raises(assistant_port.QueryTimedOut):
            await port.query({"entity": "purchase_order", "metrics": ["count"]})


async def test_near_numbers_needs_the_permission(admin_client, both, monkeypatch):
    import app.api.v1.assistant_data as endpoint

    async def near(*_):
        return ["PO-SECRET"]
    monkeypatch.setattr(cq, "near_document_numbers", near)
    _direct, http = both
    assert await http.near_numbers("purchase_order", "number", "PO-1") == ["PO-SECRET"]
    monkeypatch.setattr(endpoint, "may_view", lambda entity, perms: False)
    assert await http.near_numbers("purchase_order", "number", "PO-1") == []


async def test_an_export_is_the_same_query_up_to_the_export_cap(test_engine, admin_client, monkeypatch):
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    body = {"entity": "vendor", "select": ["name"], "order_by": {"field": "name"}, "limit": 1}
    r = await admin_client.post("/api/v1/assistant-data/export", json=body)
    assert r.status_code == 200, r.text
    factory = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as db:
        user = {"sub": str(uuid.uuid4()), "role": "system_admin"}
        whole = await cq.execute(db, body, await build_scope(db, user), for_export=True)
    assert r.json()["row_cap"] == whole["row_cap"] == cq.MAX_ROWS_EXPORT
    assert r.json()["labels"] == whole["labels"]
    assert (await admin_client.post("/api/v1/assistant-data/export", json={"entity": "budget_plan"})).status_code == 422
    assert (await admin_client.post("/api/v1/assistant-data/export",
                                    json={"entity": "vendor", "select": ["nope"]})).status_code == 422


async def test_an_export_needs_the_permission(requester_client, monkeypatch):
    from app.api.v1 import assistant_data

    async def nothing(db, user):
        return {"user_id": uuid.uuid4(), "role": "requester", "perms": {}}
    monkeypatch.setattr(assistant_data, "build_scope", nothing)
    r = await requester_client.post("/api/v1/assistant-data/export", json={"entity": "invoice", "select": ["internal_ref"]})
    assert r.status_code == 200 and r.json()["denied"] is True and not r.json().get("rows")
