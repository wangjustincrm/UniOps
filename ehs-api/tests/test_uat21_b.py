"""UAT 21 answers built in round 22, agent B.

* The incident's two investigation states: Start the investigation → under
  investigation; Save and sign → investigation completed.
* The investigation clock with its reopenings (c21-clock).
* A closed incident is read only until it is reopened.
* A worker's report is assigned to their supervisor: a task and an email.
* Only HSE ticks "The hazard has been eliminated" (c21-eliminated).

Every refusal here is paired with the same request allowed for somebody, or
on a record, it should be allowed for.
"""
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import select, text, update

from app.models.communication import Communication
from app.models.incident import Incident, IncidentEvent
from app.models.mirrors import Task, User
from app.services import incident_cost
from app.services import tasks as task_service
from tests.conftest import authed_client, hazard_on_file, make_token, make_user
from tests.test_incident_types_r12 import _near_miss
from tests.test_settings import config_row  # noqa: F401 — the fixture
from tests.test_food_safety_r13b import _food_near_miss
from tests.test_uat19_features import _at, _incident
from tests.test_worker_reach import risk_matrix  # noqa: F401 — the fixture

pytestmark = pytest.mark.usefixtures("config_row")

SIG = {"signature": "data:image/png;base64,AA"}


async def _client(test_engine, db_session, role):
    u = await make_user(test_engine, role=role)
    return u, authed_client(make_token(u.id, u.role), db_session)


async def _events(db, incident_id) -> list[IncidentEvent]:
    return list((await db.execute(select(IncidentEvent).where(
        IncidentEvent.incident_id == incident_id).order_by(IncidentEvent.at))).scalars())


async def _backdate(db, incident: Incident, **intervals) -> None:
    """Move the clock's stamps into the past, as if time had passed."""
    for column, hours in intervals.items():
        await db.execute(text(
            f"update ehs_incidents set {column} = {column} - make_interval(secs => :s)"
            " where id = :i"), {"s": hours * 3600, "i": incident.id})
    await db.refresh(incident)


# ── 1. The states ────────────────────────────────────────────────────────────

async def test_start_moves_it_under_investigation_and_sign_to_completed(
        hse_manager, test_engine, db_session):
    _, hse = hse_manager
    inc = _incident(db_session, _at(2053, 1))
    await db_session.flush()
    sup, sc = await _client(test_engine, db_session, "area_supervisor")
    async with sc:
        assert (await sc.post(f"/api/v1/incidents/{inc.id}/investigation/start")).status_code == 200
        assert (await sc.get(f"/api/v1/incidents/{inc.id}")).json()["status"] == "under_investigation"
        await sc.put(f"/api/v1/incidents/{inc.id}/investigation", json={"sequence_of_events": "x"})
        assert (await sc.post(f"/api/v1/incidents/{inc.id}/investigation/sign", json=SIG)).status_code == 200
        got = (await sc.get(f"/api/v1/incidents/{inc.id}")).json()
        assert got["status"] == "investigated"
        assert [e["kind"] for e in got["events"]] == ["investigation_completed"]
    # HSE's review and close follow as before; reopening the incident puts it
    # back under investigation.
    assert (await hse.post(f"/api/v1/incidents/{inc.id}/hse-review")).status_code == 200
    assert (await hse.post(f"/api/v1/incidents/{inc.id}/close")).json()["status"] == "closed"
    back = await hse.post(f"/api/v1/incidents/{inc.id}/reopen", json={"reason": "Wrong area"})
    assert back.json()["status"] == "under_investigation"


async def test_the_first_save_also_moves_a_submitted_one(hse_manager, db_session):
    _, hse = hse_manager
    inc = _incident(db_session, _at(2053, 2))
    await db_session.flush()
    assert (await hse.put(f"/api/v1/incidents/{inc.id}/investigation", json={})).status_code == 200
    assert (await hse.get(f"/api/v1/incidents/{inc.id}")).json()["status"] == "under_investigation"


