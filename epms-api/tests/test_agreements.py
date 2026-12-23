"""Purchase Agreement — model, CRUD, approval, and match/PA integration."""
import uuid
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.crud import user as user_crud
from app.models.agreement import PurchaseAgreement
from app.models.vendor import Vendor
from app.schemas.auth import RegisterRequest

pytestmark = pytest.mark.asyncio


async def test_agreement_model_roundtrip(test_engine):
    # NOTE: the `seeded_vendor` / `system_user_id` conftest fixtures insert via a
    # separate, uncommitted psycopg2 connection (pg_cur) — every existing use of
    # them (tests/test_nc_purchase_writer.py) reads back through that same
    # connection. This test writes through the async ORM session (test_engine)
    # instead, which is a *different* Postgres connection and would never see
    # those uncommitted rows (FK violation, confirmed empirically). So the
    # vendor/user rows are seeded in-session here, matching the pattern used by
    # tests/test_backfill_invoice_gr_links.py.
    factory = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as db:
        vendor = Vendor(
            code=f"V-{uuid.uuid4().hex[:8]}", name="Princess Auto", category="supplier",
            contact_name="AP Contact", contact_email="ap@princessauto.example",
        )
        db.add(vendor)
        user = await user_crud.create(db, RegisterRequest(
            email=f"agr-{uuid.uuid4().hex[:8]}@example.com", password="TestPass1!",
            full_name="Agreement Tester", role="procurement_officer",
        ))
        await db.flush()

        agr = PurchaseAgreement(
            # Whole-branch review finding: a 4-hex suffix (65,536 values, no
            # retry against the number unique index) already produced one
            # false "new failure" from a collision across the suite's many
            # AGR-202608-* seeds. Widened to 11 hex chars (44 bits) makes a
            # collision vanishingly unlikely — but a bare hex suffix isn't
            # enough on its own: crud._numbering.next_number() (the REAL
            # allocator, exercised by every admin_client.post(AGR_URL, ...)
            # test in this file) treats any all-DECIMAL-digit tail sharing
            # this same "AGR-202608-" prefix as an existing sequence number
            # and takes MAX(tail)+1 — an 11-hex string that happens to land
            # on only 0-9 (~2% per use) would silently poison the real
            # counter for every other test in the session. The leading "T" is
            # not just padding: it guarantees `.isdigit()` is always False,
            # so this literal can NEVER be mistaken for a real allocated
            # number regardless of what the hex digits are.
            number=f"AGR-202608-T{uuid.uuid4().hex[:11]}",
            title="Princess Auto house account",
            agreement_type="house_account",
            contract_no="CN-2026-001",
            contact_email="ap@princessauto.example",
            vendor_id=vendor.id,
            vendor_name=vendor.name,
            vendor_reference="PO-585-2606-01",
            valid_from=date(2026, 1, 1),
            valid_to=date(2026, 12, 31),
            not_to_exceed=Decimal("50000.00"),
            created_by=user.id,
        )
        db.add(agr)
        await db.commit()
        await db.refresh(agr)

    async with factory() as db:
        got = (await db.execute(
            select(PurchaseAgreement).where(PurchaseAgreement.id == agr.id)
        )).scalar_one()

    assert got.status == "draft"                    # server default
    assert got.grace_days == 30                     # server default
    assert got.consumed_amount == Decimal("0")      # server default
    assert got.currency == "CAD"
    assert got.approval_step_idx == 0
    assert got.vendor_reference == "PO-585-2606-01"


