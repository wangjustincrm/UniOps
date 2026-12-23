"""Every approval decision forwards the step it is for (ISS-0450).

ISS-0079 made approval-api refuse an approve / return / reject whose
expected_step the document has already left, but only the PR route passed the
value on. A PO, PA or agreement Approve dialog left open on an old page then
approved the NEXT step. Each route must forward the body's expected_step.
"""
import uuid

import pytest

from tests.test_agreements import AGR_URL, _agr_payload, seed_vendor_and_user
from tests.test_pa_cancel_reopens_create_pa import _seed


def _recorder(calls):
    async def _fake(doc_type, doc_id, action, comment, token, expected_step=None):  # noqa: ANN001
        calls.append({"doc_type": doc_type, "action": action, "expected_step": expected_step})
        return {"new_status": "in_review"}
    return _fake


@pytest.mark.asyncio
async def test_po_decision_forwards_expected_step(admin_client, test_engine, monkeypatch):
    _, po, _, _ = await _seed(test_engine)
    calls: list[dict] = []
    monkeypatch.setattr("app.api.v1.po.delegate_action", _recorder(calls))

    r = await admin_client.post(f"/api/v1/po/{po.id}/action",
                                json={"action": "approve", "expected_step": 1})

    assert r.status_code == 200, r.text
    assert calls == [{"doc_type": "po", "action": "approve", "expected_step": 1}]


@pytest.mark.asyncio
async def test_pa_decision_forwards_expected_step(admin_client, test_engine, monkeypatch):
    _, _, pa, _ = await _seed(test_engine)
    calls: list[dict] = []
    monkeypatch.setattr("app.api.v1.pa.delegate_action", _recorder(calls))

    r = await admin_client.post(f"/api/v1/pa/{pa.id}/action",
                                json={"action": "return", "comment": "why", "expected_step": 2})

    assert r.status_code == 200, r.text
    assert calls == [{"doc_type": "pa", "action": "return", "expected_step": 2}]


@pytest.mark.asyncio
async def test_agreement_decision_forwards_expected_step(admin_client, test_engine, monkeypatch):
    vendor_id, _, user_id = await seed_vendor_and_user(test_engine)
    created = (await admin_client.post(
        AGR_URL, json=_agr_payload(vendor_id, owner_id=str(user_id)))).json()
    calls: list[dict] = []
    monkeypatch.setattr("app.api.v1.agreements.delegate_action", _recorder(calls))

    r = await admin_client.post(f"{AGR_URL}/{created['id']}/action",
                                json={"action": "reject", "comment": "no", "expected_step": 0})

    assert r.status_code == 200, r.text
    assert calls == [{"doc_type": "agr", "action": "reject", "expected_step": 0}]


@pytest.mark.asyncio
async def test_a_refused_stale_decision_is_a_409_with_the_engine_sentence(
        admin_client, test_engine, monkeypatch):
    """What the approver sees when the PO moved on: the engine's own words."""
    _, po, _, _ = await _seed(test_engine)

    async def _refuse(doc_type, doc_id, action, comment, token, expected_step=None):  # noqa: ANN001
        raise ValueError("This PO has already moved past the step you acted on "
                         "— refresh the page to see where it is now.")
    monkeypatch.setattr("app.api.v1.po.delegate_action", _refuse)

    r = await admin_client.post(f"/api/v1/po/{po.id}/action",
                                json={"action": "approve", "expected_step": 0})

    assert r.status_code == 409
    assert "already moved past the step" in r.json()["detail"]


def test_every_decision_schema_takes_expected_step():
    """Guard: a decision body that cannot carry the step is a regression."""
    from app.schemas.agreement import AgreementActionRequest
    from app.schemas.pa import PaActionRequest
    from app.schemas.po import PoActionRequest
    from app.schemas.po_signoff import SignoffCommentRequest, SignoffSignRequest
    from app.schemas.pr import PrActionRequest
    for model in (PrActionRequest, PoActionRequest, PaActionRequest,
                  AgreementActionRequest, SignoffSignRequest, SignoffCommentRequest):
        assert "expected_step" in model.model_fields, model.__name__


def test_dashboard_approval_item_carries_the_step():
    from app.schemas.dashboard import ApprovalItem
    item = ApprovalItem(id=uuid.uuid4(), doc_type="PO", number="PO-1", title="t",
                        amount=0, currency="CAD", status="submitted",
                        submitted_days_ago=0, href="/po/x", approval_step_idx=2)
    assert item.approval_step_idx == 2