async def test_the_status_change_is_told_to_its_list(hse_manager, test_engine, db_session):
    _, hse = hse_manager
    named = await make_user(test_engine, role="requester")
    ok = await hse.put("/api/v1/settings/config", json={"incident_status_notify": {
        "investigated": [str(named.id)]}})
    assert ok.status_code == 200, ok.text
    inc = _incident(db_session, _at(2053, 3))
    await db_session.flush()
    await hse.put(f"/api/v1/incidents/{inc.id}/investigation", json={})
    await hse.post(f"/api/v1/incidents/{inc.id}/investigation/sign", json=SIG)
    sent = list((await db_session.execute(select(Communication).where(
        Communication.doc_id == inc.id, Communication.template_key == "incident_investigated"))).scalars())
    assert len(sent) == 1 and "investigation completed" in sent[0].subject
    assert sent[0].to_addrs == [named.email]


# ── 2. The clock, with its reopenings ────────────────────────────────────────

async def test_a_reopening_before_review_is_added_and_one_after_is_not(
        hse_manager, test_engine, db_session):
    _, hse = hse_manager
    inc = _incident(db_session, _at(2053, 4))
    await db_session.flush()
    sup, sc = await _client(test_engine, db_session, "area_supervisor")
    async with sc:
        await sc.post(f"/api/v1/incidents/{inc.id}/investigation/start")
        await sc.put(f"/api/v1/incidents/{inc.id}/investigation", json={"sequence_of_events": "x"})
        await _backdate(db_session, inc, investigation_started_at=3)
        await sc.post(f"/api/v1/incidents/{inc.id}/investigation/sign", json=SIG)
        t = (await sc.get(f"/api/v1/incidents/{inc.id}/investigation-time")).json()
        assert Decimal("2.99") <= Decimal(t["measured_hours"]) <= Decimal("3.01")

        # Opened again before HSE's review: the time to the next signature counts.
        r = await sc.post(f"/api/v1/incidents/{inc.id}/investigation/reopen")
        assert r.status_code == 200, r.text
        assert r.json()["completed_at"] is None
        assert (await sc.get(f"/api/v1/incidents/{inc.id}")).json()["status"] == "under_investigation"
        rows = list(inc.investigation_reopenings)
        rows[-1] = {**rows[-1], "at": (datetime.fromisoformat(rows[-1]["at"])
                                       - timedelta(hours=2)).isoformat()}
        inc.investigation_reopenings = rows
        await db_session.flush()
        await sc.post(f"/api/v1/incidents/{inc.id}/investigation/sign", json=SIG)
        t = (await sc.get(f"/api/v1/incidents/{inc.id}/investigation-time")).json()
        assert Decimal("4.99") <= Decimal(t["measured_hours"]) <= Decimal("5.01")
        assert t["reopenings"][0]["counted"] and t["reopenings"][0]["signed_at"]

        # Once HSE has reviewed it, a reopening is recorded but not added.
        assert (await hse.post(f"/api/v1/incidents/{inc.id}/hse-review")).status_code == 200
        await sc.post(f"/api/v1/incidents/{inc.id}/investigation/reopen")
        inc2 = await db_session.get(Incident, inc.id)
        assert inc2.hse_reviewed_at is None          # the review goes with it
        rows = list(inc2.investigation_reopenings)
        rows[-1] = {**rows[-1], "at": (datetime.fromisoformat(rows[-1]["at"])
                                       - timedelta(hours=7)).isoformat()}
        inc2.investigation_reopenings = rows
        await db_session.flush()
        await sc.post(f"/api/v1/incidents/{inc.id}/investigation/sign", json=SIG)
        t2 = (await sc.get(f"/api/v1/incidents/{inc.id}/investigation-time")).json()
        assert t2["measured_hours"] == t["measured_hours"]
        assert [r["counted"] for r in t2["reopenings"]] == [True, False]

    kinds = [e.kind for e in await _events(db_session, inc.id)]
    assert kinds.count("investigation_reopened") == 2
    assert kinds.count("investigation_completed") == 3
    # HSE's hours still replace the measured ones.
    put = await hse.put(f"/api/v1/incidents/{inc.id}/investigation-time", json={"hours": 1})
    assert (put.json()["source"], Decimal(put.json()["hours"])) == ("entered", 1)