async def seed_vendor_and_user(test_engine, vendor_name="Princess Auto"):
    """Seed a vendor + user through the ASYNC session and commit them.

    The conftest `seeded_vendor` / `system_user_id` fixtures write through an
    uncommitted psycopg2 connection the async engine cannot see; anything
    touching the ORM or the API needs committed rows on the same engine.
    Returns (vendor_id: uuid.UUID, vendor_name: str, user_id: uuid.UUID).
    """
    factory = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as db:
        vendor = Vendor(
            code=f"V-{uuid.uuid4().hex[:8]}", name=vendor_name, category="supplier",
            contact_name="AP Contact", contact_email="ap@example.com",
        )
        db.add(vendor)
        user = await user_crud.create(db, RegisterRequest(
            email=f"agr-{uuid.uuid4().hex[:8]}@example.com", password="TestPass1!",
            full_name="Agreement Tester", role="procurement_officer",
        ))
        await db.commit()
        await db.refresh(vendor)
        await db.refresh(user)
        return vendor.id, vendor.name, user.id


AGR_URL = "/api/v1/agreements"


def _agr_payload(vendor_id, **over):
    body = {
        "title": "Princess Auto house account",
        "agreement_type": "house_account",
        "vendor_id": str(vendor_id),
        "vendor_reference": "PO-585-2606-01",
        "valid_from": "2026-01-01",
        "valid_to": "2026-12-31",
        "not_to_exceed": "50000.00",
        "currency": "CAD",
        "tax_rate": "0.13",
        "tax_code": "HST13",
    }
    body.update(over)
    return body


async def test_create_agreement_allocates_number_and_defaults(admin_client, test_engine):
    vendor_id, vendor_name, _ = await seed_vendor_and_user(test_engine)
    r = await admin_client.post(AGR_URL, json=_agr_payload(vendor_id))
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["number"].startswith("AGR-")
    assert len(body["number"]) == len("AGR-202608-0001")
    assert body["status"] == "draft"
    assert body["vendor_name"] == vendor_name
    assert body["consumed_amount"] == "0.00"
    assert body["grace_days"] == 30


async def test_agreement_numbers_are_sequential(admin_client, test_engine):
    vendor_id, _, _ = await seed_vendor_and_user(test_engine)
    a = (await admin_client.post(AGR_URL, json=_agr_payload(vendor_id))).json()
    b = (await admin_client.post(AGR_URL, json=_agr_payload(vendor_id))).json()
    assert int(b["number"].rsplit("-", 1)[1]) == int(a["number"].rsplit("-", 1)[1]) + 1


async def test_create_agreement_rejects_inverted_validity(admin_client, test_engine):
    vendor_id, _, _ = await seed_vendor_and_user(test_engine)
    r = await admin_client.post(AGR_URL, json=_agr_payload(
        vendor_id, valid_from="2026-12-31", valid_to="2026-01-01"))
    assert r.status_code == 422
    assert "valid_to" in r.text


async def test_create_agreement_unknown_vendor_404(admin_client):
    r = await admin_client.post(AGR_URL, json=_agr_payload(str(uuid.uuid4())))
    assert r.status_code == 404


async def test_get_and_list_agreement(admin_client, test_engine):
    vendor_id, _, _ = await seed_vendor_and_user(test_engine)
    created = (await admin_client.post(AGR_URL, json=_agr_payload(vendor_id))).json()

    got = await admin_client.get(f"{AGR_URL}/{created['id']}")
    assert got.status_code == 200
    assert got.json()["number"] == created["number"]

    listed = await admin_client.get(AGR_URL, params={"vendor_id": str(vendor_id)})
    assert listed.status_code == 200
    assert created["id"] in [i["id"] for i in listed.json()["items"]]


async def test_patch_agreement_only_in_draft(admin_client, test_engine):
    vendor_id, _, _ = await seed_vendor_and_user(test_engine)
    created = (await admin_client.post(AGR_URL, json=_agr_payload(vendor_id))).json()

    ok = await admin_client.patch(f"{AGR_URL}/{created['id']}", json={"title": "Renamed"})
    assert ok.status_code == 200
    assert ok.json()["title"] == "Renamed"

    # Force the agreement past draft, then the same edit must be refused.
    factory = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as db:
        agr = (await db.execute(select(PurchaseAgreement).where(
            PurchaseAgreement.id == uuid.UUID(created["id"])))).scalar_one()
        agr.status = "active"
        await db.commit()

    blocked = await admin_client.patch(f"{AGR_URL}/{created['id']}", json={"title": "Nope"})
    assert blocked.status_code == 409


