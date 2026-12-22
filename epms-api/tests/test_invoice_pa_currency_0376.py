"""ISS-0376: an invoice is matched, and paid, only in its own currency (PA-002).
RMB (invoices) and CNY (POs) are the same currency."""
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.invoice import Invoice
from app.models.pa import PaymentApplication
from tests.test_pa_multi_po import _make_po, _make_three_way_po, _make_vendor

PA_URL = "/api/v1/pa"
INV_URL = "/api/v1/invoices"


def _factory(engine):
    return async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


async def _set_invoice(engine, inv_id, **values):
    async with _factory(engine)() as db:
        await db.execute(update(Invoice).where(Invoice.id == uuid.UUID(inv_id)).values(**values))
        await db.commit()


async def _invoice(engine, inv_id) -> Invoice:
    async with _factory(engine)() as db:
        return (await db.execute(select(Invoice).where(Invoice.id == uuid.UUID(inv_id)))).scalar_one()


async def _upload(client, vendor, currency):
    r = await client.post(INV_URL, json={
        "vendor_invoice_number": f"CUR-{uuid.uuid4().hex[:8]}", "vendor_id": vendor["id"],
        "vendor_name": vendor["name"], "invoice_date": "2026-11-01", "due_date": "2026-12-01",
        "amount": "400.00", "tax_amount": "0.00", "currency": currency,
        "line_items": [{"id": str(uuid.uuid4()), "description": "Filter Set", "quantity": "5",
                        "unit_price": "80.00", "line_total": "400.00"}],
    })
    assert r.status_code == 201, r.text
    return r.json()


def _alloc(inv, po):
    return {"allocations": [{"invoice_line_id": inv["line_items"][0]["id"], "po_id": po["id"],
                             "po_line_id": po["line_items"][0]["id"],
                             "allocated_amount": "400.00", "allocated_tax": "0"}]}


async def _approved_po(client, engine, vendor, currency):
    from app.models.po import PurchaseOrder
    po = await _make_po(client, vendor["id"], currency=currency)
    async with _factory(engine)() as db:
        await db.execute(update(PurchaseOrder).where(PurchaseOrder.id == uuid.UUID(po["id"]))
                         .values(status="issued"))
        await db.commit()
    return po


def _pa(po, inv_ids, **over):
    return {"po_id": po["id"], "title": "Currency", "pa_type": "regular", "subtotal": "400.00",
            "tax_amount": "52.00", "currency": po["currency"], "invoice_ids": inv_ids, **over}


# ── Matching ──────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
@pytest.mark.parametrize("by_line", [True, False])
async def test_match_to_a_po_in_another_currency_is_refused(admin_client, test_engine, by_line):
    v = await _make_vendor(admin_client)
    po = await _approved_po(admin_client, test_engine, v, "CAD")
    inv = await _upload(admin_client, v, "USD")
    body = _alloc(inv, po)
    if not by_line:
        body["allocations"][0]["po_line_id"] = None
    r = await admin_client.post(f"{INV_URL}/{inv['id']}/match", json=body)
    assert r.status_code == 422, r.text
    assert po["number"] in r.json()["detail"]
    assert "CAD" in r.json()["detail"] and "USD" in r.json()["detail"]
    assert (await _invoice(test_engine, inv["id"])).status == "unmatched"


@pytest.mark.asyncio
async def test_fee_only_link_to_a_po_in_another_currency_is_refused(admin_client, test_engine):
    v = await _make_vendor(admin_client)
    po = await _approved_po(admin_client, test_engine, v, "CAD")
    inv = await _upload(admin_client, v, "USD")
    body = {"allocations": [], "reference_po_id": po["id"],
            "non_po_lines": [{"line_id": inv["line_items"][0]["id"], "note": "freight"}]}
    r = await admin_client.post(f"{INV_URL}/{inv['id']}/match", json=body)
    assert r.status_code == 422, r.text
    assert "USD" in r.json()["detail"]


@pytest.mark.asyncio
@pytest.mark.parametrize("inv_cur,po_cur", [("CAD", "CAD"), ("USD", "USD"), ("RMB", "CNY")])
async def test_same_currency_still_matches(admin_client, test_engine, inv_cur, po_cur):
    v = await _make_vendor(admin_client)
    po = await _approved_po(admin_client, test_engine, v, po_cur)
    inv = await _upload(admin_client, v, inv_cur)
    r = await admin_client.post(f"{INV_URL}/{inv['id']}/match", json=_alloc(inv, po))
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "matched"


@pytest.mark.asyncio
async def test_candidates_are_the_pos_in_the_invoice_currency(admin_client, test_engine):
    v = await _make_vendor(admin_client)
    pos = {c: await _approved_po(admin_client, test_engine, v, c) for c in ("CAD", "USD", "CNY")}
    for inv_cur, expected in (("USD", "USD"), ("CAD", "CAD"), ("RMB", "CNY")):
        inv = await _upload(admin_client, v, inv_cur)
        items = (await admin_client.get(f"{INV_URL}/{inv['id']}/match-candidates")).json()["items"]
        assert [p["number"] for p in items] == [pos[expected]["number"]]


# ── Editing a matched invoice ─────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_currency_of_a_matched_invoice_cannot_move_away_from_its_po(admin_client, test_engine):
    v = await _make_vendor(admin_client)
    po = await _approved_po(admin_client, test_engine, v, "CAD")
    inv = await _upload(admin_client, v, "CAD")
    (await admin_client.post(f"{INV_URL}/{inv['id']}/match", json=_alloc(inv, po))).raise_for_status()
    r = await admin_client.patch(f"{INV_URL}/{inv['id']}", json={"currency": "USD"})
    assert r.status_code == 422, r.text
    assert (await _invoice(test_engine, inv["id"])).currency == "CAD"


