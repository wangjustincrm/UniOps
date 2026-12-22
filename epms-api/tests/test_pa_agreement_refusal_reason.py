"""The refusal for a PA on an agreement that is not admissible names the
condition that failed (AGR-012: approved AND today <= valid-to + grace days).

ISS-0275: an agreement past valid-to + grace still reads "active" until the
daily sweep (AGR-011), and the refusal said "is not active (status=active) or
is past its grace window" — the date was the reason, and it was not named."""
from datetime import date, timedelta

import pytest

from app.core.plant_time import fmt_date
from tests.test_agreement_deposit import (  # noqa: F401 — autouse fixture re-exported
    _deposit_agreement,
    _deposit_body,
    fake_upload,
)
from tests.test_agreement_invoice_match import _make_active_agreement
from tests.test_agreement_pa import _ensure_approval_dept_routing_table  # noqa: F401
from tests.test_agreements import seed_vendor_and_user

pytestmark = pytest.mark.asyncio

PA_URL = "/api/v1/pa"


async def test_deposit_pa_refusal_names_end_date_when_status_still_active(admin_client, test_engine):
    valid_to = date.today() - timedelta(days=5)
    agr, _ = await _deposit_agreement(test_engine, valid_from=valid_to - timedelta(days=60), valid_to=valid_to, grace_days=0)
    r = await admin_client.post(PA_URL, json=_deposit_body(agr))
    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    assert "status=active" not in detail
    assert "not active" not in detail
    assert f"ended on {fmt_date(valid_to)}" in detail
    assert "grace 0 days" in detail
    assert f"last day {fmt_date(valid_to)}" in detail


async def test_deposit_pa_refusal_shows_last_day_with_grace(admin_client, test_engine):
    valid_to = date.today() - timedelta(days=40)
    agr, _ = await _deposit_agreement(test_engine, valid_from=valid_to - timedelta(days=60), valid_to=valid_to, grace_days=30)
    r = await admin_client.post(PA_URL, json=_deposit_body(agr))
    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    assert "grace 30 days" in detail
    assert f"last day {fmt_date(valid_to + timedelta(days=30))}" in detail


async def test_deposit_pa_refusal_names_status_when_not_approved(admin_client, test_engine):
    agr, _ = await _deposit_agreement(test_engine, status="draft")
    r = await admin_client.post(PA_URL, json=_deposit_body(agr))
    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    assert "is draft" in detail
    assert "ended on" not in detail


async def test_deposit_pa_inside_grace_window_still_created(admin_client, test_engine):
    # AGR-012: past valid-to but inside the grace window — still admissible.
    agr, _ = await _deposit_agreement(
        test_engine, valid_to=date.today() - timedelta(days=5), grace_days=30)
    r = await admin_client.post(PA_URL, json=_deposit_body(agr))
    assert r.status_code == 201, r.text


async def test_agreement_pa_refusal_names_end_date(admin_client, test_engine):
    vendor_id, _, user_id = await seed_vendor_and_user(test_engine, vendor_name="HA past grace")
    valid_to = date.today() - timedelta(days=10)
    agr = await _make_active_agreement(test_engine, vendor_id, user_id, valid_from=valid_to - timedelta(days=60), valid_to=valid_to, grace_days=3)
    r = await admin_client.post(PA_URL, json={
        "title": "Past grace", "agreement_id": str(agr.id), "invoice_ids": [],
        "subtotal": "1.00", "tax_amount": "0.00", "payment_amount": "1.00",
        "line_items": [{"description": "x", "qty": "1", "unit": "EA",
                        "unit_price": "1.00", "line_total": "1.00"}],
    })
    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    assert "status=active" not in detail
    assert f"ended on {fmt_date(valid_to)}" in detail
    assert "grace 3 days" in detail
