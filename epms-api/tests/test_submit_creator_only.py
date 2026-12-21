"""ISS-0228 / ISS-0245: only the creator — or a System Admin — submits a draft
or returned PA or agreement.

PRD EPMS §3.3.3: `submit` — Who: Creator. Cassie decided on 2026-12-04 that a
System Admin may also submit (as for recall and cancel). Anyone else who can
open the draft — the creator's Department Manager / Department Admin, an
unrestricted role, the holder of a task on it, an agreement's Owner — is
refused with 403 before the approval engine is called.

Only submit is pinned here. Who may EDIT someone else's draft is still waiting
for the administrator (ISS-0295), and other actions are unchanged
(test_pa_write_scope.py::test_action_endpoint_answer_is_unchanged).
"""
import uuid
from datetime import date
from decimal import Decimal

import pytest

import app.api.v1.agreements as agr_api
import app.api.v1.pa as pa_api
from app.models.agreement import PurchaseAgreement
from app.models.vendor import Vendor
from tests.test_pa_write_scope import PA_URL, _client, _factory, _user, _world

AGR_URL = "/api/v1/agreements"


@pytest.fixture
def engine_calls(monkeypatch):
    """Record what reaches the approval engine; the PA's own field gates
    (invoice link, invoice on another PA) are not under test here."""
    calls = []

    async def _engine(doc_type, doc_id, action, comment, token, **kw):
        calls.append((doc_type, action))
        return {"new_status": "submitted", "status": "submitted", "step_idx": 0}

    monkeypatch.setattr(pa_api, "delegate_action", _engine)
    monkeypatch.setattr(agr_api, "delegate_action", _engine)
    monkeypatch.setattr(pa_api, "_assert_invoice_link_on_submit", lambda pa: None)

    async def _no_clash(*a, **k):
        return None

    monkeypatch.setattr(pa_api, "_assert_invoices_not_on_other_live_pa", _no_clash)
    return calls


# ── PA ────────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["draft", "returned"])
@pytest.mark.parametrize("who", ["creator", "system_admin"])
async def test_creator_or_system_admin_submits_a_pa(test_engine, engine_calls, who, status):
    w = await _world(test_engine, status)
    async with _client(*w["people"][who]) as c:
        r = await c.post(f"{PA_URL}/{w['pa_id']}/action", json={"action": "submit"})
    assert r.status_code == 200, r.text
    assert engine_calls == [("pa", "submit")]


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["draft", "returned"])
@pytest.mark.parametrize("who", [
    "dept_manager_same_dept", "dept_admin_same_dept", "procurement_officer",
    "finance_bp", "requester_plus_additional_procurement_officer",
    "task_holder_other_dept",
])
async def test_anyone_else_cannot_submit_a_pa(test_engine, engine_calls, who, status):
    """ISS-0245: a Department Manager submitted the Requester's draft and then
    received its first approval step himself."""
    w = await _world(test_engine, status)
    async with _client(*w["people"][who]) as c:
        r = await c.post(f"{PA_URL}/{w['pa_id']}/action", json={"action": "submit"})
    assert r.status_code == 403, r.text
    assert "Only the person who created this payment application" in r.json()["detail"]
    assert engine_calls == []


# ── Agreement ─────────────────────────────────────────────────────────────────

async def _agreement(test_engine, status="draft"):
    """Procurement Officer P created a draft agreement whose Owner is
    Requester R (the ISS-0228 case)."""
    tag = uuid.uuid4().hex[:11]
    async with _factory(test_engine)() as db:
        creator = await _user(db, "procurement_officer")
        owner = await _user(db, "requester")
        other_po = await _user(db, "procurement_officer")
        admin = await _user(db, "system_admin")
        v = Vendor(code=f"V-{tag}", name="Submit Vendor", category="supplier",
                   contact_name="C", contact_email="c@x.com")
        db.add(v)
        await db.flush()
        agr = PurchaseAgreement(
            number=f"AGR-202612-T{tag}", title="Submit rule", agreement_type="house_account",
            contract_no="CN-1", contact_email="c@x.com", vendor_id=v.id, vendor_name=v.name,
            valid_from=date(2026, 1, 1), valid_to=date(2026, 12, 31),
            not_to_exceed=Decimal("1000.00"), created_by=creator.id, owner_id=owner.id,
            status=status,
        )
        db.add(agr)
        await db.commit()
        return agr.id, {
            "creator": (creator.id, "procurement_officer"),
            "owner": (owner.id, "requester"),
            "other_procurement_officer": (other_po.id, "procurement_officer"),
            "system_admin": (admin.id, "system_admin"),
        }


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["draft", "returned"])
@pytest.mark.parametrize("who", ["creator", "system_admin"])
async def test_creator_or_system_admin_submits_an_agreement(test_engine, engine_calls, who, status):
    agr_id, people = await _agreement(test_engine, status)
    async with _client(*people[who]) as c:
        r = await c.post(f"{AGR_URL}/{agr_id}/action", json={"action": "submit"})
    assert r.status_code == 200, r.text
    assert engine_calls == [("agr", "submit")]


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["draft", "returned"])
@pytest.mark.parametrize("who", ["owner", "other_procurement_officer"])
async def test_owner_or_another_editor_cannot_submit_an_agreement(
        test_engine, engine_calls, who, status):
    agr_id, people = await _agreement(test_engine, status)
    async with _client(*people[who]) as c:
        r = await c.post(f"{AGR_URL}/{agr_id}/action", json={"action": "submit"})
    assert r.status_code == 403, r.text
    assert "Only the person who created this agreement" in r.json()["detail"]
    assert engine_calls == []


@pytest.mark.asyncio
async def test_other_agreement_actions_are_not_limited_to_the_creator(test_engine, engine_calls):
    """The rule is on submit only: e.g. cancel still goes to the engine, which
    applies its own rules."""
    agr_id, people = await _agreement(test_engine, "draft")
    async with _client(*people["other_procurement_officer"]) as c:
        r = await c.post(f"{AGR_URL}/{agr_id}/action", json={"action": "cancel"})
    assert r.status_code == 200, r.text
    assert engine_calls == [("agr", "cancel")]
