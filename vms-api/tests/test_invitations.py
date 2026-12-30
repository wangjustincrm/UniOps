"""Invitations + the public registration form (VMS phase 1, slice A).

Every denial test has a matching admission test next to it, so a check that
refuses everybody cannot pass.
"""
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.v1 import public as public_api
from app.core import public_guard
from app.core.config import settings
from app.core.plant_time import plant_day_start, plant_today
from app.main import create_app
from app.models.audit_log import AuditLog
from app.models.invitation import Invitation, InvitationEntry
from app.models.visitor import Visitor
from app.services import invitations as svc
from app.services import notifications as notifications_svc
from tests.conftest import authed_client, make_token, make_user

PUBLIC_FIELDS = {
    "company_or_event", "start_date", "end_date", "host_name", "zone_label", "is_open",
    "is_full", "health_questions_required", "health_questions", "entries", "edit_key",
}
PUBLIC_ENTRY_FIELDS = {
    "id", "first_name", "last_name", "company_name", "job_title", "phone", "email",
    "visitor_type", "visit_date", "is_late",
}
GMP_ANSWERS = {"fever_cough": "no", "open_wounds": "no",
               "contact_infectious": "no", "food_allergens": "no"}


# ── Fixtures / helpers ──────────────────────────────────────────────────────-

@pytest.fixture(autouse=True)
def _fresh_limiter():
    public_guard.limiter.reset()
    yield
    public_guard.limiter.reset()


@pytest.fixture
def sent_emails(monkeypatch):
    """Capture outbound email instead of reaching SMTP."""
    out: list[dict] = []

    async def _fake(*, cfg, to, subject, body):  # noqa: ARG001
        out.append({"to": to, "subject": subject, "body": body})
        return True

    monkeypatch.setattr(notifications_svc, "_send_email", _fake)
    return out


def public_client(ip: str = "203.0.113.10") -> AsyncClient:
    return AsyncClient(
        transport=ASGITransport(app=create_app(), client=(ip, 40000)),
        base_url="http://test",
    )


def _payload(**over) -> dict:
    today = plant_today()
    body = {
        "company_or_event": "Acme Audit Week",
        "visit_purpose": "audit",
        "access_area": "office",
        "start_date": today.isoformat(),
        "end_date": (today + timedelta(days=4)).isoformat(),
        "arrival_time": "09:00",
        "departure_time": "17:00",
        "contact_name": "Carla Contact",
        "contact_email": "carla@acme.example",
        "message": "Please bring ID.",
        "expected_visitors": 5,
        "ppe_needed": True,
        "ppe_notes": "Safety shoes",
    }
    body.update(over)
    return body


def _row(**over) -> dict:
    body = {
        "first_name": "Vera", "last_name": "Visitor", "company_name": "Acme",
        "job_title": "Auditor", "phone": "+1-555-0101", "email": None,
        "visitor_type": "auditor", "visit_date": plant_today().isoformat(),
    }
    body.update(over)
    return body


def _token(url: str) -> str:
    assert url.startswith(settings.VMS_PUBLIC_URL.rstrip("/") + "/register/")
    return url.rsplit("/", 1)[1]


async def _create(client, **over) -> tuple[dict, str]:
    resp = await client.post("/api/v1/invitations", json=_payload(**over))
    assert resp.status_code == 201, resp.text
    body = resp.json()
    return body, _token(body["registration_url"])


def _factory(test_engine):
    return async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)


async def _audit_rows(test_engine, **where) -> list[AuditLog]:
    async with _factory(test_engine)() as db:
        q = select(AuditLog)
        for k, v in where.items():
            q = q.where(getattr(AuditLog, k) == v)
        return list((await db.execute(q.order_by(AuditLog.id))).scalars().all())


# ── Host API ────────────────────────────────────────────────────────────────-

class Browser:
    """One phone on the public form: its own address and the row keys it kept."""

    def __init__(self, client: AsyncClient, token: str) -> None:
        self.c, self.token, self.keys = client, token, []

    @property
    def headers(self) -> dict:
        return {"X-Row-Keys": ",".join(self.keys)} if self.keys else {}

    def url(self, rest: str = "") -> str:
        return f"/api/v1/public/invitations/{self.token}{rest}"

    async def form(self):
        return await self.c.get(self.url(), headers=self.headers)

    async def add(self, **row):
        resp = await self.c.post(self.url("/entries"), json=_row(**row), headers=self.headers)
        if resp.status_code == 201:
            self.keys.append(resp.json()["edit_key"])
        return resp

    async def put(self, entry_id: str, **row):
        return await self.c.put(self.url(f"/entries/{entry_id}"), json=_row(**row), headers=self.headers)

    async def delete(self, entry_id: str):
        return await self.c.delete(self.url(f"/entries/{entry_id}"), headers=self.headers)


