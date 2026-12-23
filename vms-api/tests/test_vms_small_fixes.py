"""ISS-0394 and ISS-0406: list paging, full-name search, who printed a badge,
zone without an active manager, and what the emails say. No real mail is sent."""
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select, update

import app.db.session as session_module
from app.models.approval_event_mirror import ApprovalEvent
from app.models.health_declaration import HealthDeclaration
from app.models.user_mirror import User
from app.models.visit import Visit, VisitStatus
from app.models.visitor import Visitor
from app.models.zone import Zone
from app.services import approval as approval_svc
from app.services import notifications as notif
from tests.conftest import authed_client, make_token, make_user


@pytest.fixture(autouse=True)
def _capture_emails(monkeypatch):
    sent: list[dict] = []

    async def _fake_send_email(*, cfg, to, subject, body):
        sent.append({"to": to, "subject": subject, "body": body})
        return True

    monkeypatch.setattr(notif, "_send_email", _fake_send_email)
    return sent


def _session():
    return session_module.AsyncSessionLocal()


async def _visitor(client, first="Mary", last=None) -> dict:
    resp = await client.post("/api/v1/visitors", json={"id_verified": True,  # a badge prints only for verified visitors (VMS-CI-005, ISS-0449)
        "first_name": first, "last_name": last or f"Case{uuid.uuid4().hex[:6]}",
        "company_name": "SmallCo", "visitor_type": "supplier",
    })
    assert resp.status_code == 201, resp.text
    return resp.json()


def _payload(visitor_id, host_id, *, area="office", **kw) -> dict:
    arrival = datetime.now(timezone.utc) + timedelta(days=1)
    return {
        "visitor_id": visitor_id, "host_id": str(host_id),
        "visit_date": arrival.date().isoformat(), "planned_arrival": arrival.isoformat(),
        "visit_purpose": "meeting", "access_area": area, **kw,
    }


async def _visit(client, host_id, **kw) -> dict:
    visitor = await _visitor(client)
    resp = await client.post("/api/v1/visits", json=_payload(visitor["id"], host_id, **kw))
    assert resp.status_code == 201, resp.text
    return resp.json()


async def _zone_name(code: str) -> str:
    async with _session() as db:
        return (await db.execute(select(Zone.name).where(Zone.code == code))).scalar_one()


# ── ISS-0394 point 2: every visit on exactly one page ─────────────────────────

async def test_default_order_shows_every_visit_once_over_the_pages(requester):
    """VMS.md V2.10: many visits at the same date and time."""
    user, client = requester
    visitor = await _visitor(client)
    arrival = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(days=1)
    ids = {uuid.uuid4() for _ in range(60)}
    async with _session() as db:
        db.add_all([Visit(
            id=i, visitor_id=uuid.UUID(visitor["id"]), host_id=user.id, created_by=user.id,
            visit_date=arrival.date(), planned_arrival=arrival,
            visit_purpose="meeting", access_area="office", status=VisitStatus.confirmed,
        ) for i in ids])
        await db.commit()

    seen: list[str] = []
    for page in range(1, 7):
        r = await client.get("/api/v1/visits", params={"page": page, "page_size": 10})
        assert r.status_code == 200, r.text
        assert r.json()["total"] == 60
        seen += [v["id"] for v in r.json()["items"]]
    assert len(seen) == 60
    assert set(seen) == {str(i) for i in ids}


# ── ISS-0406 point 2: full-name search ────────────────────────────────────────

