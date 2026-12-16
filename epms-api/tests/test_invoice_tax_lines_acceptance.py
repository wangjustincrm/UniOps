"""ISS-0425 / PRD EPMS INV-3WM-005: changing tax in Invoice Details > Tax Lines
is an edit of the figures like one made through Edit. "If a later edit changes
the total or variance of an accepted invoice, the acceptance is revoked (note
included) and the invoice returns to exception." Before, the Tax Lines save
rewrote tax and total but left the invoice Matched with "Exception accepted"."""
import uuid

import pytest

import app.db.session as session_module
from app.models.invoice import Invoice

from tests.test_invoice_allocations import INV_URL
from tests.test_invoice_task_stale_close import _over_tolerance_invoice, _tasks


async def _accepted(client, tag):
    inv, _po = await _over_tolerance_invoice(client, tag)
    r = await client.post(f"{INV_URL}/{inv['id']}/exception",
                          json={"resolution": "accepted", "note": "variance ok"})
    assert r.status_code == 200 and r.json()["status"] == "matched", r.text
    assert await _tasks(inv["id"], "resolve_exception") == []
    return inv


async def _row(inv_id):
    async with session_module.AsyncSessionLocal() as db:
        return await db.get(Invoice, uuid.UUID(inv_id))


@pytest.mark.asyncio
async def test_new_tax_in_tax_lines_revokes_the_acceptance(admin_client):
    inv = await _accepted(admin_client, "TXL1")
    r = await admin_client.put(f"{INV_URL}/{inv['id']}/tax-lines",
                               json=[{"tax_code": "HST_ON", "tax_amount": "26.00"}])
    assert r.status_code == 200, r.text
    assert r.json()["total_amount"] == "226.00"

    row = await _row(inv["id"])
    assert row.status == "exception", f"the total moved; got {row.status}"
    assert row.exception_resolution is None
    assert row.exception_resolved_by is None
    assert row.exception_resolved_at is None
    assert row.exception_resolution_note is None, "the note belongs to the revoked acceptance"

    open_tasks = await _tasks(inv["id"], "resolve_exception")
    assert len(open_tasks) == 1, "back in exception: AP must be told, as after Edit"
    assert open_tasks[0].assigned_role == "ap_clerk"

    hist = await admin_client.get(f"{INV_URL}/{inv['id']}")
    assert hist.json()["status"] == "exception"


@pytest.mark.asyncio
async def test_tax_lines_with_the_same_total_keep_the_acceptance(admin_client):
    """Splitting the same tax differently does not change the total or the
    variance: the acceptance still describes these numbers."""
    inv = await _accepted(admin_client, "TXL2")
    r = await admin_client.put(f"{INV_URL}/{inv['id']}/tax-lines",
                               json=[{"tax_code": "GST", "tax_amount": "0.00"}])
    assert r.status_code == 200, r.text
    row = await _row(inv["id"])
    assert row.status == "matched"
    assert row.exception_resolution == "accepted"
    assert row.exception_resolution_note == "variance ok"
    assert await _tasks(inv["id"], "resolve_exception") == []


@pytest.mark.asyncio
async def test_tax_lines_and_edit_give_the_same_result(admin_client):
    """Same change through both doors, same outcome (one rule, not two)."""
    a = await _accepted(admin_client, "TXL3")
    b = await _accepted(admin_client, "TXL4")
    r1 = await admin_client.put(f"{INV_URL}/{a['id']}/tax-lines",
                                json=[{"tax_code": "HST_ON", "tax_amount": "15.50"}])
    r2 = await admin_client.patch(f"{INV_URL}/{b['id']}", json={"tax_amount": "15.50"})
    assert r1.status_code == 200 and r2.status_code == 200, (r1.text, r2.text)
    ra, rb = await _row(a["id"]), await _row(b["id"])
    assert (ra.status, ra.total_amount, ra.variance, ra.exception_resolution) == \
           (rb.status, rb.total_amount, rb.variance, rb.exception_resolution)
    assert ra.status == "exception"


@pytest.mark.asyncio
async def test_new_total_back_to_exception_even_when_the_rematch_is_within_tolerance(admin_client):
    """INV-3WM-005 read as written (Cassie 15/12/2026): the total moved, so the
    acceptance is revoked and the invoice returns to exception, also when the
    re-match itself now finds it within tolerance (test site INV-2026-0840)."""
    from decimal import Decimal
    from sqlalchemy import select
    from app.models.config import CompanyConfig

    inv = await _accepted(admin_client, "TXL5")
    async with session_module.AsyncSessionLocal() as db:
        cfg = (await db.execute(select(CompanyConfig).limit(1))).scalar_one_or_none()
        if cfg is None:
            cfg = CompanyConfig()
            db.add(cfg)
            await db.flush()
            await db.refresh(cfg)
        old_tol = cfg.invoice_match_tolerance_pct
        cfg.invoice_match_tolerance_pct = Decimal("500")
        await db.commit()
    try:
        r = await admin_client.put(f"{INV_URL}/{inv['id']}/tax-lines",
                                   json=[{"tax_code": "HST_ON", "tax_amount": "26.00"}])
        assert r.status_code == 200, r.text
        row = await _row(inv["id"])
        assert row.status == "exception", f"the total moved; got {row.status}"
        assert row.exception_resolution is None
        assert row.exception_resolution_note is None
        assert "the acceptance was revoked" in row.exception_reason, row.exception_reason
        assert len(await _tasks(inv["id"], "resolve_exception")) == 1
    finally:
        async with session_module.AsyncSessionLocal() as db:
            cfg = (await db.execute(select(CompanyConfig).limit(1))).scalar_one()
            cfg.invoice_match_tolerance_pct = old_tol
            await db.commit()
