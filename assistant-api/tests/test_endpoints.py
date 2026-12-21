"""The endpoints, at the paths the panels call."""
import uuid
from io import BytesIO
from types import SimpleNamespace

import httpx
import pytest
from openpyxl import load_workbook
from sqlalchemy import select

from app.models.assistant_usage import AssistantUsage
from app.services import assistant_llm, assistant_port
from tests.conftest import signed_in

P = "/api/v1/assistant"


@pytest.mark.parametrize("method,path", [("GET", "/schema"), ("POST", "/query"), ("POST", "/export"), ("POST", "/chat"),
                                         ("GET", "/saved"), ("POST", "/saved")])
async def test_nothing_without_an_access_token(client, services, method, path):
    assert (await client.request(method, P + path, json={})).status_code in (401, 403)
    r = await client.request(method, P + path, json={}, headers=signed_in(type_="refresh"))
    assert r.status_code == 401
    assert services.asked == []


async def test_health_needs_nothing(client):
    assert (await client.get("/health")).json() == {"status": "ok"}


async def test_the_panels_schema(client, services):
    r = await client.get(P + "/schema?app=epms", headers=signed_in())
    assert r.status_code == 200 and [e["name"] for e in r.json()["entities"]][:2] == ["purchase_order", "vendor"]
    assert "schema?app=epms" in services.paths("budget")


async def test_with_epms_down_the_others_are_offered(client, services):
    services.down = {"epms"}
    r = await client.get(P + "/schema", headers=signed_in())
    assert r.status_code == 200 and r.json()["unavailable"] == ["epms"]
    assert [e["name"] for e in r.json()["entities"]] == ["payment_record", "mrp_mps_line", "material", "budget_plan"]


