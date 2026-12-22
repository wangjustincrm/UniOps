"""Payment batches (payment runs) + partial-payment invoice flip (Phase a A4)."""
import uuid
from datetime import date, datetime, timezone, timedelta
from decimal import Decimal

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from jose import jwt
from sqlalchemy import select

from app.core.plant_time import plant_now, plant_today
from app.core.config import settings
from app.db.base import get_db
from app.main import app
from app.models.mirrors import ExpenseClaim, Invoice
from app.models.pa import PaymentApplication
from app.models.payment import PaymentRecord


def _token(role="finance_manager"):
    return jwt.encode({"type": "access", "sub": str(uuid.uuid4()), "role": role,
                       "exp": datetime.now(timezone.utc) + timedelta(hours=1)},
                      settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


def _h(role="finance_manager"):
    return {"Authorization": f"Bearer {_token(role)}"}


@pytest_asyncio.fixture
async def client(db_session):
    async def _override_get_db():
        yield db_session
    app.dependency_overrides[get_db] = _override_get_db
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c
    app.dependency_overrides.clear()


def _pa(amount="100.00", status="approved", currency="CAD", po_id=None,
        pa_type="regular", invoice_ids=None, agreement_id=None) -> PaymentApplication:
    return PaymentApplication(
        pa_number=f"PA-{uuid.uuid4().hex[:8]}", title="t", pa_type=pa_type,
        status=status, po_id=po_id, po_number="PO-1" if po_id else None,
        agreement_id=agreement_id,
        vendor_id=uuid.uuid4(), vendor_name="ACME", invoice_ids=invoice_ids or [],
        payment_amount=Decimal(amount), currency=currency, created_by=uuid.uuid4(),
    )


def _claim(amount="100.00", status="approved", currency="CAD", claim_type="EXP",
           submitted_at=None) -> ExpenseClaim:
    return ExpenseClaim(
        claim_number=f"{claim_type}-{uuid.uuid4().hex[:8]}", claim_type=claim_type, status=status,
        submitted_at=submitted_at,
        employee_id=uuid.uuid4(), employee_name="Jane Doe", currency=currency,
        total_amount=Decimal(amount), tax_amount=Decimal("0"), net_amount=Decimal(amount),
    )


# ── payment batches ─────────────────────────────────────────────────────────────

async def test_due_lists_approved_pas(client, db_session):
    db_session.add_all([_pa("100.00"), _pa("50.00", status="draft")])
    await db_session.flush()
    r = await client.get("/finance/v1/payments/due", headers=_h())
    assert r.status_code == 200
    assert all(row["doc_number"] for row in r.json())
    assert len(r.json()) >= 1 and all(Decimal(row["amount"]) > 0 for row in r.json())


async def test_due_classifies_agreement_pa_as_pa_not_pa_dir(client, db_session):
    """Same NEW-1 fix, list_due's row-level doc_kind (payment_batch.py's other
    site using the same is_direct discriminator)."""
    pa = _pa("75.00", po_id=None, agreement_id=uuid.uuid4())
    db_session.add(pa)
    await db_session.flush()

    rows = (await client.get("/finance/v1/payments/due", headers=_h())).json()
    row = next(r for r in rows if r["doc_id"] == str(pa.id))
    assert row["doc_kind"] == "pa"


async def test_due_classifies_freight_pa_as_pa_with_source(client, db_session):
    """A Freight PA has no PO and no agreement either — it must still be paid as
    an EPMS `pa` (so the executor writes the EPMS invoice back to paid), and the
    row says it is freight so the batch page can label it."""
    freight = _pa("86.82", po_id=None)
    freight.source = "freight"
    direct = _pa("10.00", po_id=None)          # OA Direct PA: source left at its default
    db_session.add_all([freight, direct])
    await db_session.flush()
    assert freight.is_direct is False and direct.is_direct is True

    rows = (await client.get("/finance/v1/payments/due", headers=_h())).json()
    f = next(r for r in rows if r["doc_id"] == str(freight.id))
    d = next(r for r in rows if r["doc_id"] == str(direct.id))
    assert (f["doc_kind"], f["pa_source"]) == ("pa", "freight")
    assert d["doc_kind"] == "pa_dir"


async def test_due_classifies_epms_direct_pa_as_pa_with_source(client, db_session):
    """EPMS's Direct PA (source='direct', epms dp01_direct_pa) pays EPMS
    invoices: it is a `pa` (the executor writes them back to paid), not OA's
    pa_dir — which is now source 'oa_direct'."""
    epms_direct = _pa("1130.00", po_id=None)
    epms_direct.source = "direct"
    oa_direct = _pa("10.00", po_id=None)
    oa_direct.source = "oa_direct"
    db_session.add_all([epms_direct, oa_direct])
    await db_session.flush()
    assert epms_direct.is_direct is False and oa_direct.is_direct is True

    rows = (await client.get("/finance/v1/payments/due", headers=_h())).json()
    e = next(r for r in rows if r["doc_id"] == str(epms_direct.id))
    o = next(r for r in rows if r["doc_id"] == str(oa_direct.id))
    assert (e["doc_kind"], e["pa_source"]) == ("pa", "direct")
    assert o["doc_kind"] == "pa_dir"


async def test_due_surfaces_vendor_invoice_number(client, db_session):
    """A PA's linked invoice(s) surface as vendor_inv_no in the due list;
    multiple invoices join, and PAs/claims without invoices show blank."""
    inv1 = Invoice(
        internal_ref=f"INV-{uuid.uuid4().hex[:8]}", vendor_invoice_number="VINV-001",
        vendor_id=uuid.uuid4(), vendor_name="ACME", amount=Decimal("100"),
        tax_amount=Decimal("0"), total_amount=Decimal("100"), currency="CAD",
        invoice_date=date(2026, 6, 1), due_date=date(2026, 7, 1), status="matched")
    inv2 = Invoice(
        internal_ref=f"INV-{uuid.uuid4().hex[:8]}", vendor_invoice_number="VINV-002",
        vendor_id=uuid.uuid4(), vendor_name="ACME", amount=Decimal("100"),
        tax_amount=Decimal("0"), total_amount=Decimal("100"), currency="CAD",
        invoice_date=date(2026, 6, 1), due_date=date(2026, 7, 1), status="matched")
    db_session.add_all([inv1, inv2])
    await db_session.flush()
    pa = _pa("300.00", po_id=uuid.uuid4(), invoice_ids=[str(inv1.id), str(inv2.id)])
    bare = _pa("50.00")  # no invoices
    db_session.add_all([pa, bare])
    await db_session.flush()

    rows = (await client.get("/finance/v1/payments/due", headers=_h())).json()
    by_num = {r["doc_number"]: r for r in rows}
    assert by_num[pa.pa_number]["vendor_inv_no"] == "VINV-001, VINV-002"
    assert by_num[bare.pa_number]["vendor_inv_no"] == ""


async def test_due_carries_invoice_links_and_earliest_due_date(client, db_session):
    """Each PA row lists its epms invoices (id + number, for the detail link)
    and the earliest of their due dates; PAs without invoices and claims get
    no links and no due date."""
    def _inv(no, due):
        return Invoice(
            internal_ref=f"INV-{uuid.uuid4().hex[:8]}", vendor_invoice_number=no,
            vendor_id=uuid.uuid4(), vendor_name="ACME", amount=Decimal("100"),
            tax_amount=Decimal("0"), total_amount=Decimal("100"), currency="CAD",
            invoice_date=date(2026, 6, 1), due_date=due, status="matched")
    late, early = _inv("VINV-L", date(2026, 7, 8)), _inv("VINV-E", date(2026, 7, 3))
    db_session.add_all([late, early])
    await db_session.flush()
    pa = _pa("200.00", po_id=uuid.uuid4(), invoice_ids=[str(late.id), str(early.id)])
    bare = _pa("50.00")
    claim = _claim("30.00")
    db_session.add_all([pa, bare, claim])
    await db_session.flush()

    rows = (await client.get("/finance/v1/payments/due", headers=_h())).json()
    by_num = {r["doc_number"]: r for r in rows}
    row = by_num[pa.pa_number]
    assert [(i["id"], i["number"]) for i in row["invoices"]] == [
        (str(late.id), "VINV-L"), (str(early.id), "VINV-E")]
    assert row["due_date"] == "2026-07-03"
    assert by_num[bare.pa_number]["invoices"] == []
    assert by_num[bare.pa_number]["due_date"] is None
    assert by_num[claim.claim_number]["invoices"] == []
    assert by_num[claim.claim_number]["due_date"] is None


async def test_batch_detail_surfaces_vendor_invoice_number(client, db_session):
    """Batch detail lines resolve each PA line's vendor invoice number(s)."""
    inv = Invoice(
        internal_ref=f"INV-{uuid.uuid4().hex[:8]}", vendor_invoice_number="VINV-042",
        vendor_id=uuid.uuid4(), vendor_name="ACME", amount=Decimal("100"),
        tax_amount=Decimal("0"), total_amount=Decimal("100"), currency="CAD",
        invoice_date=date(2026, 6, 1), due_date=date(2026, 7, 1), status="matched")
    db_session.add(inv)
    await db_session.flush()
    pa = _pa("100.00", po_id=uuid.uuid4(), invoice_ids=[str(inv.id)])
    db_session.add(pa)
    await db_session.flush()

    r = await client.post("/finance/v1/payments/batches", headers=_h(),
                          json={"docs": [{"doc_kind": "pa", "doc_id": str(pa.id)}]})
    assert r.status_code == 201, r.text
    batch_id = r.json()["id"]

    detail = (await client.get(f"/finance/v1/payments/batches/{batch_id}", headers=_h())).json()
    assert detail["lines"][0]["vendor_inv_no"] == "VINV-042"


async def test_create_batch_classifies_agreement_pa_as_pa_not_pa_dir(client, db_session):
    """Code review NEW-1: create_batch's line-level doc_kind used to be
    'pa_dir' whenever po_id was NULL, misclassifying an agreement PA (po_id
    NULL, agreement_id set) as an OA Direct PA. Fixed via
    PaymentApplication.is_direct (po_id AND agreement_id both NULL)."""
    pa = _pa("250.00", po_id=None, agreement_id=uuid.uuid4())
    db_session.add(pa)
    await db_session.flush()

    r = await client.post("/finance/v1/payments/batches", headers=_h(),
                          json={"docs": [{"doc_kind": "pa", "doc_id": str(pa.id)}]})
    assert r.status_code == 201, r.text

    from app.models.payment_batch import PaymentBatchLine
    line = (await db_session.execute(
        select(PaymentBatchLine).where(PaymentBatchLine.doc_id == pa.id)
    )).scalar_one()
    assert line.doc_kind == "pa"


async def test_create_and_execute_batch(client, db_session):
    a, b = _pa("100.00"), _pa("200.00")
    db_session.add_all([a, b])
    await db_session.flush()

    r = await client.post("/finance/v1/payments/batches", headers=_h(),
                          json={"docs": [{"doc_kind": "pa_dir", "doc_id": str(a.id)},
                                         {"doc_kind": "pa_dir", "doc_id": str(b.id)}]})
    assert r.status_code == 201, r.text
    batch = r.json()
    assert batch["total"] == "300.00" and batch["status"] == "draft"

    r2 = await client.post(f"/finance/v1/payments/batches/{batch['id']}/execute",
                           headers=_h("payment_officer"))
    assert r2.status_code == 200, r2.text
    assert r2.json()["paid"] == 2 and r2.json()["failed"] == 0

    await db_session.refresh(a); await db_session.refresh(b)
    assert a.status == "processed" and b.status == "processed"
    recs = (await db_session.execute(
        select(PaymentRecord).where(PaymentRecord.doc_id.in_([a.id, b.id])))).scalars().all()
    assert len(recs) == 2 and all(r.batch_id is not None for r in recs)


async def test_create_batch_rejects_mixed_currency(client, db_session):
    a, b = _pa("100.00", currency="CAD"), _pa("100.00", currency="USD")
    db_session.add_all([a, b])
    await db_session.flush()
    r = await client.post("/finance/v1/payments/batches", headers=_h(),
                          json={"docs": [{"doc_kind": "pa_dir", "doc_id": str(a.id)},
                                         {"doc_kind": "pa_dir", "doc_id": str(b.id)}]})
    assert r.status_code == 409 and "single-currency" in r.json()["detail"]


async def test_batch_isolates_line_failure(client, db_session):
    """A closed period fails one line; the rest still pay (savepoint per line)."""
    from app.models.fiscal_period import FiscalPeriod
    good = _pa("100.00")
    db_session.add(good)
    await db_session.flush()
    r = await client.post("/finance/v1/payments/batches", headers=_h(),
                          json={"docs": [{"doc_kind": "pa_dir", "doc_id": str(good.id)}]})
    batch_id = r.json()["id"]

    # close the batch's period so execution fails for that line
    db_session.add(FiscalPeriod(period=plant_today().strftime("%Y-%m"), status="hard_closed"))
    await db_session.flush()

    r2 = await client.post(f"/finance/v1/payments/batches/{batch_id}/execute", headers=_h())
    assert r2.status_code == 200
    assert r2.json()["paid"] == 0 and r2.json()["failed"] == 1
    assert "closed" in r2.json()["lines"][0]["error"]


# ── A4b partial payment ──────────────────────────────────────────────────────────

async def test_prepayment_pa_leaves_invoice_partially_paid(client, db_session):
    inv = Invoice(
        internal_ref=f"INV-{uuid.uuid4().hex[:8]}", vendor_invoice_number="VI",
        vendor_id=uuid.uuid4(), vendor_name="ACME", amount=Decimal("1000.00"),
        tax_amount=Decimal("0"), total_amount=Decimal("1000.00"), currency="CAD",
        invoice_date=date(2026, 6, 1), due_date=date(2026, 7, 1), status="matched")
    db_session.add(inv)
    await db_session.flush()

    # 50% prepayment PA (PA-PO) referencing the invoice
    prepay = _pa("500.00", po_id=uuid.uuid4(), pa_type="prepayment",
                 invoice_ids=[str(inv.id)])
    db_session.add(prepay)
    await db_session.flush()
    r = await client.post("/finance/v1/payments/execute", headers=_h("payment_officer"),
                          json={"doc_kind": "pa", "doc_id": str(prepay.id)})
    assert r.status_code == 200, r.text
    await db_session.refresh(inv)
    assert inv.status == "partially_paid"

    # NOTE: the open-items view now reads finance-owned ap_invoices, while the
    # payment executor still flips the EPMS mirror Invoice. The mirror→ap_invoice
    # payment bridge is Plan 2; until then this PA's mirror invoice is not an
    # ap_invoice, so the open-items coupling assertion was removed here.

    # 50% balance PA closes it
    balance = _pa("500.00", po_id=prepay.po_id, pa_type="balance",
                  invoice_ids=[str(inv.id)])
    db_session.add(balance)
    await db_session.flush()
    r = await client.post("/finance/v1/payments/execute", headers=_h("payment_officer"),
                          json={"doc_kind": "pa", "doc_id": str(balance.id)})
    assert r.status_code == 200, r.text
    await db_session.refresh(inv)
    assert inv.status == "paid"


# ── claims in payment batches ────────────────────────────────────────────────────

async def test_due_includes_approved_claims(client, db_session):
    db_session.add_all([_pa("100.00"), _claim("75.00")])
    await db_session.flush()
    r = await client.get("/finance/v1/payments/due", headers=_h())
    assert r.status_code == 200
    rows = r.json()
    claim_rows = [x for x in rows if x["doc_kind"] == "expense_claim"]
    assert len(claim_rows) == 1
    assert claim_rows[0]["payee"] == "Jane Doe"
    assert all("payee" in x for x in rows)


async def test_due_claim_row_carries_type_and_submitted_at(client, db_session):
    when = datetime(2026, 10, 9, 15, 0, tzinfo=timezone.utc)
    db_session.add(_claim("2824.99", submitted_at=when))
    await db_session.flush()
    rows = (await client.get("/finance/v1/payments/due", headers=_h())).json()
    claim_rows = [x for x in rows if x["doc_kind"] == "expense_claim"]
    assert len(claim_rows) == 1
    assert claim_rows[0]["claim_type"] == "EXP"
    assert claim_rows[0]["submitted_at"].startswith("2026-10-09")


async def test_due_excludes_approved_travel_application(client, db_session):
    """An approved TRA (total 0) is a pre-trip approval, not money owed."""
    tra, exp = _claim("0.00", claim_type="TRA"), _claim("50.00")
    db_session.add_all([tra, exp])
    await db_session.flush()
    rows = (await client.get("/finance/v1/payments/due", headers=_h())).json()
    ids = {x["doc_id"] for x in rows}
    assert str(tra.id) not in ids
    assert str(exp.id) in ids


async def test_create_batch_rejects_travel_application(client, db_session):
    tra = _claim("0.00", claim_type="TRA")
    db_session.add(tra)
    await db_session.flush()
    r = await client.post("/finance/v1/payments/batches", headers=_h(),
                          json={"docs": [{"doc_kind": "expense_claim", "doc_id": str(tra.id)}]})
    assert r.status_code == 409, r.text
    assert "Travel Applications are not payable" in r.json()["detail"]
    await db_session.refresh(tra)
    assert tra.status == "approved"


async def test_batch_with_claim_executes_and_flips_status(client, db_session):
    pa, claim = _pa("100.00"), _claim("75.00")
    db_session.add_all([pa, claim])
    await db_session.flush()

    r = await client.post("/finance/v1/payments/batches", headers=_h(),
                          json={"docs": [{"doc_kind": "pa_dir", "doc_id": str(pa.id)},
                                         {"doc_kind": "expense_claim", "doc_id": str(claim.id)}]})
    assert r.status_code == 201, r.text
    assert r.json()["total"] == "175.00"

    r2 = await client.post(f"/finance/v1/payments/batches/{r.json()['id']}/execute",
                           headers=_h("payment_officer"))
    assert r2.status_code == 200, r2.text
    assert r2.json()["paid"] == 2 and r2.json()["failed"] == 0

    await db_session.refresh(pa); await db_session.refresh(claim)
    assert pa.status == "processed"
    assert claim.status == "paid"


# ── ISS-0163: cancel a draft, mark documents already in a draft ─────────────────

async def _draft(client, *pas, role="finance_manager"):
    r = await client.post("/finance/v1/payments/batches", headers=_h(role),
                          json={"docs": [{"doc_kind": "pa", "doc_id": str(p.id)} for p in pas]})
    assert r.status_code == 201, r.text
    return r.json()


async def test_due_marks_a_pa_already_in_a_draft_batch(client, db_session):
    a, b = _pa("100.00"), _pa("50.00")
    db_session.add_all([a, b])
    await db_session.flush()
    batch = await _draft(client, a)

    rows = {r["doc_id"]: r for r in (await client.get(
        "/finance/v1/payments/due", headers=_h())).json()}
    assert rows[str(a.id)]["in_draft_batches"] == [batch["batch_number"]]
    assert rows[str(b.id)]["in_draft_batches"] == []

    # Still selectable into another batch (decision 2B) — it is only marked.
    second = await _draft(client, a)
    rows = {r["doc_id"]: r for r in (await client.get(
        "/finance/v1/payments/due", headers=_h())).json()}
    assert sorted(rows[str(a.id)]["in_draft_batches"]) == sorted(
        [batch["batch_number"], second["batch_number"]])


async def test_cancelling_a_draft_releases_its_documents(client, db_session):
    a = _pa("100.00")
    db_session.add(a)
    await db_session.flush()
    batch = await _draft(client, a)

    r = await client.post(f"/finance/v1/payments/batches/{batch['id']}/cancel",
                          headers=_h("payment_officer"))
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "cancelled"
    await db_session.refresh(a)
    assert a.status == "approved"
    rows = {r["doc_id"]: r for r in (await client.get(
        "/finance/v1/payments/due", headers=_h())).json()}
    assert rows[str(a.id)]["in_draft_batches"] == []

    # A cancelled (or executed) batch cannot be cancelled or executed again.
    r = await client.post(f"/finance/v1/payments/batches/{batch['id']}/cancel", headers=_h())
    assert r.status_code == 409
    r = await client.post(f"/finance/v1/payments/batches/{batch['id']}/execute", headers=_h())
    assert r.status_code == 409


async def test_cancel_needs_payment_authority(client, db_session):
    a = _pa("100.00")
    db_session.add(a)
    await db_session.flush()
    batch = await _draft(client, a)
    r = await client.post(f"/finance/v1/payments/batches/{batch['id']}/cancel",
                          headers=_h("requester"))
    assert r.status_code == 403
    r = await client.post(f"/finance/v1/payments/batches/{batch['id']}/cancel",
                          headers=_h("finance_manager"))
    assert r.status_code == 200, r.text


async def test_pa_in_two_drafts_is_paid_once(client, db_session):
    a = _pa("100.00")
    db_session.add(a)
    await db_session.flush()
    first, second = await _draft(client, a), await _draft(client, a)

    r = await client.post(f"/finance/v1/payments/batches/{first['id']}/execute",
                          headers=_h("payment_officer"))
    assert r.status_code == 200 and r.json()["paid"] == 1, r.text
    r = await client.post(f"/finance/v1/payments/batches/{second['id']}/execute",
                          headers=_h("payment_officer"))
    assert r.status_code == 200 and r.json()["paid"] == 0 and r.json()["failed"] == 1
    recs = (await db_session.execute(
        select(PaymentRecord).where(PaymentRecord.doc_id == a.id))).scalars().all()
    assert len(recs) == 1


async def test_a_paid_pa_edited_back_to_approved_is_not_paid_twice(client, db_session):
    """PA-20260930-0001 on the test site: paid, set back to approved in Data
    Maintenance, paid again. A completed payment record now refuses it."""
    a = _pa("116.24")
    db_session.add(a)
    await db_session.flush()
    first = await _draft(client, a)
    r = await client.post(f"/finance/v1/payments/batches/{first['id']}/execute",
                          headers=_h("payment_officer"))
    assert r.json()["paid"] == 1

    a.status = "approved"          # what the Data Maintenance edit did
    await db_session.flush()
    second = await _draft(client, a)
    r = await client.post(f"/finance/v1/payments/batches/{second['id']}/execute",
                          headers=_h("payment_officer"))
    assert r.json()["paid"] == 0 and r.json()["failed"] == 1
    assert "already paid" in r.json()["lines"][0]["error"]


# ── ISS-0415: the batch status follows its lines ────────────────────────────────

async def _run(client, batch):
    r = await client.post(f"/finance/v1/payments/batches/{batch['id']}/execute",
                          headers=_h("payment_officer"))
    assert r.status_code == 200, r.text
    return r.json()


async def _listed(client, batch_id):
    r = await client.get("/finance/v1/payments/batches?limit=200", headers=_h())
    assert r.status_code == 200, r.text
    return next(b for b in r.json()["items"] if b["id"] == batch_id)


async def test_all_lines_paid_is_executed_at_the_full_amount(client, db_session):
    a, b = _pa("100.00"), _pa("200.00")
    db_session.add_all([a, b])
    await db_session.flush()
    batch = await _draft(client, a, b)
    assert (await _listed(client, batch["id"]))["paid_total"] is None   # not run yet

    run = await _run(client, batch)
    assert run["batch"]["status"] == "executed"
    assert run["batch"]["paid_total"] == "300.00"
    row = await _listed(client, batch["id"])
    assert row["status"] == "executed" and row["total"] == "300.00" and row["paid_total"] == "300.00"


async def test_some_lines_failed_is_partly_paid_at_what_was_paid(client, db_session):
    a, c = _pa("100.00"), _pa("50.00")
    db_session.add_all([a, c])
    await db_session.flush()
    first, batch = await _draft(client, a), await _draft(client, a, c)
    await _run(client, first)                             # pays `a` first

    run = await _run(client, batch)
    assert run["paid"] == 1 and run["failed"] == 1
    assert run["batch"]["status"] == "partly_paid"
    row = await _listed(client, batch["id"])
    assert row["status"] == "partly_paid" and row["total"] == "150.00" and row["paid_total"] == "50.00"
    detail = (await client.get(f"/finance/v1/payments/batches/{batch['id']}", headers=_h())).json()
    assert detail["batch"]["paid_total"] == "50.00"


async def test_no_line_paid_is_failed_at_zero(client, db_session):
    a = _pa("100.00")
    db_session.add(a)
    await db_session.flush()
    first, batch = await _draft(client, a), await _draft(client, a)
    await _run(client, first)                             # `a` is paid by the first

    run = await _run(client, batch)
    assert run["paid"] == 0 and run["failed"] == 1
    assert run["batch"]["status"] == "failed"
    row = await _listed(client, batch["id"])
    assert row["status"] == "failed" and row["total"] == "100.00" and row["paid_total"] == "0.00"
    # A run is final whatever its outcome: it cannot be executed or cancelled again.
    r = await client.post(f"/finance/v1/payments/batches/{batch['id']}/execute",
                          headers=_h("payment_officer"))
    assert r.status_code == 409
    r = await client.post(f"/finance/v1/payments/batches/{batch['id']}/cancel", headers=_h())
    assert r.status_code == 409