async def test_only_a_signed_investigation_is_reopened(hse_manager, db_session):
    _, hse = hse_manager
    inc = _incident(db_session, _at(2053, 5))
    await db_session.flush()
    await hse.put(f"/api/v1/incidents/{inc.id}/investigation", json={})
    refused = await hse.post(f"/api/v1/incidents/{inc.id}/investigation/reopen")
    assert refused.status_code == 409 and "not signed" in refused.text
    await hse.post(f"/api/v1/incidents/{inc.id}/investigation/sign", json=SIG)
    assert (await hse.post(f"/api/v1/incidents/{inc.id}/investigation/reopen")).status_code == 200


async def test_a_worker_cannot_reopen_the_investigation(hse_manager, worker, db_session):
    _, hse = hse_manager
    _, wc = worker
    inc = _incident(db_session, _at(2053, 5))
    await db_session.flush()
    await hse.put(f"/api/v1/incidents/{inc.id}/investigation", json={})
    await hse.post(f"/api/v1/incidents/{inc.id}/investigation/sign", json=SIG)
    assert (await wc.post(f"/api/v1/incidents/{inc.id}/investigation/reopen")).status_code == 403
    assert (await hse.post(f"/api/v1/incidents/{inc.id}/investigation/reopen")).status_code == 200


async def test_an_edit_that_unsigns_it_is_a_reopening_too(hse_manager, db_session):
    """The page asks for Reopen first; any other caller's changing save is
    counted the same way."""
    _, hse = hse_manager
    inc = _incident(db_session, _at(2053, 6))
    await db_session.flush()
    await hse.put(f"/api/v1/incidents/{inc.id}/investigation", json={"sequence_of_events": "x"})
    await hse.post(f"/api/v1/incidents/{inc.id}/investigation/sign", json=SIG)
    # A save that changes nothing keeps the signature and is no reopening.
    await hse.put(f"/api/v1/incidents/{inc.id}/investigation", json={"sequence_of_events": "x"})
    assert (await db_session.get(Incident, inc.id)).investigation_reopenings == []
    await hse.put(f"/api/v1/incidents/{inc.id}/investigation", json={"sequence_of_events": "y"})
    got = await db_session.get(Incident, inc.id)
    assert len(got.investigation_reopenings) == 1 and got.status == "under_investigation"


def test_reopenings_add_only_when_counted_and_signed():
    start = datetime(2050, 1, 1, tzinfo=timezone.utc)
    t = incident_cost.investigation_time(
        started=start, signed=start + timedelta(hours=1), entered=None, reopened=[
            {"at": (start + timedelta(hours=5)).isoformat(),
             "signed_at": (start + timedelta(hours=7)).isoformat(), "counted": True},
            {"at": (start + timedelta(hours=8)).isoformat(),
             "signed_at": (start + timedelta(hours=18)).isoformat(), "counted": False},
            {"at": (start + timedelta(hours=20)).isoformat(), "signed_at": None, "counted": True},
        ])
    assert (t.measured, t.source) == (Decimal("3.00"), "measured")


# ── 3. A closed incident is read only ────────────────────────────────────────

async def _closed_and_open(db_session):
    closed = _incident(db_session, _at(2053, 7), status="closed")
    still = _incident(db_session, _at(2053, 7))
    for i in (closed, still):
        i.injury_class = "lost_time"
    await db_session.flush()
    return closed, still


