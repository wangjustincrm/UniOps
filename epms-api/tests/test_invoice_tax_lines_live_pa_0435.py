"""ISS-0435: Tax Lines save follows Edit's rules -- refused while a live PA
lists the invoice (INV-EDIT-012, as ISS-0125 for Edit) and re-sends the
invoice to Finance AP after a save (DM-008)."""
from datetime import date as _date

import pytest

from app.models.pa import PaymentApplication
from app.services import finance_sync
from tests.test_invoice_allocations import INV_URL
from tests.test_pa_invoice_due_window import _po_with_invoices
from tests.test_procurement_batch1 import PA_URL, _pa_body, _set

LINE_13 = [{"tax_code": "HST_ON", "tax_amount": "13.00", "taxable_amount": "100.00", "recoverable": True}]
LINE_15 = [{"tax_code": "HST_ON", "tax_amount": "15.00", "taxable_amount": "100.00", "recoverable": True}]


def _record_sync(monkeypatch) -> list:
    calls = []

    async def fake(db, inv, token):
        calls.append((str(inv.id), str(inv.total_amount)))
    monkeypatch.setattr(finance_sync, "sync_ap_invoice", fake)
    return calls


@pytest.mark.asyncio
async def test_tax_lines_refused_while_a_live_pa_lists_the_invoice(admin_client, test_engine, monkeypatch):
    calls = _record_sync(monkeypatch)
    po, invs = await _po_with_invoices(admin_client, test_engine, [_date(2026, 3, 2)])
    pa = (await admin_client.post(PA_URL, json=_pa_body(po["id"], invs))).json()

    r = await admin_client.put(f"{INV_URL}/{invs[0]}/tax-lines", json=LINE_15)
    assert r.status_code == 409, r.text
    assert pa["pa_number"] in r.json()["detail"] and "tax lines cannot be changed" in r.json()["detail"]
    inv = (await admin_client.get(f"{INV_URL}/{invs[0]}")).json()
    assert inv["tax_amount"] in ("13.00", "13") or float(inv["tax_amount"]) == 13.0
    assert calls == []

    # Once the PA lets go of the invoice, the tax can change again.
    await _set(test_engine, PaymentApplication, pa["id"], status="cancelled")
    r = await admin_client.put(f"{INV_URL}/{invs[0]}/tax-lines", json=LINE_15)
    assert r.status_code == 200, r.text
    assert float(r.json()["total_amount"]) == 115.0


@pytest.mark.asyncio
async def test_saved_lines_sent_again_unchanged_are_not_a_change(admin_client, test_engine, monkeypatch):
    _record_sync(monkeypatch)
    po, invs = await _po_with_invoices(admin_client, test_engine, [_date(2026, 3, 2)])
    r = await admin_client.put(f"{INV_URL}/{invs[0]}/tax-lines", json=LINE_13)   # same total, no PA yet
    assert r.status_code == 200, r.text
    await admin_client.post(PA_URL, json=_pa_body(po["id"], invs))
    r = await admin_client.put(f"{INV_URL}/{invs[0]}/tax-lines", json=LINE_13)
    assert r.status_code == 200, r.text


@pytest.mark.asyncio
async def test_a_tax_lines_save_is_sent_to_finance_ap(admin_client, test_engine, monkeypatch):
    calls = _record_sync(monkeypatch)
    po, invs = await _po_with_invoices(admin_client, test_engine, [_date(2026, 3, 2)])
    r = await admin_client.put(f"{INV_URL}/{invs[0]}/tax-lines", json=LINE_15)
    assert r.status_code == 200, r.text
    assert len(calls) == 1 and calls[0][0] == invs[0]
    assert float(calls[0][1]) == 115.0
