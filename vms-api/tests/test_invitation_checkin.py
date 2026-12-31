"""Invitations, slice C: personal QR code, check-in page, one-tap confirm,
failed declarations, check-out.

Every denial test has a matching admission test, so a check that refuses
everybody cannot pass.
"""
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update

from app.core.config import settings
from app.core.plant_time import plant_day_start, plant_today
from app.crud import badge as badge_crud
from app.models.health_declaration import HealthDeclaration
from app.models.visit import Visit
from app.models.vms_config import VmsConfig
from app.services import notifications as notifications_svc
from tests.conftest import authed_client, make_token, make_user
from tests.test_invitations import (  # noqa: F401  (fixtures used by name)
    GMP_ANSWERS,
    Browser,
    _audit_rows,
    _create,
    _factory,
    _fresh_limiter,
    _visits_of,
    public_client,
    sent_emails,
)

MY_VISIT_FIELDS = {"first_name", "visit_date", "planned_arrival", "planned_departure",
                   "host_name", "site", "check_in_url", "privacy_notice", "privacy_notice_version"}
SICK = {**GMP_ANSWERS, "fever_cough": "yes"}
BASE = settings.VMS_PUBLIC_URL.rstrip("/")


# ── Helpers ─────────────────────────────────────────────────────────────────-

async def _confirmed(client, rows: list[dict], **inv_over) -> tuple[dict, dict[str, dict]]:
    """Create an invitation, add `rows` on the public form, confirm the list.
    Returns (invitation detail, {first_name: entry with visit_id + my_visit_url})."""
    body, token = await _create(client, **inv_over)
    async with public_client() as pc:
        b = Browser(pc, token)
        for r in rows:
            resp = await b.add(**r)
            assert resp.status_code == 201, resp.text
    resp = await client.post(f"/api/v1/invitations/{body['id']}/confirm")
    assert resp.status_code == 200, resp.text
    got = resp.json()
    return got, {e["first_name"]: e for e in got["entries"]}


def _token_of(entry: dict) -> str:
    url = entry["my_visit_url"]
    assert url.startswith(BASE + "/my-visit/")
    return url.rsplit("/", 1)[1]


async def _visit(test_engine, visit_id) -> Visit:
    async with _factory(test_engine)() as db:
        return (await db.execute(select(Visit).where(Visit.id == uuid.UUID(str(visit_id))))).scalar_one()


async def _verify_id(client, visit_id: str) -> None:
    visit = (await client.get(f"/api/v1/visits/{visit_id}")).json()
    resp = await client.patch(f"/api/v1/visitors/{visit['visitor_id']}", json={"id_verified": True})
    assert resp.status_code == 200, resp.text


async def _print(client, visit_id: str):
    return await client.post(f"/api/v1/visits/{visit_id}/print-badge", json={"template_used": "standard"})


async def _set_contacts(test_engine, contacts: dict) -> None:
    async with _factory(test_engine)() as db:
        await db.execute(update(VmsConfig).values(notification_contacts=contacts))
        await db.commit()


def _failed_mails(sent):
    return [m for m in sent if m["subject"] == notifications_svc.HEALTH_FAILED_SUBJECT]


def _today() -> str:
    return plant_today().isoformat()


# ── 1. Personal QR code ─────────────────────────────────────────────────────-

