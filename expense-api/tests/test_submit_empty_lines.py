"""ISS-0404 point 7: a 0 km trip or an empty travel line may be kept in a draft,
but the claim cannot be submitted with it, and the refusal says which line."""
import uuid

import pytest

from app.api.v1 import expenses as expenses_api
from tests.conftest import _client, _make_token

ACCOUNT = {"budget_account_id": str(uuid.uuid4()), "budget_account_code": "GA00101",
           "budget_account_name": "Travel"}


@pytest.fixture
def engine_called(monkeypatch):
    calls = []

    async def _delegate(key, claim_id, action, comment, token, expected_step=None):
        calls.append((key, action))
        return {}

    monkeypatch.setattr(expenses_api, "delegate_action", _delegate)
    return calls


def _trip(n, km, purpose="Client"):
    return {"trip_number": n, "trip_date": "2026-12-10", "from_location": "A",
            "to_location": "B", "purpose": purpose, "distance_km": km,
            "rate_per_km": "0.72", "amount": "0"}


async def _mil(c, *trips):
    r = await c.post("/api/v1/expenses", json={
        "claim_type": "MIL", "submission_date": "2026-12-10", "currency": "CAD",
        "vehicle_description": "Civic", "line_items": [], "trip_items": list(trips)})
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def _submit(c, cid):
    return await c.post(f"/api/v1/expenses/{cid}/action", json={"action": "submit"})


def _me():
    return _client(_make_token("requester", str(uuid.uuid4())))


async def test_zero_km_trip_saves_as_draft_but_is_not_submitted(test_engine, engine_called):
    async with _me() as c:
        cid = await _mil(c, _trip(1, "20"), _trip(2, "0"))
        r = await _submit(c, cid)
    assert r.status_code == 409, r.text
    assert r.json()["detail"] == (
        "Trip 2 has 0 km. Enter its distance or remove the trip before submitting.")
    assert engine_called == []


async def test_several_zero_km_trips_are_all_named(test_engine, engine_called):
    async with _me() as c:
        r = await _submit(c, await _mil(c, _trip(1, "0"), _trip(2, "5"), _trip(3, "0")))
    assert r.json()["detail"] == (
        "Trips 1 and 3 have 0 km. Enter their distance or remove the trips before submitting.")


async def test_a_normal_mileage_claim_still_submits(test_engine, engine_called):
    """Also an old one saved without a Purpose: that does not stop it now either."""
    async with _me() as c:
        r = await _submit(c, await _mil(c, _trip(1, "20"), _trip(2, "0.5", purpose="")))
    assert r.status_code == 200, r.text
    assert engine_called == [("mil", "submit")]


def _line(n, description, amount):
    return {"line_number": n, "expense_date": "2026-12-10", "description": description,
            "total_amount": amount, "tax_amount": "0", "net_amount": amount, **ACCOUNT}


async def _trv(db_session, owner, *lines):
    """A TRV draft with the given lines and one receipt."""
    from datetime import date
    from app.crud import expense as crud
    from app.models.expense import ExpenseAttachment
    from app.schemas.expense import ExpenseClaimCreate
    claim = await crud.create_claim(
        db_session, ExpenseClaimCreate(claim_type="TRV", submission_date=date(2026, 12, 10),
                                       line_items=list(lines)),
        user_id=owner, user_name="X", department_id=None, department_name="Ops")
    db_session.add(ExpenseAttachment(claim_id=claim.id, file_id=str(uuid.uuid4()),
                                     file_name="r.pdf", file_size_bytes=1))
    await db_session.commit()
    return claim.id


async def test_empty_travel_line_is_not_submitted(db_session, engine_called):
    owner = uuid.uuid4()
    cid = await _trv(db_session, owner, _line(1, "[Hotel] Inn", "100"),
                     _line(2, "[Transportation]", "0"))
    async with _client(_make_token("requester", str(owner))) as c:
        r = await _submit(c, cid)
    assert r.status_code == 409, r.text
    assert r.json()["detail"] == (
        "Line 2 has no description and no amount. Fill it in or remove it before submitting.")
    assert engine_called == []


@pytest.mark.parametrize("description, amount", [
    ("[Transportation]", "25"),          # amount only
    ("[Transportation] Taxi", "0"),      # description only
    ("[Transportation] Refund", "-25"),
])
async def test_a_travel_line_with_one_of_the_two_still_submits(
        db_session, engine_called, description, amount):
    owner = uuid.uuid4()
    cid = await _trv(db_session, owner, _line(1, description, amount))
    async with _client(_make_token("requester", str(owner))) as c:
        r = await _submit(c, cid)
    assert r.status_code == 200, r.text
    assert engine_called == [("trv", "submit")]
