"""ISS-0293 (point 2): Portal → User Management re-saves a user with the role
it already has.

AdminPanel.tsx's Edit User always sends role = the user's current role. For a
user whose primary role is outside VALID_ROLES (director / supervisor —
PORTAL.md §4.2 "not normally assigned") PATCH /users/{id} answered 422 and
nothing was saved, so such a user could not be edited at all (USR-002: name,
email, department, Supervisor, ... are editable on any user).

An unchanged role is no longer validated; ASSIGNING one of those roles to a
user who does not hold it is still refused exactly as before (whether they may
be assigned is an open question for the administrator, not decided here).
"""
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.crud import user as user_crud
from app.schemas.auth import RegisterRequest


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    async def _resync(*a, **k):
        return {"resynced": []}
    monkeypatch.setattr("app.api.v1.users.approval_client.resync_inflight", _resync)


async def _user(test_engine, role):
    factory = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as db:
        u = await user_crud.create(db, RegisterRequest(
            email=f"{role}-{uuid.uuid4().hex[:8]}@example.com", password="TestPass1!",
            full_name=f"Resave {role}", role=role))
        u.erp_person_code = f"E{uuid.uuid4().hex[:8]}"
        await db.commit()
        return u


async def _row(test_engine, user_id):
    factory = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as db:
        return (await db.execute(text("SELECT role, full_name FROM users WHERE id = :i"),
                                 {"i": str(user_id)})).first()


def _edit_body(u, **changes):
    """What AdminPanel.tsx handleSave (edit) sends."""
    body = {"email": u.email, "full_name": u.full_name, "role": u.role,
            "department_id": None, "supervisor_id": None, "is_active": True,
            "teams_account": None, "erp_person_code": u.erp_person_code}
    body.update(changes)
    return body


@pytest.mark.parametrize("role", ["director", "supervisor", "dept_admin"])
async def test_resave_with_current_role_saves_the_other_fields(admin_client, test_engine, role):
    u = await _user(test_engine, role)
    r = await admin_client.patch(f"/api/v1/users/{u.id}",
                                 json=_edit_body(u, full_name="Renamed by admin"))
    assert r.status_code == 200, r.text
    assert r.json()["role"] == role
    row = await _row(test_engine, u.id)
    assert row.role == role and row.full_name == "Renamed by admin"


@pytest.mark.parametrize("role", ["director", "supervisor"])
async def test_assigning_unassignable_role_still_refused(admin_client, test_engine, role):
    u = await _user(test_engine, "requester")
    r = await admin_client.patch(f"/api/v1/users/{u.id}", json=_edit_body(u, role=role))
    assert r.status_code == 422, r.text
    assert "Invalid role" in r.text
    assert (await _row(test_engine, u.id)).role == "requester"


async def test_director_can_be_changed_to_a_valid_role(admin_client, test_engine):
    u = await _user(test_engine, "director")
    r = await admin_client.patch(f"/api/v1/users/{u.id}", json=_edit_body(u, role="requester"))
    assert r.status_code == 200, r.text
    assert (await _row(test_engine, u.id)).role == "requester"


async def test_unknown_role_still_refused(admin_client, test_engine):
    u = await _user(test_engine, "requester")
    r = await admin_client.patch(f"/api/v1/users/{u.id}", json={"role": "not_a_role"})
    assert r.status_code == 422, r.text