async def test_an_error_reaches_the_page_with_its_cors_headers(services, monkeypatch):
    from app.core.config import settings
    from app.main import create_app

    async def broken(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(assistant_port.HttpPort, "ask", broken)
    origin = settings.ALLOWED_ORIGINS[0]
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://test") as c:
        r = await c.get(P + "/schema", headers={**signed_in(), "Origin": origin})
        assert (r.status_code, r.json()) == (500, {"detail": "Internal server error"})
        assert r.headers["access-control-allow-origin"] == origin
        r = await c.options(P + "/chat", headers={"Origin": origin, "Access-Control-Request-Method": "POST",
                                                  "Access-Control-Request-Headers": "authorization,content-type"})
        assert r.status_code == 200 and r.headers["access-control-allow-origin"] == origin


async def test_a_query_and_its_refusals(client, services):
    services.answers[("epms", "query")] = {"rows": [], "denied": True}
    h = signed_in()
    assert (await client.post(P + "/query", json={"entity": "vendor", "question": "q"}, headers=h)).json()["denied"] is True
    assert services.asked[-1][3] == {"entity": "vendor"}
    assert (await client.post(P + "/query", json={"entity": "nope"}, headers=h)).status_code == 422
    services.answers[("epms", "query")] = httpx.Response(504)
    assert (await client.post(P + "/query", json={"entity": "vendor"}, headers=h)).status_code == 504


async def test_an_answer_as_a_workbook(client, services):
    services.answers[("epms", "export")] = {
        "rows": [{"number": "PO-1", "vendor.name": "Acme", "count": 2}], "labels": ["number", "vendor.name", "count"],
        "truncated": False, "row_cap": 50000}
    r = await client.post(P + "/export", headers=signed_in(), json={
        "entity": "purchase_order", "select": ["number"], "question": "which?", "period": {"from": "2026-01-01"}})
    assert r.status_code == 200, r.text
    assert "attachment; filename=" in r.headers["content-disposition"]
    said = [c.value for row in load_workbook(BytesIO(r.content)).active.iter_rows() for c in row if c.value is not None]
    for text in ("which?", "PO-1", "Acme", "A field", "Vendor: Vendor name — as invoiced", "How many"):
        assert any(text in str(x) for x in said), text
    assert services.asked[-1][3] == {"entity": "purchase_order", "select": ["number"], "period": {"from": "2026-01-01"}}


async def test_a_workbook_of_what_one_may_not_see_is_refused(client, services):
    services.answers[("epms", "export")] = {"denied": True, "rows": []}
    h = signed_in()
    assert (await client.post(P + "/export", json={"entity": "vendor"}, headers=h)).status_code == 403
    assert (await client.post(P + "/export", json={"entity": "nope"}, headers=h)).status_code == 422


async def test_marked_questions_are_the_callers_own(client, services, db):
    me, other = signed_in(uuid.uuid4()), signed_in(uuid.uuid4())
    r = await client.post(P + "/saved", json={"question": " how many POs? "}, headers=me)
    assert [i["question"] for i in r.json()["items"]] == ["how many POs?"] and r.json()["limit"] == 10
    assert (await client.get(P + "/saved", headers=other)).json()["items"] == []
    await client.delete(f"{P}/saved/{r.json()['items'][0]['id']}", headers=other)
    assert len((await client.get(P + "/saved", headers=me)).json()["items"]) == 1
    assert (await client.delete(f"{P}/saved/{r.json()['items'][0]['id']}", headers=me)).json()["items"] == []


# ── The chat ─────────────────────────────────────────────────────────────────

async def test_an_oa_question_is_answered_from_oas_card_without_the_model(client, services):
    services.answers[("oa", "answer/rules_filled")] = [[{"id": "oa_mileage", "answer": "A mileage claim needs no receipt."}], []]
    r = await client.post(P + "/chat", headers=signed_in(), json={
        "message": "Do I need a receipt for a mileage claim? mileage receipt", "context": {"app": "oa"}})
    assert r.status_code == 200, r.text
    assert "needs no receipt" in r.json()["answer"]
    assert {m for m, *_ in services.asked} >= {"epms", "oa"}


async def test_without_a_key_a_question_for_the_model_is_503(client, services):
    services.answers[("epms", "answer/caller")] = {"name": "A", "primary_role": "Requester"}
    r = await client.post(P + "/chat", headers=signed_in(), json={"message": "How many vendors are there?"})
    assert r.status_code == 503 and "ANTHROPIC_API_KEY" in r.json()["detail"]


async def test_a_question_is_planned_queried_and_told(client, services, db, monkeypatch):
    """The whole way: the planner's tool call, the owner's rows, the narrator's words."""
    services.answers[("epms", "answer/caller")] = {"name": "A", "primary_role": "Requester"}
    services.answers[("epms", "query")] = {
        "entity": "vendor", "rows": [{"count": 7}], "labels": ["count"], "row_count": 1, "total_rows": 1,
        "truncated": False, "matched_rows": 7}
    sent = []

    async def create(**kw):
        sent.append(kw)
        usage = SimpleNamespace(input_tokens=1, output_tokens=1, cache_read_input_tokens=0, cache_creation_input_tokens=0)
        if kw.get("tools"):
            block = SimpleNamespace(type="tool_use", name="run_query", id="1",
                                    input={"entity": "vendor", "metrics": ["count"]})
            return SimpleNamespace(content=[block], stop_reason="tool_use", usage=usage)
        return SimpleNamespace(content=[SimpleNamespace(type="text", text="There are 7 vendors.")],
                               stop_reason="end_turn", usage=usage)
    monkeypatch.setattr(assistant_llm, "_client", lambda: SimpleNamespace(messages=SimpleNamespace(create=create)))
    r = await client.post(P + "/chat", headers=signed_in(uuid.uuid4()), json={"message": "How many vendors are there?"})
    assert r.status_code == 200, r.text
    assert "7" in r.json()["answer"] and r.json()["query"]["entity"] == "vendor"
    assert sent
    stages = [row.stage for row in (await db.execute(select(AssistantUsage))).scalars()]
    assert "plan" in stages


@pytest.mark.parametrize("message,said", [
    ("How many journal vouchers are there?", "Finance data could not be read just now"),
    ("有多少张凭证？", "财务数据现在读不到")])
async def test_what_could_not_be_read_is_not_said_to_be_missing(client, services, db, monkeypatch, message, said):
    services.answers[("epms", "answer/caller")] = {"name": "A", "primary_role": "Requester"}

    async def create(**kw):
        usage = SimpleNamespace(input_tokens=1, output_tokens=1, cache_read_input_tokens=0, cache_creation_input_tokens=0)
        names = {t["name"] for t in kw.get("tools") or []}
        if "run_query" in names:
            block = SimpleNamespace(type="tool_use", name="cannot_answer", id="1",
                                    input={"reason": "not_in_data", "explanation": "That is not in my data."})
        elif names:
            block = SimpleNamespace(type="tool_use", name="not_a_rule_question", id="1", input={})
        else:
            return SimpleNamespace(content=[SimpleNamespace(type="text", text="(told)")], stop_reason="end_turn", usage=usage)
        return SimpleNamespace(content=[block], stop_reason="tool_use", usage=usage)
    monkeypatch.setattr(assistant_llm, "_client", lambda: SimpleNamespace(messages=SimpleNamespace(create=create)))
    h = signed_in(uuid.uuid4())
    r = (await client.post(P + "/chat", headers=h, json={"message": message})).json()
    assert r["kind"] == "cannot_answer" and said not in r["answer"] and "unavailable" not in r
    services.down = {"finance"}
    r = (await client.post(P + "/chat", headers=h, json={"message": message})).json()
    assert r["kind"] == "cannot_answer" and r["unavailable"] == ["finance"], r
    assert said in r["answer"]


async def test_without_epms_another_modules_question_is_answered(client, services, db, monkeypatch):
    """The whole way with EPMS out of reach: no caller, no rule book of its own."""
    services.down = {"epms"}
    services.answers[("finance", "query")] = {
        "entity": "payment_record", "rows": [{"count": 3}], "labels": ["count"], "row_count": 1, "total_rows": 1,
        "truncated": False, "matched_rows": 3}
    seen = {}

    async def create(**kw):
        usage = SimpleNamespace(input_tokens=1, output_tokens=1, cache_read_input_tokens=0, cache_creation_input_tokens=0)
        if "run_query" in {t["name"] for t in kw.get("tools") or []}:
            seen["schema"] = kw["system"][-1]["text"]
            block = SimpleNamespace(type="tool_use", name="run_query", id="1",
                                    input={"entity": "payment_record", "metrics": ["count"]})
            return SimpleNamespace(content=[block], stop_reason="tool_use", usage=usage)
        return SimpleNamespace(content=[SimpleNamespace(type="text", text="3 payments.")], stop_reason="end_turn", usage=usage)
    monkeypatch.setattr(assistant_llm, "_client", lambda: SimpleNamespace(messages=SimpleNamespace(create=create)))
    r = await client.post(P + "/chat", headers=signed_in(uuid.uuid4()), json={
        "message": "How many payments were made?",
        "context": {"app": "finance", "doc_type": "pa", "doc_id": str(uuid.uuid4())}})
    assert r.status_code == 200, r.text
    assert "3" in r.json()["answer"] and r.json()["query"]["entity"] == "payment_record"
    assert "purchase_order" not in seen["schema"] and "payment_record" in seen["schema"]
    # EPMS's own questions are said to be unreadable, not missing.
    services.answers[("oa", "answer/rules_filled")] = [[{"id": "oa_mileage", "answer": "No receipt."}], []]
    r = await client.post(P + "/chat", headers=signed_in(), json={
        "message": "Do I need a receipt for a mileage claim? mileage receipt", "context": {"app": "oa"}})
    assert r.status_code == 200 and "No receipt." in r.json()["answer"]


@pytest.mark.parametrize("message,said", [
    ("How much budget is left?", "Budget data could not be read just now"),
    ("预算还剩多少？", "预算数据现在读不到")])
async def test_an_answer_that_could_not_be_read_is_said_in_the_questions_language(
        client, services, db, monkeypatch, message, said):
    services.answers[("epms", "answer/caller")] = {"name": "A", "primary_role": "Requester"}
    services.down = {"budget"}

    async def create(**kw):
        usage = SimpleNamespace(input_tokens=1, output_tokens=1, cache_read_input_tokens=0, cache_creation_input_tokens=0)
        block = SimpleNamespace(type="tool_use", name="budget_vs_actual", id="1",
                                input={"fiscal_year": 2026, "through_month": 10})
        return SimpleNamespace(content=[block], stop_reason="tool_use", usage=usage)
    monkeypatch.setattr(assistant_llm, "_client", lambda: SimpleNamespace(messages=SimpleNamespace(create=create)))
    r = await client.post(P + "/chat", headers=signed_in(uuid.uuid4()), json={"message": message})
    assert r.status_code == 200, r.text
    out = r.json()
    assert (out["kind"], out["reason"], out["unavailable"]) == ("cannot_answer", "unavailable", ["budget"])
    assert said in out["answer"]


async def test_an_oa_question_with_oa_down_is_said(client, services):
    services.down = {"oa"}
    r = await client.post(P + "/chat", headers=signed_in(), json={
        "message": "报里程需要收据吗？", "context": {"app": "oa"}})
    assert r.status_code == 200 and "OA 数据现在读不到" in r.json()["answer"]


def _planning(monkeypatch, *plans):
    """The planner calls these tools in turn; anything told is "(told)"."""
    left = list(plans)

    async def create(**kw):
        usage = SimpleNamespace(input_tokens=1, output_tokens=1, cache_read_input_tokens=0, cache_creation_input_tokens=0)
        if "run_query" in {t["name"] for t in kw.get("tools") or []}:
            name, given = left.pop(0)
            block = SimpleNamespace(type="tool_use", name=name, id="1", input=given)
            return SimpleNamespace(content=[block], stop_reason="tool_use", usage=usage)
        return SimpleNamespace(content=[SimpleNamespace(type="text", text="(told)")], stop_reason="end_turn", usage=usage)
    monkeypatch.setattr(assistant_llm, "_client", lambda: SimpleNamespace(messages=SimpleNamespace(create=create)))


async def test_a_refused_argument_is_said_and_costs_only_its_part(client, services, db, monkeypatch):
    services.answers[("epms", "answer/caller")] = {"name": "A", "primary_role": "Requester"}
    services.answers[("mrp", "answer/producible")] = httpx.Response(422, json={"detail": "producible: too long"})
    services.answers[("epms", "query")] = {"entity": "vendor", "rows": [{"count": 7}], "labels": ["count"],
                                           "row_count": 1, "total_rows": 1, "truncated": False, "matched_rows": 7}
    made = ("how_many_can_we_make", {"product": "x" * 300})
    h = signed_in(uuid.uuid4())
    _planning(monkeypatch, made)
    r = await client.post(P + "/chat", headers=h, json={"message": "How many can we make?"})
    assert r.status_code == 200, r.text
    assert (r.json()["kind"], r.json()["reason"]) == ("cannot_answer", "refused")
    assert "could not look that up" in r.json()["answer"]
    _planning(monkeypatch, made, ("run_query", {"entity": "vendor", "metrics": ["count"]}))
    r = await client.post(P + "/chat", headers=h, json={
        "message": "How many of product X can we make? And how many vendors are there?"})
    assert r.status_code == 200, r.text
    assert r.json()["kind"] == "parts" and "(told)" in r.json()["answer"] and "could not look that up" in r.json()["answer"]


async def test_a_fault_in_a_module_is_not_blamed_on_the_question(client, services, db, monkeypatch):
    services.answers[("epms", "answer/caller")] = {"name": "A", "primary_role": "Requester"}
    services.answers[("mrp", "answer/producible")] = httpx.Response(500, json={"detail": "Internal server error"})
    _planning(monkeypatch, ("how_many_can_we_make", {"product": "P"}))
    r = await client.post(P + "/chat", headers=signed_in(uuid.uuid4()), json={"message": "How many can we make?"})
    assert (r.status_code, r.json()["reason"]) == (200, "unavailable")
    assert "MRP data could not be read just now" in r.json()["answer"]


async def test_an_error_while_answering_is_said_in_words(client, services, db, monkeypatch, caplog):
    """ISS-0101: "Internal server error" in the panel. Logged with its traceback, and the
    other parts of the message are still answered."""
    services.answers[("epms", "answer/caller")] = {"name": "A", "primary_role": "Requester"}
    services.answers[("epms", "query")] = {"entity": "vendor", "rows": [{"count": 7}], "labels": ["count"],
                                           "row_count": 1, "total_rows": 1, "truncated": False, "matched_rows": 7}

    async def broken(self, request):
        raise RuntimeError("boom")
    h = signed_in(uuid.uuid4())
    with monkeypatch.context() as m:
        m.setattr(assistant_port.HttpPort, "query", broken)
        _planning(m, ("run_query", {"entity": "vendor", "metrics": ["count"]}))
        r = await client.post(P + "/chat", headers=h, json={"message": "How many vendors are there?"})
    assert r.status_code == 200, r.text
    assert (r.json()["kind"], r.json()["reason"]) == ("cannot_answer", "error")
    assert "Something went wrong while I was answering" in r.json()["answer"] and "boom" not in r.text
    assert "RuntimeError: boom" in caplog.text

    async def broken_for_mrp(self, module, name, args, *a):
        raise RuntimeError("boom")
    with monkeypatch.context() as m:
        m.setattr(assistant_port.HttpPort, "ask", _but(assistant_port.HttpPort.ask, "producible", broken_for_mrp))
        _planning(m, ("how_many_can_we_make", {"product": "P"}), ("run_query", {"entity": "vendor", "metrics": ["count"]}))
        r = await client.post(P + "/chat", headers=h, json={
            "message": "How many of product X can we make? And how many vendors are there?"})
    assert r.status_code == 200 and r.json()["kind"] == "parts"
    assert "Something went wrong" in r.json()["answer"] and "(told)" in r.json()["answer"]


def _but(ask, name, other):
    async def asked(self, asked_for, /, **args):
        if asked_for == name:
            return await other(self, "mrp", name, args)
        return await ask(self, asked_for, **args)
    return asked


@pytest.mark.parametrize("planned", [
    {"period": "{\"from\": \"2026-11-10\", \"to\": \"2026-11-10\"}"}, {"order_by": "number"},
    {"order_by": [{"field": "number", "desc": True}]}, {"metrics": "count"}, {"limit": "5"},
    {"where": {"field": "number", "op": "eq", "value": "PO-1"}}])
async def test_a_plan_in_another_shape_is_read_as_meant(client, services, db, monkeypatch, planned):
    services.answers[("epms", "answer/caller")] = {"name": "A", "primary_role": "Requester"}
    services.answers[("epms", "query")] = {"entity": "purchase_order", "rows": [{"number": "PO-1"}], "labels": ["number"],
                                           "row_count": 1, "total_rows": 1, "truncated": False}
    _planning(monkeypatch, ("run_query", {"entity": "purchase_order", **planned}))
    r = await client.post(P + "/chat", headers=signed_in(uuid.uuid4()), json={"message": "Which orders?"})
    assert r.status_code == 200 and r.json()["kind"] == "answer", r.text


async def test_a_plan_that_cannot_be_read_gets_its_one_retry(client, services, db, monkeypatch):
    services.answers[("epms", "answer/caller")] = {"name": "A", "primary_role": "Requester"}
    services.answers[("epms", "query")] = {"entity": "purchase_order", "rows": [], "labels": ["number"],
                                           "row_count": 0, "total_rows": 0, "truncated": False}
    good = ("run_query", {"entity": "purchase_order", "select": ["number"]})
    for bad in ({"period": "some time ago"}, {"where": "x"}, {"limit": "ten"}, {"metrics": [{"fn": "count"}]}):
        _planning(monkeypatch, ("run_query", {"entity": "purchase_order", **bad}), good)
        r = await client.post(P + "/chat", headers=signed_in(uuid.uuid4()), json={"message": "Which orders?"})
        assert r.status_code == 200 and r.json()["kind"] == "answer", (bad, r.text)
        _planning(monkeypatch, *[("run_query", {"entity": "purchase_order", **bad})] * 2)
        r = await client.post(P + "/chat", headers=signed_in(uuid.uuid4()), json={"message": "Which orders?"})
        assert (r.status_code, r.json()["reason"]) == (200, "invalid_plan"), (bad, r.text)


async def test_a_long_answer_does_not_end_the_conversation(client, services, db, monkeypatch):
    """ISS-0265: every later question carried it back and was refused ("history.5.text:
    String should have at most 4000 characters")."""
    services.answers[("epms", "answer/caller")] = {"name": "A", "primary_role": "Requester"}
    services.answers[("epms", "query")] = {"entity": "vendor", "rows": [{"count": 7}], "labels": ["count"],
                                           "row_count": 1, "total_rows": 1, "truncated": False, "matched_rows": 7}
    sent = []
    _planning(monkeypatch, ("run_query", {"entity": "vendor", "metrics": ["count"]}))
    made = assistant_llm._client().messages.create

    async def create(**kw):
        sent.append(kw)
        return await made(**kw)
    monkeypatch.setattr(assistant_llm, "_client", lambda: SimpleNamespace(messages=SimpleNamespace(create=create)))
    r = await client.post(P + "/chat", headers=signed_in(uuid.uuid4()), json={
        "message": "How many vendors are there?",
        "history": [{"role": "user", "text": "q"}, {"role": "assistant", "text": "长" * 50_000, "query": {"entity": "vendor"}}]})
    assert r.status_code == 200, r.text
    (_, answer, _) = sent[0]["messages"]
    assert answer["content"].startswith("长" * 4000 + "…") and len(answer["content"]) < 4200
