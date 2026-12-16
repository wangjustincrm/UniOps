"""Calculation batch 1, purchasing (PRD draft AST-063, decided by Cassie 2026-12-02).

Counts and sums the database works out (value still to receive, days past the
expected delivery, delivery against the date needed, first and latest receipt,
share of an agreement's ceiling used, an agreement period's invoice against its
expected amount), a PO's progress (received, invoiced, paid — each only as far as
the asker may see it), and the supplier on-time rate with the late POs listed.
"""
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from jose import jwt
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.core.plant_time import plant_today
from app.models.agreement import PurchaseAgreement
from app.models.gr import GoodsReceipt
from app.models.pa import PaymentApplication
from app.models.pa_po_link import PaPoLink
from app.models.po import PoLineItem, PurchaseOrder
from app.models.pr import PurchaseRequest
from app.models.vendor import Vendor

QUERY = "/api/v1/assistant/query"
CHAT = "/api/v1/assistant/chat"


def _uid(client) -> uuid.UUID:
    token = client.headers["Authorization"].split()[1]
    return uuid.UUID(jwt.decode(token, settings.JWT_SECRET_KEY,
                                algorithms=[settings.JWT_ALGORITHM])["sub"])


def _factory(test_engine):
    return async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)


def _at(d: date) -> datetime:
    return datetime(d.year, d.month, d.day, 15, tzinfo=timezone.utc)


async def _vendor(db, tag):
    v = Vendor(code=f"V-{uuid.uuid4().hex[:6]}", name=f"Calc1 {tag}", category="Services",
               contact_name="A", contact_email="a@t.test")
    db.add(v)
    await db.flush()
    return v


async def _po(db, v, uid, number, *, status="issued", expected=None, qty="10", price="5",
              received="0", pr_id=None, type_=2):
    total = Decimal(qty) * Decimal(price)
    po = PurchaseOrder(number=number, title="t", type=type_, vendor_id=v.id, vendor_name=v.name,
                       subtotal=total, tax_amount=Decimal("0"), total=total, status=status,
                       expected_delivery=expected, pr_id=pr_id, created_by=uid)
    db.add(po)
    await db.flush()
    db.add(PoLineItem(po_id=po.id, description="widget", qty=Decimal(qty), unit="pcs",
                      unit_price=Decimal(price), line_total=total, received_qty=Decimal(received)))
    await db.flush()
    return po


def _gr(po, v, uid, number, when, status="collected"):
    return GoodsReceipt(number=number, title="r", po_id=po.id, po_number=po.number, vendor_id=v.id,
                        vendor_name=v.name, gr_type="physical", procurement_type=2, status=status,
                        created_by=uid, received_at=_at(when))


# ── fields the database works out ────────────────────────────────────────────

async def test_po_and_line_fields(test_engine, admin_client):
    tag, uid, today = uuid.uuid4().hex[:6], _uid(admin_client), plant_today()
    async with _factory(test_engine)() as db:
        v = await _vendor(db, tag)
        pr = PurchaseRequest(number=f"PR-2099{tag[:4]}-0001", title="t", type=2, status="approved",
                             amount=Decimal("50"), created_by=uid, required_by=today - timedelta(days=8))
        db.add(pr)
        await db.flush()
        po = await _po(db, v, uid, f"PO-C1{tag}-01", status="partially_received",
                       expected=today - timedelta(days=5), received="4", pr_id=pr.id)
        db.add_all([_gr(po, v, uid, f"GR-C1{tag}-1", today - timedelta(days=20)),
                    _gr(po, v, uid, f"GR-C1{tag}-2", today - timedelta(days=12)),
                    _gr(po, v, uid, f"GR-C1{tag}-3", today - timedelta(days=2), status="cancelled")])
        await db.commit()
    r = await admin_client.post(QUERY, json={
        "entity": "purchase_order", "select": ["number", "days_past_delivery", "delivery_vs_required_days",
                                               "first_received_on", "last_received_on"],
        "where": [{"field": "number", "op": "eq", "value": f"PO-C1{tag}-01"}]})
    assert r.status_code == 200, r.text
    row = r.json()["rows"][0]
    assert row["days_past_delivery"] == 5
    assert row["delivery_vs_required_days"] == 3          # needed 8 days ago, due 5 days ago
    assert str(row["first_received_on"])[:10] == (today - timedelta(days=20)).isoformat()
    assert str(row["last_received_on"])[:10] == (today - timedelta(days=12)).isoformat()   # cancelled one not counted
    r = await admin_client.post(QUERY, json={
        "entity": "po_line", "metrics": ["value", "outstanding"],
        "where": [{"field": "order.number", "op": "eq", "value": f"PO-C1{tag}-01"}]})
    assert r.status_code == 200, r.text
    assert Decimal(r.json()["rows"][0]["outstanding"]) == Decimal("30.00")   # (10 - 4) × 5


