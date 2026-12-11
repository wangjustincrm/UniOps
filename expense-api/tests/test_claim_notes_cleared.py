"""ISS-0257: emptying a note and saving clears it.

The OA forms send `notes: null` for an empty note, and update_claim read every
null as "not sent", so the old note stayed and the save reported success. A
field the client did not send still means "unchanged"; a null for a field that
cannot be empty (currency, submission date) still changes nothing.
"""
import uuid
from datetime import date

import pytest
from sqlalchemy import select

import app.db.base as db_module
from app.models.expense import ExpenseClaim
from tests.conftest import _client, _make_token


async def _draft(owner: uuid.UUID, claim_type="EXP", **kw) -> uuid.UUID:
    cid = uuid.uuid4()
    async with db_module.AsyncSessionLocal() as db:
        db.add(ExpenseClaim(
            id=cid, claim_number=f"{claim_type}-T257-{cid.hex[:6]}", claim_type=claim_type,
            employee_id=owner, employee_name="X", department_name="Ops",
            submission_date=date(2026, 11, 11), status="draft", created_by=owner,
            **{"notes": "note to clear", "purpose": "Trip", **kw}))
        await db.commit()
    return cid


async def _stored(cid) -> ExpenseClaim:
    async with db_module.AsyncSessionLocal() as db:
        return (await db.execute(select(ExpenseClaim).where(ExpenseClaim.id == cid))).scalar_one()


async def _patch(cid, owner, body):
    async with _client(_make_token("requester", str(owner))) as c:
        r = await c.patch(f"/api/v1/expenses/{cid}", json=body)
    assert r.status_code == 200, r.text
    return r.json()


@pytest.mark.parametrize("claim_type", ["EXP", "MIL", "TRV", "TRA"])
async def test_null_note_clears_it(test_engine, claim_type):
    owner = uuid.uuid4()
    cid = await _draft(owner, claim_type)
    assert (await _patch(cid, owner, {"notes": None}))["notes"] is None
    assert (await _stored(cid)).notes is None


async def test_note_not_sent_is_unchanged(test_engine):
    owner = uuid.uuid4()
    cid = await _draft(owner)
    await _patch(cid, owner, {"purpose": "New purpose"})
    claim = await _stored(cid)
    assert (claim.notes, claim.purpose) == ("note to clear", "New purpose")


async def test_null_on_a_field_that_cannot_be_empty_changes_nothing(test_engine):
    owner = uuid.uuid4()
    cid = await _draft(owner)
    await _patch(cid, owner, {"currency": None, "submission_date": None,
                              "transport_modes": None, "purpose": None})
    claim = await _stored(cid)
    assert (claim.currency, claim.submission_date, claim.purpose) == (
        "CAD", date(2026, 11, 11), "Trip")


async def test_leave_dates_of_a_travel_application_can_be_cleared(test_engine):
    """Same cause: the form sends null for an emptied Leave date (WF-RET-004)."""
    owner = uuid.uuid4()
    cid = await _draft(owner, "TRA", leave_from_date=date(2026, 11, 12),
                       leave_to_date=date(2026, 11, 13))
    await _patch(cid, owner, {"leave_from_date": None, "leave_to_date": None})
    claim = await _stored(cid)
    assert (claim.leave_from_date, claim.leave_to_date) == (None, None)


async def test_custom_form_note_is_cleared(test_engine):
    """A custom form keeps its remark inside the answers it always sends."""
    owner = uuid.uuid4()
    cid = await _draft(owner, "CFM_T257", notes='{"a": "1", "_user_notes": "old"}')
    await _patch(cid, owner, {"notes": '{"a": "1", "_user_notes": ""}'})
    async with _client(_make_token("requester", str(owner))) as c:
        body = (await c.get(f"/api/v1/expenses/{cid}")).json()
    assert body["user_notes"] is None
    assert body["form_fields"] == [{"label": "a", "value": "1"}]
