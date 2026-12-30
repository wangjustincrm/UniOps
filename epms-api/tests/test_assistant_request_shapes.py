"""What the planner writes is not checked by anyone else (ISS-0101, ISS-0048): a request
in another shape is read as meant or rejected, and never an error of ours."""
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest

from app.core.delegation import local_today
from app.core.ontology import REGISTRY
from app.models.pa import PaymentApplication
from app.services import controlled_query as cq, period_words
from tests.test_assistant_iss_batch4 import _stub
from tests.test_assistant_query import _factory, _seed_po, _seed_vendor, _user_id

QUERY = "/api/v1/assistant/query"
CHAT = "/api/v1/assistant/chat"
GR = REGISTRY["goods_receipt"]
TODAY = date(2026, 11, 12)

PLAIN = {"entity": "purchase_order", "select": ["number"],
         "where": [{"field": "status", "op": "in", "value": ["issued"]}],
         "order_by": {"field": "number", "desc": True}, "period": {"calendar": "this_month"}, "limit": 5}


# ── tidy ─────────────────────────────────────────────────────────────────────

def test_a_request_in_its_shape_comes_back_as_it_is():
    for request in (PLAIN, {"entity": "vendor"}, {"entity": "vendor", "period": None, "where": None},
                    {**PLAIN, "period": {"field": "created_at", "from": "2026-11-01T00:00:00-05:00", "to": None}},
                    {**PLAIN, "period": {"last_n_days": 7}}, {**PLAIN, "where": []}):
        assert cq.tidy(request) is request


@pytest.mark.parametrize("written,meant", [
    ({"period": '{"from": "2026-11-10", "to": "2026-11-10"}'}, {"period": {"from": "2026-11-10", "to": "2026-11-10"}}),
    ({"period": "this_month"}, {"period": {"calendar": "this_month"}}),
    ({"period": {"last_n_days": "7"}}, {"period": {"last_n_days": 7}}),
    ({"period": "{}"}, {"period": None}),
    ({"order_by": "number"}, {"order_by": {"field": "number"}}),
    ({"order_by": [{"field": "number", "desc": True}, {"field": "total"}]}, {"order_by": {"field": "number", "desc": True}}),
    ({"order_by": '{"field": "number"}'}, {"order_by": {"field": "number"}}),
    ({"order_by": "[]"}, {"order_by": None}),
    ({"select": "number"}, {"select": ["number"]}),
    ({"select": '["number", "total"]'}, {"select": ["number", "total"]}),
    ({"metrics": "count"}, {"metrics": ["count"]}),
    ({"where": {"field": "number", "value": "x"}}, {"where": [{"field": "number", "value": "x"}]}),
    ({"where": '[{"field": "number", "value": "x"}]'}, {"where": [{"field": "number", "value": "x"}]}),
    ({"where": ['{"field": "number", "value": "x"}']}, {"where": [{"field": "number", "value": "x"}]}),
    ({"where": [{"field": "status", "op": "in", "value": '["issued"]'}]},
     {"where": [{"field": "status", "op": "in", "value": ["issued"]}]}),
    ({"limit": "5"}, {"limit": 5}),
])
def test_another_shape_is_read_as_meant(written, meant):
    assert cq.tidy({"entity": "purchase_order", **written}) == {"entity": "purchase_order", **meant}


@pytest.mark.parametrize("request_", [
    "purchase_order", None, {"entity": ["purchase_order"]},
    *({"entity": "purchase_order", **bad} for bad in (
        {"period": "some time ago"}, {"period": ["2026-11-10"]}, {"period": {"from": "2026-11"}},
        {"period": {"from": "2026-11-31"}}, {"period": {"last_n_days": "seven"}}, {"period": {"last_n_days": True}},
        {"period": {"calendar": "the_day"}}, {"period": {"calendar": 7}}, {"period": {"calendar": "this_year", "shift_years": "x"}},
        {"order_by": {"desc": True}}, {"order_by": 7}, {"where": "x"}, {"where": ["x"]}, {"where": [{"op": "eq", "value": "x"}]},
        {"where": [{"field": "number", "op": 7}]}, {"select": [1]}, {"metrics": [{"fn": "count"}]}, {"group_by": {"a": 1}},
        {"limit": "ten"}, {"limit": True}))])