async def test_agreement_action_endpoint_delegates(admin_client, test_engine, monkeypatch):
    vendor_id, _, user_id = await seed_vendor_and_user(test_engine)
    # owner_id is load-bearing here, not decoration: submit is refused without
    # one (see test_submit_without_an_owner_is_refused below).
    created = (await admin_client.post(
        AGR_URL, json=_agr_payload(vendor_id, owner_id=str(user_id)))).json()

    calls = []

    async def _fake_delegate(doc_type, doc_id, action, comment, token, expected_step=None):
        calls.append((doc_type, doc_id, action))
        return {"status": "in_review", "step_idx": 1}

    monkeypatch.setattr("app.api.v1.agreements.delegate_action", _fake_delegate)

    r = await admin_client.post(f"{AGR_URL}/{created['id']}/action",
                                json={"action": "submit", "comment": None})
    assert r.status_code == 200, r.text
    assert calls == [("agr", created["id"], "submit")]


async def test_agreement_action_unknown_id_404(admin_client):
    r = await admin_client.post(f"{AGR_URL}/{uuid.uuid4()}/action", json={"action": "submit"})
    assert r.status_code == 404


# ── Whole-branch review Item 5: a milestone agreement with zero stages ─────
# would be unusable forever once approved — no stage can be added after
# active (EDITABLE_STATUSES), and claim_milestone always requires a
# schedule_id, so no invoice could ever match it. validate_milestones never
# checked emptiness (recurring is protected the same way by
# validate_recurrence's own coherence rule) — this must be caught at submit,
# the last point it can still be fixed (add a stage, then submit again).

async def test_milestone_agreement_submit_with_zero_stages_is_refused(
        admin_client, test_engine, monkeypatch):
    vendor_id, _, user_id = await seed_vendor_and_user(test_engine)
    # An owner is set so this exercises the stage gate specifically — submit is
    # refused ahead of it when there is none (test_submit_without_an_owner_...).
    created = (await admin_client.post(AGR_URL, json=_agr_payload(
        vendor_id, agreement_type="milestone", owner_id=str(user_id)))).json()
    assert created["agreement_type"] == "milestone"

    calls = []

    async def _fake_delegate(doc_type, doc_id, action, comment, token, expected_step=None):
        calls.append((doc_type, doc_id, action))
        return {"status": "in_review", "step_idx": 1}

    monkeypatch.setattr("app.api.v1.agreements.delegate_action", _fake_delegate)

    r = await admin_client.post(f"{AGR_URL}/{created['id']}/action",
                                json={"action": "submit", "comment": None})
    assert r.status_code == 422, r.text
    assert "milestone stage" in r.text
    # The approval engine must never even be asked — this has to fail before
    # any state change, not roll one back after the fact.
    assert calls == []


async def test_milestone_agreement_submit_with_a_stage_delegates_normally(
        admin_client, test_engine, monkeypatch):
    vendor_id, _, user_id = await seed_vendor_and_user(test_engine)
    created = (await admin_client.post(AGR_URL, json=_agr_payload(
        vendor_id, agreement_type="milestone", owner_id=str(user_id), milestones=[
            {"milestone_name": "Deposit on signing", "expected_amount": "1000.00"},
        ]))).json()

    calls = []

    async def _fake_delegate(doc_type, doc_id, action, comment, token, expected_step=None):
        calls.append((doc_type, doc_id, action))
        return {"status": "in_review", "step_idx": 1}

    monkeypatch.setattr("app.api.v1.agreements.delegate_action", _fake_delegate)

    r = await admin_client.post(f"{AGR_URL}/{created['id']}/action",
                                json={"action": "submit", "comment": None})
    assert r.status_code == 200, r.text
    assert calls == [("agr", created["id"], "submit")]


