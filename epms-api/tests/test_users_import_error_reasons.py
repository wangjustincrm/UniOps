"""ISS-0301: From ERP import and CSV import report a failed item / row in
plain words, never the raw exception text.

Before, a failed From ERP item's reason was f"db error: {e}" and a failed CSV
row's error f"Row {i}: {exc}". SQLAlchemy's text lists the INSERT statement,
every value written and the new user's bcrypt password hash ("$2b$..."); a
pydantic error quotes the value typed (a CSV password included). Now:
- a value too long for its column names the field ("E-mail is longer than
  255 characters");
- any other database error: "Could not be saved (database error), see the
  server log";
- the detail goes to the server log with the item's ERP code / row number,
  without the values, the password or its hash.
PRD: PORTAL.md USR-004 (line 460, "reports ... per-row errors") and USR-005
(line 461) do not word the errors; the other messages on the page name the
field and the rule (e.g. "invalid role 'director'").
"""
import csv
import io
import logging
import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.crud import user as user_crud
from app.schemas.auth import RegisterRequest

_HEADERS = ["email", "full_name", "role", "department_code", "is_active", "teams_account", "password"]
_GENERIC = "Could not be saved (database error), see the server log"
_RAW_MARKERS = ("[SQL:", "[parameters:", "$2b$", "sqlalche.me", "asyncpg", "INSERT", "UPDATE")


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    async def _resync(*a, **k):
        return {"resynced": []}
    monkeypatch.setattr("app.api.v1.users.approval_client.resync_inflight", _resync)


@pytest.fixture
def log(caplog):
    caplog.set_level(logging.WARNING, logger="app.api.v1.users")
    return caplog


def _no_raw(text: str) -> None:
    for marker in _RAW_MARKERS:
        assert marker not in text, f"{marker!r} in {text!r}"


def _mdm(persons=None, raises=None):
    stub = AsyncMock()

    async def _get_person(code):
        if raises is not None:
            raise raises
        return (persons or {}).get(code)

    stub.get_person.side_effect = _get_person
    ctx = AsyncMock()
    ctx.__aenter__.return_value = stub
    ctx.__aexit__.return_value = None
    return MagicMock(return_value=ctx)


async def _erp(admin_client, items, persons=None, raises=None):
    with patch("app.api.v1.users.MdmClient", _mdm(persons, raises)):
        return await admin_client.post("/api/v1/users/import-from-erp", json={"items": items})


def _person(code):
    return {"erp_person_code": code, "person_name": f"RE ERP {code}", "department_code": None}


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


async def _user(test_engine):
    factory = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as db:
        u = await user_crud.create(db, RegisterRequest(
            email=f"re-{uuid.uuid4().hex[:8]}@import-reasons.com", password="TestPass1!",
            full_name="RE Existing", role="requester"))
        await db.commit()
        return u


# ── From ERP ────────────────────────────────────────────────────────────────

async def test_erp_too_long_value_names_the_field(admin_client, log):
    code = f"L{uuid.uuid4().hex[:8]}"
    r = await _erp(admin_client, [{"erp_person_code": code, "email": "e" * 300 + "@x.com"}],
                   {code: _person(code)})
    assert r.status_code == 200, r.text
    [err] = r.json()["errors"]
    _no_raw(err["reason"])
    assert err == {"erp_person_code": code, "reason": "E-mail is longer than 255 characters"}
    # The detail is in the server log, with the item's code, without the values.
    assert code in log.text and "22001" in log.text
    assert "$2b$" not in log.text and "e" * 50 not in log.text


async def test_erp_other_database_error_is_generic(admin_client, log, monkeypatch):
    """A value the admin did not type (here a password hash too long for its
    column) cannot be named: the generic reason, the detail in the log."""
    monkeypatch.setattr("app.api.v1.users.hash_password", lambda p: "x" * 300)
    code = f"G{uuid.uuid4().hex[:8]}"
    r = await _erp(admin_client, [{"erp_person_code": code, "email": f"re-{code}@x.com"}],
                   {code: _person(code)})
    [err] = r.json()["errors"]
    _no_raw(err["reason"])
    assert err == {"erp_person_code": code, "reason": _GENERIC}
    assert code in log.text and "x" * 50 not in log.text


async def test_erp_mirror_error_is_plain(admin_client, log):
    code = f"M{uuid.uuid4().hex[:8]}"
    r = await _erp(admin_client, [{"erp_person_code": code, "email": f"re-{code}@x.com"}],
                   raises=RuntimeError("connect failed http://mdm-api:8000/api/v1/erp/persons"))
    [err] = r.json()["errors"]
    assert err == {"erp_person_code": code,
                   "reason": "Could not read this person from the ERP mirror, see the server log"}
    assert code in log.text and "connect failed" in log.text


# ── CSV import ──────────────────────────────────────────────────────────────

async def test_csv_invalid_value_names_the_field_without_the_value(admin_client):
    """A value the new-user schema refuses: plain reason, never the value
    typed (the password, here)."""
    tag = uuid.uuid4().hex[:8]
    short_pw, long_name = (f"re-pw-{tag}@import-reasons.com", f"re-nm-{tag}@import-reasons.com")
    r = await _import(admin_client, _csv([
        [short_pw, "RE Short Password", "requester", "", "true", "", "Ab1#x"],
        [long_name, "N" * 300, "requester", "", "true", "", ""],
    ]))
    assert r.status_code == 200, r.text
    errors = r.json()["errors"]
    assert errors == [
        f"Row 2 ({short_pw}): Password must be at least 8 characters",
        f"Row 3 ({long_name}): Full name is longer than 255 characters",
    ]
    text = " ".join(errors)
    _no_raw(text)
    assert "Ab1#x" not in text and "N" * 20 not in text and "validation error" not in text


async def test_csv_other_database_error_is_generic(test_engine, admin_client, log, monkeypatch):
    """Existing user, a new password in the row, and a hash too long for its
    column: the generic reason; neither the password nor the hash anywhere."""
    monkeypatch.setattr("app.api.v1.users.hash_password", lambda p: "x" * 300)
    u = await _user(test_engine)
    r = await _import(admin_client, _csv([[u.email, u.full_name, "requester", "", "true", "", "NewPass123!"]]))
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["updated"] == 0
    assert data["errors"] == [f"Row 2 ({u.email}): {_GENERIC}"]
    assert "row 2" in log.text.lower() and u.email in log.text
    assert "NewPass123!" not in log.text and "x" * 50 not in log.text and "$2b$" not in log.text
