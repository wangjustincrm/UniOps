"""A prepayment deducted on a settlement PA comes off the invoice's AP
outstanding, and prepaid orders invoiced in full raise an AP task.

The figures are production's (2026-12-31): PO-L37-2611-01, 14,500.00 before
tax, prepaid 7,612.50; invoice WS1111.S 15,790.00 settled for 8,177.50, while
the provisional WS1111 (15,225.00) it replaced was still open.
"""
import uuid
from datetime import date
from decimal import Decimal as D

import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from app.crud import ap_invoice as ap_crud
from app.db.base import get_db
from app.main import app
from app.models.mirrors import Invoice, PurchaseOrder, Task
from app.models.pa import PaymentApplication
from app.services import ap_prepayment as svc
from app.services import nc_push
from tests.test_payment_reverse import _doc, _execute, _h, _reverse

AP = "/finance/v1/ap"
VENDOR = uuid.uuid4()


@pytest_asyncio.fixture
async def client(db_session):
    async def _override():
        yield db_session
    app.dependency_overrides[get_db] = _override
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c
    app.dependency_overrides.clear()


async def _po(db, number="PO-L37-2611-01", subtotal="14500.00"):
    po = PurchaseOrder(number=number, title="Swaddles", subtotal=D(subtotal), currency="CAD")
    db.add(po)
    await db.flush()
    return po


def _payload(inv, **kw):
    return {**dict(source_ref=inv.internal_ref, vendor_id=VENDOR, vendor_name="Lolli 37",
                   vendor_invoice_number=inv.vendor_invoice_number, amount=str(inv.amount),
                   tax_amount=str(inv.tax_amount), total_amount=str(inv.total_amount),
                   currency="CAD", invoice_date=inv.invoice_date, due_date=inv.due_date,
                   status="posted", source_status="matched", po_id=inv.po_id, po_number="PO"), **kw}


async def _inv(db, po, no="WS1111.S", amount="15000.00", tax="790.00"):
    inv = Invoice(internal_ref=f"INV-{uuid.uuid4().hex[:8]}", vendor_invoice_number=no,
                  vendor_id=VENDOR, vendor_name="Lolli 37", amount=D(amount), tax_amount=D(tax),
                  total_amount=D(amount) + D(tax), currency="CAD", invoice_date=date(2026, 12, 10),
                  due_date=date(2026, 12, 12), status="matched", po_id=po.id)
    db.add(inv)
    await db.flush()
    ap = await ap_crud.upsert(db, source="epms", source_invoice_id=inv.id,
                              payload=_payload(inv), tax_lines=[])
    return inv, ap


async def _pa(db, po, kind, amount, invoices=(), status="approved", prepay=None, applied=None):
    pa = PaymentApplication(
        pa_number=f"PA-{uuid.uuid4().hex[:8]}", title="t", pa_type=kind, status=status,
        po_id=po.id, po_number=po.number, vendor_id=VENDOR, vendor_name="Lolli 37",
        invoice_ids=[str(i.id) for i in invoices], payment_amount=D(amount), currency="CAD",
        prepayment_pa_id=prepay.id if prepay else None,
        prepayment_applied=D(applied) if applied else None, created_by=uuid.uuid4())
    db.add(pa)
    await db.flush()
    return pa


async def _case(db, status="approved"):
    po = await _po(db)
    pre = await _pa(db, po, "prepayment", "7612.50", status="processed")
    inv, ap = await _inv(db, po)
    st = await _pa(db, po, "settlement", "8177.50", [inv], status, pre, "7612.50")
    return po, pre, inv, ap, st


def _out(ap):
    return ap.total_amount - ap.paid_amount


async def _tasks(db):
    return (await db.execute(text(
        "select title, description, priority, assigned_role, document_number, is_completed, notified_at "
        "from tasks where document_type = 'ap_prepayment' order by created_at"))).all()


# ── credit ───────────────────────────────────────────────────────────────────

def test_split_applied_fills_invoices_in_order():
    assert svc.split_applied(D("120"), ["a", "b", "c"], {"a": D("100"), "b": D("50"), "c": D("9")}) \
        == {"a": D("100"), "b": D("20")}


async def test_approved_settlement_leaves_the_net_outstanding(client, db_session):
    *_, ap, st = await _case(db_session)
    r = await client.post(f"{AP}/apply-prepayment", headers=_h("requester"), json={"pa_id": str(st.id)})
    assert r.status_code == 200 and r.json() == {"updated": 1}
    assert (_out(ap), ap.status) == (D("8177.50"), "partially_paid")
    # Aging nets it too, and asking again changes nothing.
    aging = (await client.get(f"{AP}/aging", headers=_h("ap_clerk"))).json()
    assert [r["total"] for r in aging] == ["8177.50"]
    r = await client.post(f"{AP}/apply-prepayment", headers=_h("requester"), json={"pa_id": str(st.id)})
    assert r.json() == {"updated": 0}


async def test_no_credit_before_approval_or_for_an_unpaid_prepayment(db_session):
    _, pre, inv, ap, st = await _case(db_session, status="in_review")
    assert await svc.recompute(db_session, [inv.id]) == 0
    assert (_out(ap), ap.status) == (D("15790.00"), "posted")
    st.status, pre.status = "approved", "approved"      # prepayment approved, never paid
    assert await svc.recompute(db_session, [inv.id]) == 0
    pre.status = "processed"
    assert await svc.recompute(db_session, [inv.id]) == 1


