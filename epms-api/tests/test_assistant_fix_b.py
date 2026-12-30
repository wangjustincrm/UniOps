"""Assistant fixes, 2026-11-25, group B: dates, figures and lists (ISS-0020, 0021, 0035
and 0015, 0059, 0072, 0110, and the list points of 0013).

Every model here is stubbed NOT to cooperate: the planner picks the wrong entity, date
or filter, the narrator writes the wrong year, the wrong count, the English sentence.
"""
import json
import re
import sys
import types
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
import yaml
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.v1 import assistant_chat
from app.api.v1.assistant_chat import ChatTurn
from app.core.delegation import local_today
from app.core.ontology import REGISTRY
from app.core.plant_time import fmt_date
from app.models.invoice import Invoice
from app.models.pa import PaymentApplication
from app.models.po import PurchaseOrder
from app.models.pr import PurchaseRequest
from app.models.vendor import Vendor
from app.services import (answer_facts, assistant_llm, assistant_port, controlled_query as cq,
                          fact_replies, period_words, query_conditions)
from tests.test_assistant_iss_batch4 import _stub, _uid

CHAT = "/api/v1/assistant/chat"
TODAY = date(2026, 11, 12)          # the day of the retest
PO, PA, INVOICE = (REGISTRY[n] for n in ("purchase_order", "payment_application", "invoice"))


def _factory(test_engine):
    return async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)


def _tag() -> str:
    return uuid.uuid4().hex[:6].upper()


def _turns(*pairs) -> list[ChatTurn]:
    out = []
    for question, query in pairs:
        out += [ChatTurn(role="user", text=question),
                ChatTurn(role="assistant", text="…", query=query)]
    return out


def _runs(planned, message, *before):
    """The query a planned one runs as."""
    return assistant_chat._query_to_run(planned, message, _turns(*before))[0]


async def _vendor(db, name=None) -> Vendor:
    v = Vendor(code=f"V{_tag()}", name=name or f"Fix B {_tag()}", category="Services",
               contact_name="A", contact_email="a@t.test")
    db.add(v)
    await db.flush()
    return v


def _order(v, uid, total, when, status="issued", **kw) -> PurchaseOrder:
    return PurchaseOrder(number=f"PO-B{_tag()}-2511-01", title="t", type=2, vendor_id=v.id,
                         vendor_name=v.name, subtotal=Decimal(total), total=Decimal(total),
                         status=status, created_by=uid, currency="CAD", created_at=when, **kw)


def _invoice(v, uid, due, status="matched", **kw) -> Invoice:
    return Invoice(internal_ref=f"INV-B{_tag()}", vendor_invoice_number=_tag(), vendor_id=v.id,
                   vendor_name=v.name, amount=Decimal("100"), tax_amount=Decimal("0"),
                   total_amount=Decimal("100"), invoice_date=date(2026, 9, 1), due_date=due,
                   status=status, line_items=[], uploaded_by=uid, **kw)


async def _ask(client, message, **extra) -> dict:
    r = await client.post(CHAT, json={"message": message, **extra})
    assert r.status_code == 200, r.text
    return r.json()


# ── ISS-0020: the same period last year ──────────────────────────────────────

ALONE = "去年同期的采购额是多少？"


@pytest.mark.parametrize("planned", [
    {"entity": "purchase_order", "metrics": ["amount"], "period": {"calendar": "this_month"}},
    {"entity": "purchase_order", "metrics": ["amount"], "period": {"calendar": "this_year"}},
    {"entity": "purchase_order", "metrics": ["amount"], "period": {"last_n_months": 12}},
    {"entity": "purchase_order", "metrics": ["amount"],
     "period": {"calendar": "this_month", "shift_years": -1}},
    {"entity": "purchase_order", "metrics": ["amount"],
     "period": {"calendar": "this_month", "shift_years": -1, "compare_previous_year": True}},
    {"entity": "purchase_order", "metrics": ["amount"],
     "period": {"calendar": "this_month", "compare_previous_year": True}},
    {"entity": "purchase_order", "metrics": ["amount"]},
])
def test_asked_alone_it_is_this_month_one_year_back_however_planned(planned):
    """2024 once, 2025 once; moved back by the words and then compared with the year before."""
    assert _runs(planned, ALONE)["period"] == {"calendar": "this_month", "shift_years": -1}


def test_asked_after_a_period_it_is_that_period_one_year_back_every_time():
    plan = {"entity": "purchase_order", "metrics": ["amount"], "period": {"calendar": "this_year"}}
    quarter = {"entity": "purchase_order", "metrics": ["amount"], "period": {"calendar": "this_quarter"}}
    one = _runs(plan, ALONE, ("本季度的采购额是多少？", quarter))
    assert one["period"] == {"calendar": "this_quarter", "shift_years": -1}
    # A turn with no period in between, and the question asked again.
    again = _runs(plan, ALONE, ("本季度的采购额是多少？", quarter), ("有几家供应商？", {"entity": "vendor"}),
                  (ALONE, one))
    assert again["period"] == one["period"]
    # A period written out is moved, and only once.
    september = {"entity": "purchase_order", "metrics": ["amount"],
                 "period": {"from": "2026-09-01", "to": "2026-09-30"}}
    one = _runs(plan, ALONE, ("9 月的采购额是多少？", september))
    assert one["period"] == {"from": "2025-09-01", "to": "2025-09-30"}
    assert _runs(plan, ALONE, ("9 月的采购额是多少？", september), (ALONE, one))["period"] == one["period"]


@pytest.mark.parametrize("message", [
    "本季度和去年同期的采购额分别是多少？", "本季度的采购额是多少？去年同期呢？",
    "本季度采购额和去年同期相比增长了多少？", "How did this quarter's spend change against the same period last year?",
    "What is this quarter's spend and the same period last year?"])
