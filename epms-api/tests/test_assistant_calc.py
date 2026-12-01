"""Calculations by the server, never by the model (PRD draft AST-055).

Production, 2026-11-13: USD October against September was 852.8 %; asked twice,
the Assistant answered 852.9 % and 852.7 %. Totals, counts and averages from the
query were right. These tests hold the arithmetic in code: two periods compared,
shares of a total, the year-on-year percent rounded half up, and the model's own
percentages taken out of the reply.
"""
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

from jose import jwt
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.models.po import PurchaseOrder
from app.models.vendor import Vendor
from app.services import answer_facts, calc, period_words

CHAT = "/api/v1/assistant/chat"


# ── calc ─────────────────────────────────────────────────────────────────────

def test_percent_is_rounded_half_up_to_one_decimal():
    assert calc.percent("8528", "1000") == Decimal("852.8")
    assert calc.percent("2.5", "1000") == Decimal("0.3")     # half-even would give 0.2
    assert calc.percent("-2.5", "1000") == Decimal("-0.3")
    assert calc.percent("1", "3") == Decimal("33.3")


def test_no_percent_over_a_zero_base():
    assert calc.percent("5", "0") is None
    assert calc.percent("5", None) is None
    assert calc.change("10", "0")["change_pct"] is None


def test_change_and_formula():
    c = calc.change("9528", "1000")
    assert c == {"current": "9528", "earlier": "1000", "change": "8528", "change_pct": "852.8"}
    assert calc.change_formula("9528", "1000", unit="USD") == \
        "USD 9,528.00 − USD 1,000.00 = +USD 8,528.00 (+852.8%)"
    assert calc.change_formula("800", "1000") == "800.00 − 1,000.00 = -200.00 (-20.0%)"
    assert calc.change_formula("3", "0", calc.quantity) == "3 − 0 = +3"


def test_money_and_quantity_display():
    assert calc.money("1234.565") == "1,234.57"
    assert calc.money(None) == "0.00"
    assert calc.quantity("12.500") == "12.5"
    assert calc.quantity("12.000") == "12"


def test_shares_of_a_total():
    rows = calc.shares([{"v": "A", "amount": "300"}, {"v": "B", "amount": "100"}], "amount", "400")
    assert [r["share_pct"] for r in rows] == ["75.0", "25.0"]
    assert calc.shares([{"amount": "1"}], "amount", "0")[0]["share_pct"] is None


# ── two periods read from the question ───────────────────────────────────────

TODAY = date(2026, 12, 1)


def test_two_named_months():
    assert period_words.two_periods("10月比9月采购额增长了多少？", TODAY) == [
        {"from": "2026-10-01", "to": "2026-10-31"}, {"from": "2026-09-01", "to": "2026-09-30"}]
    assert period_words.two_periods("Compare October with September spend", TODAY) == [
        {"from": "2026-10-01", "to": "2026-10-31"}, {"from": "2026-09-01", "to": "2026-09-30"}]


def test_a_month_ahead_of_today_is_last_year():
    assert period_words.two_periods("12月比11月多了多少", date(2027, 1, 15)) == [
        {"from": "2026-12-01", "to": "2026-12-31"}, {"from": "2026-11-01", "to": "2026-11-30"}]


def test_calendar_words_and_quarters():
    assert period_words.two_periods("本月和上月相比采购额变化多少", TODAY) == [
        {"calendar": "this_month"}, {"calendar": "last_month"}]
    assert period_words.two_periods("Q3 vs Q2 spend", TODAY) == [
        {"from": "2026-07-01", "to": "2026-09-30"}, {"from": "2026-04-01", "to": "2026-06-30"}]
    assert period_words.two_periods("第三季度比第二季度", TODAY)[0] == {"from": "2026-07-01", "to": "2026-09-30"}


def test_not_two_periods():
    assert period_words.two_periods("最近3个月的采购额", TODAY) is None
    assert period_words.two_periods("本月采购额", TODAY) is None
    assert period_words.two_periods("May I see this month and last month", TODAY) == [
        {"calendar": "this_month"}, {"calendar": "last_month"}]