async def test_sweep_applies_a_missed_credit_and_takes_back_a_stale_one(db_session):
    *_, ap, st = await _case(db_session)
    assert (await svc.run(db_session))["credited"] == 1
    assert _out(ap) == D("8177.50")
    st.status = "cancelled"
    assert (await svc.run(db_session))["credited"] == 1
    assert (_out(ap), ap.status) == (D("15790.00"), "posted")


async def test_resync_from_epms_keeps_the_credit(db_session):
    _, _, inv, ap, _ = await _case(db_session)
    await svc.recompute(db_session, [inv.id])
    await ap_crud.upsert(db_session, source="epms", source_invoice_id=inv.id,
                         payload=_payload(inv, due_date=date(2026, 12, 20)), tax_lines=[])
    assert (_out(ap), ap.status, ap.due_date) == (D("8177.50"), "partially_paid", date(2026, 12, 20))


async def test_pay_then_reverse_returns_to_the_net(client, db_session):
    _, _, inv, ap, st = await _case(db_session)
    db_session.add(Task(document_type="pa", document_id=st.id, is_completed=False))
    await svc.recompute(db_session, [inv.id])
    bid, _ = await _execute(client, [_doc(st)])
    await db_session.refresh(ap)
    assert (ap.status, ap.paid_amount) == ("paid", D("15790.00"))
    r = await _reverse(client, bid)
    assert r.status_code == 200, r.text
    await db_session.refresh(ap)
    assert (_out(ap), ap.status) == (D("8177.50"), "partially_paid")
    await db_session.refresh(st)
    assert st.status == "approved"


async def test_push_to_nc_refused_with_a_deduction_only(db_session, monkeypatch):
    async def _yes(*_a):
        return True
    monkeypatch.setattr(nc_push, "_has_accrual", _yes)
    po, _, _, ap, st = await _case(db_session)

    async def why(row):
        try:
            await nc_push.plan_bill(db_session, row)
        except nc_push.PushRefused as e:
            return str(e)

    msg = await why(ap)
    assert st.pa_number in msg and "8177.50" in msg and "by hand" in msg
    ap.status = "paid"      # still wrong at the full amount once paid
    assert "prepayment" in await why(ap)
    st.status = "cancelled"
    await db_session.flush()
    assert "prepayment" not in (await why(ap) or "")


# ── alert ────────────────────────────────────────────────────────────────────

async def test_settled_order_with_one_invoice_is_quiet(db_session):
    await _case(db_session)
    assert await svc.findings(db_session) == []


async def test_replaced_invoice_left_open_is_flagged_until_voided(client, db_session):
    po, *_ = await _case(db_session)
    _, old = await _inv(db_session, po, "WS1111", "14500.00", "725.00")
    found = await svc.findings(db_session)
    assert [(f.kind, f.ap_ids) for f in found] == [(svc.OVER_INVOICED, [old.id])]
    assert "29,500.00 CAD" in found[0].message and "WS1111 (" in found[0].message

    assert (await svc.run(db_session))["raised"] == 1
    t = (await _tasks(db_session))[0]
    assert (t.assigned_role, t.priority, t.document_number) == ("ap_clerk", "urgent", po.number)
    again = await svc.run(db_session)
    assert (again["raised"], again["updated"], again["closed"]) == (0, 0, 0)

    items = (await client.get(f"{AP}/invoices", headers=_h("ap_clerk"))).json()["items"]
    flagged = {i["vendor_invoice_number"]: i["prepayment_alert"] for i in items}
    assert flagged["WS1111"]["urgent"] is True and flagged["WS1111.S"] is None

    old.status = "void"
    assert (await svc.run(db_session))["closed"] == 1
    assert [t.is_completed for t in await _tasks(db_session)] == [True]


async def test_partial_invoices_within_the_order_are_not_flagged(db_session):
    po = await _po(db_session)
    pre = await _pa(db_session, po, "prepayment", "7612.50", status="processed")
    a, _ = await _inv(db_session, po, "A", "10000.00", "0")
    await _inv(db_session, po, "B", "4500.00", "0")
    await _pa(db_session, po, "settlement", "2387.50", [a], "approved", pre, "7612.50")
    assert await svc.findings(db_session) == []


async def test_full_invoice_without_settlement_then_on_a_regular_pa(db_session):
    po = await _po(db_session)
    await _pa(db_session, po, "prepayment", "7612.50", status="processed")
    inv, ap = await _inv(db_session, po, "A", "14500.00", "725.00")
    await svc.run(db_session)
    await db_session.execute(text("update tasks set notified_at = now()"))
    assert [f.kind for f in await svc.findings(db_session)] == [svc.UNSETTLED]
    t = (await _tasks(db_session))[0]
    assert t.priority == "normal" and "Settlement PA" in t.description

    # A regular PA would pay it in full: urgent, same task, emailed again.
    reg = await _pa(db_session, po, "regular", "15225.00", [inv], "in_review")
    assert (await svc.run(db_session))["updated"] == 1
    t = (await _tasks(db_session))[0]
    assert t.priority == "urgent" and reg.pa_number in t.description and t.notified_at is None


async def test_no_alert_when_nothing_is_open_or_the_prepayment_is_unpaid(db_session):
    po = await _po(db_session)
    pre = await _pa(db_session, po, "prepayment", "7612.50", status="approved")
    _, ap = await _inv(db_session, po, "A", "14500.00", "725.00")
    assert await svc.findings(db_session) == []
    pre.status = "processed"
    await db_session.flush()
    assert len(await svc.findings(db_session)) == 1
    ap.status = "paid"
    await db_session.flush()
    assert await svc.findings(db_session) == []