def test_both_periods_are_compared_and_moved_once(message):
    for period in ({"calendar": "this_quarter"}, {"calendar": "this_quarter", "shift_years": -1}):
        out = _runs({"entity": "purchase_order", "metrics": ["amount"], "period": period}, message)
        assert out["period"] == {"calendar": "this_quarter", "compare_previous_year": True}
    only = _runs({"entity": "purchase_order", "metrics": ["amount"]}, "本季度去年同期的采购额是多少？")
    assert only["period"] == {"calendar": "this_quarter", "shift_years": -1}


async def test_the_reply_opens_with_the_figures_and_dates_of_last_year(test_engine, admin_client, monkeypatch):
    """The planner counts requests, the narrator names 2024 and says there were none."""
    frm, to = cq.calendar_range("this_month", -1)
    async with _factory(test_engine)() as db:
        v = await _vendor(db)
        noon = datetime(frm.year, frm.month, frm.day, 17, tzinfo=timezone.utc)
        db.add_all([_order(v, _uid(admin_client), "1200.50", noon),
                    _order(v, _uid(admin_client), "900", noon, status="cancelled"),
                    _order(v, _uid(admin_client), "7", noon - timedelta(days=366))])
        await db.commit()
    calls = _stub(monkeypatch, plans=[{"kind": "query", "query": {
        "entity": "purchase_request", "metrics": ["amount", "count"],
        "where": [{"field": "vendor_name", "op": "eq", "value": v.name, "because": "v"},
                  {"field": "status", "op": "eq", "value": "approved", "because": "x"}],
        "period": {"calendar": "this_month"}}}],
        narration=f"去年同期（{frm.year - 1}-NOV-01 – {frm.year - 1}-NOV-12）没有采购记录。")
    body = await _ask(admin_client, ALONE)
    assert body["query"]["entity"] == "purchase_order"
    assert body["query"]["period"] == {"calendar": "this_month", "shift_years": -1}
    assert body["answer"].startswith(f"去年同期（{fmt_date(frm)} – {fmt_date(to)}）：PO 含税总额 CAD 1,200.50")
    assert "没有采购" not in body["answer"] and str(frm.year - 1) not in body["answer"]
    assert calls["narrate"][0]["result"]["resolved_period"]["from"] == frm.isoformat()


# ── ISS-0020 / ISS-0021: spend is purchase orders ────────────────────────────

@pytest.mark.parametrize("message", ["本季度的采购额是多少？", "本季度采购金额合计多少？",
                                     "What is the purchase amount this quarter?",
                                     "How much did we spend this quarter?"])
def test_a_total_of_requests_is_run_on_orders(message):
    out = _runs({"entity": "purchase_request", "metrics": ["amount", "count"],
                 "where": [{"field": "status", "op": "in", "value": ["approved"], "because": "x"}],
                 "period": {"calendar": "this_quarter", "field": "approved_at"}}, message)
    assert out == {"entity": "purchase_order", "metrics": ["amount", "count"],
                   "period": {"calendar": "this_quarter"}}


def test_the_same_total_of_orders_whatever_else_the_planner_added():
    """Before tax, without one status, by the placing date: another figure each time."""
    out = _runs({"entity": "purchase_order", "metrics": ["subtotal"],
                 "where": [{"field": "status", "op": "ne", "value": "cancelled", "because": "x"},
                           {"field": "vendor_name", "op": "like", "value": "Amazon", "because": "v"}],
                 "period": {"calendar": "this_year", "field": "placed_at"}}, "今年 Amazon 的采购额是多少？")
    assert out["metrics"] == ["amount"] and out["period"] == {"calendar": "this_year"}
    assert [c["field"] for c in out["where"]] == ["vendor_name"]
    kept = {"entity": "purchase_order", "metrics": ["subtotal"],
            "where": [{"field": "status", "op": "eq", "value": "closed", "because": "x"}]}
    assert _runs(kept, "已关闭订单的税前采购额是多少？") == kept


def test_groups_keep_their_meaning_on_orders():
    out = _runs({"entity": "purchase_request", "metrics": ["amount"], "group_by": ["department_name"],
                 "order_by": {"field": "amount", "desc": True}, "limit": 10}, "今年各部门的采购额是多少？")
    assert out["group_by"] == ["originating_pr.department_name"]
    assert out["order_by"] == {"field": "amount", "desc": True} and out["limit"] == 10
    out = _runs({"entity": "purchase_request", "metrics": ["amount"], "group_by": ["created_at:month"]},
                "今年每个月的采购金额是多少？")
    assert out["group_by"] == ["created_at:month"] and out["entity"] == "purchase_order"


@pytest.mark.parametrize("message, query", [
    ("今年请购单的采购金额合计是多少？", {"entity": "purchase_request", "metrics": ["amount"]}),
    ("今年 PR 的采购金额合计是多少？", {"entity": "purchase_request", "metrics": ["amount"]}),
    ("What is the purchase amount of purchase requests this year?",
     {"entity": "purchase_request", "metrics": ["amount"]}),
    ("今年采购额超预算的有多少？", {"entity": "purchase_request", "metrics": ["amount"]}),
    ("这张单的采购金额是多少？", {"entity": "purchase_request", "select": ["amount"],
                           "where": [{"field": "number", "op": "eq", "value": "PR-1", "because": "page"}]}),
    ("How much did we spend on invoices this year?", {"entity": "invoice", "metrics": ["total"]}),
])
def test_requests_the_budget_and_one_document_are_left_alone(message, query):
    assert _runs(query, message)["entity"] == query["entity"]


def test_a_follow_up_to_a_spend_question_is_spend():
    out = _runs({"entity": "purchase_request", "metrics": ["amount"]}, "那上个月呢？",
                ("本月的采购额是多少？", {"entity": "purchase_order", "metrics": ["amount"],
                               "period": {"calendar": "this_month"}}))
    assert out == {"entity": "purchase_order", "metrics": ["amount"], "period": {"calendar": "last_month"}}