def test_anything_else_is_rejected(request_):
    with pytest.raises(cq.QueryRejected):
        cq.tidy(request_)


# ── the engine ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("where", [
    {"field": "created_at", "op": "gte", "value": None}, {"field": "created_at", "op": "eq", "value": "2026-11-31"},
    {"field": "created_at", "op": "between", "value": ["2026-11-01", None]}, {"field": "number", "op": "like", "value": None}])
async def test_a_condition_that_says_nothing_is_rejected_not_a_500(admin_client, where):
    r = await admin_client.post(QUERY, json={"entity": "purchase_order", "select": ["number"], "where": [where]})
    assert r.status_code == 422, r.text


async def test_empty_is_still_a_condition(admin_client, test_engine):
    vendor = await _seed_vendor(test_engine)
    await _seed_po(test_engine, vendor, _user_id(admin_client), number=f"PO-E-{uuid.uuid4().hex[:6]}")
    for op in ("eq", "ne"):
        r = await admin_client.post(QUERY, json={"entity": "purchase_order", "select": ["number"], "where": [
            {"field": "placed_at", "op": op, "value": None}]})
        assert r.status_code == 200, r.text


async def test_grouping_by_a_worked_out_date(admin_client, test_engine):
    """A PA's payment date is worked out with bound values: grouped by it, the query was
    refused by the database every time."""
    creator, vendor = _user_id(admin_client), await _seed_vendor(test_engine)
    po = await _seed_po(test_engine, vendor, creator, number=f"PO-G-{uuid.uuid4().hex[:6]}")
    async with _factory(test_engine)() as db:
        for n, day in enumerate((16, 16, 17)):
            db.add(PaymentApplication(
                pa_number=f"PA-G-{uuid.uuid4().hex[:8]}", title="t", status="processed", po_id=po,
                vendor_id=vendor.id, vendor_name=vendor.name, subtotal=Decimal("10"),
                payment_amount=Decimal("10"), currency="CAD", created_by=creator,
                paid_at=datetime(2031, 10, day, 15, n, tzinfo=timezone.utc)))
        await db.commit()
    body = {"entity": "payment_application", "group_by": ["paid_on"], "metrics": ["count"],
            "period": {"field": "paid_on", "from": "2031-10-01", "to": "2031-10-31"}}
    for order in (None, {"field": "paid_on", "desc": True}, {"field": "count", "desc": False}):
        r = await admin_client.post(QUERY, json={**body, **({"order_by": order} if order else {})})
        assert r.status_code == 200, r.text
        assert {row["paid_on"]: row["count"] for row in r.json()["rows"]} == {"2031-10-16": 2, "2031-10-17": 1}, r.text
    assert [row["paid_on"] for row in (await admin_client.post(QUERY, json={
        **body, "order_by": {"field": "paid_on", "desc": True}})).json()["rows"]] == ["2031-10-17", "2031-10-16"]


# ── the one day a question names ─────────────────────────────────────────────

@pytest.mark.parametrize("message", [
    "10/11 那天收了哪些货？", "10/11收了哪些货", "11月10日收到了哪些货？", "What was received on 10/11?", "2026-NOV-10 的收货"])
@pytest.mark.parametrize("planned", [
    {"period": {"from": "2025-11-10", "to": "2025-11-10"}}, {"period": {"from": "2026-11-10"}},
    {"period": {"from": "2026-10-11", "to": "2026-10-12"}}, {"period": {"calendar": "today"}},
    {"where": [{"field": "received_at", "op": "gte", "value": "2026-10-11"},
               {"field": "received_at", "op": "lt", "value": "2026-10-12"}]},
    {"where": [{"field": "received_at", "op": "eq", "value": "2026-10-11"}]},
    {"where": [{"field": "received_at", "op": "between", "value": ["2026-10-11", "2026-10-11"]}]}])
def test_the_day_is_the_one_written_however_it_was_planned(message, planned):
    other = [{"field": "status", "op": "eq", "value": "confirmed"}]
    query = {"entity": "goods_receipt", "select": ["number"], **planned,
             "where": [*planned.get("where", []), *other]}
    out, changed = period_words.enforce(query, message, GR, TODAY)
    period = out["period"]
    assert (period["from"], period["to"]) == ("2026-11-10", "2026-11-10") and changed
    assert period.get("field") in (None, "received_at") and "calendar" not in period
    assert out["where"] == other