def test_a_comparison_planned_by_month_is_run_as_two_periods():
    planned = {"entity": "purchase_order", "metrics": ["amount"],
               "group_by": ["created_at:month", "currency"],
               "period": {"from": "2026-09-01", "to": "2026-10-31"}, "limit": 12}
    out = answer_facts.with_two_periods("10月比9月采购额增长了多少？", planned)
    assert out["period"] == {"from": "2026-10-01", "to": "2026-10-31",
                             "compare_with": {"from": "2026-09-01", "to": "2026-09-30"}}
    assert out["group_by"] == ["currency"] and "limit" not in out


def test_left_as_planned():
    q = {"entity": "purchase_order", "metrics": ["amount"], "group_by": ["vendor_name"],
         "period": {"from": "2026-09-01", "to": "2026-10-31"}}
    # Which vendor grew: not a total.
    assert answer_facts.with_two_periods("10月比9月哪个供应商增长最多", q) == q
    # No comparison asked.
    q2 = {"entity": "purchase_order", "metrics": ["amount"], "period": {"calendar": "this_month"}}
    assert answer_facts.with_two_periods("本月和上月的采购单", q2) == q2
    # 同比 stays the year-on-year comparison.
    assert answer_facts.with_two_periods("本月同比增长多少", q2) == q2


# ── through the chat ─────────────────────────────────────────────────────────

def _uid(client) -> uuid.UUID:
    token = client.headers["Authorization"].split()[1]
    return uuid.UUID(jwt.decode(token, settings.JWT_SECRET_KEY,
                                algorithms=[settings.JWT_ALGORITHM])["sub"])


async def _orders(test_engine, client, tag, rows):
    uid = _uid(client)
    async with async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)() as db:
        vendors = {}
        for i, (vendor, total, when) in enumerate(rows):
            if vendor not in vendors:
                v = Vendor(code=f"V-{uuid.uuid4().hex[:6]}", name=f"{vendor} {tag}", category="Services",
                           contact_name="A", contact_email="a@t.test")
                db.add(v)
                await db.flush()
                vendors[vendor] = v
            v = vendors[vendor]
            db.add(PurchaseOrder(number=f"PO-CALC-{tag}-{i}", title="t", type=2, vendor_id=v.id,
                                 vendor_name=v.name, total=Decimal(total), subtotal=Decimal(total),
                                 status="issued", created_by=uid, created_at=when))
        await db.commit()


def _at(y, m, d):
    return datetime(y, m, d, 15, tzinfo=timezone.utc)


async def test_two_periods_are_compared_by_code(test_engine, admin_client, monkeypatch):
    from app.services import assistant_llm

    tag = uuid.uuid4().hex[:6]
    await _orders(test_engine, admin_client, tag,
                  [("Calc", "1000", _at(2099, 9, 10)), ("Calc", "9528", _at(2099, 10, 10))])

    async def fake_plan(schema, message, context=None, retry_error=None, history=None):
        return {"kind": "query", "usage": {}, "query": {
            "entity": "purchase_order", "metrics": ["amount"],
            "where": [{"field": "number", "op": "like", "value": f"PO-CALC-{tag}"}],
            "period": {"from": "2099-10-01", "to": "2099-10-31",
                       "compare_with": {"from": "2099-09-01", "to": "2099-09-30"}}}}

    seen = {}

    async def fake_narrate(message, query, result):
        seen.update(result)
        return {"text": "10 月比 9 月增长了约 852.9%。供应商只有一家。", "usage": {}}

    monkeypatch.setattr(assistant_llm, "plan", fake_plan)
    monkeypatch.setattr(assistant_llm, "narrate", fake_narrate)
    r = await admin_client.post(CHAT, json={"message": "2099年10月比2099年9月采购额增长了多少？"})
    assert r.status_code == 200, r.text
    assert seen["period_comparison"] == [{"currency": "CAD", "metric": "amount", "current": "9528.00",
                                          "earlier": "1000.00", "change": "8528.00",
                                          "change_pct": "852.8"}]
    assert seen["compared_with"]["resolved_period"] == {"from": "2099-09-01", "to": "2099-09-30"}
    answer = r.json()["answer"]
    assert "CAD 9,528.00 − CAD 1,000.00 = +CAD 8,528.00 (+852.8%)" in answer
    assert "852.9" not in answer          # the model's own percent is taken out
    assert "供应商只有一家" in answer       # the rest of its reply stays