async def test_confirm_issues_a_personal_token_and_emails_the_link(requester, test_engine, sent_emails):
    user, client = requester
    inv, rows = await _confirmed(client, [
        {"first_name": "Mail", "email": "mail@acme.example"},
        {"first_name": "Nomail", "last_name": "Person", "email": None},
        {"first_name": "Nomail2", "last_name": "Other", "email": None},
    ])
    visits = await _visits_of(test_engine, inv["id"])
    tokens = {v.checkin_token for v in visits}
    assert len(tokens) == 3 and all(t and len(t) >= 30 for t in tokens)
    for e in rows.values():
        assert _token_of(e) in tokens
        assert e["visit_status"] == "confirmed"

    # The visitor with an email gets their own link.
    mine = [m for m in sent_emails if m["subject"] == notifications_svc.MY_VISIT_SUBJECT]
    assert [m["to"] for m in mine] == ["mail@acme.example"]
    assert rows["Mail"]["my_visit_url"] in mine[0]["body"]
    assert rows["Nomail"]["my_visit_url"] not in mine[0]["body"]
    # The two without email: ONE email to the contact listing both.
    contact = [m for m in sent_emails if m["subject"] == notifications_svc.MY_VISIT_CONTACT_SUBJECT]
    assert [m["to"] for m in contact] == ["carla@acme.example"]
    for name in ("Nomail", "Nomail2"):
        assert rows[name]["my_visit_url"] in contact[0]["body"]
        assert f"{name} {rows[name]['last_name']}" in contact[0]["body"]
    assert rows["Mail"]["my_visit_url"] not in contact[0]["body"]
    # The Host: ONE summary of who got a link and who was sent via the contact.
    host_mails = [m for m in sent_emails if m["to"] == user.email and m["subject"] not in (
        notifications_svc.INVITATION_HOST_COPY_SUBJECT, notifications_svc.ROWS_ADDED_SUBJECT)]
    assert len(host_mails) == 1
    summary = host_mails[0]
    assert summary["subject"] == "VMS — Check-in QR codes sent to 3 visitor(s)"
    assert "mail@acme.example" in summary["body"] and "carla@acme.example" in summary["body"]
    for name in ("Mail", "Nomail", "Nomail2"):
        assert f"- {name} " in summary["body"]
        assert rows[name]["my_visit_url"] not in summary["body"]
    # Fixed subjects: nothing typed reaches them.
    for m in mine + contact:
        assert "Mail" not in m["subject"] and "Acme" not in m["subject"]

    # The visit detail shows the same link; the audit log never holds the token.
    detail = (await client.get(f"/api/v1/visits/{rows['Mail']['visit_id']}")).json()
    assert detail["my_visit_url"] == rows["Mail"]["my_visit_url"]
    assert "checkin_token" not in detail
    for v in visits:
        for row in await _audit_rows(test_engine, entity_id=v.id):
            assert v.checkin_token not in str(row.new_value) + str(row.old_value) + str(row.notes)
    confirm = await _audit_rows(test_engine, entity_id=uuid.UUID(inv["id"]),
                                action_type="invitation.confirm_list")
    assert len(confirm) == 1 and "1 of 1 visitor email(s) sent" in confirm[0].notes
    assert "2 visitor(s) without email listed to the contact" in confirm[0].notes


async def test_late_row_confirm_sends_only_its_own_link(requester, test_engine, sent_emails):
    _, client = requester
    inv, _ = await _confirmed(client, [{"first_name": "First", "email": "first@acme.example"}])
    sent_emails.clear()
    body =(await client.get(f"/api/v1/invitations/{inv['id']}")).json()
    assert body["registration_url"]
    async with public_client() as pc:
        b = Browser(pc, body["registration_url"].rsplit("/", 1)[1])
        late = (await b.add(first_name="Late", email="late@acme.example")).json()["entries"][0]
    resp = await client.post(f"/api/v1/invitations/{inv['id']}/entries/{late['id']}/confirm")
    assert resp.status_code == 200, resp.text
    mine = [m for m in sent_emails if m["subject"] == notifications_svc.MY_VISIT_SUBJECT]
    assert [m["to"] for m in mine] == ["late@acme.example"]
    links = await _audit_rows(test_engine, entity_id=uuid.UUID(inv["id"]),
                              action_type="invitation.check_in_links")
    assert len(links) == 1 and f"row {late['id']}" in links[0].notes


