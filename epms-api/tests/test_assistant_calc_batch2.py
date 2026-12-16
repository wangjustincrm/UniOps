"""Calculation batch 2, finance and budget (PRD draft AST-064, decided by Cassie 2026-12-02).

Paid date, days to pay and paid against the due date of an invoice; a PO fee
invoice's type; invoice aging (EPMS invoices); freight totals kept apart by kind;
budget actual against the annual plan, the plan to date and the time gone, and
the variance ranking.
"""
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from jose import jwt
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.core.plant_time import plant_today
from app.models.invoice import Invoice
from app.models.invoice_fee_link import InvoiceFeeLink
from app.models.pa import PaymentApplication
from app.models.po import PurchaseOrder
from app.models.vendor import Vendor
from app.services import answer_facts

QUERY = "/api/v1/assistant/query"
CHAT = "/api/v1/assistant/chat"


def _uid(client) -> uuid.UUID:
    token = client.headers["Authorization"].split()[1]
    return uuid.UUID(jwt.decode(token, settings.JWT_SECRET_KEY,
                                algorithms=[settings.JWT_ALGORITHM])["sub"])


def _factory(test_engine):
    return async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)


async def _vendor(db, tag):
    v = Vendor(code=f"V-{uuid.uuid4().hex[:6]}", name=f"Calc2 {tag}", category="Services",
               contact_name="A", contact_email="a@t.test")
    db.add(v)
    await db.flush()
    return v


def _inv(v, uid, ref, *, total="100", invoice_date=date(2026, 10, 1), due=date(2026, 10, 31),
         status="matched", **kw):
    return Invoice(internal_ref=ref, vendor_invoice_number=ref, vendor_id=v.id, vendor_name=v.name,
                   amount=Decimal(total), tax_amount=Decimal("0"), total_amount=Decimal(total),
                   invoice_date=invoice_date, due_date=due, line_items=[], uploaded_by=uid,
                   status=status, **kw)


# ── fields the database works out ────────────────────────────────────────────

async def test_paid_date_days_to_pay_and_fee_type(test_engine, admin_client):
    tag, uid = uuid.uuid4().hex[:6], _uid(admin_client)
    async with _factory(test_engine)() as db:
        v = await _vendor(db, tag)
        paid = _inv(v, uid, f"INV-B2{tag}-P", status="paid")
        waiting = _inv(v, uid, f"INV-B2{tag}-W")
        fee = _inv(v, uid, f"INV-B2{tag}-F", match_route="direct")
        db.add_all([paid, waiting, fee])
        await db.flush()
        db.add(PaymentApplication(pa_number=f"PA-B2{tag}", title="t", vendor_id=v.id, vendor_name=v.name,
                                  subtotal=Decimal("100"), payment_amount=Decimal("100"), created_by=uid,
                                  status="processed", source="direct", invoice_ids=[str(paid.id)],
                                  paid_at=datetime(2026, 11, 5, tzinfo=timezone.utc)))
        po = PurchaseOrder(number=f"PO-B2{tag}-01", title="t", type=1, vendor_id=v.id, vendor_name=v.name,
                           subtotal=Decimal("1"), total=Decimal("1"), status="issued", created_by=uid)
        db.add(po)
        await db.flush()
        db.add(InvoiceFeeLink(invoice_id=fee.id, fee_type="freight", po_id=po.id))
        await db.commit()
    r = await admin_client.post(QUERY, json={
        "entity": "invoice", "select": ["internal_ref", "paid_on", "days_to_pay", "paid_vs_due_days", "fee_type"],
        "where": [{"field": "internal_ref", "op": "like", "value": f"INV-B2{tag}"}]})
    assert r.status_code == 200, r.text
    got = {x["internal_ref"][-1]: x for x in r.json()["rows"]}
    assert str(got["P"]["paid_on"])[:10] == "2026-11-05"
    assert got["P"]["days_to_pay"] == 35 and got["P"]["paid_vs_due_days"] == 5     # 5 days after due
    assert got["W"]["paid_on"] is None and got["W"]["days_to_pay"] is None
    assert got["F"]["fee_type"] == "freight" and got["P"]["fee_type"] is None


# ── aging ────────────────────────────────────────────────────────────────────