async def test_non_submit_action_on_a_zero_stage_milestone_agreement_is_unaffected(
        admin_client, test_engine, monkeypatch):
    """The gate is specific to action=='submit' — an approve/return/cancel
    dispatched on the same agreement (e.g. by an out-of-band admin action)
    must not be blocked by it."""
    vendor_id, _, _ = await seed_vendor_and_user(test_engine)
    created = (await admin_client.post(AGR_URL, json=_agr_payload(
        vendor_id, agreement_type="milestone"))).json()

    async def _fake_delegate(doc_type, doc_id, action, comment, token, expected_step=None):
        return {"status": "draft", "step_idx": 0}

    monkeypatch.setattr("app.api.v1.agreements.delegate_action", _fake_delegate)

    r = await admin_client.post(f"{AGR_URL}/{created['id']}/action",
                                json={"action": "cancel", "comment": None})
    assert r.status_code == 200, r.text


# ── Owner is required to leave draft ──────────────────────────────────────
# _confirm_assignee (crud/agreement_schedule.py) asks for the owner first when
# it has to decide who confirms a period; with no owner it falls back to the
# department's manager, and with neither the task lands on a system_admin-only
# fallback — a live agreement whose periods only an admin can confirm. owner_id
# is frozen once the agreement leaves EDITABLE_STATUSES, so submit is the last
# moment the gap can still be closed.

async def test_submit_without_an_owner_is_refused(admin_client, test_engine, monkeypatch):
    vendor_id, _, _ = await seed_vendor_and_user(test_engine)
    created = (await admin_client.post(AGR_URL, json=_agr_payload(vendor_id))).json()
    assert created["owner_id"] is None

    calls = []

    async def _fake_delegate(doc_type, doc_id, action, comment, token, expected_step=None):
        calls.append((doc_type, doc_id, action))
        return {"status": "in_review", "step_idx": 1}

    monkeypatch.setattr("app.api.v1.agreements.delegate_action", _fake_delegate)

    r = await admin_client.post(f"{AGR_URL}/{created['id']}/action",
                                json={"action": "submit", "comment": None})
    assert r.status_code == 422, r.text
    assert "Owner" in r.text
    # Same contract as the milestone gate: refuse before the approval engine is
    # touched at all, rather than rolling a state change back afterwards.
    assert calls == []


async def test_draft_can_still_be_created_and_saved_without_an_owner(
        admin_client, test_engine):
    """The gate is on submit, NOT on AgreementCreate/AgreementUpdate — the
    create schema is shared with 'Save as draft', and a draft is allowed to be
    incomplete. Only leaving draft requires an owner."""
    vendor_id, _, user_id = await seed_vendor_and_user(test_engine)
    r = await admin_client.post(AGR_URL, json=_agr_payload(vendor_id))
    assert r.status_code == 201, r.text
    created = r.json()
    assert created["owner_id"] is None

    r = await admin_client.patch(f"{AGR_URL}/{created['id']}",
                                 json={"title": "Renamed while still ownerless"})
    assert r.status_code == 200, r.text

    # ...and setting one later is what unblocks the submit.
    r = await admin_client.patch(f"{AGR_URL}/{created['id']}",
                                 json={"owner_id": str(user_id)})
    assert r.status_code == 200, r.text
    assert r.json()["owner_id"] == str(user_id)


async def test_non_submit_action_without_an_owner_is_unaffected(
        admin_client, test_engine, monkeypatch):
    """Cancelling (or returning) an ownerless draft must stay possible — the
    gate is specific to action=='submit'."""
    vendor_id, _, _ = await seed_vendor_and_user(test_engine)
    created = (await admin_client.post(AGR_URL, json=_agr_payload(vendor_id))).json()

    async def _fake_delegate(doc_type, doc_id, action, comment, token, expected_step=None):
        return {"status": "cancelled", "step_idx": 0}

    monkeypatch.setattr("app.api.v1.agreements.delegate_action", _fake_delegate)

    r = await admin_client.post(f"{AGR_URL}/{created['id']}/action",
                                json={"action": "cancel", "comment": None})
    assert r.status_code == 200, r.text
