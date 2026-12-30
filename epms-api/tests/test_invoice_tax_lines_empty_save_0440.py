"""ISS-0440: saving no tax lines leaves the invoice uncoded and keeps its
header tax (INV-EDIT-003, INV-006) -- it used to become 0.00, and Finance AP
followed. The live-PA lock (INV-EDIT-012, ISS-0435) also holds for an uncoded
invoice: there the lines are the same before and after (none), and only the
header tax moved."""
from datetime import date as _date

import pytest

from app.services import finance_sync
from tests.test_invoice_allocations import INV_URL
from tests.test_pa_invoice_due_window import _po_with_invoices
from tests.test_procurement_batch1 import PA_URL, _pa_body

LINE_13 = [{"tax_code": "HST_ON", "tax_amount": "13.00", "taxable_amount": "100.00", "recoverable": True}]


def _record_sync(monkeypatch) -> list:
    calls = []

    async def fake(db, inv, token):
        calls.append((str(inv.id), str(inv.tax_amount), str(inv.total_amount)))
    monkeypatch.setattr(finance_sync, "sync_ap_invoice", fake)
    return calls


async def _header(client, inv_id):
    inv = (await client.get(f"{INV_URL}/{inv_id}")).json()
    return float(inv["tax_amount"]), float(inv["total_amount"])


@pytest.mark.asyncio
async def test_deleting_every_line_keeps_the_header_tax(admin_client, test_engine, monkeypatch):
    calls = _record_sync(monkeypatch)
    _, invs = await _po_with_invoices(admin_client, test_engine, [_date(2026, 3, 2)])
    tax0, total0 = await _header(admin_client, invs[0])
    assert tax0 > 0
    r = await admin_client.put(f"{INV_URL}/{invs[0]}/tax-lines", json=LINE_13)
    assert r.status_code == 200, r.text

    r = await admin_client.put(f"{INV_URL}/{invs[0]}/tax-lines", json=[])
    assert r.status_code == 200, r.text
    assert r.json()["lines"] == []
    assert float(r.json()["tax_amount"]) == 13.0
    assert await _header(admin_client, invs[0]) == (13.0, float(r.json()["total_amount"]))
    assert float(calls[-1][1]) == 13.0          # Finance AP keeps the tax too


@pytest.mark.asyncio
async def test_empty_save_on_an_uncoded_invoice_changes_nothing(admin_client, test_engine, monkeypatch):
    _record_sync(monkeypatch)
    _, invs = await _po_with_invoices(admin_client, test_engine, [_date(2026, 3, 2)])
    before = await _header(admin_client, invs[0])
    assert before[0] > 0
    r = await admin_client.put(f"{INV_URL}/{invs[0]}/tax-lines", json=[])
    assert r.status_code == 200, r.text
    assert await _header(admin_client, invs[0]) == before


@pytest.mark.asyncio
async def test_uncoded_invoice_on_a_live_pa_keeps_its_tax(admin_client, test_engine, monkeypatch):
    """INV-2026-0790 / 0146 on the test site: Add Line, delete it, Save put
    the tax of an invoice on a live PA to 0.00."""
    calls = _record_sync(monkeypatch)
    po, invs = await _po_with_invoices(admin_client, test_engine, [_date(2026, 3, 2)])
    before = await _header(admin_client, invs[0])
    pa = (await admin_client.post(PA_URL, json=_pa_body(po["id"], invs))).json()

    r = await admin_client.put(f"{INV_URL}/{invs[0]}/tax-lines", json=[])
    assert r.status_code == 200, r.text            # nothing changes, so nothing to refuse
    assert await _header(admin_client, invs[0]) == before

    r = await admin_client.put(f"{INV_URL}/{invs[0]}/tax-lines", json=LINE_13)
    assert r.status_code == 409, r.text            # coding it is a change
    assert pa["pa_number"] in r.json()["detail"]
    assert await _header(admin_client, invs[0]) == before
    assert all(float(c[1]) == before[0] for c in calls)


@pytest.mark.asyncio
async def test_deleting_the_lines_of_an_invoice_on_a_live_pa_is_refused(admin_client, test_engine, monkeypatch):
    _record_sync(monkeypatch)
    po, invs = await _po_with_invoices(admin_client, test_engine, [_date(2026, 3, 2)])
    r = await admin_client.put(f"{INV_URL}/{invs[0]}/tax-lines", json=LINE_13)
    assert r.status_code == 200, r.text
    pa = (await admin_client.post(PA_URL, json=_pa_body(po["id"], invs))).json()

    r = await admin_client.put(f"{INV_URL}/{invs[0]}/tax-lines", json=[])
    assert r.status_code == 409, r.text
    assert pa["pa_number"] in r.json()["detail"]
    lines = (await admin_client.get(f"{INV_URL}/{invs[0]}/tax-lines")).json()["lines"]
    assert len(lines) == 1