async def test_create_invitation_emails_contact_and_host(requester, sent_emails):
    user, client = requester
    body, token = await _create(client)
    assert body["status"] == "open"
    assert body["host_id"] == str(user.id)
    assert body["email_sent"] is True
    assert body["entries"] == []
    assert len(token) >= 40
    # One email to the contact, one copy to the Host; fixed subjects.
    assert [m["to"] for m in sent_emails] == ["carla@acme.example", user.email]
    assert sent_emails[0]["subject"] == notifications_svc.INVITATION_SUBJECT
    assert sent_emails[1]["subject"] == notifications_svc.INVITATION_HOST_COPY_SUBJECT
    assert body["registration_url"] in sent_emails[0]["body"]


async def test_typed_text_never_reaches_the_subject(requester, sent_emails):
    _, client = requester
    await _create(client, company_or_event="Evil\r\nBcc: x@y.z <b>bold</b>",
                  message="<a href='http://evil'>click</a>")
    for m in sent_emails:
        assert "Evil" not in m["subject"] and "<" not in m["subject"]
    # Body is plain text: the text is there exactly as typed, nothing rendered.
    assert "<a href='http://evil'>click</a>" in sent_emails[0]["body"]


async def test_link_base_comes_from_server_config_not_the_request(requester, sent_emails):
    _, client = requester
    resp = await client.post(
        "/api/v1/invitations", json=_payload(),
        headers={"Host": "evil.example", "Origin": "https://evil.example",
                 "X-Forwarded-Host": "evil.example"},
    )
    assert resp.status_code == 201, resp.text
    url = resp.json()["registration_url"]
    assert url.startswith(settings.VMS_PUBLIC_URL.rstrip("/") + "/register/")
    assert "evil" not in sent_emails[0]["body"]


async def test_link_is_stored_and_shown_to_the_host(requester, test_engine, sent_emails):
    _, client = requester
    body, token = await _create(client)
    async with _factory(test_engine)() as db:
        inv = (await db.execute(select(Invitation).where(Invitation.id == uuid.UUID(body["id"])))).scalar_one()
    assert inv.token == token
    assert token not in str(svc.snapshot(inv))
    assert "token" not in body
    # The detail page can always show the same link (and QR code).
    got = (await client.get(f"/api/v1/invitations/{body['id']}")).json()
    assert got["registration_url"] == body["registration_url"]
    # The list does not carry it.
    listed = (await client.get("/api/v1/invitations")).json()["items"]
    assert all(i["registration_url"] is None for i in listed)

async def test_create_rejects_bad_input(requester, sent_emails):
    _, client = requester
    bad = [
        _payload(contact_email="not-an-email"),
        _payload(end_date=(plant_today() - timedelta(days=1)).isoformat(),
                 start_date=(plant_today() - timedelta(days=2)).isoformat()),
        _payload(end_date=(plant_today() - timedelta(days=1)).isoformat()),   # end before start
        _payload(company_or_event="x" * 201),
        _payload(expected_visitors=0),
        _payload(expected_visitors=201),
        _payload(end_date=(plant_today() + timedelta(days=40)).isoformat()),
        _payload(access_area="no_such_zone"),
        _payload(departure_time="08:00"),
        {**_payload(), "registration_base_url": "https://evil.example"},       # not accepted
    ]
    for p in bad:
        resp = await client.post("/api/v1/invitations", json=p)
        assert resp.status_code == 422, (p, resp.text)
    # Admission: the same payload with good values is accepted.
    assert (await client.post("/api/v1/invitations", json=_payload())).status_code == 201


async def test_auditor_cannot_create_but_requester_can(auditor, requester, sent_emails):
    _, aud = auditor
    assert (await aud.post("/api/v1/invitations", json=_payload())).status_code == 403
    _, req = requester
    assert (await req.post("/api/v1/invitations", json=_payload())).status_code == 201