async def test_investigation_time_and_lost_time_wait_for_a_reopening(hse_manager, db_session):
    _, hse = hse_manager
    closed, still = await _closed_and_open(db_session)
    for path, body in (("investigation-time", {"hours": 2}),
                       ("lost-time", {"hours_per_shift": 8, "first_day_hours_missed": 2,
                                      "shifts_missed": 1})):
        refused = await hse.put(f"/api/v1/incidents/{closed.id}/{path}", json=body)
        assert refused.status_code == 409 and "Reopen it first" in refused.text
        assert (await hse.put(f"/api/v1/incidents/{still.id}/{path}", json=body)).status_code == 200


async def test_the_risk_assessment_waits_for_a_reopening(hse_manager, db_session, risk_matrix):
    _, hse = hse_manager
    closed, still = await _closed_and_open(db_session)
    body = {"source_type": "incident", "consequence_type": "people",
            "likelihood_code": "C", "severity_level": 3}
    refused = await hse.post("/api/v1/risk/assessments", json={**body, "source_id": str(closed.id)})
    assert refused.status_code == 409 and "risk assessment" in refused.text
    ok = await hse.post("/api/v1/risk/assessments", json={**body, "source_id": str(still.id)})
    assert ok.status_code == 201, ok.text


async def test_the_food_safety_assessment_waits_for_a_reopening(hse_manager, db_session):
    _, hse = hse_manager
    food = await _food_near_miss(hse, db_session)
    body = {"probability": 2, "severity": 2, "detectability": 2}
    assert (await hse.post(f"/api/v1/incidents/{food['id']}/food-safety-assessments",
                           json=body)).status_code == 201
    await db_session.execute(update(Incident).where(Incident.id == uuid.UUID(food["id"]))
                             .values(status="closed"))
    refused = await hse.post(f"/api/v1/incidents/{food['id']}/food-safety-assessments", json=body)
    assert refused.status_code == 409


async def test_the_investigation_cannot_be_reopened_on_a_closed_incident(hse_manager, db_session):
    _, hse = hse_manager
    inc = _incident(db_session, _at(2053, 8))
    await db_session.flush()
    await hse.put(f"/api/v1/incidents/{inc.id}/investigation", json={})
    await hse.post(f"/api/v1/incidents/{inc.id}/investigation/sign", json=SIG)
    inc.status = "closed"
    await db_session.flush()
    assert (await hse.post(f"/api/v1/incidents/{inc.id}/investigation/reopen")).status_code == 409


# ── 4. A worker's report goes to their supervisor ────────────────────────────

async def _report_as(client) -> str:
    made = await client.post("/api/v1/incidents", json=_near_miss(
        "near_miss", description="Guard <b>off</b> & the lid left open"))
    assert made.status_code in (200, 201), made.text
    sent = await client.post(f"/api/v1/incidents/{made.json()['id']}/submit")
    assert sent.status_code == 200, sent.text
    return made.json()["id"]


async def _investigate_tasks(db, iid: str) -> list[Task]:
    return list((await db.execute(select(Task).where(
        Task.document_id == uuid.UUID(iid),
        Task.type == task_service.TASK_INVESTIGATE))).scalars())


async def _set_supervisor(db, user, boss) -> None:
    await db.execute(update(User).where(User.id == user.id).values(supervisor_id=boss.id))


async def test_the_supervisor_gets_the_task_and_the_email_and_signing_closes_it(
        worker, test_engine, db_session):
    me, wc = worker
    sup, sc = await _client(test_engine, db_session, "area_supervisor")
    await _set_supervisor(db_session, me, sup)
    iid = await _report_as(wc)
    [task] = await _investigate_tasks(db_session, iid)
    assert (task.assigned_user_id, task.is_completed) == (sup.id, False)
    [mail] = list((await db_session.execute(select(Communication).where(
        Communication.doc_id == uuid.UUID(iid),
        Communication.template_key == "investigation_assigned"))).scalars())
    assert mail.to_addrs == [sup.email]
    assert "supervisor" in mail.body_text
    # What the worker wrote is escaped in the HTML.
    assert "<b>off</b>" not in mail.body_html and "&lt;b&gt;off&lt;/b&gt;" in mail.body_html
    async with sc:
        await sc.put(f"/api/v1/incidents/{iid}/investigation", json={})
        assert (await sc.post(f"/api/v1/incidents/{iid}/investigation/sign", json=SIG)).status_code == 200
    await db_session.refresh(task)
    assert task.is_completed and task.completed_by == sup.id