@pytest.mark.parametrize("message", [
    "10/11 之后收了哪些货？", "10/11 以前收的货", "11月10日前收的货", "从 10/11 开始收的货", "10/11 到现在收了哪些货？",
    "What was received since 10/11?", "Received before 10/11", "10/11 到 20/11 收的货", "最近 10/11 的收货", "今天和 10/11 收的货"])
def test_a_range_or_several_days_is_left_as_planned(message):
    query = {"entity": "goods_receipt", "select": ["number"], "period": {"from": "2026-11-10"}}
    assert period_words.the_day(message, TODAY) is None
    assert period_words.enforce(query, message, GR, TODAY)[0] == query


def test_a_query_with_no_date_or_dates_on_two_fields_is_left_alone():
    for query in ({"entity": "goods_receipt", "select": ["number"]},
                  {"entity": "goods_receipt", "select": ["number"], "period": {"from": "2026-10-11", "to": "2026-10-11"},
                   "where": [{"field": "created_at", "op": "gte", "value": "2026-01-01"}]}):
        assert period_words.enforce(query, "10/11 收了哪些货？", GR, TODAY) == (query, [])


async def test_the_receiving_report_is_for_the_day_written(admin_client, monkeypatch):
    _stub(monkeypatch, plans=[{"kind": "receiving", "from": "2026-10-11", "to": "2026-10-12"}])
    r = await admin_client.post(CHAT, json={"message": "10/11 那天收了多少行？"})
    assert r.status_code == 200, r.text
    day = f"{local_today().year}-11-10"
    assert r.json()["receiving_report"]["period"] == {"from": day, "to": day}


async def test_a_calendar_the_planner_made_up_is_not_an_error(admin_client, monkeypatch):
    _stub(monkeypatch, plans=[{"kind": "receiving", "calendar": "the_other_day"}])
    r = await admin_client.post(CHAT, json={"message": "收货报表有多少行？"})
    assert r.status_code == 200 and r.json()["kind"] == "receiving_report", r.text


# ── the chat ─────────────────────────────────────────────────────────────────

async def test_the_question_of_iss_0101_is_answered_whatever_shape_it_was_planned_in(admin_client, monkeypatch):
    for period in ('{"from": "2025-11-10", "to": "2025-11-10"}', {"from": "2026-11-10"}, "today"):
        for app in ("portal", "epms"):
            _stub(monkeypatch, plans=[{"kind": "query", "query": {
                "entity": "goods_receipt", "select": ["number"], "period": period}}], narration="没有收货记录。")
            r = await admin_client.post(CHAT, json={"message": "10/11 那天收了哪些货？", "context": {"app": app}})
            assert r.status_code == 200, r.text
            day = f"{local_today().year}-11-10"
            assert r.json()["query"]["period"] == {"from": day, "to": day}, (period, app)


async def test_an_error_while_answering_is_said_in_words(admin_client, monkeypatch, caplog):
    _stub(monkeypatch, plans=[{"kind": "query", "query": {"entity": "purchase_order", "metrics": ["count"]}}])

    async def broken(*a, **k):
        raise RuntimeError("boom")
    monkeypatch.setattr(cq, "execute", broken)
    r = await admin_client.post(CHAT, json={"message": "有多少张采购订单？"})
    assert r.status_code == 200, r.text
    assert (r.json()["kind"], r.json()["reason"], r.json()["query"]) == ("cannot_answer", "error", None)
    assert "Internal server error" not in r.text and "boom" not in r.text
    assert "RuntimeError: boom" in caplog.text
    monkeypatch.undo()
    assert (await admin_client.get("/api/v1/assistant/schema")).status_code == 200


async def test_a_long_answer_does_not_end_the_conversation(admin_client, monkeypatch):
    calls = _stub(monkeypatch, plans=[{"kind": "query", "query": {"entity": "purchase_order", "metrics": ["count"]}}])
    r = await admin_client.post(CHAT, json={"message": "有多少张采购订单？", "history": [
        {"role": "user", "text": "q"}, {"role": "assistant", "text": "x" * 50_000}]})
    assert r.status_code == 200, r.text
    assert [len(t["content"]) for t in calls["plan"][0]["history"]] == [1, 4001]