async def test_what_cannot_be_rewritten_is_planned_again(admin_client, monkeypatch):
    calls = _stub(monkeypatch, plans=[
        {"kind": "query", "query": {"entity": "purchase_request", "select": ["number", "amount"]}},
        {"kind": "query", "query": {"entity": "purchase_order", "metrics": ["amount"],
                                    "period": {"calendar": "this_year"}}}])
    body = await _ask(admin_client, "今年的采购额是多少？")
    assert "purchase_order" in calls["plan"][1]["retry_error"]
    assert body["query"]["entity"] == "purchase_order"


# ── ISS-0021: no English at the end of a Chinese answer ──────────────────────

async def test_the_comparison_is_in_chinese_and_its_english_copy_goes(test_engine, admin_client, monkeypatch):
    now = datetime.now(timezone.utc)
    async with _factory(test_engine)() as db:
        v = await _vendor(db)
        db.add_all([_order(v, _uid(admin_client), "300", now),
                    _order(v, _uid(admin_client), "200", now - timedelta(days=365))])
        await db.commit()

    async def fake_plan(schema, message, context=None, retry_error=None, history=None):
        return {"kind": "query", "query": {
            "entity": "purchase_request", "metrics": ["amount"],
            "where": [{"field": "vendor_name", "op": "eq", "value": v.name, "because": "v"}],
            "period": {"calendar": "this_month"}}}

    async def fake_narrate(message, query, result):
        english = next(n[1] for n in result["said_with_this_list"] if n[0] == "year_on_year")
        return {"text": "无法计算增长幅度。\n\n" + english + "\n\nTotal ordered amount including tax: "
                        "up 50% on last year.\n\n本月采购正常。", "usage": {}}

    monkeypatch.setattr(assistant_llm, "plan", fake_plan)
    monkeypatch.setattr(assistant_llm, "narrate", fake_narrate)
    answer = (await _ask(admin_client, "本月采购额和去年同期相比增长了多少？"))["answer"]
    assert answer.startswith("PO 含税总额：本期（")
    assert "CAD 300.00" in answer and "CAD 200.00" in answer and "+50.0%" in answer
    assert "Total ordered" not in answer and "this period" not in answer and "无法计算" not in answer
    assert "本月采购正常。" in answer


async def test_the_narrator_is_given_the_sentence_in_the_replys_language(monkeypatch):
    mod = types.ModuleType("anthropic")
    for name in ("APIConnectionError", "RateLimitError", "APIStatusError"):
        setattr(mod, name, type(name, (Exception,), {}))
    monkeypatch.setitem(sys.modules, "anthropic", mod)
    sent: list = []

    class _Client:
        def __init__(self):
            self.messages = self

        async def create(self, **kw):
            sent.append(json.loads(kw["messages"][0]["content"]))
            return types.SimpleNamespace(
                content=[types.SimpleNamespace(type="text", text="ok")], usage=None)

    monkeypatch.setattr(assistant_llm, "_client", _Client)
    result = {"rows": [], "said_with_this_list": [("k", "English sentence.", "中文句子。"),
                                                  ("list_cut", "There are 12.", "")]}
    await assistant_llm.narrate("本月采购额是多少？", {}, result)
    await assistant_llm.narrate("What is the spend?", {}, result)
    assert sent[0]["added_below_your_reply"] == ["中文句子。", "There are 12."]
    assert sent[1]["added_below_your_reply"] == ["English sentence.", "There are 12."]


async def test_a_said_sentence_is_never_there_twice(admin_client, monkeypatch):
    frm, to = cq.calendar_range("this_month")
    _stub(monkeypatch, plans=[{"kind": "query", "query": {
        "entity": "purchase_order", "metrics": ["count"], "period": {"calendar": "this_month"}}}],
        narration=f"共 12 张。\n\n**Period used: {fmt_date(frm)} – {fmt_date(to)}.**\n\n"
                  f"查询期间：{fmt_date(frm)} – {fmt_date(to)}。")
    answer = (await _ask(admin_client, "本月一共下了多少张 PO？"))["answer"]
    assert answer == f"共 12 张。\n\n查询期间：{fmt_date(frm)} – {fmt_date(to)}。"


# ── ISS-0020 (list), ISS-0013: short lists whole, cut lists said once ────────

async def _prs(test_engine, client, n, prefix):
    async with _factory(test_engine)() as db:
        db.add_all([PurchaseRequest(number=f"{prefix}-{i:02d}", title=f"Item {i}", type=2, status="approved",
                                    amount=Decimal("1234.5"), currency="CAD", created_by=_uid(client),
                                    submitted_at=datetime.now(timezone.utc)) for i in range(n)])
        await db.commit()
    return {"entity": "purchase_request", "select": ["number", "status", "amount", "over_budget", "submitted_at"],
            "where": [{"field": "number", "op": "like", "value": prefix, "because": "t"}],
            "order_by": {"field": "number"}}


async def test_every_row_of_a_short_list_is_in_the_table(test_engine, admin_client, monkeypatch):
    """20 PRs: a table of ten, the rest as text under it, and "click Export"."""
    prefix = f"PR-B{_tag()}"
    plan = await _prs(test_engine, admin_client, 14, prefix)
    rows = "\n".join(f"| {prefix}-{i:02d} | Item {i} |" for i in range(10))
    _stub(monkeypatch, plans=[{"kind": "query", "query": plan}],
          narration="本周提交的请购单如下。共 14 张，以下是前 10 张——点击下方的 Export to Excel 查看完整列表。\n\n"
                    f"| PR | 标题 |\n|---|---|\n{rows}\n\n都已批准。其余请点击 Export to Excel 下载。")
    answer = (await _ask(admin_client, "本周提交了哪些请购单？"))["answer"]
    table = [line for line in answer.split("\n") if line.startswith("|")]
    assert table[0] == "| PR Number | Status | Amount | 超出预算 | Submitted |"
    assert len(table) == 16 and all(sum(f"{prefix}-{i:02d}" in line for line in table) == 1 for i in range(14))
    assert f"| {prefix}-13 |" in table[-1] and "1,234.50" in table[-1] and "| 否 |" in table[-1]
    assert "漏列" not in answer and "Export" not in answer and "前 10" not in answer
    assert answer.startswith("本周提交的请购单如下。") and "都已批准。" in answer and "共 14 条：" in answer