async def test_health_declarations_found_by_the_full_name_shown(requester):
    """VMS-AU-005; single words and the company still work."""
    user, client = requester
    last = f"Van Dyk{uuid.uuid4().hex[:5]}"
    visitor = await _visitor(client, first="Anna Lee", last=last)
    visit = (await client.post("/api/v1/visits", json=_payload(visitor["id"], user.id))).json()
    async with _session() as db:
        db.add(HealthDeclaration(
            visit_id=uuid.UUID(visit["id"]), visitor_id=uuid.UUID(visitor["id"]),
            questionnaire_data={}, result="passed",
        ))
        await db.commit()

    async def names(q):
        r = await client.get("/api/v1/health-declarations", params={"q": q})
        assert r.status_code == 200, r.text
        return r.json()["total"]

    assert await names(f"Anna Lee {last}") == 1
    assert await names(f"  anna lee {last.lower()} ") == 1
    assert await names(f"Lee {last}") == 1
    assert await names(last) == 1
    assert await names("smallco") == 1
    assert await names("Nobody Here") == 0


# ── ISS-0406 point 3: who printed ─────────────────────────────────────────────

async def test_badge_history_names_who_printed(test_engine, requester):
    """VMS-LB-009."""
    user, client = requester
    visit = await _visit(client, user.id)
    admin = await make_user(test_engine, role="system_admin")
    r = await client.post(f"/api/v1/visits/{visit['id']}/print-badge", json={})
    assert r.status_code == 201, r.text
    async with authed_client(make_token(admin.id, admin.role)) as ac:
        r = await ac.post(f"/api/v1/visits/{visit['id']}/print-badge",
                          json={"reprint_reason": "Badge lost"})
        assert r.status_code == 201, r.text

    r = await client.get(f"/api/v1/visits/{visit['id']}/badge-history")
    assert r.status_code == 200, r.text
    assert {p["reprint_reason"]: p["printed_by_name"] for p in r.json()} == {
        None: user.full_name, "Badge lost": admin.full_name}


# ── ISS-0406 point 4: no active manager ───────────────────────────────────────

async def test_visit_page_says_the_zone_has_no_active_manager(test_engine, requester, zone_managers):
    """PRD 2.1.5: the reason is on the visit itself, not only in the answer to
    Submit; it goes away once the zone has an active manager again."""
    user, client = requester
    gone = await make_user(test_engine, role="requester")
    await zone_managers("production_gmp", [gone.id])
    async with _session() as db:
        await db.execute(update(User).where(User.id == gone.id).values(is_active=False))
        await db.commit()

    visit = await _visit(client, user.id, area="production_gmp")
    reason = visit["approval_submit_error"]
    assert reason.startswith(f"No active manager is set for zone '{await _zone_name('production_gmp')}'.")

    r = await client.get(f"/api/v1/visits/{visit['id']}")
    assert r.json()["approval_status"] == "draft"
    assert r.json()["approval_submit_error"] == reason

    await zone_managers("production_gmp", [(await make_user(test_engine, role="requester")).id])
    r = await client.get(f"/api/v1/visits/{visit['id']}")
    assert r.json()["approval_submit_error"] is None


async def test_visit_page_has_no_reason_when_approval_runs_or_is_not_needed(
    test_engine, requester, zone_managers, monkeypatch,
):
    """Submitted, confirmed, and a failed hand-off (its text is technical)."""
    user, client = requester
    await zone_managers("warehouse", [(await make_user(test_engine, role="requester")).id])
    submitted = await _visit(client, user.id, area="warehouse")
    confirmed = await _visit(client, user.id, area="office")

    async def _boom(visit_id, bearer_token):
        raise RuntimeError("approval-api unreachable")
    monkeypatch.setattr(approval_svc, "submit_for_approval", _boom)
    failed = await _visit(client, user.id, area="warehouse")

    for v, state in ((submitted, "submitted"), (confirmed, None), (failed, "draft")):
        r = await client.get(f"/api/v1/visits/{v['id']}")
        assert r.json()["approval_status"] == state
        assert r.json()["approval_submit_error"] is None


# ── ISS-0406 point 5: emails ──────────────────────────────────────────────────