async def test_aging_buckets(test_engine, admin_client, monkeypatch):
    from app.services import assistant_llm

    tag, uid, today = uuid.uuid4().hex[:6], _uid(admin_client), plant_today()
    async with _factory(test_engine)() as db:
        v = await _vendor(db, tag)
        db.add_all([_inv(v, uid, f"INV-AG{tag}-{n}", total=t, due=today - timedelta(days=d))
                    for n, t, d in (("a", "10", 5), ("b", "20", 29), ("c", "40", 45), ("d", "80", 100))]
                   + [_inv(v, uid, f"INV-AG{tag}-x", total="999", due=today - timedelta(days=10), status="paid")])
        await db.commit()

    async def fake_plan(schema, message, context=None, retry_error=None, history=None):
        return {"kind": "query", "usage": {}, "query": {
            "entity": "invoice", "metrics": ["count"], "where": [
                {"field": "vendor_name", "op": "eq", "value": f"Calc2 {tag}"}]}}

    async def fake_narrate(message, query, result):
        return {"text": "大部分都在 30 天内。", "usage": {}}

    monkeypatch.setattr(assistant_llm, "plan", fake_plan)
    monkeypatch.setattr(assistant_llm, "narrate", fake_narrate)
    r = await admin_client.post(CHAT, json={"message": f"供应商 Calc2 {tag} 的逾期发票账龄分一下"})
    assert r.status_code == 200, r.text
    a = r.json()["answer"]
    assert "1–30 天：2 张，CAD 30.00；31–60 天：1 张，CAD 40.00；61–90 天：0 张，CAD 0.00；90+ 天：1 张，CAD 80.00；合计 4 张，CAD 150.00" in a
    assert "999" not in a                                    # a paid invoice is not overdue


# ── freight totals ───────────────────────────────────────────────────────────

async def test_freight_totals_kept_apart(test_engine, admin_client, monkeypatch):
    from app.services import assistant_llm

    tag, uid = uuid.uuid4().hex[:6], _uid(admin_client)
    async with _factory(test_engine)() as db:
        v = await _vendor(db, tag)
        courier = _inv(v, uid, f"INV-FR{tag}-c", total="55", match_route="freight")
        fr = _inv(v, uid, f"INV-FR{tag}-f", total="300", match_route="direct")
        cu = _inv(v, uid, f"INV-FR{tag}-u", total="120", match_route="direct")
        db.add_all([courier, fr, cu])
        po = PurchaseOrder(number=f"PO-FR{tag}-01", title="t", type=1, vendor_id=v.id, vendor_name=v.name,
                           subtotal=Decimal("1"), total=Decimal("1"), status="issued", created_by=uid)
        db.add(po)
        await db.flush()
        db.add_all([InvoiceFeeLink(invoice_id=fr.id, fee_type="freight", po_id=po.id),
                    InvoiceFeeLink(invoice_id=cu.id, fee_type="customs", po_id=po.id)])
        await db.commit()

    async def fake_plan(schema, message, context=None, retry_error=None, history=None):
        return {"kind": "query", "usage": {}, "query": {
            "entity": "invoice", "metrics": ["total"],
            "where": [{"field": "vendor_name", "op": "eq", "value": f"Calc2 {tag}"}]}}

    async def fake_narrate(message, query, result):
        return {"text": "运费一共约 475，占采购额 3%。", "usage": {}}

    monkeypatch.setattr(assistant_llm, "plan", fake_plan)
    monkeypatch.setattr(assistant_llm, "narrate", fake_narrate)
    r = await admin_client.post(CHAT, json={"message": f"供应商 Calc2 {tag} 的运费一共多少？"})
    assert r.status_code == 200, r.text
    a = r.json()["answer"]
    assert "快递运费：1 张，CAD 55.00；PO 运费发票：1 张，CAD 300.00；清关费：1 张，CAD 120.00" in a
    assert "3%" not in a


# ── budget against time and the ranking ──────────────────────────────────────

RESULT = {"allowed": True, "fiscal_year": 2026, "through_month": 9, "currency": "CAD",
          "totals": {"annual_plan": "1200.00", "plan_to_date": "900.00", "actual_to_date": "990.00",
                     "variance_vs_annual": "210.00", "variance_pct_vs_annual": "17.5"},
          "rows": [
              {"cost_center_code": "A", "plan_to_date": "100.00", "actual_to_date": "150.00",
               "variance_pct_vs_plan_to_date": "-50.0"},
              {"cost_center_code": "B", "plan_to_date": "500.00", "actual_to_date": "400.00",
               "variance_pct_vs_plan_to_date": "20.0"},
              {"cost_center_code": "C", "plan_to_date": "300.00", "actual_to_date": "440.00",
               "variance_pct_vs_plan_to_date": "-46.7"}]}