async def test_a_bulleted_list_and_a_sentence_in_english(test_engine, admin_client, monkeypatch):
    prefix = f"PR-B{_tag()}"
    plan = await _prs(test_engine, admin_client, 3, prefix)
    _stub(monkeypatch, plans=[{"kind": "query", "query": plan}],
          narration=f"Here are the first 2:\n- {prefix}-00: Item 0\n  - approved\n- {prefix}-01: Item 1\n  - approved\n"
                    "\nClick Export to Excel below for the full list.")
    answer = (await _ask(admin_client, "Which PRs were submitted this week?"))["answer"]
    assert "| PR Number | Status | Amount |" in answer and answer.count(f"{prefix}-02") == 1
    assert "first 2" not in answer and "Export" not in answer and "- approved" not in answer
    # A sentence that names one row is an answer, not a list: it stays.
    _stub(monkeypatch, plans=[{"kind": "query", "query": plan}],
          narration=f"The largest is {prefix}-00.")
    answer = (await _ask(admin_client, "Which PRs were submitted this week?"))["answer"]
    assert answer.startswith(f"The largest is {prefix}-00.") and f"| {prefix}-02 |" in answer


@pytest.mark.parametrize("message, said", [
    ("List all issued purchase orders",
     "Here are the first 100 issued purchase orders. There are 12 in total; here are the first 10 — click Export "
     "to Excel below for the full list.\n\n{table}\n\nClick Export to Excel below for the full list."),
    ("列出所有 issued 状态的采购订单",
     "共有 12 张采购订单；以下是最近的 100 份。点击下方的 Export to Excel 查看完整列表。\n\n{table}\n\n上表显示前 10 条，"
     "完整列表请点击下方 Export to Excel 下载查看。")])
async def test_a_cut_list_is_said_once_and_first(test_engine, admin_client, monkeypatch, message, said):
    tag = _tag()
    async with _factory(test_engine)() as db:
        v = await _vendor(db)
        for i in range(12):
            po = _order(v, _uid(admin_client), "1", datetime.now(timezone.utc))
            po.number = f"PO-C{tag}-2610-{i:02d}"
            db.add(po)
        await db.commit()
    monkeypatch.setattr(cq, "MAX_ROWS_DETAIL", 5)
    table = "| PO | Status |\n|---|---|\n" + "\n".join(
        f"| PO-C{tag}-2610-{i:02d} | Issued, first 100 |" for i in range(3))
    _stub(monkeypatch, plans=[{"kind": "query", "query": {
        "entity": "purchase_order", "select": ["number", "status"],
        "where": [{"field": "vendor_name", "op": "eq", "value": v.name, "because": "v"}],
        "order_by": {"field": "number"}}}], narration=said.format(table=table))
    answer = (await _ask(admin_client, message))["answer"]
    assert answer.startswith("There are 12 in total; 3 are listed here" if message.startswith("List")
                             else "一共 12 条，这里列出了 3 条")
    assert answer.count("Export to Excel") == 1
    without_table = "\n".join(line for line in answer.split("\n") if not line.startswith("|"))
    assert "100" not in without_table and "first 10" not in without_table and "前 10" not in without_table
    assert table in answer, "the rows are never touched"


# ── ISS-0035 / ISS-0015: due is not overdue ──────────────────────────────────

DUE = "本月到期待付款的发票总额是多少？"


@pytest.mark.parametrize("where", [
    [{"field": "overdue", "op": "eq", "value": True, "because": "到期"},
     {"field": "status", "op": "not_in", "value": ["paid", "cancelled"], "because": "待付款"}],
    [{"field": "overdue", "op": "eq", "value": True, "because": "到期"}],
    [{"field": "overdue", "op": "eq", "value": True, "because": "到期"},
     {"field": "status", "op": "ne", "value": "paid", "because": "待付款"}],
    [{"field": "overdue", "op": "eq", "value": True, "because": "x"},
     {"field": "status", "op": "eq", "value": "matched", "because": "x"},
     {"field": "due_date", "op": "between", "value": ["2026-11-01", "2026-11-11"], "because": "x"}],
])
def test_due_this_month_never_runs_as_overdue(where):
    for message in (DUE, "What is the total of unpaid invoices due this month?"):
        out = _runs({"entity": "invoice", "metrics": ["total", "count"], "where": where}, message)
        assert [(c["field"], c["op"], c["value"]) for c in out["where"]] == [
            ("status", "not_in", ["paid", "cancelled"])], message
        assert out["period"] == {"calendar": "this_month", "field": "due_date"}


@pytest.mark.parametrize("message", ["哪些发票已经逾期未付？", "本月有哪些逾期的发票？", "Which invoices are overdue?",
                                     "本月到期的发票里哪些已经逾期？", "到期未付的发票有哪些？"])
def test_overdue_asked_stays_overdue(message):
    where = [{"field": "overdue", "op": "eq", "value": True, "because": "逾期"}]
    assert {c["field"] for c in _runs({"entity": "invoice", "metrics": ["count"], "where": where},
                                      message)["where"]} == {"overdue"}