async def test_my_visit_returns_only_the_listed_fields(requester, test_engine, sent_emails):
    user, client = requester
    _, rows = await _confirmed(client, [{"first_name": "Vera", "last_name": "Secretname",
                                          "phone": "+1-555-0199", "email": "vera@acme.example"}])
    token = _token_of(rows["Vera"])
    async with public_client() as pc:
        resp = await pc.get(f"/api/v1/public/my-visit/{token}")
    assert resp.status_code == 200, resp.text
    got = resp.json()
    assert set(got) == MY_VISIT_FIELDS
    assert got["first_name"] == "Vera"
    assert got["visit_date"] == _today()
    assert (got["planned_arrival"], got["planned_departure"]) == ("09:00", "17:00")
    assert got["host_name"] == user.full_name
    assert got["site"] == "Office"
    assert got["check_in_url"] == f"{BASE}/check-in/{token}"
    for secret in ("Secretname", "555-0199", "vera@acme.example", "Acme", user.email):
        assert secret not in resp.text


async def test_my_visit_unknown_or_cancelled_is_404(requester, test_engine, sent_emails):
    _, client = requester
    inv, rows = await _confirmed(client, [{"first_name": "Stay"}, {"first_name": "Gone"}])
    async with public_client() as pc:
        assert (await pc.get("/api/v1/public/my-visit/not-a-token")).status_code == 404
        assert (await pc.get("/api/v1/public/my-visit/" + "x" * 300)).status_code == 404
        # Removing the row cancels its visit: its page stops answering.
        assert (await client.post(f"/api/v1/invitations/{inv['id']}/entries/{rows['Gone']['id']}/remove",
                                  json={})).status_code == 200
        gone = await pc.get(f"/api/v1/public/my-visit/{_token_of(rows['Gone'])}")
        assert gone.status_code == 404
        # Admission: the other visitor's page still works.
        assert (await pc.get(f"/api/v1/public/my-visit/{_token_of(rows['Stay'])}")).status_code == 200
        unknown = await pc.get("/api/v1/public/my-visit/not-a-token")
    assert gone.json() == unknown.json()


async def test_my_visit_is_rate_limited(requester, monkeypatch, sent_emails):
    _, client = requester
    _, rows = await _confirmed(client, [{"first_name": "Rate"}])
    token = _token_of(rows["Rate"])
    monkeypatch.setattr(settings, "PUBLIC_RATE_LOAD_LIMIT", 3)
    async with public_client("203.0.113.70") as pc:
        for _ in range(3):
            assert (await pc.get(f"/api/v1/public/my-visit/{token}")).status_code == 200
        assert (await pc.get(f"/api/v1/public/my-visit/{token}")).status_code == 429
        # Unknown tokens count too.
        assert (await pc.get("/api/v1/public/my-visit/guess")).status_code == 429
    # Admission: another address is not affected.
    async with public_client("203.0.113.71") as pc:
        assert (await pc.get(f"/api/v1/public/my-visit/{token}")).status_code == 200


async def test_check_in_page_needs_a_login(requester, sent_emails):
    _, client = requester
    _, rows = await _confirmed(client, [{"first_name": "Anon"}])
    token = _token_of(rows["Anon"])
    async with public_client() as pc:
        assert (await pc.get(f"/api/v1/check-in/{token}")).status_code in (401, 403)
        assert (await pc.post(f"/api/v1/check-in/{token}/confirm-declaration")).status_code in (401, 403)
    # Admission: the Host.
    assert (await client.get(f"/api/v1/check-in/{token}")).status_code == 200


# ── 2. Check-in page ────────────────────────────────────────────────────────-