async def test_agreement_used_share(test_engine, admin_client):
    tag, uid = uuid.uuid4().hex[:6], _uid(admin_client)
    async with _factory(test_engine)() as db:
        v = await _vendor(db, tag)
        db.add_all([
            PurchaseAgreement(number=f"AGR-C1{tag}-1", title="t", agreement_type="house_account",
                              vendor_id=v.id, vendor_name=v.name, valid_from=date(2026, 1, 1),
                              valid_to=date(2027, 12, 31), not_to_exceed=Decimal("1000"),
                              consumed_amount=Decimal("333.5"), created_by=uid, status="active"),
            PurchaseAgreement(number=f"AGR-C1{tag}-2", title="t", agreement_type="house_account",
                              vendor_id=v.id, vendor_name=v.name, valid_from=date(2026, 1, 1),
                              valid_to=date(2027, 12, 31), consumed_amount=Decimal("10"),
                              created_by=uid, status="active")])
        await db.commit()
        # The query side, as the Assistant's queries read it (the test database's
        # admin lacks the agreement view key, so not through the endpoint).
        from sqlalchemy import select
        rows = (await db.execute(select(PurchaseAgreement.number, PurchaseAgreement.used_pct).where(
            PurchaseAgreement.number.in_([f"AGR-C1{tag}-1", f"AGR-C1{tag}-2"])))).all()
    got = {n[-1]: p for n, p in rows}
    assert Decimal(str(got["1"])) == Decimal("33.4")      # 33.35 rounded half up
    assert got["2"] is None                               # no ceiling, no share


def test_the_ceiling_sentence_carries_the_share():
    from app.services import answer_facts

    en, zh = answer_facts.agreement_ceiling_sentences([{
        "number": "AGR-1", "currency": "CAD", "not_to_exceed": "1000", "consumed_amount": "333.5",
        "remaining_amount": "666.5", "used_pct": "33.4"}])
    assert "33.4% used" in en[0] and "使用率 33.4%" in zh[0]


# ── PO progress ──────────────────────────────────────────────────────────────

async def _progress_world(test_engine, client, tag):
    uid = _uid(client)
    async with _factory(test_engine)() as db:
        v = await _vendor(db, tag)
        po = await _po(db, v, uid, f"PO-P1{tag}-01", received="4")          # 50.00, 20.00 received
        other = await _po(db, v, uid, f"PO-P1{tag}-02")
        own = PaymentApplication(pa_number=f"PA-P1{tag}-1", title="t", vendor_id=v.id, vendor_name=v.name,
                                 po_id=po.id, subtotal=Decimal("10"), payment_amount=Decimal("10"),
                                 created_by=uid, status="processed")
        shared = PaymentApplication(pa_number=f"PA-P1{tag}-2", title="t", vendor_id=v.id, vendor_name=v.name,
                                    po_id=po.id, subtotal=Decimal("7"), payment_amount=Decimal("7"),
                                    created_by=uid, status="processed")
        db.add_all([own, shared])
        await db.flush()
        db.add(PaPoLink(pa_id=shared.id, po_id=other.id, po_number=other.number))
        await db.commit()
    return f"PO-P1{tag}-01"


async def test_progress_each_part_as_far_as_the_asker_may_see(test_engine, admin_client):
    from app.services import po_match_view

    number = await _progress_world(test_engine, admin_client, uuid.uuid4().hex[:6])
    full = {"perms": {"view_po": True, "view_invoice": True, "view_pa": True, "view_gr": True},
            "po_subq": None, "gr_po_subq": None, "restrict": False}
    async with _factory(test_engine)() as db:
        seen = await po_match_view.progress(db, full, number)
        no_inv = await po_match_view.progress(db, {**full, "perms": {**full["perms"], "view_invoice": False}}, number)
        no_pa = await po_match_view.progress(db, {**full, "perms": {**full["perms"], "view_pa": False}}, number)
    assert Decimal(seen["received_value"]) == Decimal("20.00")
    assert seen["invoiced"] is not None and Decimal(seen["payments"]["paid_total"]) == Decimal("10")
    assert [p["pa_number"][-1] for p in seen["payments"]["paid_with_other_pos"]] == ["2"]
    assert no_inv["invoiced"] is None and no_inv["payments"] is not None
    assert no_pa["payments"] is None and no_pa["invoiced"] is not None


def test_progress_sentences():
    from app.services import answer_facts

    en, zh = answer_facts.po_progress_sentences({
        "po_number": "PO-1", "currency": "CAD", "status": "partially_received",
        "po_pre_tax": "50.00", "po_total": "50.00", "lines_value": "50.00", "received_value": "20.00",
        "invoiced": None,
        "payments": {"paid_for_this_po": [{"pa_number": "PA-1", "amount": "10", "currency": "CAD"}],
                     "paid_with_other_pos": [{"pa_number": "PA-2", "amount": "7", "currency": "CAD"}],
                     "paid_total": "10"}})
    assert "已收货 20.00 / 订购 50.00（40.0%）" in zh
    assert "发票：你没有查看发票的权限，不显示" in zh
    assert "已付款 10.00（占 PO 含税的 20.0%），付款申请 PA-1" in zh
    assert "PA-2 同时付了其他 PO" in zh
    assert "received 20.00 of 50.00 ordered (40.0%)" in en


# ── supplier on-time rate ────────────────────────────────────────────────────