async def test_an_invoice_due_at_month_end_is_in_and_no_po_is_checked(test_engine, admin_client, monkeypatch):
    """Every invoice bills the same PO, so its check opened the reply; the one due at
    month end (INV-2026-0795) was left out."""
    first, last = cq.calendar_range("this_month", whole=True)
    async with _factory(test_engine)() as db:
        v = await _vendor(db)
        po = _order(v, _uid(admin_client), "7458.33", datetime.now(timezone.utc))
        db.add(po)
        await db.flush()
        kw = {"po_id": po.id, "po_number": po.number}
        db.add_all([_invoice(v, _uid(admin_client), first, **kw), _invoice(v, _uid(admin_client), last, **kw),
                    _invoice(v, _uid(admin_client), last, status="paid", **kw),
                    _invoice(v, _uid(admin_client), last, status="cancelled", **kw)])
        await db.commit()
    plan = {"entity": "invoice", "select": ["internal_ref", "po_number", "due_date"],
            "where": [{"field": "vendor_name", "op": "eq", "value": v.name, "because": "v"},
                      {"field": "overdue", "op": "eq", "value": True, "because": "到期"}]}
    calls = _stub(monkeypatch, plans=[{"kind": "query", "query": plan}], narration="共 2 张。")
    body = await _ask(admin_client, "本月到期待付款的发票有哪些？")
    assert len(calls["narrate"][0]["result"]["rows"]) == 2
    assert "系统核对" not in body["answer"]
    # Asked what it used: every condition in words.
    _stub(monkeypatch, plans=[{"kind": "query", "query": plan}])
    said = await _ask(admin_client, "这个结果用的到期日范围和发票状态条件是什么？", history=[
        {"role": "user", "text": DUE}, {"role": "assistant", "text": "…", "query": body["query"]}])
    assert "- Due Date：" in said["answer"] and "overdue" not in said["answer"].lower()


def test_conditions_are_in_words_and_true_is_yes():
    query = {"entity": "invoice", "group_by": ["created_at:month"], "where": [
        {"field": "overdue", "op": "eq", "value": True}, {"field": "pa_payment_shown", "op": "eq", "value": False}]}
    en, zh = query_conditions.describe(query)
    assert "- Overdue is yes" in en and "- Status shows the payment is no" in en
    assert "- Overdue = 是" in zh and "- Status 已显示付款 = 否" in zh
    assert "Upload Date by month" in en and "Upload Date（按月）" in zh
    for text in (en, zh):
        assert "true" not in text.lower() and "created_at" not in text and "exactly the Invoices" not in text


@pytest.mark.parametrize("message", ["本月到期的发票有哪些？", "PO 的发票付了吗？", "Which invoices are due this month?",
                                     "哪些发票已经匹配了但货还没收到？"])
async def test_no_po_check_without_one_document_and_a_comparison(test_engine, admin_client, monkeypatch, message):
    async with _factory(test_engine)() as db:
        v = await _vendor(db)
        po = _order(v, _uid(admin_client), "10", datetime.now(timezone.utc))
        db.add(po)
        await db.flush()
        db.add(_invoice(v, _uid(admin_client), local_today(), po_id=po.id, po_number=po.number))
        await db.commit()
    _stub(monkeypatch, plans=[{"kind": "query", "query": {
        "entity": "invoice", "select": ["internal_ref", "po_number"],
        "where": [{"field": "vendor_name", "op": "eq", "value": v.name, "because": "v"}]}}], narration="1.")
    answer = (await _ask(admin_client, message))["answer"]
    assert "系统核对" not in answer and "Code check" not in answer


async def test_the_po_check_stays_for_a_comparison_of_one_document(test_engine, admin_client, monkeypatch):
    async with _factory(test_engine)() as db:
        v = await _vendor(db)
        po = _order(v, _uid(admin_client), "10", datetime.now(timezone.utc))
        db.add(po)
        await db.flush()
        inv = _invoice(v, _uid(admin_client), local_today(), po_id=po.id, po_number=po.number)
        db.add(inv)
        await db.commit()
    plan = {"entity": "invoice", "select": ["internal_ref", "po_number"],
            "where": [{"field": "internal_ref", "op": "eq", "value": inv.internal_ref, "because": "i"}]}
    for message, asks in (("这张发票有没有超过 PO？", True), ("这张发票什么时候到期？", False)):
        _stub(monkeypatch, plans=[{"kind": "query", "query": plan}], narration="…")
        assert ("系统核对" in (await _ask(admin_client, message))["answer"]) is asks


# ── ISS-0059: the invoices of paid PAs ───────────────────────────────────────

PAID = "已付款 PA 对应的发票是否都显示 paid？"


async def _paid_pas(test_engine, client, vendor=None) -> Vendor:
    """Two regular PAs' invoices (one shown paid), three of prepayments (one shown), one of
    a settlement, one on a PA not paid yet."""
    uid = _uid(client)
    async with _factory(test_engine)() as db:
        v = await _vendor(db, vendor)
        for pa_type, pa_status, status in (
                ("regular", "processed", "paid"), ("regular", "processed", "match_review"),
                ("prepayment", "processed", "partially_paid"), ("prepayment", "processed", "paid"),
                ("prepayment", "processed", "matched"), ("settlement", "processed", "matched"),
                ("regular", "approved", "matched")):
            inv = _invoice(v, uid, date(2026, 10, 1), status=status)
            db.add(inv)
            await db.flush()
            db.add(PaymentApplication(pa_number=f"PA-B{_tag()}", title="t", vendor_id=v.id, vendor_name=v.name,
                                      subtotal=Decimal("1"), payment_amount=Decimal("1"), created_by=uid,
                                      status=pa_status, pa_type=pa_type, invoice_ids=[str(inv.id)]))
        await db.commit()
    return v