async def test_visibility_matches_visits(test_engine, sent_emails):
    dept = uuid.uuid4()
    host = await make_user(test_engine, role="requester", department_id=dept)
    other = await make_user(test_engine, role="requester")
    manager = await make_user(test_engine, role="dept_manager", department_id=dept)
    other_manager = await make_user(test_engine, role="dept_manager", department_id=uuid.uuid4())
    async with authed_client(make_token(host.id, "requester")) as hc:
        body, _ = await _create(hc)
    inv_id = body["id"]

    async with authed_client(make_token(other.id, "requester")) as oc:
        assert (await oc.get(f"/api/v1/invitations/{inv_id}")).status_code == 404
        listed = (await oc.get("/api/v1/invitations")).json()
        assert inv_id not in {i["id"] for i in listed["items"]}
        assert (await oc.post(f"/api/v1/invitations/{inv_id}/cancel")).status_code == 404
    async with authed_client(make_token(other_manager.id, "dept_manager")) as omc:
        assert (await omc.get(f"/api/v1/invitations/{inv_id}")).status_code == 404

    # Admission: the Host's department manager sees it and may manage it.
    async with authed_client(make_token(manager.id, "dept_manager")) as mc:
        got = await mc.get(f"/api/v1/invitations/{inv_id}")
        assert got.status_code == 200 and got.json()["can_manage"] is True
        listed = (await mc.get("/api/v1/invitations")).json()
        assert inv_id in {i["id"] for i in listed["items"]}
    async with authed_client(make_token(host.id, "requester")) as hc:
        listed = (await hc.get("/api/v1/invitations")).json()
        mine = [i for i in listed["items"] if i["id"] == inv_id]
        assert mine and mine[0]["entry_count"] == 0 and mine[0]["host_name"] == host.full_name


async def test_auditor_reads_but_cannot_change(test_engine, auditor, requester, sent_emails):
    _, req = requester
    body, _ = await _create(req)
    _, aud = auditor
    got = await aud.get(f"/api/v1/invitations/{body['id']}")
    assert got.status_code == 200 and got.json()["can_manage"] is False
    for path in ("cancel", "regenerate-link", "resend"):
        assert (await aud.post(f"/api/v1/invitations/{body['id']}/{path}")).status_code == 403
    assert (await aud.patch(f"/api/v1/invitations/{body['id']}",
                            json={"expected_visitors": 3})).status_code == 403
    # Admission: the Host may.
    assert (await req.patch(f"/api/v1/invitations/{body['id']}",
                            json={"expected_visitors": 3})).status_code == 200


async def test_update_dates_moves_expiry_and_guards_rows(requester, test_engine, sent_emails):
    _, client = requester
    body, token = await _create(client)
    day3 = (plant_today() + timedelta(days=3)).isoformat()
    async with public_client() as pc:
        assert (await pc.post(f"/api/v1/public/invitations/{token}/entries",
                              json=_row(visit_date=day3))).status_code == 201

    # Denial: the new range would drop the row's day.
    short = (plant_today() + timedelta(days=1)).isoformat()
    resp = await client.patch(f"/api/v1/invitations/{body['id']}", json={"end_date": short})
    assert resp.status_code == 409
    # Denial: the zone cannot change once rows exist.
    resp = await client.patch(f"/api/v1/invitations/{body['id']}", json={"access_area": "warehouse"})
    assert resp.status_code == 409
    # Denial: required field cleared.
    resp = await client.patch(f"/api/v1/invitations/{body['id']}", json={"contact_name": None})
    assert resp.status_code == 422

    # Admission: a range that keeps the row's day.
    new_end = plant_today() + timedelta(days=6)
    resp = await client.patch(f"/api/v1/invitations/{body['id']}",
                              json={"end_date": new_end.isoformat(), "message": None})
    assert resp.status_code == 200, resp.text
    assert resp.json()["message"] is None
    async with _factory(test_engine)() as db:
        inv = (await db.execute(select(Invitation).where(Invitation.id == uuid.UUID(body["id"])))).scalar_one()
    assert inv.token_expires_at == plant_day_start(new_end + timedelta(days=1))


async def test_host_sees_the_rows(requester, sent_emails):
    _, client = requester
    body, token = await _create(client)
    async with public_client() as pc:
        await pc.post(f"/api/v1/public/invitations/{token}/entries", json=_row())
    got = (await client.get(f"/api/v1/invitations/{body['id']}")).json()
    assert got["entry_count"] == 1
    assert got["entries"][0]["first_name"] == "Vera"
    assert got["entries"][0]["is_late"] is False


# ── Token: expiry, regenerate, cancel ───────────────────────────────────────-

async def test_expiry_is_end_of_last_day_in_plant_time(requester, test_engine, sent_emails):
    _, client = requester
    body, token = await _create(client)
    async with _factory(test_engine)() as db:
        inv = (await db.execute(select(Invitation).where(Invitation.id == uuid.UUID(body["id"])))).scalar_one()
    assert inv.token_expires_at == plant_day_start(inv.end_date + timedelta(days=1))

    async with public_client() as pc:
        # Admission: before expiry the link works.
        assert (await pc.get(f"/api/v1/public/invitations/{token}")).status_code == 200
        async with _factory(test_engine)() as db:
            await db.execute(update(Invitation).where(Invitation.id == inv.id).values(
                token_expires_at=datetime.now(timezone.utc) - timedelta(seconds=1)))
            await db.commit()
        # Denial: after expiry it does not, for reads and writes.
        assert (await pc.get(f"/api/v1/public/invitations/{token}")).status_code == 404
        assert (await pc.post(f"/api/v1/public/invitations/{token}/entries",
                              json=_row())).status_code == 404


