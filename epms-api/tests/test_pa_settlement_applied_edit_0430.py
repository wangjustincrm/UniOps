"""ISS-0430 / PRD EPMS PP-012: "Prepayment applied may not exceed the total
actually prepaid on the PO ... and the net payable may not be negative."

Create already refused both. Editing a draft settlement (PATCH) had no limit:
it saved any applied amount, and a negative net was quietly stored as 0."""
import pytest

from tests.test_pa import PA_URL, _make_po, _make_prepayment, _make_vendor, _pa_payload


async def _draft_settlement(client, tag):
    v = await _make_vendor(client, f"VND-0430-{tag}")
    po = await _make_po(client, v["id"])
    prepay = await _make_prepayment(client, po["id"], subtotal="100.00")
    s = await client.post(PA_URL, json=_pa_payload(
        po["id"], pa_type="settlement", prepayment_pa_id=prepay["id"],
        subtotal="500.00", tax_amount="0.00", prepayment_applied="100.00",
        receipt_override=True, receipt_override_reason="settlement test setup"))
    assert s.status_code == 201, s.text
    assert s.json()["status"] == "draft", s.json()["status"]
    assert float(s.json()["payment_amount"]) == pytest.approx(400.0)
    return po, prepay, s.json()


@pytest.mark.asyncio
async def test_create_refuses_more_than_was_prepaid(admin_client):
    v = await _make_vendor(admin_client, "VND-0430-C")
    po = await _make_po(admin_client, v["id"])
    prepay = await _make_prepayment(admin_client, po["id"], subtotal="100.00")
    r = await admin_client.post(PA_URL, json=_pa_payload(
        po["id"], pa_type="settlement", prepayment_pa_id=prepay["id"],
        subtotal="500.00", tax_amount="0.00", prepayment_applied="100.01",
        receipt_override=True, receipt_override_reason="settlement test setup"))
    assert r.status_code == 422
    assert "exceeds the amount actually prepaid" in r.json()["detail"]


@pytest.mark.asyncio
async def test_edit_refuses_more_than_was_prepaid(admin_client):
    _po, _prepay, s = await _draft_settlement(admin_client, "E1")
    r = await admin_client.patch(f"{PA_URL}/{s['id']}", json={"prepayment_applied": "150.00"})
    assert r.status_code == 422, r.text
    assert "exceeds the amount actually prepaid" in r.json()["detail"]
    got = (await admin_client.get(f"{PA_URL}/{s['id']}")).json()
    assert float(got["prepayment_applied"]) == pytest.approx(100.0)
    assert float(got["payment_amount"]) == pytest.approx(400.0)


@pytest.mark.asyncio
async def test_edit_within_the_prepaid_total_is_saved_as_sent(admin_client):
    _po, _prepay, s = await _draft_settlement(admin_client, "E2")
    r = await admin_client.patch(f"{PA_URL}/{s['id']}", json={"prepayment_applied": "80.00"})
    assert r.status_code == 200, r.text
    assert float(r.json()["prepayment_applied"]) == pytest.approx(80.0)
    assert float(r.json()["payment_amount"]) == pytest.approx(420.0)


@pytest.mark.asyncio
async def test_edit_refuses_a_negative_net(admin_client):
    """Lowering the total under the applied amount was saved with net 0."""
    _po, _prepay, s = await _draft_settlement(admin_client, "E3")
    r = await admin_client.patch(f"{PA_URL}/{s['id']}", json={"subtotal": "50.00"})
    assert r.status_code == 422, r.text
    assert "Net payable is negative" in r.json()["detail"]


@pytest.mark.asyncio
async def test_edit_that_leaves_the_figures_alone_is_not_checked(admin_client):
    _po, _prepay, s = await _draft_settlement(admin_client, "E4")
    r = await admin_client.patch(f"{PA_URL}/{s['id']}", json={
        "title": "Renamed", "subtotal": "500.00", "prepayment_applied": "100.00"})
    assert r.status_code == 200, r.text
    assert r.json()["title"] == "Renamed"