async def test_emails_show_the_zone_name(test_engine, requester, _capture_emails, zone_managers):
    """Every visit email: the zone's name, not "production gmp"."""
    user, client = requester
    await zone_managers("production_gmp", [(await make_user(test_engine, role="requester")).id])
    visit = await _visit(client, user.id, area="production_gmp",
                         ppe_requested={"items": [], "notes": None})
    name = await _zone_name("production_gmp")
    _capture_emails.clear()
    async with _session() as db:
        row = await db.get(Visit, uuid.UUID(visit["id"]))
        visitor = await db.get(Visitor, row.visitor_id)
        host = await db.get(User, user.id)
        kw = dict(visit=row, visitor=visitor, host=host)
        await notif.notify_host_approval_resolved(db, approved=True, **kw)
        await notif.notify_host_approval_resolved(db, approved=False, **kw)
        await notif.notify_host_visit_cancelled(db, cancelled_by="Pat", **kw)
        await notif.notify_host_visit_reminder(db, **kw)
        await notif.notify_host_overdue(db, **kw)
        await notif.notify_manager_overdue_escalation(db, manager=host, **kw)
        bodies = [e["body"] for e in _capture_emails]
        bodies.append((await notif._format_ppe_request_email(db, row, visitor, host))[1])
        await notif._load_smtp_config(db)
    assert len(bodies) == 7
    for body in bodies:
        line = next(x for x in body.splitlines() if x.startswith("Access area:"))
        assert line.split(":", 1)[1].strip() == name
        assert "production gmp" not in body and "production_gmp" not in body


async def test_training_email_shows_the_zone_name(
    test_engine, requester, admin, _capture_emails,
):
    user, client = requester
    _a, admin_client = admin
    cfg = (await admin_client.get("/api/v1/admin/notification-contacts")).json()
    try:
        r = await admin_client.put("/api/v1/admin/notification-contacts",
                                   json={**cfg, "training_email": "hr@test.com"})
        assert r.status_code == 200, r.text
        visit = await _visit(client, user.id, area="office")
        _capture_emails.clear()
        async with _session() as db:
            row = await db.get(Visit, uuid.UUID(visit["id"]))
            row.access_area = "production_gmp"   # not committed
            await notif.maybe_dispatch_visit_notifications(
                db, visit=row, visitor=await db.get(Visitor, row.visitor_id), host=None)
            await db.rollback()
    finally:
        await admin_client.put("/api/v1/admin/notification-contacts", json=cfg)
    [mail] = _capture_emails
    assert f"Access area:    {await _zone_name('production_gmp')}\n" in mail["body"]


@pytest.mark.parametrize("comment", ["Line stopped that day", None])
async def test_rejection_email_gives_the_reason(
    test_engine, requester, _capture_emails, zone_managers, comment,
):
    """The reason is in the email; it no longer asks to cancel a visit that the
    rejection has already cancelled."""
    user, client = requester
    approver = await make_user(test_engine, role="requester")
    await zone_managers("warehouse", [approver.id])
    visit = await _visit(client, user.id, area="warehouse")
    vid = uuid.UUID(visit["id"])
    now = datetime.now(timezone.utc)
    async with _session() as db:
        # An earlier return has its own comment: it must not be used.
        db.add_all([ApprovalEvent(
            document_type="vms_visit", document_id=vid, document_number="x", action=action,
            actor_id=approver.id, actor_role="requester", comment=text, created_at=at,
        ) for action, text, at in (("return", "Add a phone number", now - timedelta(hours=1)),
                                   ("reject", comment, now))])
        await db.execute(update(Visit).where(Visit.id == vid).values(approval_status="rejected"))
        await db.commit()
    _capture_emails.clear()

    assert (await client.get(f"/api/v1/visits/{vid}")).json()["status"] == "cancelled"
    [mail] = [e for e in _capture_emails if e["to"] == user.email]
    assert "rejected" in mail["subject"]
    assert "Please cancel" not in mail["body"]
    assert "Add a phone number" not in mail["body"]
    if comment:
        assert "Line stopped that day" in mail["body"]
    else:
        assert "Reason" not in mail["body"]