async def test_regenerate_stops_the_old_link(requester, test_engine, sent_emails):
    _, client = requester
    body, old = await _create(client)
    resp = await client.post(f"/api/v1/invitations/{body['id']}/regenerate-link")
    assert resp.status_code == 200
    new = _token(resp.json()["registration_url"])
    assert new != old
    async with public_client() as pc:
        assert (await pc.get(f"/api/v1/public/invitations/{old}")).status_code == 404
        assert (await pc.get(f"/api/v1/public/invitations/{new}")).status_code == 200
    assert await _audit_rows(test_engine, entity_id=uuid.UUID(body["id"]),
                             action_type="invitation.regenerate_link")


async def test_resend_emails_the_same_link(requester, sent_emails):
    _, client = requester
    body, token = await _create(client)
    sent_emails.clear()
    resp = await client.post(f"/api/v1/invitations/{body['id']}/resend")
    assert resp.status_code == 200
    assert _token(resp.json()["registration_url"]) == token
    assert [m["to"] for m in sent_emails][0] == "carla@acme.example"
    assert token in sent_emails[0]["body"]
    async with public_client() as pc:
        assert (await pc.get(f"/api/v1/public/invitations/{token}")).status_code == 200

async def test_cancel_stops_the_link(requester, test_engine, sent_emails):
    _, client = requester
    body, token = await _create(client)
    async with public_client() as pc:
        assert (await pc.get(f"/api/v1/public/invitations/{token}")).status_code == 200
        resp = await client.post(f"/api/v1/invitations/{body['id']}/cancel")
        assert resp.status_code == 200 and resp.json()["status"] == "cancelled"
        assert (await pc.get(f"/api/v1/public/invitations/{token}")).status_code == 404
        assert (await pc.post(f"/api/v1/public/invitations/{token}/entries",
                              json=_row())).status_code == 404
    # A cancelled invitation cannot get a new link or be cancelled twice.
    assert (await client.post(f"/api/v1/invitations/{body['id']}/regenerate-link")).status_code == 409
    assert (await client.post(f"/api/v1/invitations/{body['id']}/cancel")).status_code == 409


async def test_unknown_tokens_all_look_the_same():
    async with public_client() as pc:
        a = await pc.get("/api/v1/public/invitations/nope")
        b = await pc.get("/api/v1/public/invitations/" + "x" * 500)
    assert a.status_code == b.status_code == 404
    assert a.json() == b.json()


# ── Public form ─────────────────────────────────────────────────────────────-

async def test_public_get_returns_only_the_form(test_engine, sent_emails):
    host = await make_user(test_engine, role="requester", full_name="Hanna Host",
                           email="hanna.secret@crm.example")
    async with authed_client(make_token(host.id, "requester")) as hc:
        body, token = await _create(hc)
        await _create(hc, company_or_event="Some Other Invitation")
    async with public_client() as pc:
        b = Browser(pc, token)
        added = await b.add()
        assert added.status_code == 201
        assert set(added.json()) == PUBLIC_FIELDS and added.json()["edit_key"]
        resp = await b.form()
    assert resp.status_code == 200
    form = resp.json()
    assert set(form) == PUBLIC_FIELDS
    assert form["edit_key"] is None
    assert set(form["entries"][0]) == PUBLIC_ENTRY_FIELDS
    assert form["host_name"] == "Hanna Host"
    assert form["zone_label"] == "Office"
    assert form["is_open"] is True and form["is_full"] is False
    assert form["health_questions_required"] is False and form["health_questions"] == []
    text = resp.text
    for secret in ("hanna.secret@crm.example", str(host.id), body["id"], "carla@acme.example",
                   "Some Other Invitation", "Please bring ID.", "Safety shoes", b.keys[0]):
        assert secret not in text, secret


