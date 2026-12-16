"""ISS-0293 (point 1), Access Control → User Roles (PUT /authz/users/{id}/roles).

PORTAL.md ROLE-002 (line 358): a post can be held by only one ACTIVE user. A
post still held by a deactivated user is released from them when an admin
assigns it here: an additional role is removed (before the new holder's row is
inserted, so uq_user_roles_singleton_post is never hit), a primary role becomes
Requester, one audit_log row each. An active holder still refuses (409).
"""
import uuid

import pytest
import sqlalchemy as sa
from httpx import ASGITransport, AsyncClient

from app.core.security import create_access_token
from app.main import app
from scripts.seed_authz import seed_authz

pytestmark = pytest.mark.asyncio
BASE = "/identity/v1"


@pytest.fixture
async def seeded(db_session, monkeypatch):
    await db_session.execute(sa.text(
        "ALTER TABLE company_config ADD COLUMN IF NOT EXISTS role_permissions jsonb DEFAULT '{}'::jsonb"))
    await db_session.execute(sa.text(
        "ALTER TABLE company_config ADD COLUMN IF NOT EXISTS custom_roles jsonb DEFAULT '[]'::jsonb"))
    await seed_authz(db_session)
    await db_session.commit()

    async def _resync(*a, **k):
        return {"resynced": []}
    monkeypatch.setattr("app.api.v1.authz.approval_client.resync_inflight", _resync)
    yield


async def _clear_post(db, role):
    await db.execute(sa.text("UPDATE users SET role = 'requester' WHERE role = :r"), {"r": role})
    await db.execute(sa.text("DELETE FROM user_roles WHERE role_code = :r"), {"r": role})
    await db.commit()


async def _user(db, *, role="requester", active=True, additional=None, name="U"):
    uid = uuid.uuid4()
    await db.execute(sa.text(
        "INSERT INTO users (id, email, hashed_password, full_name, role, is_active, mfa_enabled, "
        "must_change_password, notification_channel, erp_imported) "
        "VALUES (:i, :e, 'x', :n, :r, :a, false, false, 'email_only', false)"),
        {"i": str(uid), "e": f"{uid}@t.co", "n": name, "r": role, "a": active})
    if additional:
        await db.execute(sa.text("INSERT INTO user_roles(user_id, role_code) VALUES (:u, :r)"),
                         {"u": str(uid), "r": additional})
    await db.commit()
    return uid


def _client():
    token = create_access_token(str(uuid.uuid4()), "system_admin")
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test",
                       headers={"Authorization": f"Bearer {token}"})


async def _one(db, sql, **p):
    return (await db.execute(sa.text(sql), p)).all()


async def _audit(db, uid):
    return await _one(db, "SELECT action, object_type, detail FROM audit_log "
                          "WHERE action = 'post_released' AND object_id = :i", i=str(uid))


async def test_inactive_primary_holder_released(seeded, db_session):
    await _clear_post(db_session, "gm")
    old = await _user(db_session, role="gm", active=False, name="Old GM")
    new = await _user(db_session)
    async with _client() as c:
        r = await c.put(f"{BASE}/authz/users/{new}/roles",
                        json={"primary": "requester", "additional": ["gm"]})
    assert r.status_code == 200, r.text
    db_session.expire_all()
    assert (await _one(db_session, "SELECT role FROM users WHERE id = :i", i=str(old)))[0][0] == "requester"
    assert {x[0] for x in await _one(db_session, "SELECT role_code FROM user_roles WHERE user_id = :i",
                                     i=str(new))} == {"gm"}
    rows = await _audit(db_session, old)
    assert len(rows) == 1 and rows[0][1] == "user"
    assert rows[0][2]["post"] == "gm" and rows[0][2]["held_as"] == "primary"
    assert rows[0][2]["assigned_to_id"] == str(new)
    await _clear_post(db_session, "gm")


async def test_inactive_additional_holder_released(seeded, db_session):
    await _clear_post(db_session, "vendor_manager")
    old = await _user(db_session, active=False, additional="vendor_manager")
    new = await _user(db_session)
    async with _client() as c:
        r = await c.put(f"{BASE}/authz/users/{new}/roles",
                        json={"primary": "requester", "additional": ["vendor_manager"]})
    assert r.status_code == 200, r.text
    holders = await _one(db_session, "SELECT user_id FROM user_roles WHERE role_code = 'vendor_manager'")
    assert [h[0] for h in holders] == [new]
    rows = await _audit(db_session, old)
    assert len(rows) == 1 and rows[0][2]["held_as"] == "additional"
    await _clear_post(db_session, "vendor_manager")


async def test_active_holder_still_refuses_and_inactive_kept(seeded, db_session):
    await _clear_post(db_session, "opm")
    active = await _user(db_session, additional="opm", name="Active OPM")
    inactive = await _user(db_session, role="opm", active=False)
    new = await _user(db_session)
    async with _client() as c:
        r = await c.put(f"{BASE}/authz/users/{new}/roles",
                        json={"primary": "requester", "additional": ["opm"]})
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["conflict"]["held_by"] == str(active)
    assert r.json()["detail"]["message"].startswith("Operations Manager is already held by Active OPM.")
    db_session.expire_all()
    assert (await _one(db_session, "SELECT role FROM users WHERE id = :i", i=str(inactive)))[0][0] == "opm"
    assert await _audit(db_session, inactive) == []
    await _clear_post(db_session, "opm")


async def test_reactivated_released_user_is_not_a_second_holder(seeded, db_session):
    await _clear_post(db_session, "finance_manager")
    old = await _user(db_session, active=False, additional="finance_manager")
    new = await _user(db_session)
    async with _client() as c:
        r = await c.put(f"{BASE}/authz/users/{new}/roles",
                        json={"primary": "requester", "additional": ["finance_manager"]})
    assert r.status_code == 200, r.text
    await db_session.execute(sa.text("UPDATE users SET is_active = true WHERE id = :i"), {"i": str(old)})
    await db_session.commit()
    holders = await _one(db_session,
                         "SELECT u.id FROM users u WHERE u.role = 'finance_manager' AND u.is_active "
                         "UNION ALL SELECT ur.user_id FROM user_roles ur JOIN users u ON u.id = ur.user_id "
                         "WHERE ur.role_code = 'finance_manager' AND u.is_active")
    assert [h[0] for h in holders] == [new]
    await _clear_post(db_session, "finance_manager")
