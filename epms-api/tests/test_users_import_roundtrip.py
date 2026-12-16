"""ISS-0296: Portal -> User Management, CSV import and From ERP import.

1. PORTAL.md USR-004 (line 460): CSV export columns are email, full_name,
   role, department_code, is_active, teams_account, password; CSV import
   "matches users by email, creates or updates them". A file written by
   GET /users/export must therefore import back. The role check is the one
   Edit User uses (ISS-0175 / ISS-0293): dept_admin is a valid primary role;
   a role that is not being changed is not validated, so a row that keeps a
   Director / Supervisor user's current role is accepted. Giving Director or
   Supervisor to a new user or changing someone to them is still refused
   (PORTAL.md section 4.2: "not normally assigned"; waiting for the
   administrator).
   Additional roles are not a CSV column (USR-004, USR-006: assigned in
   Access Control), so an import leaves them as they are.

2. From ERP (USR-005, line 461): an item that fails when it is saved is
   reported in errors and does not undo the items saved before it: each one
   is saved in its own savepoint. Before, the failure rolled back the whole
   transaction while the response still listed the earlier ones as created
   (with a temporary password).

3. CSV import (USR-004, "reports created / updated / per-row errors"): the
   same per-row savepoint. Before, one row that failed when written made the
   whole import answer 500 with nothing saved.

4. PORTAL.md ROLE-003 (line 359): HR, Payment Officer, ERP PA Officer and
   Finance Director given as a primary role are refused with a message
   pointing to Access Control -> User Roles, the same on Add User, Edit User,
   CSV import and From ERP.
"""
import csv
import io
import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.crud import user as user_crud
from app.schemas.auth import RegisterRequest

_HEADERS = ["email", "full_name", "role", "department_code", "is_active", "teams_account", "password"]


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    async def _resync(*a, **k):
        return {"resynced": []}
    monkeypatch.setattr("app.api.v1.users.approval_client.resync_inflight", _resync)


async def _user(test_engine, role, *, additional=()):
    factory = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as db:
        u = await user_crud.create(db, RegisterRequest(
            email=f"rt-{role}-{uuid.uuid4().hex[:8]}@import-roundtrip.com", password="TestPass1!",
            full_name=f"RT {role} {uuid.uuid4().hex[:4]}", role=role))
        u.erp_person_code = f"E{uuid.uuid4().hex[:8]}"
        await db.flush()
        for r in additional:
            await db.execute(sa.text("INSERT INTO user_roles(user_id, role_code) VALUES (:u, :r)"),
                             {"u": str(u.id), "r": r})
        await db.commit()
        return u


async def _q(test_engine, sql, **params):
    async with test_engine.connect() as conn:
        return (await conn.execute(sa.text(sql), params)).all()


async def _role_of(test_engine, email):
    rows = await _q(test_engine, "SELECT role FROM users WHERE email = :e", e=email)
    return rows[0][0] if rows else None


async def _additional(test_engine, user_id):
    return {r[0] for r in await _q(test_engine,
                                   "SELECT role_code FROM user_roles WHERE user_id = :i",
                                   i=str(user_id))}


def _csv(rows):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(_HEADERS)
    for r in rows:
        w.writerow(r)
    return buf.getvalue()


async def _import(admin_client, text):
    return await admin_client.post(
        "/api/v1/users/import",
        files={"file": ("users.csv", io.BytesIO(text.encode()), "text/csv")})


# ── 1. export -> import round trip ──────────────────────────────────────────

async def test_exported_file_imports_back(test_engine, admin_client):
    """Director, Supervisor, Department Admin and Requester rows, exactly as
    GET /users/export writes them, import back as 4 updates with no errors.
    Additional roles (not a CSV column) stay as they are."""
    users = {
        "director": await _user(test_engine, "director"),
        "supervisor": await _user(test_engine, "supervisor"),
        "dept_admin": await _user(test_engine, "dept_admin", additional=("hr",)),
        "requester": await _user(test_engine, "requester", additional=("payment_officer", "finance_bp")),
    }
    emails = {u.email for u in users.values()}

    exp = await admin_client.get("/api/v1/users/export")
    assert exp.status_code == 200, exp.text
    lines = exp.text.splitlines()
    assert lines[0].split(",") == _HEADERS
    mine = [line for line in lines[1:] if line.split(",", 1)[0] in emails]
    assert len(mine) == 4
    roundtrip = "\n".join([lines[0]] + mine) + "\n"

    r = await _import(admin_client, roundtrip)
    assert r.status_code == 200, r.text
    assert r.json() == {"created": 0, "updated": 4, "errors": []}

    for role, u in users.items():
        assert await _role_of(test_engine, u.email) == role
    assert await _additional(test_engine, users["dept_admin"].id) == {"hr"}
    assert await _additional(test_engine, users["requester"].id) == {"payment_officer", "finance_bp"}

    # The same file again is still a clean no-op (idempotent).
    r2 = await _import(admin_client, roundtrip)
    assert r2.json() == {"created": 0, "updated": 4, "errors": []}