async def test_check_in_page_follows_visit_visibility(requester, test_engine, auditor, sent_emails):
    user, client = requester
    _, rows = await _confirmed(client, [{"first_name": "Seen", "company_name": "Acme Ltd"}])
    token = _token_of(rows["Seen"])
    stranger = await make_user(test_engine, role="requester")
    async with authed_client(make_token(stranger.id, stranger.role)) as sc:
        denied = await sc.get(f"/api/v1/check-in/{token}")
        unknown = await sc.get("/api/v1/check-in/no-such-token")
        assert (await sc.post(f"/api/v1/check-in/{token}/confirm-declaration")).status_code == 404
    assert denied.status_code == 404 and unknown.status_code == 404
    assert denied.json() == unknown.json()
    assert (await client.get("/api/v1/check-in/no-such-token")).status_code == 404
    # Admission: the Host, and an auditor (who sees every visit).
    resp = await client.get(f"/api/v1/check-in/{token}")
    assert resp.status_code == 200, resp.text
    got = resp.json()
    assert got["visit_id"] == rows["Seen"]["visit_id"]
    assert (got["first_name"], got["company_name"]) == ("Seen", "Acme Ltd")
    assert got["zone_label"] == "Office" and got["host_name"] == user.full_name
    assert got["status"] == "confirmed" and got["visit_date"] == _today()
    assert got["health_required"] is False and got["declaration"] is None
    assert got["missing"] == ['Check the visitor\'s photo ID and tick "ID verified"']
    assert got["can_print"] is False
    _, ac = auditor
    assert (await ac.get(f"/api/v1/check-in/{token}")).status_code == 200
    # Office zone: once the ID is verified nothing else is needed.
    await _verify_id(client, rows["Seen"]["visit_id"])
    got = (await client.get(f"/api/v1/check-in/{token}")).json()
    assert got["missing"] == [] and got["can_print"] is True


async def test_one_tap_confirm_then_the_badge_prints(requester, test_engine, sent_emails):
    user, client = requester
    _, rows = await _confirmed(client, [{"first_name": "Gmp", "health_answers": GMP_ANSWERS}],
                               access_area="production_gmp")
    visit_id, token = rows["Gmp"]["visit_id"], _token_of(rows["Gmp"])
    await _verify_id(client, visit_id)

    view = (await client.get(f"/api/v1/check-in/{token}")).json()
    decl = view["declaration"]
    assert view["health_required"] is True and view["health_decl_status"] == "passed"
    assert decl["filled_by_contact"] is True and decl["confirmed_today"] is False
    assert {a["id"]: a["answer"] for a in decl["answers"]} == GMP_ANSWERS
    assert all(a["text"] for a in decl["answers"])
    assert view["missing"] == ["The visitor confirms the health answers their contact gave"]
    assert view["can_print"] is False

    # Denial: passed, ID verified, but not confirmed by the visitor today.
    resp = await _print(client, visit_id)
    assert resp.status_code == 422 and resp.json()["detail"] == badge_crud.NOT_CONFIRMED_TODAY
    assert (await _visit(test_engine, visit_id)).status.value == "confirmed"

    resp = await client.post(f"/api/v1/check-in/{token}/confirm-declaration")
    assert resp.status_code == 200, resp.text
    view = resp.json()
    assert view["declaration"]["confirmed_today"] is True
    assert view["declaration"]["confirmed_by_name"] == user.full_name
    assert view["missing"] == [] and view["can_print"] is True
    async with _factory(test_engine)() as db:
        row = (await db.execute(select(HealthDeclaration).where(
            HealthDeclaration.visit_id == uuid.UUID(visit_id)))).scalar_one()
    assert row.visitor_confirmed_by == user.id and row.visitor_confirmed_at is not None
    audit = await _audit_rows(test_engine, entity_id=uuid.UUID(visit_id),
                              action_type="health_decl.visitor_confirm")
    assert len(audit) == 1 and audit[0].user_id == user.id
    assert audit[0].new_value["declaration"]["visitor_confirmed_by"] == str(user.id)
    assert audit[0].old_value["declaration"]["visitor_confirmed_at"] is None

    # Admission: the existing print endpoint now prints and checks in.
    resp = await _print(client, visit_id)
    assert resp.status_code == 201, resp.text
    assert resp.json()["status"] == "checked_in"
    view = (await client.get(f"/api/v1/check-in/{token}")).json()
    assert view["status"] == "checked_in" and view["can_print"] is False
    # Nothing left to confirm once checked in.
    assert (await client.post(f"/api/v1/check-in/{token}/confirm-declaration")).status_code == 409