async def test_second_browser_sees_and_touches_none_of_the_first_browsers_rows(requester, sent_emails):
    _, client = requester
    _, token = await _create(client)
    async with public_client("203.0.113.61") as p1, public_client("203.0.113.62") as p2:
        first, second = Browser(p1, token), Browser(p2, token)
        resp = await first.add(first_name="Alice", phone="+1-555-0111", email="alice@cand.example")
        entry_id = resp.json()["entries"][0]["id"]

        # Denial: the second browser (no keys) sees nothing of Alice.
        other = await second.form()
        assert other.status_code == 200 and other.json()["entries"] == []
        for leak in ("Alice", "555-0111", "alice@cand.example", entry_id):
            assert leak not in other.text
        # ... and cannot change or remove her row: the same 404 as an unknown row.
        unknown = await second.put(str(uuid.uuid4()))
        assert unknown.status_code == 404
        put = await second.put(entry_id, first_name="Mallory")
        delete = await second.delete(entry_id)
        assert put.status_code == delete.status_code == 404
        assert put.json() == delete.json() == unknown.json()

        # A row the second browser adds is its own and only its own.
        await second.add(first_name="Bob")
        assert [e["first_name"] for e in (await second.form()).json()["entries"]] == ["Bob"]

        # Admission: the first browser still sees and edits its own row.
        mine = (await first.form()).json()["entries"]
        assert [e["first_name"] for e in mine] == ["Alice"]
        assert (await first.put(entry_id, first_name="Alicia")).status_code == 200
        assert (await first.form()).json()["entries"][0]["first_name"] == "Alicia"
        assert (await first.delete(entry_id)).status_code == 200
        assert (await first.form()).json()["entries"] == []

    # The Host still sees every row.
    inv_id = (await client.get("/api/v1/invitations")).json()["items"][0]["id"]
    rows = (await client.get(f"/api/v1/invitations/{inv_id}")).json()["entries"]
    assert [r["first_name"] for r in rows] == ["Bob"]


async def test_bad_or_oversized_key_header_is_ignored(requester, sent_emails):
    _, client = requester
    _, token = await _create(client)
    async with public_client() as pc:
        b = Browser(pc, token)
        entry_id = (await b.add()).json()["entries"][0]["id"]
        url = f"/api/v1/public/invitations/{token}"
        good = b.keys[0]
        for header in ("x" * 20000,                          # oversized
                       ",".join(["k"] * 500),                 # too many (all wrong)
                       "not a key, ,,", "%%%,;;",               # junk
                       good + "x" * 100):                    # too long
            resp = await pc.get(url, headers={"X-Row-Keys": header})
            assert resp.status_code == 200 and resp.json()["entries"] == [], header[:20]
            resp = await pc.delete(f"{url}/entries/{entry_id}", headers={"X-Row-Keys": header})
            assert resp.status_code == 404
        # An oversized header hides even a good key inside it.
        resp = await pc.get(url, headers={"X-Row-Keys": good + "," + "y" * 20000})
        assert resp.json()["entries"] == []
        # Admission: the good key among junk still works.
        resp = await pc.get(url, headers={"X-Row-Keys": f"junk, {good} ,other"})
        assert [e["id"] for e in resp.json()["entries"]] == [entry_id]


async def test_public_add_edit_remove_rows(requester, test_engine, sent_emails):
    _, client = requester
    body, token = await _create(client)
    async with public_client() as pc:
        b = Browser(pc, token)
        resp = await b.add(email="vera@acme.example")
        assert resp.status_code == 201, resp.text
        entry_id = resp.json()["entries"][0]["id"]

        resp = await b.put(entry_id, first_name="Veronica")
        assert resp.status_code == 200
        assert resp.json()["entries"][0]["first_name"] == "Veronica"

        resp = await b.delete(entry_id)
        assert resp.status_code == 200 and resp.json()["entries"] == []
        # A removed row cannot be changed again, even with its key.
        assert (await b.put(entry_id)).status_code == 404
    assert (await client.get(f"/api/v1/invitations/{body['id']}")).json()["entries"] == []


async def test_public_row_of_another_invitation_is_not_reachable(requester, sent_emails):
    _, client = requester
    _, token_a = await _create(client)
    _, token_b = await _create(client)
    async with public_client() as pc:
        b = Browser(pc, token_b)
        entry_b = (await b.add()).json()["entries"][0]["id"]
        # Denial: invitation A's link cannot touch B's row, even with its key.
        a = Browser(pc, token_a)
        a.keys = list(b.keys)
        assert (await a.put(entry_b)).status_code == 404
        assert (await a.delete(entry_b)).status_code == 404
        assert (await a.form()).json()["entries"] == []
        # Admission: B's own link can.
        assert (await b.put(entry_b)).status_code == 200