async def test_the_counts_of_the_invoices_of_paid_pas_add_up(test_engine, admin_client):
    import app.db.session as sm
    from app.core.access_scope import build_scope
    v = await _paid_pas(test_engine, admin_client)
    async with sm.AsyncSessionLocal() as db:
        scope = await build_scope(db, {"sub": str(_uid(admin_client)), "role": "system_admin"})
        f = await fact_replies.paid_pa_invoices_facts(assistant_port.of(db, scope), v.name)
    assert (f["total"], f["shown"], f["missing"]) == (6, 2, 4)
    assert f["kinds"] == {"regular": 1, "prepayment": 2, "settlement": 1, "other": 0}
    assert {r["status"] for r in f["rows"]} == {"match_review", "paid", "matched"}
    en, zh = fact_replies.paid_pa_invoices_sentences(f, None)
    assert zh.startswith("没有全部显示。Processed 的 PA 上共有 6 张发票：2 张已显示付款，4 张没有显示"
                         "（按 PA Type：Regular 1 张，Prepayment 2 张，Settlement 1 张）。")
    assert en.startswith("Not all of them. Of the 6 invoices on Processed PAs, 2 show the payment and 4 do not "
                         "(by PA type: Regular 1, Prepayment 2, Settlement 1). ")
    for text in (en, zh):
        assert text.count("Partially Paid") == 1 and "PAY-005" in text


@pytest.mark.parametrize("message", [PAID, "Do the invoices of paid PAs all show paid?",
                                     "哪些已付款的付款申请的发票没有显示 Paid？"])
async def test_the_whole_reply_is_the_codes_and_can_be_exported(test_engine, admin_client, monkeypatch, message):
    """The planner filters on Paid, the narrator says they all are."""
    for _ in range(3):
        await _paid_pas(test_engine, admin_client)
    calls = _stub(monkeypatch, plans=[{"kind": "query", "query": {
        "entity": "invoice", "select": ["internal_ref", "pa_payment_shown"],
        "where": [{"field": "status", "op": "eq", "value": "paid", "because": "x"}]}}],
        narration="是的，已付款 PA 对应的发票都显示为 Paid。所有 100 条记录都显示 pa_payment_shown 为 true。")
    body = await _ask(admin_client, message)
    assert not calls["plan"] and not calls["narrate"]
    answer = body["answer"]
    zh = not message.isascii()
    assert answer.startswith("没有全部显示。" if zh else "Not all of them.")
    total, shown, missing = (int(n) for n in re.findall(r"\d+", answer)[:3])
    assert total == shown + missing
    kinds = [int(n) for n in re.findall(r"(?:Regular|Prepayment|Settlement) (\d+)", answer)]
    assert sum(kinds) == missing
    rows = [line for line in answer.split("\n") if line.startswith("| INV-")]
    assert len(rows) == 10
    # Statuses as the Invoices list names them, never the stored code.
    assert all(r.split(" | ")[2] in ("Matched", "Pending Review", "Paid", "Partially Paid", "Unmatched",
                                     "Exception", "Cancelled") for r in rows), rows
    assert answer.count("Export to Excel") == 1 and "pa_payment" not in answer and "true" not in answer.lower()
    assert body["query"]["where"][-1]["field"] == "pa_payment_shown" and body["sources"]["entity"] == "invoice"
    r = await admin_client.post("/api/v1/assistant/query", json={
        k: body["query"][k] for k in ("entity", "select", "where", "order_by")})
    assert r.status_code == 200 and (r.json().get("total_rows") or r.json()["row_count"]) == missing


@pytest.mark.parametrize("message", [
    "PA-20260923-0028 已付款，它的发票显示 paid 吗？", "PA 付款后发票会变成什么状态？", "已付款的 PA 有哪些？",
    "上个月已付款 PA 的发票是否都显示 paid？", "哪些发票还没有付款？", "没有付款的 PA 的发票有哪些？",
    "Which invoices are not paid?", "What happens to the invoices when a PA is paid?"])
def test_other_questions_about_paid_pas_are_not_taken(message):
    assert not fact_replies.asks_paid_pa_invoices(message)


async def test_a_planned_query_over_them_adds_up_too(test_engine, admin_client, monkeypatch):
    v = await _paid_pas(test_engine, admin_client)
    _stub(monkeypatch, plans=[{"kind": "query", "query": {
        "entity": "invoice", "select": ["internal_ref", "status", "pa_payment_shown"],
        "where": [{"field": "vendor_name", "op": "eq", "value": v.name, "because": "v"},
                  {"field": "pa_payment_shown", "op": "eq", "value": True, "because": "x"}]}}],
        narration="是的，都显示为 Paid。所有记录的 pa_payment_shown 都为 true。")
    answer = (await _ask(admin_client, "2026 年这些已付 PA 的发票是否都显示 paid？"))["answer"]
    assert answer.startswith("这里 Processed 的 PA 上共有 6 张发票：2 张已显示付款，4 张没有显示，其中 2 张应为 Paid，2 张在 Prepayment PA 上")
    assert "都显示为 Paid" not in answer and "true" not in answer and "pa_payment" not in answer


# ── ISS-0072: which dates ────────────────────────────────────────────────────

@pytest.mark.parametrize("message", [
    "上周是哪几天？", "这里的'上周'是哪几天？是按什么日期算的？", "这里的“上周”具体是哪几天？", "上周指的是哪几天？",
    "Which dates does last week cover?", "What dates are last week?", "What does last week mean?"])
async def test_the_dates_of_last_week_are_said_by_code(admin_client, monkeypatch, message):
    calls = _stub(monkeypatch, plans=[{"kind": "recall", "position": 1}, {"kind": "recall", "position": 1}],
                  narration="16/12/2024 – 22/12/2024")
    body = await _ask(admin_client, message)
    frm, to = cq.calendar_range("last_week")
    assert fmt_date(frm) in body["answer"] and fmt_date(to) in body["answer"]
    assert not calls["plan"] and "2024" not in body["answer"]
    assert ("（周一）" in body["answer"]) if not message.isascii() else ("(Monday)" in body["answer"])