async def test_a_confirmation_from_another_day_does_not_count(requester, test_engine, sent_emails):
    _, client = requester
    _, rows = await _confirmed(client, [{"first_name": "Old", "health_answers": GMP_ANSWERS}],
                               access_area="production_gmp")
    visit_id, token = rows["Old"]["visit_id"], _token_of(rows["Old"])
    await _verify_id(client, visit_id)
    assert (await client.post(f"/api/v1/check-in/{token}/confirm-declaration")).status_code == 200
    async with _factory(test_engine)() as db:
        await db.execute(update(HealthDeclaration)
                         .where(HealthDeclaration.visit_id == uuid.UUID(visit_id))
                         .values(visitor_confirmed_at=plant_day_start(plant_today()) - timedelta(hours=1)))
        await db.commit()
    # Denial: confirmed yesterday.
    assert (await _print(client, visit_id)).status_code == 422
    assert (await client.get(f"/api/v1/check-in/{token}")).json()["declaration"]["confirmed_today"] is False
    # Admission: confirmed again today.
    assert (await client.post(f"/api/v1/check-in/{token}/confirm-declaration")).status_code == 200
    assert (await _print(client, visit_id)).status_code == 201


async def test_confirm_refusals(requester, test_engine, auditor, sent_emails):
    _, client = requester
    _, rows = await _confirmed(client, [
        {"first_name": "Ok", "health_answers": GMP_ANSWERS},
        {"first_name": "Sick", "health_answers": SICK},
    ], access_area="production_gmp")
    _, ac = auditor
    # Auditor: read-only.
    assert (await ac.post(f"/api/v1/check-in/{_token_of(rows['Ok'])}/confirm-declaration")).status_code == 403
    # A failed declaration cannot be confirmed (the visitor answers again instead).
    assert (await client.post(f"/api/v1/check-in/{_token_of(rows['Sick'])}/confirm-declaration")).status_code == 409
    # Office zone: no declaration from the contact at all.
    _, office = await _confirmed(client, [{"first_name": "Off"}])
    assert (await client.post(f"/api/v1/check-in/{_token_of(office['Off'])}/confirm-declaration")).status_code == 409
    # Admission: the Host confirms the passing one.
    assert (await client.post(f"/api/v1/check-in/{_token_of(rows['Ok'])}/confirm-declaration")).status_code == 200


async def test_changed_answers_are_declared_again(requester, test_engine, sent_emails):
    """The visitor says something changed: they answer the questions again
    (existing endpoint and result computation). Their own answers need no
    confirmation; a failing re-declaration blocks the badge."""
    _, client = requester
    _, rows = await _confirmed(client, [
        {"first_name": "Again", "health_answers": GMP_ANSWERS},
        {"first_name": "Worse", "health_answers": GMP_ANSWERS},
    ], access_area="production_gmp")
    for name in ("Again", "Worse"):
        await _verify_id(client, rows[name]["visit_id"])
    answers = [{"id": k, "answer": v} for k, v in GMP_ANSWERS.items()]
    resp = await client.post(f"/api/v1/visits/{rows['Again']['visit_id']}/health-declaration",
                             json={"answers": answers, "safety_training_confirmed": True})
    assert resp.status_code == 201, resp.text
    assert resp.json()["result"] == "passed" and resp.json()["visitor_confirmed_at"] is None
    view = (await client.get(f"/api/v1/check-in/{_token_of(rows['Again'])}")).json()
    assert view["declaration"]["filled_by_contact"] is False and view["missing"] == []
    # Admission: printed without a confirmation (the visitor answered themselves).
    assert (await _print(client, rows["Again"]["visit_id"])).status_code == 201

    sick = [{"id": k, "answer": v} for k, v in SICK.items()]
    resp = await client.post(f"/api/v1/visits/{rows['Worse']['visit_id']}/health-declaration",
                             json={"answers": sick, "safety_training_confirmed": True})
    assert resp.status_code == 201 and resp.json()["result"] == "failed"
    # Denial: failed now.
    assert (await _print(client, rows["Worse"]["visit_id"])).status_code == 422
    view = (await client.get(f"/api/v1/check-in/{_token_of(rows['Worse'])}")).json()
    assert view["missing"] == ["The health declaration failed: this visitor cannot enter this area today"]