async def test_a_two_period_question_planned_by_month_is_compared_by_code(test_engine, admin_client,
                                                                        monkeypatch):
    from app.services import assistant_llm

    tag = uuid.uuid4().hex[:6]
    await _orders(test_engine, admin_client, tag,
                  [("Calc", "200", _at(2099, 9, 10)), ("Calc", "150", _at(2099, 10, 10))])

    async def fake_plan(schema, message, context=None, retry_error=None, history=None):
        return {"kind": "query", "usage": {}, "query": {
            "entity": "purchase_order", "metrics": ["amount"], "group_by": ["created_at:month"],
            "where": [{"field": "number", "op": "like", "value": f"PO-CALC-{tag}"}],
            "period": {"from": "2099-09-01", "to": "2099-10-31"}}}

    seen = {}

    async def fake_narrate(message, query, result):
        seen.update(result)
        return {"text": "ok", "usage": {}}

    monkeypatch.setattr(assistant_llm, "plan", fake_plan)
    monkeypatch.setattr(assistant_llm, "narrate", fake_narrate)
    r = await admin_client.post(CHAT, json={"message": "2099年10月和2099年9月相比采购额变化多少？"})
    assert r.status_code == 200, r.text
    assert seen["period_comparison"][0]["change"] == "-50.00"
    assert seen["period_comparison"][0]["change_pct"] == "-25.0"
    assert "-25.0%" in r.json()["answer"]


async def test_shares_are_worked_out_by_code(test_engine, admin_client, monkeypatch):
    from app.services import assistant_llm

    tag = uuid.uuid4().hex[:6]
    await _orders(test_engine, admin_client, tag,
                  [("Alpha", "300", _at(2099, 5, 1)), ("Beta", "100", _at(2099, 5, 2))])

    async def fake_plan(schema, message, context=None, retry_error=None, history=None):
        return {"kind": "query", "usage": {}, "query": {
            "entity": "purchase_order", "metrics": ["amount"], "group_by": ["vendor_name"],
            "where": [{"field": "number", "op": "like", "value": f"PO-CALC-{tag}"}],
            "period": {"from": "2099-05-01", "to": "2099-05-31"}}}

    async def fake_narrate(message, query, result):
        return {"text": f"Alpha {tag} 约占 80%。", "usage": {}}

    monkeypatch.setattr(assistant_llm, "plan", fake_plan)
    monkeypatch.setattr(assistant_llm, "narrate", fake_narrate)
    r = await admin_client.post(CHAT, json={"message": "2099年5月各供应商的采购额占比是多少？"})
    assert r.status_code == 200, r.text
    answer = r.json()["answer"]
    assert f"Alpha {tag} 75.0%（CAD 300.00 ÷ CAD 400.00）" in answer
    assert f"Beta {tag} 25.0%" in answer
    assert "80%" not in answer


# ── days overdue, counted by the database ────────────────────────────────────

async def test_days_overdue_is_counted_for_overdue_invoices_only(test_engine, admin_client):
    from datetime import timedelta

    from app.core.plant_time import plant_today
    from app.models.invoice import Invoice

    tag = uuid.uuid4().hex[:6]
    uid = _uid(admin_client)
    today = plant_today()
    async with async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)() as db:
        v = Vendor(code=f"V-{uuid.uuid4().hex[:6]}", name=f"Days {tag}", category="Services",
                   contact_name="A", contact_email="a@t.test")
        db.add(v)
        await db.flush()

        def inv(ref, due, status):
            return Invoice(internal_ref=f"INV-D-{tag}-{ref}", vendor_invoice_number=f"D{tag}{ref}",
                           vendor_id=v.id, vendor_name=v.name, amount=Decimal("10"),
                           tax_amount=Decimal("0"), total_amount=Decimal("10"),
                           invoice_date=today - timedelta(days=40), due_date=due,
                           line_items=[], uploaded_by=uid, status=status)
        db.add_all([inv("late", today - timedelta(days=12), "matched"),
                    inv("paid", today - timedelta(days=12), "paid"),
                    inv("ahead", today + timedelta(days=5), "matched")])
        await db.commit()
    r = await admin_client.post("/api/v1/assistant/query", json={
        "entity": "invoice", "select": ["internal_ref", "days_overdue"],
        "where": [{"field": "internal_ref", "op": "like", "value": f"INV-D-{tag}"}]})
    assert r.status_code == 200, r.text
    got = {row["internal_ref"].rsplit("-", 1)[1]: row["days_overdue"] for row in r.json()["rows"]}
    assert got == {"late": 12, "paid": None, "ahead": None}