async def test_as_a_follow_up_it_says_which_date_was_used(admin_client, monkeypatch):
    _stub(monkeypatch, plans=[{"kind": "recall", "position": 1}])
    history = [{"role": "user", "text": "上周一共给供应商付了多少钱？"},
               {"role": "assistant", "text": "CAD 319,710.41", "query": {
                   "entity": "payment_application", "metrics": ["amount"],
                   "period": {"calendar": "last_week", "field": "paid_on"}}}]
    frm, to = cq.calendar_range("last_week")
    answer = (await _ask(admin_client, "这里的'上周'是哪几天？是按什么日期算的？", history=history))["answer"]
    assert answer == f"“上周”是 {fmt_date(frm)}（周一） – {fmt_date(to)}（周日）。上一个回答按 付款日期 统计。"
    answer = (await _ask(admin_client, "Which dates does that cover?", history=history))["answer"]
    assert answer == (f"The previous answer covered {fmt_date(frm)} – {fmt_date(to)}, counted by Payment date.")


async def test_as_one_part_of_a_message(admin_client, monkeypatch):
    calls = _stub(monkeypatch, plans=[{"kind": "query", "query": {
        "entity": "payment_application", "metrics": ["amount"], "period": {"calendar": "last_week"}}}],
        narration="CAD 1.00. Last week is 16/12/2024 – 22/12/2024.")
    body = await _ask(admin_client, "How much was paid last week? Which dates does last week cover?")
    assert [p["question"] for p in body["parts"]] == ["How much was paid last week?",
                                                       "Which dates does last week cover?"]
    frm, to = cq.calendar_range("last_week")
    assert body["parts"][1]["answer"].startswith(f"Last week is {fmt_date(frm)} (Monday) – {fmt_date(to)} (Sunday).")
    assert len(calls["plan"]) == 1


@pytest.mark.parametrize("message", [
    "上周收货的是哪几天？", "上周哪几天付了款？", "Which days last week had receipts?", "这张单是哪天创建的？",
    "这个报销单按什么日期算？", "上面这份采购订单是哪天创建的？", "本月到期的发票有哪些？",
    "Which dates are the invoices due last week?"])
def test_a_question_about_data_is_not_about_the_dates(message):
    assert not period_words.asks_which_dates(message)


# ── ISS-0110: the same question on every page ────────────────────────────────

PROCESSED = "10 月 16 日处理了哪些付款申请？"


def test_the_page_is_not_in_the_planners_note_unless_asked_about():
    session = {"conversation": {"earlier_questions": 0, "shown_questions": 0}}
    notes = {assistant_llm._context_note({"app": "epms", "route": route, **session}, PROCESSED)
             for route in ("/dashboard", "/payment-applications")}
    assert len(notes) == 1 and "/dashboard" not in notes.pop()
    for message in ("这个页面上的数字是怎么来的？", "What does this page show?", "这里的列表是什么？"):
        assert "route=/dashboard" in assistant_llm._context_note({"app": "epms", "route": "/dashboard"}, message)
    opened = assistant_llm._context_note({"app": "epms", "route": "/pa/1", "doc_type": "pa", "doc_id": "x",
                                          "doc_number": "PA-1", "doc_number_field": "pa_number"}, PROCESSED)
    assert "doc_number=PA-1" in opened


async def test_the_note_reaches_the_planner_without_the_page(monkeypatch):
    mod = types.ModuleType("anthropic")
    for name in ("APIConnectionError", "RateLimitError", "APIStatusError"):
        setattr(mod, name, type(name, (Exception,), {}))
    monkeypatch.setitem(sys.modules, "anthropic", mod)
    sent: list = []

    class _Client:
        def __init__(self):
            self.messages = self

        async def create(self, **kw):
            sent.append(kw["messages"][-1]["content"])
            return types.SimpleNamespace(content=[], usage=None)

    monkeypatch.setattr(assistant_llm, "_client", _Client)
    for route in ("/dashboard", "/payment-applications"):
        await assistant_llm.plan([], PROCESSED, {"app": "epms", "route": route})
    assert sent[0] == sent[1]


@pytest.mark.parametrize("planned", [
    {"period": {"field": "approved_at", "from": "2026-10-16", "to": "2026-10-16"}},
    {"period": {"from": "2026-10-16", "to": "2026-10-16"}},
    {"where": [{"field": "approved_at", "op": "gte", "value": "2026-10-16", "because": "x"},
               {"field": "approved_at", "op": "lt", "value": "2026-10-17T00:00:00", "because": "x"},
               {"field": "status", "op": "in", "value": ["processed", "approved"], "because": "x"}]},
    {"where": [{"field": "approved_at", "op": "eq", "value": "2026-10-16", "because": "x"},
               {"field": "status", "op": "eq", "value": "approved", "because": "x"}]},
    {"where": [{"field": "paid_on", "op": "eq", "value": "2026-10-16", "because": "x"}]},
    {},
])
@pytest.mark.parametrize("message", [PROCESSED, "Which payment applications were processed on 16/10/2026?",
                                     "10月16日付了哪些 PA？", "2026-OCT-16 已付款的付款申请有哪些？"])
def test_processed_on_a_day_is_the_payment_date(planned, message):
    out = period_words.enforce({"entity": "payment_application", "select": ["pa_number"], **planned},
                               message, PA, TODAY)[0]
    assert out["period"] == {"from": "2026-10-16", "to": "2026-10-16", "field": "paid_on"}
    for c in out.get("where") or []:
        assert c["field"] == "status" and set(c["value"]) <= {"processed", "paid"}
    said = period_words.stated({"from": "2026-10-16", "to": "2026-10-16", "field": "paid_on"}, PA)
    assert said == ("Period used: 2026-OCT-16 – 2026-OCT-16 (by Payment date).",
                    "查询期间：2026-OCT-16 – 2026-OCT-16（按 付款日期）。")