async def test_csv_dept_admin_can_be_assigned(test_engine, admin_client):
    """Department Admin is accepted exactly as Add / Edit User accepts it:
    for a new user and as a change of an existing user's role."""
    existing = await _user(test_engine, "requester")
    new_email = f"rt-new-da-{uuid.uuid4().hex[:8]}@import-roundtrip.com"
    r = await _import(admin_client, _csv([
        [existing.email, existing.full_name, "dept_admin", "", "true", "", ""],
        [new_email, "RT New Dept Admin", "dept_admin", "", "true", "", ""],
    ]))
    assert r.status_code == 200, r.text
    assert r.json() == {"created": 1, "updated": 1, "errors": []}
    assert await _role_of(test_engine, existing.email) == "dept_admin"
    assert await _role_of(test_engine, new_email) == "dept_admin"


@pytest.mark.parametrize("role", ["director", "supervisor"])
async def test_csv_director_supervisor_still_not_assignable(test_engine, admin_client, role):
    """Giving Director / Supervisor to a new user, or changing a user to it,
    is refused with the same message as before; nothing is written."""
    existing = await _user(test_engine, "requester")
    new_email = f"rt-new-{role}-{uuid.uuid4().hex[:8]}@import-roundtrip.com"
    r = await _import(admin_client, _csv([
        [existing.email, existing.full_name, role, "", "true", "", ""],
        [new_email, f"RT New {role}", role, "", "true", "", ""],
    ]))
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["created"] == 0 and data["updated"] == 0
    assert data["errors"] == [
        f"Row 2 ({existing.email}): invalid role '{role}'",
        f"Row 3 ({new_email}): invalid role '{role}'",
    ]
    assert await _role_of(test_engine, existing.email) == "requester"
    assert await _role_of(test_engine, new_email) is None


async def test_csv_director_can_be_changed_to_a_valid_role(test_engine, admin_client):
    u = await _user(test_engine, "director")
    r = await _import(admin_client, _csv([[u.email, u.full_name, "requester", "", "true", "", ""]]))
    assert r.json() == {"created": 0, "updated": 1, "errors": []}
    assert await _role_of(test_engine, u.email) == "requester"


# ── PORTAL.md ROLE-003: additional-only roles as a primary role ─────────────
# "ERP PA Officer, Payment Officer, Finance Director and HR cannot be primary
# roles; an attempt is refused with a message pointing to Additional Roles."
# Same message on Add User, Edit User, CSV import and From ERP.

_ADDITIONAL_ONLY = {"hr": "HR", "payment_officer": "Payment Officer",
                    "erp_pa_officer": "ERP PA Officer", "finance_director": "Finance Director"}


def _role003(role):
    return (f"{_ADDITIONAL_ONLY[role]} can only be an additional role — assign it in "
            f"Access Control → User Roles.")


@pytest.mark.parametrize("role", list(_ADDITIONAL_ONLY))
async def test_csv_additional_only_role_refused_pointing_to_access_control(test_engine, admin_client, role):
    u = await _user(test_engine, "requester")
    new_email = f"rt-new-{role}-{uuid.uuid4().hex[:8]}@import-roundtrip.com"
    r = await _import(admin_client, _csv([
        [u.email, u.full_name, role, "", "true", "", ""],
        [new_email, "RT New", role, "", "true", "", ""],
    ]))
    data = r.json()
    assert data["created"] == 0 and data["updated"] == 0
    assert data["errors"] == [f"Row 2 ({u.email}): {_role003(role)}",
                              f"Row 3 ({new_email}): {_role003(role)}"]
    assert await _role_of(test_engine, u.email) == "requester"
    assert await _role_of(test_engine, new_email) is None


@pytest.mark.parametrize("role", list(_ADDITIONAL_ONLY))
async def test_add_user_additional_only_role_refused_pointing_to_access_control(admin_client, role):
    r = await admin_client.post("/api/v1/users", json={
        "email": f"rt-add-{role}-{uuid.uuid4().hex[:8]}@import-roundtrip.com",
        "full_name": "RT Add", "password": "TestPass1!", "role": role,
        "erp_person_code": f"A{uuid.uuid4().hex[:8]}"})
    assert r.status_code == 422, r.text
    assert r.json()["detail"] == _role003(role)