async def test_re_declaring_clears_an_earlier_confirmation(requester, test_engine, sent_emails):
    _, client = requester
    _, rows = await _confirmed(client, [{"first_name": "Re", "health_answers": GMP_ANSWERS}],
                               access_area="production_gmp")
    token = _token_of(rows["Re"])
    assert (await client.post(f"/api/v1/check-in/{token}/confirm-declaration")).status_code == 200
    answers = [{"id": k, "answer": v} for k, v in GMP_ANSWERS.items()]
    await client.post(f"/api/v1/visits/{rows['Re']['visit_id']}/health-declaration",
                      json={"answers": answers})
    async with _factory(test_engine)() as db:
        row = (await db.execute(select(HealthDeclaration).where(
            HealthDeclaration.visit_id == uuid.UUID(rows["Re"]["visit_id"])))).scalar_one()
    assert row.visitor_confirmed_at is None and row.visitor_confirmed_by is None


# ── 3. A failed declaration stops only that visitor ─────────────────────────-

async def test_one_visitor_fails_the_other_is_badged(requester, test_engine, sent_emails):
    _, client = requester
    _, rows = await _confirmed(client, [
        {"first_name": "Ok", "health_answers": GMP_ANSWERS},
        {"first_name": "Sick", "health_answers": SICK},
    ], access_area="production_gmp")
    for name in ("Ok", "Sick"):
        await _verify_id(client, rows[name]["visit_id"])
    assert rows["Ok"]["visit_id"] != rows["Sick"]["visit_id"]
    # Denial: the failing visitor.
    assert (await _print(client, rows["Sick"]["visit_id"])).status_code == 422
    # Admission: the other visitor of the same invitation day.
    assert (await client.post(f"/api/v1/check-in/{_token_of(rows['Ok'])}/confirm-declaration")).status_code == 200
    assert (await _print(client, rows["Ok"]["visit_id"])).status_code == 201
    assert (await _visit(test_engine, rows["Ok"]["visit_id"])).status.value == "checked_in"
    assert (await _visit(test_engine, rows["Sick"]["visit_id"])).status.value == "confirmed"


async def test_failed_declaration_emails_host_and_quality_once(requester, test_engine, sent_emails):
    user, client = requester
    await _set_contacts(test_engine, {"quality_email": "quality@vms-test.com"})
    try:
        _, rows = await _confirmed(client, [
            {"first_name": "Ok", "health_answers": GMP_ANSWERS},
            {"first_name": "Sick", "last_name": "Person", "company_name": "Acme Foods",
             "health_answers": SICK},
        ], access_area="production_gmp")
        failed = _failed_mails(sent_emails)
        assert sorted(m["to"] for m in failed) == sorted([user.email, "quality@vms-test.com"])
        for m in failed:
            assert "Sick Person" in m["body"] and "Production (GMP)" in m["body"]
            assert "Acme Foods" in m["body"]
            # Not the answers: no question text, no yes/no list.
            for q in ("fever", "wound", "infectious", "allergen", "yes"):
                assert q not in m["body"].lower()
            assert "Sick" not in m["subject"]
        audit = await _audit_rows(test_engine, entity_id=uuid.UUID(rows["Sick"]["visit_id"]),
                                  action_type="health_decl.failed_notified")
        assert len(audit) == 1 and "quality@vms-test.com" in audit[0].notes
        assert "Host only" not in audit[0].notes
        # Once: failing again at check-in sends nothing more.
        sick = [{"id": k, "answer": v} for k, v in SICK.items()]
        resp = await client.post(f"/api/v1/visits/{rows['Sick']['visit_id']}/health-declaration",
                                 json={"answers": sick})
        assert resp.status_code == 201 and resp.json()["result"] == "failed"
        assert len(_failed_mails(sent_emails)) == 2
        # The passing visitor caused none.
        assert all("Ok " not in m["body"] for m in _failed_mails(sent_emails))
    finally:
        await _set_contacts(test_engine, {})