async def test_on_time_rate_and_the_late_ones(test_engine, admin_client, monkeypatch):
    from app.services import assistant_llm

    tag, uid, today = uuid.uuid4().hex[:6], _uid(admin_client), plant_today()
    async with _factory(test_engine)() as db:
        v = await _vendor(db, tag)
        a = await _po(db, v, uid, f"PO-T1{tag}-A", status="fully_received",
                      expected=today - timedelta(days=30), received="10")
        b = await _po(db, v, uid, f"PO-T1{tag}-B", status="fully_received",
                      expected=today - timedelta(days=30), received="10")
        c = await _po(db, v, uid, f"PO-T1{tag}-C", status="partially_received",
                      expected=today - timedelta(days=10), received="4")
        await _po(db, v, uid, f"PO-T1{tag}-D", status="issued", expected=None)                  # no date
        await _po(db, v, uid, f"PO-T1{tag}-E", status="issued", expected=today + timedelta(days=5))  # not due
        await _po(db, v, uid, f"PO-T1{tag}-S", status="issued", expected=today - timedelta(days=40),
                  type_=4)                                                                        # service
        db.add_all([_gr(a, v, uid, f"GR-T1{tag}-A", today - timedelta(days=31)),
                    _gr(b, v, uid, f"GR-T1{tag}-B1", today - timedelta(days=33)),
                    _gr(b, v, uid, f"GR-T1{tag}-B2", today - timedelta(days=27)),
                    _gr(c, v, uid, f"GR-T1{tag}-C", today - timedelta(days=12))])
        await db.commit()

    async def fake_plan(schema, message, context=None, retry_error=None, history=None):
        return {"kind": "query", "usage": {}, "query": {
            "entity": "purchase_order", "select": ["number"],
            "where": [{"field": "vendor_name", "op": "eq", "value": f"Calc1 {tag}"}]}}

    async def fake_narrate(message, query, result):
        return {"text": "准时率大约 70%。", "usage": {}}

    monkeypatch.setattr(assistant_llm, "plan", fake_plan)
    monkeypatch.setattr(assistant_llm, "narrate", fake_narrate)
    r = await admin_client.post(CHAT, json={"message": f"供应商 Calc1 {tag} 的准时交货率是多少？"})
    assert r.status_code == 200, r.text
    a_ = r.json()["answer"]
    assert "3 张 PO 中 1 张按预计交期收齐（1 ÷ 3 = 33.3%）" in a_
    assert "晚交：2 张，平均晚 6.5 天" in a_                       # B 3 days, C 10 days
    assert "未计入：1 张没有预计交期，1 张还没到交期" in a_
    assert f"PO-T1{tag}-C" in a_ and "还没收齐，已过交期 10 天；还缺 30.00（已收 40.0%）" in a_.replace("CAD 30.00", "30.00")
    assert f"PO-T1{tag}-B" in a_ and "晚了 3 天" in a_
    assert f"PO-T1{tag}-S" not in a_ and "70%" not in a_


async def test_agreement_period_invoice_against_expected(test_engine, admin_client):
    from sqlalchemy import select

    from app.models.agreement_schedule import AgreementPaymentSchedule
    from app.models.invoice import Invoice

    tag, uid = uuid.uuid4().hex[:6], _uid(admin_client)
    async with _factory(test_engine)() as db:
        v = await _vendor(db, tag)
        agr = PurchaseAgreement(number=f"AGR-P2{tag}", title="t", agreement_type="house_account",
                                vendor_id=v.id, vendor_name=v.name, valid_from=date(2026, 1, 1),
                                valid_to=date(2027, 12, 31), created_by=uid, status="active")
        db.add(agr)
        await db.flush()
        inv = Invoice(internal_ref=f"INV-P2{tag}", vendor_invoice_number=f"P2{tag}", vendor_id=v.id,
                      vendor_name=v.name, amount=Decimal("1080.00"), tax_amount=Decimal("0"),
                      total_amount=Decimal("1080.00"), invoice_date=date(2026, 10, 1),
                      due_date=date(2026, 11, 1), line_items=[], uploaded_by=uid, status="matched")
        db.add(inv)
        await db.flush()
        billed = AgreementPaymentSchedule(agreement_id=agr.id, schedule_type="period", sequence=1,
                                          expected_amount=Decimal("1000.00"), status="received",
                                          invoice_id=inv.id)
        waiting = AgreementPaymentSchedule(agreement_id=agr.id, schedule_type="period", sequence=2,
                                           expected_amount=Decimal("1000.00"), status="overdue")
        db.add_all([billed, waiting])
        await db.commit()
        rows = (await db.execute(select(
            AgreementPaymentSchedule.sequence, AgreementPaymentSchedule.invoiced_amount,
            AgreementPaymentSchedule.amount_difference).where(
            AgreementPaymentSchedule.agreement_id == agr.id).order_by(AgreementPaymentSchedule.sequence))).all()
    assert rows[0][1] == Decimal("1080.00") and rows[0][2] == Decimal("80.00")   # billed 80 more
    assert rows[1][1] is None and rows[1][2] is None                            # no invoice yet