def test_calendar_words_and_written_ranges_too():
    out = period_words.enforce({"entity": "payment_application", "metrics": ["amount"],
                                "period": {"last_n_days": 7}}, "上周处理了多少付款申请？", PA, TODAY)[0]
    assert out["period"] == {"calendar": "last_week", "field": "paid_on"}
    out = period_words.enforce({"entity": "payment_application", "metrics": ["amount"],
                                "period": {"from": "2026-10-01", "to": "2026-10-31", "field": "approved_at"}},
                               "10 月付了多少付款申请？", PA, TODAY)[0]
    assert out["period"] == {"from": "2026-10-01", "to": "2026-10-31", "field": "paid_on"}


@pytest.mark.parametrize("message", [
    "10 月 16 日待处理的付款申请有哪些？", "10 月 16 日提交的付款申请有哪些？", "10月16日批准的付款申请付款了吗？",
    "10 月 16 日有哪些付款申请？", "10月16日还没付款的付款申请有哪些？", "10月16日待付款的 PA 有哪些？",
    "Which payment applications were approved on 16/10/2026?", "Which PAs created on 16/10/2026 are unpaid?"])
def test_not_paid_and_other_events_keep_the_planners_date(message):
    planned = {"entity": "payment_application", "select": ["pa_number"],
               "period": {"field": "approved_at", "from": "2026-10-16", "to": "2026-10-16"}}
    assert period_words.enforce(planned, message, PA, TODAY)[0]["period"]["field"] == "approved_at"


async def test_the_same_answer_from_every_page(admin_client, monkeypatch):
    queries = []
    for route, field in (("/dashboard", "paid_on"), ("/payment-applications", "approved_at")):
        _stub(monkeypatch, plans=[{"kind": "query", "query": {
            "entity": "payment_application", "select": ["pa_number", "status"],
            "period": {"field": field, "from": f"{local_today().year}-10-16", "to": f"{local_today().year}-10-16"}}}],
            narration="…")
        body = await _ask(admin_client, PROCESSED, context={"app": "epms", "route": route})
        assert "（按 付款日期）" in body["answer"]
        queries.append(body["query"])
    assert queries[0] == queries[1]


# ── The short names ──────────────────────────────────────────────────────────

def test_every_epms_field_has_a_name_people_can_read():
    from app.core.ontology import _ONTOLOGY_DIR
    names = yaml.safe_load((_ONTOLOGY_DIR / "epms.yaml").read_text(encoding="utf-8"))["entities"]
    for entity in (REGISTRY[n] for n in names):
        for spec in (*entity.fields.values(), *entity.metrics.values()):
            words = spec.words("en")
            assert words and "_" not in words and "\n" not in words and len(words) <= 48, (entity.name, words)
            # The name on the screen stays as shown in Chinese; a total has no screen name.
            assert spec.words("zh") == (spec.zh or words)
        assert all(m.zh for m in entity.metrics.values()), entity.name


def test_definitions_are_read_with_and_without_the_names():
    from uniops_assistant_query.ontology import Field
    from uniops_assistant_query.schema import definitions, entity_of
    raw = next(e for e in json.loads(json.dumps(definitions()))["entities"] if e["name"] == "invoice")
    # A reader built before the names existed takes every key of a field as it is.
    old = {f for f in Field.__dataclass_fields__ if f not in ("short", "zh")}
    assert all(set(f) <= old for f in raw["fields"].values())
    assert entity_of(raw).fields["overdue"].words("zh") == "Overdue"
    assert entity_of(raw).fields["pa_payment_shown"].words("zh") == "Status 已显示付款"
    # A service that sends none.
    raw.pop("words")
    bare = entity_of(raw)
    assert bare.fields["overdue"].words("zh") == "Overdue and unpaid" and bare.metrics["count"].words("zh")


# ── ISS-0015 with ISS-0035: the requester is the conclusion ──────────────────

async def test_the_requester_opens_the_reply_now_the_po_check_does_not(test_engine, admin_client, monkeypatch):
    """The PO check used to open this reply and took the narrator's opening with it; with
    no check (not a comparison) the code's requester sentence opens it, and the wrong name
    and "look in NC" go."""
    import sqlalchemy as sa
    from tests.test_assistant_asst2_b import _po_535
    d = await _po_535(test_engine, admin_client)
    pr_number = f"PR-2097{uuid.uuid4().int % 10000:04d}-0001"
    async with _factory(test_engine)() as db:
        pr = PurchaseRequest(number=pr_number, title="Seals for Kristupas", type=3,
                             created_by=_uid(admin_client), status="approved")
        db.add(pr)
        await db.flush()
        await db.execute(sa.update(PurchaseOrder).where(PurchaseOrder.id == d["po_id"])
                         .values(pr_id=pr.id, pr_number=pr_number))
        await db.commit()
    _stub(monkeypatch, plans=[{"kind": "query", "query": {
        "entity": "invoice", "select": ["internal_ref", "po_number"],
        "where": [{"field": "internal_ref", "op": "eq", "value": d["inv"], "because": "inv"}]}}],
        narration="是 Kristupas 申请的。请查看 NC 系统。发票金额 CAD 7,175.17。它已在付款申请 PA-20990101-0001 上。")
    answer = (await _ask(admin_client, f"发票 {d['inv']} 最早是谁申请采购的？"))["answer"]
    assert answer.startswith(f"{d['inv']} 对应 {d['po']}") and "Test system_admin" in answer
    assert "Kristupas" not in answer and "NC" not in answer and "系统核对" not in answer
    assert "发票金额 CAD 7,175.17。" in answer
    # A payment application (付款申请) is not the requester: that sentence stays (found 26/11).
    assert "它已在付款申请 PA-20990101-0001 上。" in answer