async def test_public_row_validation(requester, sent_emails):
    _, client = requester
    _, token = await _create(client)
    outside = (plant_today() + timedelta(days=10)).isoformat()
    bad = [
        _row(visit_date=outside),
        _row(email="not-an-email"),
        _row(first_name=""),
        _row(first_name="x" * 101),
        _row(phone="1" * 21),
        _row(company_name="c" * 201),
        _row(visitor_type="spy"),
        {**_row(), "visitor_id": str(uuid.uuid4())},          # unknown field
        _row(health_answers=GMP_ANSWERS),                     # office asks no questions
    ]
    async with public_client() as pc:
        for p in bad:
            resp = await pc.post(f"/api/v1/public/invitations/{token}/entries", json=p)
            assert resp.status_code == 422, (p, resp.text)
        resp = await pc.post(f"/api/v1/public/invitations/{token}/entries",
                             content=b"{not json", headers={"Content-Type": "application/json"})
        assert resp.status_code == 422
        resp = await pc.post(f"/api/v1/public/invitations/{token}/entries",
                             json=_row(job_title="j" * 20000))
        assert resp.status_code == 413
        # Admission: a good row, last day of the range.
        last = (plant_today() + timedelta(days=4)).isoformat()
        resp = await pc.post(f"/api/v1/public/invitations/{token}/entries",
                             json=_row(visit_date=last, email="ok@acme.example"))
        assert resp.status_code == 201, resp.text


async def test_gmp_zone_rows_need_health_answers_never_echoed(requester, test_engine, sent_emails):
    _, client = requester
    body, token = await _create(client, access_area="production_gmp")
    async with public_client() as pc:
        b = Browser(pc, token)
        form = (await b.form()).json()
        assert form["health_questions_required"] is True
        assert {q["id"] for q in form["health_questions"]} == set(GMP_ANSWERS)
        # Denial: none, some, or a bad answer.
        for answers in (None, {"fever_cough": "no"}, {**GMP_ANSWERS, "fever_cough": "maybe"},
                        {**GMP_ANSWERS, "extra": "no"}):
            resp = await b.add(health_answers=answers)
            assert resp.status_code == 422, (answers, resp.text)
        # Admission: every question answered — and the answers are not sent back.
        resp = await b.add(health_answers={**GMP_ANSWERS, "open_wounds": "yes"})
        assert resp.status_code == 201, resp.text
        assert "health_answers" not in resp.text and '"yes"' not in resp.text
        entry_id = resp.json()["entries"][0]["id"]
        assert "health_answers" not in (await b.form()).text
        # A change must answer again (nothing is echoed to fill the form from).
        assert (await b.put(entry_id)).status_code == 422
        assert (await b.put(entry_id, health_answers=GMP_ANSWERS)).status_code == 200
    # The Host sees the stored answers.
    rows = (await client.get(f"/api/v1/invitations/{body['id']}")).json()["entries"]
    assert rows[0]["health_answers"]["answers"] == GMP_ANSWERS


async def test_row_limit(requester, monkeypatch, sent_emails):
    monkeypatch.setattr(public_api, "MAX_ENTRIES", 2)
    _, client = requester
    _, token = await _create(client)
    async with public_client("203.0.113.71") as p1, public_client("203.0.113.72") as p2:
        first, second = Browser(p1, token), Browser(p2, token)
        assert (await first.add()).status_code == 201
        assert (await second.add()).status_code == 201
        # Full: refused, and the form says so without counting anyone's rows.
        resp = await first.add()
        assert resp.status_code == 409 and "2" not in resp.json()["detail"]
        assert (await second.form()).json()["is_full"] is True
        # A removed row frees its place again.
        await first.delete((await first.form()).json()["entries"][0]["id"])
        assert (await second.form()).json()["is_full"] is False
        assert (await second.add()).status_code == 201


async def test_closed_invitation_reads_but_takes_no_rows(requester, test_engine, sent_emails):
    _, client = requester
    body, token = await _create(client)
    async with public_client() as pc:
        b = Browser(pc, token)
        # Admission while open.
        assert (await b.add()).status_code == 201
        async with _factory(test_engine)() as db:
            await db.execute(update(Invitation).where(Invitation.id == uuid.UUID(body["id"]))
                             .values(status="closed"))
            await db.commit()
        form = await b.form()
        assert form.status_code == 200 and form.json()["is_open"] is False
        assert (await b.add()).status_code == 409
        entry_id = form.json()["entries"][0]["id"]
        assert (await b.delete(entry_id)).status_code == 409


async def test_late_rows_are_marked(requester, test_engine, sent_emails):
    _, client = requester
    body, token = await _create(client)
    async with public_client() as pc:
        b = Browser(pc, token)
        first = (await b.add()).json()
        assert first["entries"][0]["is_late"] is False
        async with _factory(test_engine)() as db:
            await db.execute(update(Invitation).where(Invitation.id == uuid.UUID(body["id"]))
                             .values(list_confirmed_at=datetime.now(timezone.utc)))
            await db.commit()
        after = (await b.add(first_name="Lena")).json()
    late = {e["first_name"]: e["is_late"] for e in after["entries"]}
    assert late == {"Vera": False, "Lena": True}