async def test_no_supervisor_who_can_investigate_sends_it_to_hse(worker, test_engine, db_session):
    me, wc = worker
    # A supervisor on record who cannot investigate is passed over.
    boss = await make_user(test_engine, role="dept_manager")
    await _set_supervisor(db_session, me, boss)
    iid = await _report_as(wc)
    [task] = await _investigate_tasks(db_session, iid)
    assert (task.assigned_user_id, task.assigned_role) == (None, "ehs_manager")


async def test_an_anonymous_report_goes_to_hse_not_the_supervisor(worker, test_engine, db_session):
    me, wc = worker
    sup = await make_user(test_engine, role="area_supervisor")
    await _set_supervisor(db_session, me, sup)
    made = await wc.post("/api/v1/incidents", json=_near_miss("near_miss", is_anonymous=True))
    assert made.status_code in (200, 201), made.text
    await wc.post(f"/api/v1/incidents/{made.json()['id']}/submit")
    [task] = await _investigate_tasks(db_session, made.json()["id"])
    assert (task.assigned_user_id, task.assigned_role) == (None, "ehs_manager")


async def test_a_supervisors_own_report_raises_no_task(test_engine, db_session):
    sup, sc = await _client(test_engine, db_session, "area_supervisor")
    async with sc:
        iid = await _report_as(sc)
    assert await _investigate_tasks(db_session, iid) == []


async def test_closing_without_an_investigation_closes_the_task(worker, hse_manager, db_session):
    _, wc = worker
    _, hse = hse_manager
    iid = await _report_as(wc)
    assert (await hse.post(f"/api/v1/incidents/{iid}/close")).status_code == 200
    [task] = await _investigate_tasks(db_session, iid)
    assert task.is_completed and "Closed with the incident" in (task.description or "")


async def test_the_wording_is_on_the_email_wording_page(hse_manager):
    _, hse = hse_manager
    listed = {t["key"] for t in (await hse.get("/api/v1/settings/email-templates")).json()}
    assert "investigation_assigned" in listed


# ── 5. Only HSE ticks "The hazard has been eliminated" ───────────────────────

ASSESS = {"consequence_type": "people", "likelihood_code": "C", "severity_level": 3,
          "residual_likelihood_code": "B", "residual_severity_level": 2}


async def test_a_supervisor_may_assess_but_not_eliminate(
        hse_manager, test_engine, db_session, risk_matrix):
    _, hse = hse_manager
    sup, sc = await _client(test_engine, db_session, "area_supervisor")
    async with sc:
        h = await hazard_on_file(db_session, sc, {"title": "Wet floor at the CIP"})
        refused = await sc.post(f"/api/v1/hazards/{h['id']}/assess", json={**ASSESS, "eliminated": True})
        assert refused.status_code == 403 and "Only HSE" in refused.text
        ok = await sc.post(f"/api/v1/hazards/{h['id']}/assess", json=ASSESS)
        assert ok.status_code == 200 and ok.json()["status"] == "open"
        patched = await sc.patch(f"/api/v1/hazards/{h['id']}", json={"status": "eliminated"})
        assert patched.status_code == 403
    done = await hse.post(f"/api/v1/hazards/{h['id']}/assess", json={**ASSESS, "eliminated": True})
    assert done.status_code == 200 and done.json()["status"] == "eliminated"