async def test_failed_at_check_in_emails_too(requester, test_engine, sent_emails):
    user, client = requester
    await _set_contacts(test_engine, {"quality_email": "quality@vms-test.com"})
    try:
        _, rows = await _confirmed(client, [{"first_name": "Later", "health_answers": GMP_ANSWERS}],
                                   access_area="production_gmp")
        # Admission counterpart: a passing declaration emails nobody.
        assert _failed_mails(sent_emails) == []
        sick = [{"id": k, "answer": v} for k, v in SICK.items()]
        await client.post(f"/api/v1/visits/{rows['Later']['visit_id']}/health-declaration",
                          json={"answers": sick})
        assert sorted(m["to"] for m in _failed_mails(sent_emails)) == sorted(
            [user.email, "quality@vms-test.com"])
    finally:
        await _set_contacts(test_engine, {})


async def test_no_quality_email_means_host_only(requester, test_engine, sent_emails):
    user, client = requester
    await _set_contacts(test_engine, {})
    _, rows = await _confirmed(client, [{"first_name": "Sick", "health_answers": SICK}],
                               access_area="production_gmp")
    assert [m["to"] for m in _failed_mails(sent_emails)] == [user.email]
    audit = await _audit_rows(test_engine, entity_id=uuid.UUID(rows["Sick"]["visit_id"]),
                              action_type="health_decl.failed_notified")
    assert len(audit) == 1 and "Host only" in audit[0].notes


async def test_hand_booked_visit_is_unchanged(requester, test_engine, sent_emails):
    """No token, no confirmation needed, no failed-declaration email."""
    user, client = requester
    await _set_contacts(test_engine, {"quality_email": "quality@vms-test.com"})
    try:
        visitor = (await client.post("/api/v1/visitors", json={
            "first_name": "Hand", "last_name": "Booked", "company_name": "X",
            "visitor_type": "other", "id_verified": True,
        })).json()
        today = plant_today()
        resp = await client.post("/api/v1/visits", json={
            "visitor_id": visitor["id"], "host_id": str(user.id), "visit_date": today.isoformat(),
            "planned_arrival": plant_day_start(today).isoformat(), "visit_purpose": "meeting",
            "access_area": "production_gmp",
        })
        assert resp.status_code == 201, resp.text
        visit = resp.json()
        assert (await _visit(test_engine, visit["id"])).checkin_token is None
        assert (await client.get(f"/api/v1/visits/{visit['id']}")).json()["my_visit_url"] is None
        if visit["status"] == "pending_approval":
            async with _factory(test_engine)() as db:
                await db.execute(update(Visit).where(Visit.id == uuid.UUID(visit["id"]))
                                 .values(status="confirmed"))
                await db.commit()
        # Denial: no declaration yet (today's gate).
        assert (await _print(client, visit["id"])).status_code == 422
        sick = [{"id": k, "answer": v} for k, v in SICK.items()]
        await client.post(f"/api/v1/visits/{visit['id']}/health-declaration", json={"answers": sick})
        assert _failed_mails(sent_emails) == []
        ok = [{"id": k, "answer": v} for k, v in GMP_ANSWERS.items()]
        await client.post(f"/api/v1/visits/{visit['id']}/health-declaration", json={"answers": ok})
        # Admission: prints with no visitor confirmation.
        assert (await _print(client, visit["id"])).status_code == 201
    finally:
        await _set_contacts(test_engine, {})


# ── 4. Check-out ────────────────────────────────────────────────────────────-