@pytest.mark.asyncio
async def test_an_old_mismatched_invoice_can_be_edited_and_corrected(admin_client, test_engine):
    """Matched before this rule: its notes stay editable, and putting the
    right currency on it is how it gets repaired."""
    v = await _make_vendor(admin_client)
    po = await _approved_po(admin_client, test_engine, v, "CAD")
    inv = await _upload(admin_client, v, "CAD")
    (await admin_client.post(f"{INV_URL}/{inv['id']}/match", json=_alloc(inv, po))).raise_for_status()
    await _set_invoice(test_engine, inv["id"], currency="USD")
    r = await admin_client.patch(f"{INV_URL}/{inv['id']}", json={"notes": "asked the vendor",
                                                                 "currency": "USD"})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "matched"
    r = await admin_client.patch(f"{INV_URL}/{inv['id']}", json={"currency": "CAD"})
    assert r.status_code == 200, r.text
    assert (r.json()["currency"], r.json()["status"]) == ("CAD", "matched")


# ── Payment applications ──────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_pa_with_an_invoice_in_another_currency_is_refused(admin_client, test_engine):
    v = await _make_vendor(admin_client)
    po, inv = await _make_three_way_po(admin_client, test_engine, v["id"])
    await _set_invoice(test_engine, inv, currency="USD")
    r = await admin_client.post(PA_URL, json=_pa(po, [inv]))
    assert r.status_code == 422, r.text
    ref = (await _invoice(test_engine, inv)).internal_ref
    assert ref in r.json()["detail"] and "USD" in r.json()["detail"]


@pytest.mark.asyncio
async def test_pa_in_cny_takes_an_rmb_invoice(admin_client, test_engine):
    v = await _make_vendor(admin_client)
    po, inv = await _make_three_way_po(admin_client, test_engine, v["id"], currency="CNY")
    await _set_invoice(test_engine, inv, currency="RMB")
    r = await admin_client.post(PA_URL, json=_pa(po, [inv]))
    assert r.status_code == 201, r.text


@pytest.mark.asyncio
async def test_draft_edit_and_submit_check_the_currency_again(admin_client, test_engine):
    v = await _make_vendor(admin_client)
    po, inv = await _make_three_way_po(admin_client, test_engine, v["id"])
    pa = (await admin_client.post(PA_URL, json=_pa(po, [inv]))).json()
    # A draft saved before the rule existed.
    await _set_invoice(test_engine, inv, currency="USD")
    r = await admin_client.post(f"{PA_URL}/{pa['id']}/action", json={"action": "submit"})
    assert r.status_code == 409, r.text
    assert "USD" in r.json()["detail"]
    r = await admin_client.patch(f"{PA_URL}/{pa['id']}", json={"invoice_ids": [inv]})
    assert r.status_code == 422, r.text
    # Its title can still be changed, and the invoice taken off.
    r = await admin_client.patch(f"{PA_URL}/{pa['id']}", json={"title": "Renamed"})
    assert r.status_code == 200, r.text
    r = await admin_client.patch(f"{PA_URL}/{pa['id']}", json={"invoice_ids": []})
    assert r.status_code == 200, r.text


@pytest.mark.asyncio
async def test_submit_in_one_currency_is_not_stopped_by_this_rule(admin_client, test_engine):
    v = await _make_vendor(admin_client)
    po, inv = await _make_three_way_po(admin_client, test_engine, v["id"], currency="CNY")
    await _set_invoice(test_engine, inv, currency="RMB")
    pa = (await admin_client.post(PA_URL, json=_pa(po, [inv]))).json()
    r = await admin_client.post(f"{PA_URL}/{pa['id']}/action", json={"action": "submit"})
    assert "currency" not in r.text     # approval-api itself is not running here


# ── ISS-0383 (2): settling a prepayment that holds the invoice ────────────────

@pytest.mark.asyncio
async def test_settlement_counts_the_receipt_of_a_partially_paid_invoice(admin_client, test_engine):
    from tests.test_pa import _paid_prepayment_holding_invoice, _pa_payload
    po, prepay, inv_id = await _paid_prepayment_holding_invoice(admin_client, test_engine)
    body = _pa_payload(po["id"], pa_type="settlement", prepayment_pa_id=prepay["id"],
                       subtotal="400.00", tax_amount="52.00", prepayment_applied="100.00",
                       invoice_ids=[inv_id])
    r = await admin_client.post(PA_URL, json=body)          # no receipt override
    assert r.status_code == 201, r.text
    assert Decimal(str(r.json()["payment_amount"])) == Decimal("352.00")


@pytest.mark.asyncio
async def test_regular_pa_still_needs_a_matched_invoice(admin_client, test_engine):
    """partially_paid counts for a settlement only: a regular PA would pay it twice."""
    from tests.test_pa import _paid_prepayment_holding_invoice, _pa_payload
    po, prepay, _ = await _paid_prepayment_holding_invoice(admin_client, test_engine)
    async with _factory(test_engine)() as db:
        await db.execute(update(PaymentApplication)
                         .where(PaymentApplication.id == uuid.UUID(prepay["id"]))
                         .values(settlement_status="settled"))
        await db.commit()
    r = await admin_client.post(PA_URL, json=_pa_payload(po["id"]))
    assert r.status_code == 422, r.text
    assert "3-way matched" in r.json()["detail"]