@pytest.mark.parametrize("role", list(_ADDITIONAL_ONLY))
async def test_edit_user_additional_only_role_refused_pointing_to_access_control(test_engine, admin_client, role):
    u = await _user(test_engine, "requester")
    r = await admin_client.patch(f"/api/v1/users/{u.id}", json={"role": role})
    assert r.status_code == 422, r.text
    assert r.json()["detail"] == _role003(role)
    assert await _role_of(test_engine, u.email) == "requester"


@pytest.mark.parametrize("role", list(_ADDITIONAL_ONLY))
async def test_erp_additional_only_role_refused_pointing_to_access_control(test_engine, admin_client, role):
    code = f"H{uuid.uuid4().hex[:8]}"
    person = {"erp_person_code": code, "person_name": "RT ERP Extra", "department_code": None}
    with patch("app.api.v1.users.MdmClient", _mdm({code: person})):
        r = await admin_client.post("/api/v1/users/import-from-erp", json={"items": [
            {"erp_person_code": code, "email": f"rt-{code}@import-roundtrip.com", "role": role}]})
    data = r.json()
    assert data["created"] == []
    assert data["errors"] == [{"erp_person_code": code, "reason": _role003(role)}]


async def test_other_invalid_roles_keep_their_messages(test_engine, admin_client):
    """Only the four additional-only roles get the ROLE-003 text."""
    r = await admin_client.post("/api/v1/users", json={
        "email": f"rt-add-dir-{uuid.uuid4().hex[:8]}@import-roundtrip.com",
        "full_name": "RT Add", "password": "TestPass1!", "role": "director",
        "erp_person_code": f"A{uuid.uuid4().hex[:8]}"})
    assert r.status_code == 422
    assert r.json()["detail"].startswith("Invalid role. Must be one of: ")
    u = await _user(test_engine, "requester")
    r = await admin_client.patch(f"/api/v1/users/{u.id}", json={"role": "not_a_role"})
    assert r.json()["detail"].startswith("Invalid role. Must be one of: ")
    code = f"D{uuid.uuid4().hex[:8]}"
    person = {"erp_person_code": code, "person_name": "RT ERP Dir", "department_code": None}
    with patch("app.api.v1.users.MdmClient", _mdm({code: person})):
        r = await admin_client.post("/api/v1/users/import-from-erp", json={"items": [
            {"erp_person_code": code, "email": f"rt-{code}@import-roundtrip.com", "role": "director"}]})
    assert r.json()["errors"] == [{"erp_person_code": code, "reason": "invalid role: director"}]


# ── CSV: a row that fails when saved does not undo the others ───────────────

async def test_csv_row_failing_at_save_does_not_undo_the_others(test_engine, admin_client):
    """Row 3's Teams account and row 5's full name (an existing user) are
    longer than their columns (255): they pass every check and fail only when
    written. Before, the whole import answered 500 and nothing was saved. Now
    rows 2 and 4 are saved and counted, rows 3 and 5 are listed under errors
    with a plain reason (ISS-0301) and are not saved."""
    tag = uuid.uuid4().hex[:8]
    e1, e2, e3 = (f"rt-csv{n}-{tag}@import-roundtrip.com" for n in (1, 2, 3))
    old = await _user(test_engine, "requester")
    r = await _import(admin_client, _csv([
        [e1, "RT CSV One", "requester", "", "true", "", ""],
        [e2, "RT CSV Two", "requester", "", "true", "t" * 300 + "@x.com", ""],
        [e3, "RT CSV Three", "requester", "", "true", "", ""],
        [old.email, "N" * 300, "requester", "", "true", "", ""],
    ]))
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["created"] == 2 and data["updated"] == 0
    assert data["errors"] == [
        f"Row 3 ({e2}): Teams account is longer than 255 characters",
        f"Row 5 ({old.email}): Full name is longer than 255 characters",
    ]
    assert await _role_of(test_engine, e1) == "requester"
    assert await _role_of(test_engine, e2) is None
    assert await _role_of(test_engine, e3) == "requester"
    rows = await _q(test_engine, "SELECT full_name FROM users WHERE id = :i", i=str(old.id))
    assert rows[0][0] == old.full_name