async def test_single_check_out_of_an_invitation_visit(requester, test_engine, sent_emails):
    _, client = requester
    _, rows = await _confirmed(client, [{"first_name": "Out"}])
    visit_id = rows["Out"]["visit_id"]
    await _verify_id(client, visit_id)
    assert (await _print(client, visit_id)).status_code == 201
    stranger = await make_user(test_engine, role="requester")
    async with authed_client(make_token(stranger.id, stranger.role)) as sc:
        assert (await sc.post(f"/api/v1/visits/{visit_id}/check-out", json={})).status_code == 404
    resp = await client.post(f"/api/v1/visits/{visit_id}/check-out", json={"badge_returned": True})
    assert resp.status_code == 200 and resp.json()["status"] == "checked_out"
    assert len(await _audit_rows(test_engine, entity_id=uuid.UUID(visit_id),
                                 action_type="visit.check_out")) == 1
    # Badge scan: the badge's QR code is the visit id, which finds this visit.
    assert (await client.get(f"/api/v1/visits/{visit_id}")).json()["status"] == "checked_out"


async def test_group_check_out_counts(requester, test_engine, auditor, sent_emails):
    _, client = requester
    tomorrow = (plant_today() + timedelta(days=1)).isoformat()
    inv, rows = await _confirmed(client, [
        {"first_name": "A"}, {"first_name": "B"}, {"first_name": "C"},
        {"first_name": "Tomorrow", "visit_date": tomorrow},
    ])
    for name in ("A", "B"):
        await _verify_id(client, rows[name]["visit_id"])
        assert (await _print(client, rows[name]["visit_id"])).status_code == 201
    url = f"/api/v1/invitations/{inv['id']}/check-out-day"

    stranger = await make_user(test_engine, role="requester")
    async with authed_client(make_token(stranger.id, stranger.role)) as sc:
        assert (await sc.post(url, json={"visit_date": _today()})).status_code == 404
    _, ac = auditor
    assert (await ac.post(url, json={"visit_date": _today()})).status_code == 403
    for name in ("A", "B"):
        assert (await _visit(test_engine, rows[name]["visit_id"])).status.value == "checked_in"

    # Admission: the Host.
    resp = await client.post(url, json={"visit_date": _today()})
    assert resp.status_code == 200, resp.text
    got = resp.json()
    assert (got["checked_out"], got["not_on_site"]) == (2, 1)
    statuses = {e["first_name"]: e["visit_status"] for e in got["entries"]}
    assert statuses == {"A": "checked_out", "B": "checked_out", "C": "confirmed", "Tomorrow": "confirmed"}
    for name in ("A", "B"):
        assert len(await _audit_rows(test_engine, entity_id=uuid.UUID(rows[name]["visit_id"]),
                                     action_type="visit.check_out")) == 1
    assert len(await _audit_rows(test_engine, entity_id=uuid.UUID(inv["id"]),
                                 action_type="invitation.check_out_day")) == 1
    # Again: nobody left on site.
    again = (await client.post(url, json={"visit_date": _today()})).json()
    assert (again["checked_out"], again["not_on_site"]) == (0, 3)


async def test_group_check_out_after_the_invitation_is_cancelled(requester, test_engine, sent_emails):
    _, client = requester
    inv, rows = await _confirmed(client, [{"first_name": "Here"}, {"first_name": "Away"}])
    await _verify_id(client, rows["Here"]["visit_id"])
    assert (await _print(client, rows["Here"]["visit_id"])).status_code == 201
    assert (await client.post(f"/api/v1/invitations/{inv['id']}/cancel")).status_code == 200
    got = (await client.post(f"/api/v1/invitations/{inv['id']}/check-out-day",
                             json={"visit_date": _today()})).json()
    # The cancelled visit is not counted as "not on site".
    assert (got["checked_out"], got["not_on_site"]) == (1, 0)


def test_confirmed_today_uses_the_plant_day():
    from app.api.v1.check_in import _confirmed_today

    class _D:
        visitor_confirmed_at = None

    d = _D()
    assert _confirmed_today(d) is False
    d.visitor_confirmed_at = datetime.now(timezone.utc)
    assert _confirmed_today(d) is True
    d.visitor_confirmed_at = plant_day_start(plant_today()) - timedelta(seconds=1)
    assert _confirmed_today(d) is False
