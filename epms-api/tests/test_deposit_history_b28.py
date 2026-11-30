"""OneTime (Deposit): what the trail records (ISS-0270 point 2, ISS-0276 point 3).

* Agreement Detail's Audit History (GET /agreements/{id}/events) lists the
  deposit agreement's attachment uploads and removals and the deposit PA raised
  on it — the attachments are the deposit's only evidence (AGR-090 / AGR-092).
* A deposit refund PA keeps Finance's decision (who, when, why) in its own
  trail (GET /pa/{id}/events), so its Approval Progress can show the Return /
  confirmation on the Finance step (AGR-094).
"""
import uuid

import pytest

from tests.test_agreement_deposit import (  # noqa: F401 — autouse fixtures re-exported
    AGR_URL,
    PA_URL,
    _deposit_agreement,
    _deposit_body,
    _paid_deposit,
    _refund,
    fake_upload,
)
from tests.test_agreement_invoice_match import _make_active_agreement
from tests.test_agreement_pa import _ensure_approval_dept_routing_table  # noqa: F401
from tests.test_agreements import seed_vendor_and_user

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def fake_file_server(monkeypatch):
    async def _upload(data, filename, content_type, doc_type, doc_id, token):
        return uuid.uuid4()

    async def _noop(*a, **k):
        return None

    monkeypatch.setattr("app.api.v1.agreement_attachments.upload_to_file_server", _upload)
    monkeypatch.setattr("app.api.v1.agreement_attachments.delete_from_file_server", _noop)


async def _events(client, url):
    r = await client.get(url)
    assert r.status_code == 200, r.text
    return r.json()


async def test_deposit_attachment_add_and_remove_are_in_audit_history(admin_client, test_engine):
    agr, _ = await _deposit_agreement(test_engine, attach=False)   # active
    up1 = await admin_client.post(f"{AGR_URL}/{agr.id}/attachments",
                                  files={"file": ("DEP-AGREEMENT-1.pdf", b"%PDF-1", "application/pdf")})
    assert up1.status_code == 201, up1.text
    up2 = await admin_client.post(f"{AGR_URL}/{agr.id}/attachments",
                                  files={"file": ("DEP-AGREEMENT-2.pdf", b"%PDF-2", "application/pdf")})
    assert up2.status_code == 201, up2.text
    rm = await admin_client.delete(f"{AGR_URL}/{agr.id}/attachments/{up1.json()['id']}")
    assert rm.status_code == 204, rm.text

    evs = await _events(admin_client, f"{AGR_URL}/{agr.id}/events")
    got = [(e["action"], e["comment"]) for e in evs]
    assert got == [
        ("attachment_added", "DEP-AGREEMENT-1.pdf"),
        ("attachment_added", "DEP-AGREEMENT-2.pdf"),
        ("attachment_removed", "DEP-AGREEMENT-1.pdf"),
    ]
    assert all(e["actor_name"] == "Test system_admin" for e in evs)


async def test_refused_removal_records_nothing(admin_client, test_engine):
    agr, _ = await _deposit_agreement(test_engine, attach=False)
    up = await admin_client.post(f"{AGR_URL}/{agr.id}/attachments",
                                 files={"file": ("only.pdf", b"%PDF", "application/pdf")})
    rm = await admin_client.delete(f"{AGR_URL}/{agr.id}/attachments/{up.json()['id']}")
    assert rm.status_code == 409, rm.text     # last attachment of a submitted deposit
    evs = await _events(admin_client, f"{AGR_URL}/{agr.id}/events")
    assert [e["action"] for e in evs] == ["attachment_added"]


async def test_other_agreement_types_get_no_attachment_rows(admin_client, test_engine):
    vendor_id, _, user_id = await seed_vendor_and_user(test_engine, vendor_name="HA hist")
    agr = await _make_active_agreement(test_engine, vendor_id, user_id)
    up = await admin_client.post(f"{AGR_URL}/{agr.id}/attachments",
                                 files={"file": ("x.pdf", b"%PDF", "application/pdf")})
    assert up.status_code == 201, up.text
    assert await _events(admin_client, f"{AGR_URL}/{agr.id}/events") == []


async def test_deposit_pa_creation_is_in_audit_history(admin_client, test_engine):
    agr, _ = await _deposit_agreement(test_engine)
    r = await admin_client.post(PA_URL, json=_deposit_body(agr))
    assert r.status_code == 201, r.text
    evs = await _events(admin_client, f"{AGR_URL}/{agr.id}/events")
    assert [e["action"] for e in evs] == ["deposit_pa_created"]
    assert r.json()["pa_number"] in evs[0]["comment"]
    assert "400000.00" in evs[0]["comment"]


async def test_refund_return_is_kept_with_who_and_why(admin_client, test_engine):
    agr, dep = await _paid_deposit(admin_client, test_engine)
    ref = (await _refund(admin_client, dep["id"], "400000.00")).json()
    ret = await admin_client.post(f"{PA_URL}/{ref['id']}/return-deposit-refund",
                                  json={"comment": "Not on the bank statement yet"})
    assert ret.status_code == 200, ret.text
    evs = await _events(admin_client, f"{PA_URL}/{ref['id']}/events")
    assert [(e["action"], e["comment"]) for e in evs] == [
        ("refund_returned", "Not on the bank statement yet")]
    assert evs[0]["actor_name"] == "Test system_admin"
    assert evs[0]["actor_role"] == "system_admin"


async def test_refund_confirmation_is_kept(admin_client, test_engine):
    agr, dep = await _paid_deposit(admin_client, test_engine)
    ref = (await _refund(admin_client, dep["id"], "400000.00")).json()
    c = await admin_client.post(f"{PA_URL}/{ref['id']}/confirm-settlement")
    assert c.status_code == 200, c.text
    evs = await _events(admin_client, f"{PA_URL}/{ref['id']}/events")
    assert [e["action"] for e in evs] == ["refund_confirmed"]
    assert evs[0]["actor_name"] == "Test system_admin"
    # idempotent second call adds nothing
    again = await admin_client.post(f"{PA_URL}/{ref['id']}/confirm-settlement")
    assert again.status_code == 200, again.text
    assert len(await _events(admin_client, f"{PA_URL}/{ref['id']}/events")) == 1