async def test_csv_failed_row_does_not_claim_its_post(test_engine, admin_client):
    """A row that fails when saved does not take its post for the rest of the
    file (ROLE-002): a later row for the same post is saved."""
    async def _clear():
        async with test_engine.begin() as conn:
            await conn.execute(sa.text("UPDATE users SET role = 'requester' WHERE role = 'vendor_manager'"))
            await conn.execute(sa.text("DELETE FROM user_roles WHERE role_code = 'vendor_manager'"))
    await _clear()
    try:
        tag = uuid.uuid4().hex[:8]
        bad, good = (f"rt-csvvm{n}-{tag}@import-roundtrip.com" for n in (1, 2))
        r = await _import(admin_client, _csv([
            [bad, "RT CSV VM Bad", "vendor_manager", "", "true", "t" * 300, ""],
            [good, "RT CSV VM Good", "vendor_manager", "", "true", "", ""],
        ]))
        assert r.status_code == 200, r.text
        data = r.json()
        assert data["created"] == 1
        assert data["errors"] == [f"Row 2 ({bad}): Teams account is longer than 255 characters"]
        assert await _role_of(test_engine, good) == "vendor_manager"
        assert await _role_of(test_engine, bad) is None
    finally:
        await _clear()


# ── 2. From ERP: an item that fails when saved does not undo the others ─────

def _mdm(persons):
    stub = AsyncMock()

    async def _get_person(code):
        return persons.get(code)

    stub.get_person.side_effect = _get_person
    ctx = AsyncMock()
    ctx.__aenter__.return_value = stub
    ctx.__aexit__.return_value = None
    return MagicMock(return_value=ctx)


async def test_erp_item_failing_at_save_does_not_undo_earlier_items(test_engine, admin_client):
    """Item 2's e-mail is longer than the column (255): it passes every check
    and fails only when written. Items 1 and 3 are created (and exist);
    item 2 is in errors, gets no temporary password and is not saved."""
    tag = uuid.uuid4().hex[:6]
    codes = [f"R{tag}{n}" for n in (1, 2, 3)]
    emails = [f"rt-erp1-{tag}@import-roundtrip.com",
              "e" * 300 + "@import-roundtrip.com",
              f"rt-erp3-{tag}@import-roundtrip.com"]
    persons = {c: {"erp_person_code": c, "person_name": f"RT ERP {c}", "department_code": None}
               for c in codes}
    with patch("app.api.v1.users.MdmClient", _mdm(persons)):
        r = await admin_client.post("/api/v1/users/import-from-erp", json={"items": [
            {"erp_person_code": c, "email": e} for c, e in zip(codes, emails)]})
    assert r.status_code == 200, r.text
    data = r.json()
    assert [c["email"] for c in data["created"]] == [emails[0], emails[2]]
    assert all(c["temp_password"] for c in data["created"])
    assert data["errors"] == [{"erp_person_code": codes[1],
                               "reason": "E-mail is longer than 255 characters"}]
    saved = {row[0] for row in await _q(
        test_engine, "SELECT erp_person_code FROM users WHERE erp_person_code = ANY(:c)", c=codes)}
    assert saved == {codes[0], codes[2]}


async def test_erp_failed_item_does_not_claim_its_post(test_engine, admin_client):
    """An item that fails when saved does not take its post for the rest of
    the import (ROLE-002): a later item for the same post is created."""
    async def _clear():
        async with test_engine.begin() as conn:
            await conn.execute(sa.text("UPDATE users SET role = 'requester' WHERE role = 'vendor_manager'"))
            await conn.execute(sa.text("DELETE FROM user_roles WHERE role_code = 'vendor_manager'"))
    await _clear()
    try:
        tag = uuid.uuid4().hex[:6]
        codes = [f"V{tag}{n}" for n in (1, 2)]
        persons = {c: {"erp_person_code": c, "person_name": f"RT VM {c}", "department_code": None}
                   for c in codes}
        good = f"rt-vm2-{tag}@import-roundtrip.com"
        with patch("app.api.v1.users.MdmClient", _mdm(persons)):
            r = await admin_client.post("/api/v1/users/import-from-erp", json={"items": [
                {"erp_person_code": codes[0], "email": "v" * 300 + "@import-roundtrip.com",
                 "role": "vendor_manager"},
                {"erp_person_code": codes[1], "email": good, "role": "vendor_manager"},
            ]})
        assert r.status_code == 200, r.text
        data = r.json()
        assert [c["email"] for c in data["created"]] == [good]
        assert [e["erp_person_code"] for e in data["errors"]] == [codes[0]]
        assert await _role_of(test_engine, good) == "vendor_manager"
    finally:
        await _clear()
