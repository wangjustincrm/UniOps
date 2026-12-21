"""ISS-0293 (point 1): a post held only by a DEACTIVATED user is released when
an admin assigns it to someone else.

PORTAL.md ROLE-002 (line 358): posts "can each be held by only one active
user". Before the fix every User Management path counted inactive holders
too, so a post whose holder had been deactivated (USR-003) could never be
given to anybody. Now, on assignment only: an additional-role holder loses
that role, a primary-role holder becomes Requester, in the same transaction,
recorded in admin_audit_log (action 'post_released', entity 'user'). An
ACTIVE holder still refuses the assignment exactly as before.
"""
import io
import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.crud import user as user_crud
from app.schemas.auth import RegisterRequest


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    async def _resync(*a, **k):
        return {"resynced": []}
    monkeypatch.setattr("app.api.v1.users.approval_client.resync_inflight", _resync)


async def _clear_post(test_engine, role):
    """Same pattern as test_user_supervisor_assignment.py: the session-wide
    test DB may already hold this post from another module."""
    async with test_engine.begin() as conn:
        await conn.execute(sa.text("UPDATE users SET role = 'requester' WHERE role = :r"), {"r": role})
        await conn.execute(sa.text("DELETE FROM user_roles WHERE role_code = :r"), {"r": role})


@pytest.fixture
async def post(test_engine, request):
    role = request.param
    await _clear_post(test_engine, role)
    yield role
    await _clear_post(test_engine, role)


async def _user(test_engine, role, *, active=True, additional=None):
    factory = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as db:
        u = await user_crud.create(db, RegisterRequest(
            email=f"{role}-{uuid.uuid4().hex[:8]}@post-release.com", password="TestPass1!",
            full_name=f"PR {role} {uuid.uuid4().hex[:4]}", role=role))
        u.erp_person_code = f"E{uuid.uuid4().hex[:8]}"
        u.is_active = active
        await db.flush()
        if additional:
            await db.execute(sa.text("INSERT INTO user_roles(user_id, role_code) VALUES (:u, :r)"),
                             {"u": str(u.id), "r": additional})
        await db.commit()
        return u


async def _q(test_engine, sql, **params):
    async with test_engine.connect() as conn:
        return (await conn.execute(sa.text(sql), params)).all()


async def _role(test_engine, user_id):
    return (await _q(test_engine, "SELECT role FROM users WHERE id = :i", i=str(user_id)))[0][0]


async def _additional(test_engine, user_id):
    return {r[0] for r in await _q(test_engine, "SELECT role_code FROM user_roles WHERE user_id = :i",
                                   i=str(user_id))}


async def _audit(test_engine, user_id):
    return await _q(test_engine,
                    "SELECT before, after, cascade_summary FROM admin_audit_log "
                    "WHERE entity = 'user' AND action = 'post_released' AND record_id = :i",
                    i=str(user_id))


async def _holders(test_engine, role):
    """Every holder of `role`, primary or additional, with is_active."""
    return await _q(test_engine,
                    "SELECT u.id, u.is_active FROM users u WHERE u.role = :r "
                    "UNION ALL SELECT u.id, u.is_active FROM user_roles ur "
                    "JOIN users u ON u.id = ur.user_id WHERE ur.role_code = :r", r=role)


def _new_user_body(role):
    tag = uuid.uuid4().hex[:8]
    return {"email": f"new-{tag}@post-release.com", "full_name": f"New {tag}", "role": role,
            "password": "TestPass1!", "erp_person_code": f"N{tag}"}


# ── released: inactive primary holder ───────────────────────────────────────────

@pytest.mark.parametrize("post", ["gm"], indirect=True)
async def test_add_user_releases_post_from_inactive_primary_holder(test_engine, admin_client, post):
    old = await _user(test_engine, post, active=False)
    r = await admin_client.post("/api/v1/users", json=_new_user_body(post))
    assert r.status_code == 201, r.text
    assert await _role(test_engine, old.id) == "requester"
    rows = await _audit(test_engine, old.id)
    assert len(rows) == 1
    before, after, summary = rows[0]
    assert before == {"role": post} and after == {"role": "requester"}
    assert summary["post"] == post and summary["held_as"] == "primary"
    assert summary["assigned_to"] == r.json()["email"]


@pytest.mark.parametrize("post", ["opm"], indirect=True)
async def test_edit_user_releases_post_from_inactive_primary_holder(test_engine, admin_client, post):
    old = await _user(test_engine, post, active=False)
    new = await _user(test_engine, "requester")
    r = await admin_client.patch(f"/api/v1/users/{new.id}", json={"role": post})
    assert r.status_code == 200, r.text
    assert await _role(test_engine, new.id) == post
    assert await _role(test_engine, old.id) == "requester"
    assert len(await _audit(test_engine, old.id)) == 1


# ── released: inactive additional holder ────────────────────────────────────────

@pytest.mark.parametrize("post", ["vendor_manager"], indirect=True)
async def test_edit_user_releases_post_from_inactive_additional_holder(test_engine, admin_client, post):
    old = await _user(test_engine, "requester", active=False, additional=post)
    new = await _user(test_engine, "requester")
    r = await admin_client.patch(f"/api/v1/users/{new.id}", json={"role": post})
    assert r.status_code == 200, r.text
    assert post not in await _additional(test_engine, old.id)
    assert await _role(test_engine, old.id) == "requester"
    rows = await _audit(test_engine, old.id)
    assert len(rows) == 1
    assert rows[0][0] == {"additional_role": post} and rows[0][1] == {"additional_role": None}