async def test_rows_are_never_matched_to_existing_visitors(requester, test_engine, sent_emails):
    _, client = requester
    async with _factory(test_engine)() as db:
        db.add(Visitor(first_name="Someone", last_name="Else", company_name="Other",
                       email="shared@acme.example", visitor_type="other",
                       safety_training_confirmed_at=datetime.now(timezone.utc)))
        await db.commit()
        before = (await db.execute(select(func.count()).select_from(Visitor))).scalar_one()
    _, token = await _create(client)
    async with public_client() as pc:
        resp = await Browser(pc, token).add(email="SHARED@acme.example")
        assert resp.status_code == 201
    async with _factory(test_engine)() as db:
        after = (await db.execute(select(func.count()).select_from(Visitor))).scalar_one()
    assert after == before
    assert "safety_training" not in resp.text and "Someone" not in resp.text


async def test_only_the_row_key_hash_is_stored(requester, test_engine, sent_emails):
    _, client = requester
    _, token = await _create(client)
    async with public_client() as pc:
        b = Browser(pc, token)
        entry_id = (await b.add()).json()["entries"][0]["id"]
    async with _factory(test_engine)() as db:
        row = (await db.execute(select(InvitationEntry).where(InvitationEntry.id == uuid.UUID(entry_id)))).scalar_one()
    assert row.edit_key_hash == svc.hash_key(b.keys[0]) != b.keys[0]
    assert "edit_key_hash" not in svc.snapshot(row)


# ── Audit ───────────────────────────────────────────────────────────────────-

async def test_host_actions_and_public_submits_are_audited(requester, test_engine, sent_emails):
    user, client = requester
    body, token = await _create(client)
    inv_id = uuid.UUID(body["id"])
    await client.patch(f"/api/v1/invitations/{inv_id}", json={"expected_visitors": 7})
    async with public_client("198.51.100.7") as pc:
        b = Browser(pc, token)
        entry_id = (await b.add()).json()["entries"][0]["id"]
        await b.put(entry_id, last_name="V2")
        await b.delete(entry_id)
    await client.post(f"/api/v1/invitations/{inv_id}/resend")
    await client.post(f"/api/v1/invitations/{inv_id}/regenerate-link")
    await client.post(f"/api/v1/invitations/{inv_id}/cancel")

    host_rows = await _audit_rows(test_engine, entity_id=inv_id)
    assert [r.action_type for r in host_rows] == [
        "invitation.create", "invitation.update", "invitation.resend",
        "invitation.regenerate_link", "invitation.cancel",
    ]
    assert all(r.user_id == user.id for r in host_rows)
    for r in host_rows:
        for snap in (r.old_value or {}, r.new_value or {}):
            assert "token" not in snap and token not in str(snap)

    public_rows = await _audit_rows(test_engine, entity_id=uuid.UUID(entry_id))
    assert [r.action_type for r in public_rows] == [
        "invitation.entry.add", "invitation.entry.update", "invitation.entry.remove",
    ]
    for r in public_rows:
        assert r.user_id == svc.PUBLIC_ACTOR_ID
        assert r.user_name == svc.PUBLIC_ACTOR_NAME
        assert r.ip_address == "198.51.100.7"
        assert "edit_key_hash" not in (r.new_value or {})



# ── Rate limits and client address ──────────────────────────────────────────-

async def test_load_rate_limit(requester, monkeypatch, sent_emails):
    monkeypatch.setattr(settings, "PUBLIC_RATE_LOAD_LIMIT", 3)
    _, client = requester
    _, token = await _create(client)
    async with public_client("203.0.113.20") as pc:
        for _ in range(3):
            assert (await pc.get(f"/api/v1/public/invitations/{token}")).status_code == 200
        assert (await pc.get(f"/api/v1/public/invitations/{token}")).status_code == 429
    # Admission: another address is not affected.
    async with public_client("203.0.113.21") as pc:
        assert (await pc.get(f"/api/v1/public/invitations/{token}")).status_code == 200


async def test_unknown_tokens_count_against_the_limit(monkeypatch):
    monkeypatch.setattr(settings, "PUBLIC_RATE_LOAD_LIMIT", 2)
    async with public_client("203.0.113.30") as pc:
        assert (await pc.get("/api/v1/public/invitations/guess1")).status_code == 404
        assert (await pc.get("/api/v1/public/invitations/guess2")).status_code == 404
        assert (await pc.get("/api/v1/public/invitations/guess3")).status_code == 429