def test_budget_against_the_time_gone():
    en, zh, pcts = answer_facts.budget_execution_sentences(RESULT, "今年预算用了多少")
    assert "实际 990.00，占全年预算 1,200.00 的 82.5%，占到目前为止计划 900.00 的 110.0%；时间过去 9 ÷ 12 = 75.0%" in zh
    assert "Most over" not in en and set(pcts) == {Decimal("82.5"), Decimal("110.0"), Decimal("75.0")}


def test_budget_ranking():
    en, zh, _ = answer_facts.budget_execution_sentences(RESULT, "哪个成本中心超得最多？")
    assert zh.index("A 实际 150.00") < zh.index("C 实际 440.00")          # -50.0 before -46.7
    assert "结余最多：B 实际 400.00，计划 500.00（+20.0%）" in zh


# ── owed and falling due (EPMS invoices) ─────────────────────────────────────

async def _owed_world(test_engine, client, tag):
    uid, today = _uid(client), plant_today()
    async with _factory(test_engine)() as db:
        v = await _vendor(db, tag)
        db.add_all([
            _inv(v, uid, f"INV-OW{tag}-1", total="100", due=today + timedelta(days=2)),            # week 1
            _inv(v, uid, f"INV-OW{tag}-2", total="50", due=today + timedelta(days=9)),             # week 2
            _inv(v, uid, f"INV-OW{tag}-3", total="25", due=today - timedelta(days=3)),             # overdue
            _inv(v, uid, f"INV-OW{tag}-4", total="70", due=today + timedelta(days=3), status="partially_paid"),
            _inv(v, uid, f"INV-OW{tag}-5", total="999", due=today + timedelta(days=1), status="paid"),
            _inv(v, uid, f"INV-OW{tag}-6", total="888", due=today + timedelta(days=1), status="cancelled")])
        await db.commit()


def _plan_on_vendor(monkeypatch, tag, said="大概欠 1000。"):
    from app.services import assistant_llm

    async def fake_plan(schema, message, context=None, retry_error=None, history=None):
        return {"kind": "query", "usage": {}, "query": {
            "entity": "invoice", "metrics": ["total"],
            "where": [{"field": "vendor_name", "op": "eq", "value": f"Calc2 {tag}"}]}}

    async def fake_narrate(message, query, result):
        return {"text": said, "usage": {}}

    monkeypatch.setattr(assistant_llm, "plan", fake_plan)
    monkeypatch.setattr(assistant_llm, "narrate", fake_narrate)


async def test_what_is_still_owed(test_engine, admin_client, monkeypatch):
    tag = uuid.uuid4().hex[:6]
    await _owed_world(test_engine, admin_client, tag)
    _plan_on_vendor(monkeypatch, tag)
    r = await admin_client.post(CHAT, json={"message": f"我们还欠供应商 Calc2 {tag} 多少钱？"})
    assert r.status_code == 200, r.text
    a = r.json()["answer"]
    assert "未付（CAD）：3 张，含税 CAD 175.00" in a
    assert "另有部分付款（预付款已付）的 1 张，按发票全额 CAD 70.00" in a
    assert "999" not in a and "888" not in a


async def test_what_falls_due_week_by_week(test_engine, admin_client, monkeypatch):
    tag = uuid.uuid4().hex[:6]
    await _owed_world(test_engine, admin_client, tag)
    _plan_on_vendor(monkeypatch, tag, "下周大概要付 200。")
    r = await admin_client.post(CHAT, json={"message": f"供应商 Calc2 {tag} 接下来有哪些发票要到期？"})
    assert r.status_code == 200, r.text
    a = r.json()["answer"]
    assert "未付发票按到期日分周（CAD）：" in a
    assert "：1 张，CAD 100.00；" in a and "：1 张，CAD 50.00；" in a      # weeks 1 and 2
    assert "已经逾期的：1 张，CAD 25.00" in a