# ── CSV import and From-ERP import take the same rule ──────────────────────────

@pytest.mark.parametrize("post", ["finance_manager"], indirect=True)
async def test_csv_import_releases_post_from_inactive_holder(test_engine, admin_client, post):
    old = await _user(test_engine, post, active=False)
    email = f"csv-{uuid.uuid4().hex[:8]}@post-release.com"
    csv_text = f"email,full_name,role,department_code,is_active,teams_account,password\n" \
               f"{email},CSV New,{post},,true,,TestPass1!\n"
    r = await admin_client.post("/api/v1/users/import",
                                files={"file": ("u.csv", io.BytesIO(csv_text.encode()), "text/csv")})
    assert r.status_code == 200, r.text
    assert r.json()["errors"] == [] and r.json()["created"] == 1
    assert await _role(test_engine, old.id) == "requester"
    assert len(await _audit(test_engine, old.id)) == 1


def _mock_mdm(person):
    stub = AsyncMock()
    stub.get_person.return_value = person
    ctx = AsyncMock()
    ctx.__aenter__.return_value = stub
    ctx.__aexit__.return_value = None
    return MagicMock(return_value=ctx)


@pytest.mark.parametrize("post", ["procurement_manager"], indirect=True)
async def test_erp_import_releases_post_from_inactive_holder(test_engine, admin_client, post):
    old = await _user(test_engine, "requester", active=False, additional=post)
    code = f"9{uuid.uuid4().int % 10**7:07d}"
    person = {"erp_person_code": code, "person_name": "ERP New", "department_code": None}
    with patch("app.api.v1.users.MdmClient", _mock_mdm(person)):
        r = await admin_client.post("/api/v1/users/import-from-erp", json={"items": [
            {"erp_person_code": code, "email": f"erp-{code}@post-release.com", "role": post}]})
    assert r.status_code == 200, r.text
    assert r.json()["errors"] == [] and len(r.json()["created"]) == 1
    assert post not in await _additional(test_engine, old.id)
    assert len(await _audit(test_engine, old.id)) == 1


# ── active holder: refused exactly as before, nothing released ─────────────────

@pytest.mark.parametrize("post", ["gm"], indirect=True)
async def test_active_holder_still_refuses_add_and_edit(test_engine, admin_client, post):
    holder = await _user(test_engine, post)
    r_add = await admin_client.post("/api/v1/users", json=_new_user_body(post))
    assert r_add.status_code == 409, r_add.text
    assert f"is already held by {holder.full_name}" in r_add.text
    other = await _user(test_engine, "requester")
    r_edit = await admin_client.patch(f"/api/v1/users/{other.id}", json={"role": post})
    assert r_edit.status_code == 409, r_edit.text
    assert await _role(test_engine, holder.id) == post
    assert await _audit(test_engine, holder.id) == []


@pytest.mark.parametrize("post", ["opm"], indirect=True)
async def test_active_and_inactive_holders_refused_and_inactive_kept(test_engine, admin_client, post):
    """An active holder anywhere refuses — the inactive one is not released either."""
    await _user(test_engine, post)                                    # active, primary
    inactive = await _user(test_engine, "requester", active=False, additional=post)
    other = await _user(test_engine, "requester")
    r = await admin_client.patch(f"/api/v1/users/{other.id}", json={"role": post})
    assert r.status_code == 409, r.text
    assert post in await _additional(test_engine, inactive.id)
    assert await _audit(test_engine, inactive.id) == []


# ── nothing happens on its own; a refused save releases nothing ────────────────

@pytest.mark.parametrize("post", ["gm"], indirect=True)
async def test_refused_edit_releases_nothing(test_engine, admin_client, post):
    """Release and assignment share one transaction: an edit refused later
    (unknown department → 404) leaves the inactive holder untouched."""
    old = await _user(test_engine, post, active=False)
    new = await _user(test_engine, "requester")
    r = await admin_client.patch(f"/api/v1/users/{new.id}",
                                 json={"role": post, "department_id": str(uuid.uuid4())})
    assert r.status_code == 404, r.text
    assert await _role(test_engine, old.id) == post
    assert await _role(test_engine, new.id) == "requester"
    assert await _audit(test_engine, old.id) == []


@pytest.mark.parametrize("post", ["gm"], indirect=True)
async def test_non_post_edit_releases_nothing(test_engine, admin_client, post):
    old = await _user(test_engine, post, active=False)
    new = await _user(test_engine, "requester")
    r = await admin_client.patch(f"/api/v1/users/{new.id}", json={"role": "finance_bp"})
    assert r.status_code == 200, r.text
    assert await _role(test_engine, old.id) == post
    assert await _audit(test_engine, old.id) == []


# ── reactivating the released user does not make two holders ──────────────────

@pytest.mark.parametrize("post", ["gm"], indirect=True)
async def test_reactivating_released_user_gives_single_holder(test_engine, admin_client, post):
    old = await _user(test_engine, post, active=False)
    new = await _user(test_engine, "requester")
    assert (await admin_client.patch(f"/api/v1/users/{new.id}", json={"role": post})).status_code == 200
    r = await admin_client.patch(f"/api/v1/users/{old.id}", json={"is_active": True})
    assert r.status_code == 200, r.text
    assert r.json()["role"] == "requester"
    holders = await _holders(test_engine, post)
    assert [(h[0], h[1]) for h in holders] == [(new.id, True)]