async def test_hse_by_an_additional_role_may_eliminate(test_engine, db_session, risk_matrix):
    u = await make_user(test_engine, role="area_supervisor")
    await db_session.execute(text("insert into user_roles (user_id, role_code) values (:u, 'ehs_manager')"),
                             {"u": u.id})
    async with authed_client(make_token(u.id, u.role), db_session) as c:
        h = await hazard_on_file(db_session, c, {"title": "Loose grating"})
        got = await c.patch(f"/api/v1/hazards/{h['id']}", json={"status": "eliminated"})
        assert got.status_code == 200 and got.json()["status"] == "eliminated"


# ── 7. Supervisors schedule course sessions (identity 0030) ──────────────────

async def _course(hse) -> dict:
    made = await hse.post("/api/v1/training/courses", json={"name": f"Ladders {uuid.uuid4().hex[:6]}"})
    assert made.status_code == 201, made.text
    return made.json()


@pytest.mark.parametrize("role", ["area_supervisor", "supervisor"])
async def test_a_supervisor_schedules_a_session_and_fills_its_roster(
        role, hse_manager, worker, test_engine, db_session):
    _, hse = hse_manager
    learner, _ = worker
    course = await _course(hse)
    runner = await make_user(test_engine, role="requester")
    sup, sc = await _client(test_engine, db_session, role)
    async with sc:
        made = await sc.post("/api/v1/course-sessions", json={
            "course_id": course["id"], "session_date": "2053-06-01",
            "coordinator_id": str(runner.id)})
        assert made.status_code == 201, made.text
        # The Schedule form adds the learners straight after, whoever runs it.
        roster = await sc.post(f"/api/v1/course-sessions/{made.json()['id']}/roster",
                               json={"user_ids": [str(learner.id)]})
        assert roster.status_code in (200, 201), roster.text
        # Not somebody else's session's roster.
        other = (await hse.post("/api/v1/course-sessions", json={
            "course_id": course["id"], "session_date": "2053-06-02",
            "coordinator_id": str(runner.id)})).json()
        assert (await sc.post(f"/api/v1/course-sessions/{other['id']}/roster",
                              json={"user_ids": [str(learner.id)]})).status_code == 403


async def test_a_worker_cannot_schedule_a_session(hse_manager, worker):
    _, hse = hse_manager
    _, wc = worker
    course = await _course(hse)
    body = {"course_id": course["id"], "session_date": "2053-06-03"}
    assert (await wc.post("/api/v1/course-sessions", json=body)).status_code == 403
    assert (await hse.post("/api/v1/course-sessions", json=body)).status_code == 201


async def test_the_session_key_opens_nothing_else_in_training(
        hse_manager, worker, test_engine, db_session):
    """Courses, records, quizzes and certificates stay ehs.training.write: the
    supervisor is refused each, HSE allowed it."""
    _, hse = hse_manager
    learner, _ = worker
    course = await _course(hse)
    record = {"user_id": str(learner.id), "course_id": course["id"], "completed_on": "2026-11-01"}
    quiz = {"course_id": course["id"], "title": "Ladder quiz"}
    sup, sc = await _client(test_engine, db_session, "area_supervisor")
    async with sc:
        assert (await sc.post("/api/v1/training/courses", json={"name": "Not mine"})).status_code == 403
        assert (await sc.patch(f"/api/v1/training/courses/{course['id']}",
                               json={"name": "Renamed"})).status_code == 403
        assert (await sc.post("/api/v1/training/records", json=record)).status_code == 403
        assert (await sc.post("/api/v1/quizzes", json=quiz)).status_code == 403
    assert (await hse.patch(f"/api/v1/training/courses/{course['id']}",
                            json={"name": "Renamed"})).status_code == 200
    rec = await hse.post("/api/v1/training/records", json=record)
    assert rec.status_code == 201, rec.text
    assert (await hse.post("/api/v1/quizzes", json=quiz)).status_code == 201
    async with authed_client(make_token(sup.id, sup.role), db_session) as sc2:
        cert = await sc2.post(f"/api/v1/training/records/{rec.json()['id']}/certificate",
                              files={"file": ("c.pdf", b"%PDF-1.4", "application/pdf")})
        assert cert.status_code == 403