async def test_submit_limit_runs_before_body_validation(requester, monkeypatch, sent_emails):
    monkeypatch.setattr(settings, "PUBLIC_RATE_SUBMIT_LIMIT", 1)
    _, client = requester
    _, token = await _create(client)
    async with public_client("203.0.113.40") as pc:
        # Admission: under the limit a broken body is a 422.
        resp = await pc.post(f"/api/v1/public/invitations/{token}/entries",
                             content=b"{broken", headers={"Content-Type": "application/json"})
        assert resp.status_code == 422
        # Over the limit, the same broken body is refused before it is read.
        resp = await pc.post(f"/api/v1/public/invitations/{token}/entries",
                             content=b"{broken", headers={"Content-Type": "application/json"})
        assert resp.status_code == 429
        resp = await pc.put(f"/api/v1/public/invitations/{token}/entries/not-a-uuid", json={})
        assert resp.status_code == 429


async def test_spoofed_xff_from_untrusted_peer_does_not_dodge_the_limit(requester, monkeypatch, sent_emails):
    monkeypatch.setattr(settings, "PUBLIC_RATE_LOAD_LIMIT", 2)
    _, client = requester
    _, token = await _create(client)
    async with public_client("203.0.113.50") as pc:     # not a trusted proxy
        codes = [
            (await pc.get(f"/api/v1/public/invitations/{token}",
                          headers={"X-Forwarded-For": f"10.9.8.{i}"})).status_code
            for i in range(4)
        ]
    assert codes == [200, 200, 429, 429]


async def test_xff_from_trusted_proxy_separates_clients(requester, monkeypatch, sent_emails):
    monkeypatch.setattr(settings, "PUBLIC_RATE_LOAD_LIMIT", 2)
    _, client = requester
    _, token = await _create(client)
    async with public_client("172.18.0.5") as pc:       # the edge proxy
        url = f"/api/v1/public/invitations/{token}"
        a = [(await pc.get(url, headers={"X-Forwarded-For": "198.51.100.1"})).status_code for _ in range(3)]
        # The client-written left part is ignored: right-most untrusted wins.
        b = [(await pc.get(url, headers={"X-Forwarded-For": "1.2.3.4, 198.51.100.2"})).status_code
             for _ in range(2)]
    assert a == [200, 200, 429]
    assert b == [200, 200]


def _req(peer: str, xff: str | None):
    from starlette.requests import Request

    headers = [(b"x-forwarded-for", xff.encode())] if xff else []
    return Request({"type": "http", "headers": headers, "client": (peer, 1)})


def test_client_ip_rules():
    ip = public_guard.client_ip
    assert ip(_req("203.0.113.9", "1.1.1.1")) == "203.0.113.9"           # untrusted: ignored
    assert ip(_req("172.18.0.2", None)) == "172.18.0.2"
    assert ip(_req("172.18.0.2", "1.1.1.1")) == "1.1.1.1"
    assert ip(_req("172.18.0.2", "6.6.6.6, 1.1.1.1")) == "1.1.1.1"       # right-most
    assert ip(_req("172.18.0.2", "1.1.1.1, 172.18.0.9")) == "1.1.1.1"    # skip trusted hops
    assert ip(_req("172.18.0.2", "192.168.1.1, 172.20.0.1")) == "172.18.0.2"


def test_limiter_is_bounded_and_forgets_idle_keys():
    lim = public_guard.RateLimiter(max_keys=3)
    for i in range(10):
        assert lim.hit(f"k{i}", limit=5, window=60, now=100.0)
    assert len(lim) == 3
    # Idle for a whole window: forgotten.
    lim.hit("fresh", limit=5, window=60, now=200.0)
    assert len(lim) == 1
    # Denial then admission in the next window.
    for _ in range(2):
        assert lim.hit("a", limit=2, window=60, now=300.0)
    assert not lim.hit("a", limit=2, window=60, now=301.0)
    assert lim.hit("a", limit=2, window=60, now=361.0)


async def test_public_endpoints_need_no_login_and_host_endpoints_do(requester, sent_emails):
    _, client = requester
    body, token = await _create(client)
    async with public_client() as pc:
        assert (await pc.get(f"/api/v1/public/invitations/{token}")).status_code == 200
        # The Host API refuses an anonymous caller.
        assert (await pc.get("/api/v1/invitations")).status_code in (401, 403)
        assert (await pc.get(f"/api/v1/invitations/{body['id']}")).status_code in (401, 403)


def test_expiry_for_uses_plant_day():
    inv = Invitation(end_date=date(2027, 3, 13))        # DST starts 2027-03-14 in Toronto
    assert svc.expiry_for(inv) == plant_day_start(date(2027, 3, 14))
