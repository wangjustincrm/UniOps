"""UAT 22 answers built in round 23, agent B.

* TC-13: a course takes several files and links when it is first added (the
  form; the server side is the material endpoints, used in sequence).
* Retiring a training course, and restoring it.
* The course list: the day each course was added, filtered on.
* The quiz list's Results button: how many times a quiz has been answered.
* c22-reopenemail: HSE's own email wording is sent as written — a subject
  naming {kind} is not given " — Near Miss" after it.
* c22-suptraining: an area supervisor schedules a session and runs it.

Every refusal here is paired with the same request allowed for somebody, or
on a record, it should be allowed for.
"""
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select, update

from app.models.communication import Communication
from app.models.incident import Incident
from app.models.quiz import Quiz, QuizQuestion
from app.models.training import Course
from app.services import notify
from app.services.day_range import plant_today
from tests.conftest import authed_client, make_token, make_user
from tests.test_settings import config_row  # noqa: F401 — the fixture
from tests.test_training_materials import files  # noqa: F401 — the fixture

pytestmark = pytest.mark.usefixtures("config_row")


async def _client(test_engine, db_session, role):
    u = await make_user(test_engine, role=role)
    return u, authed_client(make_token(u.id, u.role), db_session)


async def _course(hse, name: str | None = None) -> dict:
    made = await hse.post("/api/v1/training/courses", json={
        "name": name or f"Ladder safety {uuid.uuid4().hex[:6]}"})
    assert made.status_code == 201, made.text
    return made.json()


async def _schedule(client, course_id: str, **extra) -> dict:
    return await client.post("/api/v1/course-sessions", json={
        "course_id": course_id, "session_date": plant_today().isoformat(), **extra})


# ── TC-13: several files and links at creation ───────────────────────────────

async def test_a_new_course_takes_two_files_and_a_link_in_one_go(hse_manager, files):  # noqa: F811
    """What the Add a course form sends on one press of Add: the course, then
    each file and each link chosen with it."""
    _, hse = hse_manager
    course = await _course(hse)
    base = f"/api/v1/training/courses/{course['id']}/materials"
    for name in ("deck.pdf", "handout.docx"):
        ctype = ("application/pdf" if name.endswith(".pdf") else
                 "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
        got = await hse.post(base, files={"file": (name, b"x", ctype)})
        assert got.status_code == 201, got.text
    link = await hse.post(f"{base}/link", json={"url": "https://example.com/video", "title": "Video"})
    assert link.status_code == 201, link.text
    listed = (await hse.get(base)).json()
    assert sorted(m["filename"] for m in listed) == ["Video", "deck.pdf", "handout.docx"]


# ── Retiring a course ────────────────────────────────────────────────────────

class TestRetiringACourse:
    async def test_retired_is_off_the_lists_and_restored_comes_back(self, hse_manager):
        _, hse = hse_manager
        course = await _course(hse)
        retired = await hse.post(f"/api/v1/training/courses/{course['id']}/retire")
        assert retired.status_code == 200, retired.text
        assert retired.json()["is_active"] is False

        page = (await hse.get("/api/v1/training/courses/page?page_size=200")).json()
        assert course["id"] not in {c["id"] for c in page["items"]}
        assert course["id"] not in {c["id"] for c in (await hse.get("/api/v1/training/courses")).json()}
        shown = (await hse.get("/api/v1/training/courses/page?page_size=200&include_retired=true")).json()
        assert course["id"] in {c["id"] for c in shown["items"]}

        restored = await hse.post(f"/api/v1/training/courses/{course['id']}/restore")
        assert restored.status_code == 200 and restored.json()["is_active"] is True
        page = (await hse.get("/api/v1/training/courses/page?page_size=200")).json()
        assert course["id"] in {c["id"] for c in page["items"]}

    async def test_only_training_staff_retire_one(self, hse_manager, test_engine, db_session):
        _, hse = hse_manager
        course = await _course(hse)
        _, sup = await _client(test_engine, db_session, "area_supervisor")
        async with sup:
            refused = await sup.post(f"/api/v1/training/courses/{course['id']}/retire")
        assert refused.status_code == 403
        assert (await hse.post(f"/api/v1/training/courses/{course['id']}/retire")).status_code == 200

    async def test_refused_while_a_session_is_open_and_allowed_once_it_is_cancelled(self, hse_manager):
        _, hse = hse_manager
        course = await _course(hse)
        session = (await _schedule(hse, course["id"])).json()
        refused = await hse.post(f"/api/v1/training/courses/{course['id']}/retire")
        assert refused.status_code == 409 and "still open" in refused.json()["detail"]
        assert (await hse.post(f"/api/v1/course-sessions/{session['id']}/cancel")).status_code == 200
        assert (await hse.post(f"/api/v1/training/courses/{course['id']}/retire")).status_code == 200

    async def test_refused_while_a_position_requires_it_and_allowed_once_it_does_not(self, hse_manager):
        _, hse = hse_manager
        course = await _course(hse)
        position = (await hse.post("/api/v1/positions", json={
            "code": f"P{uuid.uuid4().hex[:6]}", "name": f"Ladder user {uuid.uuid4().hex[:4]}"})).json()
        url = f"/api/v1/positions/{position['id']}/requirements"
        assert (await hse.put(url, json={"requirements": [
            {"requirement_type": "training", "course_id": course["id"]}]})).status_code == 200
        refused = await hse.post(f"/api/v1/training/courses/{course['id']}/retire")
        assert refused.status_code == 409 and position["name"] in refused.json()["detail"]
        # The other door is checked the same way.
        assert (await hse.patch(f"/api/v1/training/courses/{course['id']}",
                                json={"is_active": False})).status_code == 409
        assert (await hse.put(url, json={"requirements": []})).status_code == 200
        assert (await hse.post(f"/api/v1/training/courses/{course['id']}/retire")).status_code == 200

    async def test_refused_while_everybody_takes_it(self, hse_manager):
        _, hse = hse_manager
        course = await _course(hse)
        assert (await hse.patch(f"/api/v1/training/courses/{course['id']}",
                                json={"applies_to_all": True})).status_code == 200
        refused = await hse.post(f"/api/v1/training/courses/{course['id']}/retire")
        assert refused.status_code == 409 and "Every employee" in refused.json()["detail"]
        assert (await hse.patch(f"/api/v1/training/courses/{course['id']}",
                                json={"applies_to_all": False})).status_code == 200
        assert (await hse.post(f"/api/v1/training/courses/{course['id']}/retire")).status_code == 200

    async def test_a_retired_course_is_not_scheduled_or_newly_required(self, hse_manager):
        _, hse = hse_manager
        course, live = await _course(hse), await _course(hse)
        assert (await hse.post(f"/api/v1/training/courses/{course['id']}/retire")).status_code == 200
        refused = await _schedule(hse, course["id"])
        assert refused.status_code == 409 and "retired" in refused.json()["detail"]
        assert (await _schedule(hse, live["id"])).status_code == 201

        position = (await hse.post("/api/v1/positions", json={
            "code": f"P{uuid.uuid4().hex[:6]}", "name": f"Painter {uuid.uuid4().hex[:4]}"})).json()
        url = f"/api/v1/positions/{position['id']}/requirements"
        assert (await hse.put(url, json={"requirements": [
            {"requirement_type": "training", "course_id": course["id"]}]})).status_code == 409
        assert (await hse.put(url, json={"requirements": [
            {"requirement_type": "training", "course_id": live["id"]}]})).status_code == 200

    async def test_its_quiz_and_results_are_kept(self, hse_manager, db_session):
        _, hse = hse_manager
        course = await _course(hse)
        quiz = await _quiz(db_session, course["id"])
        assert (await hse.post(f"/api/v1/training/courses/{course['id']}/retire")).status_code == 200
        assert (await hse.get(f"/api/v1/quizzes/{quiz.id}/results")).status_code == 200
        assert str(quiz.id) in {q["id"] for q in (await hse.get("/api/v1/quizzes")).json()}


# ── The day a course was added ───────────────────────────────────────────────

async def test_the_list_shows_and_filters_on_the_day_a_course_was_added(hse_manager, db_session):
    _, hse = hse_manager
    old, new = await _course(hse, f"Old {uuid.uuid4().hex[:6]}"), await _course(hse, f"New {uuid.uuid4().hex[:6]}")
    long_ago = datetime(2025, 3, 10, 15, 0, tzinfo=timezone.utc)
    await db_session.execute(update(Course).where(Course.id == uuid.UUID(old["id"]))
                             .values(created_at=long_ago))
    await db_session.flush()

    every = (await hse.get("/api/v1/training/courses/page?page_size=200")).json()["items"]
    shown = {c["id"]: c for c in every}
    assert shown[old["id"]]["created_at"].startswith("2025-03-10")

    march = (await hse.get("/api/v1/training/courses/page?page_size=200"
                           "&created_from=2025-03-01&created_to=2025-03-31")).json()["items"]
    assert old["id"] in {c["id"] for c in march} and new["id"] not in {c["id"] for c in march}
    today = plant_today().isoformat()
    recent = (await hse.get(f"/api/v1/training/courses/page?page_size=200&created_from={today}")).json()["items"]
    assert new["id"] in {c["id"] for c in recent} and old["id"] not in {c["id"] for c in recent}

    by_day = (await hse.get("/api/v1/training/courses/page?page_size=200&sort=created_at&dir=asc")).json()
    ids = [c["id"] for c in by_day["items"]]
    assert ids.index(old["id"]) < ids.index(new["id"])


# ── The Results button ───────────────────────────────────────────────────────

async def _quiz(db, course_id: str) -> Quiz:
    q = Quiz(id=uuid.uuid4(), course_id=uuid.UUID(course_id), title=f"Ladder quiz {uuid.uuid4().hex[:4]}",
             pass_mark_percent=100)
    db.add(q)
    await db.flush()
    db.add(QuizQuestion(id=uuid.uuid4(), quiz_id=q.id, seq=1, prompt="Three points of contact?",
                        kind="true_false",
                        options=[{"key": "t", "label": "True"}, {"key": "f", "label": "False"}],
                        correct=["t"]))
    await db.flush()
    return q


async def test_the_quiz_list_says_when_a_quiz_has_been_taken(hse_manager, worker, db_session):
    _, hse = hse_manager
    _, emp = worker
    quiz = await _quiz(db_session, (await _course(hse))["id"])
    listed = {q["id"]: q for q in (await hse.get("/api/v1/quizzes")).json()}
    assert listed[str(quiz.id)]["attempt_count"] == 0
    question = (await emp.get(f"/api/v1/quizzes/{quiz.id}/questions")).json()[0]
    taken = await emp.post(f"/api/v1/quizzes/{quiz.id}/attempts",
                           json={"answers": {question["id"]: ["t"]}})
    assert taken.status_code == 201, taken.text
    listed = {q["id"]: q for q in (await hse.get("/api/v1/quizzes")).json()}
    assert listed[str(quiz.id)]["attempt_count"] == 1
    # The results behind the button: the training register's to read, not everybody's.
    assert (await hse.get(f"/api/v1/quizzes/{quiz.id}/attempts")).status_code == 200
    assert (await emp.get(f"/api/v1/quizzes/{quiz.id}/attempts")).status_code == 403


# ── c22-reopenemail ──────────────────────────────────────────────────────────

HSE_SUBJECT = "{kind} incident {incident_no} was changed to: {change}"
HSE_BODY = ("{incident_no} has been {change}{by}.\n\n{detail}\n\n{title}\nWhere: {where}\n\n"
            "{copied_note}\n\n\nCreated by Email Wording Registry - An Incident status change")


async def test_the_preview_is_hse_s_wording_and_nothing_more(hse_manager):
    """HSE's words: "the subject states Near Miss incident INC-2026-0134 was
    changed to: closed — Near Miss. remove the — Near Miss … same on the body"."""
    _, hse = hse_manager
    got = (await hse.post("/api/v1/settings/email-templates/incident_status/preview",
                          json={"subject": HSE_SUBJECT, "body": HSE_BODY})).json()
    assert got["problems"] == []
    assert got["subject"] == "Near Miss incident INC-2026-0134 was changed to: closed"
    assert "Incident category" not in got["html"] and "What kind of incident" not in got["html"]
    # The default wording names them itself, and keeps them.
    default = (await hse.get("/api/v1/settings/email-templates")).json()
    t = next(x for x in default if x["key"] == "incident_status")
    shown = (await hse.post("/api/v1/settings/email-templates/incident_status/preview",
                            json={"subject": t["default_subject"], "body": t["default_body"]})).json()
    assert shown["subject"] == "Safety incident INC-2026-0134 — Near Miss: closed"
    assert "Incident category: Near Miss" in shown["html"]


async def test_the_email_sent_is_hse_s_wording_and_nothing_more(hse_manager, test_engine, db_session):
    _, hse = hse_manager
    told = await make_user(test_engine, role="requester")
    assert (await hse.put("/api/v1/settings/config", json={
        "incident_status_notify": {"closed": [str(told.id)]}})).status_code == 200
    assert (await hse.put("/api/v1/settings/email-templates/incident_status",
                          json={"subject": HSE_SUBJECT, "body": HSE_BODY})).status_code == 200
    made = await hse.post("/api/v1/incidents", json={
        "form_kind": "equipment", "title": "Forklift into the racking",
        "occurred_at": (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(),
        "incident_type": "property_damage"})
    assert made.status_code in (200, 201), made.text
    incident = await db_session.get(Incident, uuid.UUID(made.json()["id"]))
    await notify.incident_status_changed(db_session, incident, "closed", by_name="Marie Tremblay")
    await db_session.flush()
    [m] = (await db_session.execute(select(Communication).where(
        Communication.doc_id == incident.id,
        Communication.template_key == "incident_closed"))).scalars().all()
    assert m.subject.endswith(f"incident {incident.incident_no} was changed to: closed"), m.subject
    assert "—" not in m.subject
    assert m.body_text.startswith(f"{incident.incident_no} has been closed by Marie Tremblay.")
    assert "Incident category" not in m.body_text and "What kind of incident" not in m.body_text


# ── c22-suptraining ──────────────────────────────────────────────────────────

class TestAnAreaSupervisorRunsTheSessionTheyScheduled:
    async def test_schedules_builds_the_roster_marks_and_closes(
            self, hse_manager, worker, test_engine, db_session):
        _, hse = hse_manager
        learner, _ = worker
        course = await _course(hse)
        sup_user, sup = await _client(test_engine, db_session, "area_supervisor")
        runner = await make_user(test_engine, role="requester")
        async with sup:
            # Named somebody else to run it — they still run it with them.
            made = await _schedule(sup, course["id"], coordinator_id=str(runner.id))
            assert made.status_code == 201, made.text
            s = made.json()
            assert s["created_by"] == str(sup_user.id)
            assert (await sup.get(f"/api/v1/course-sessions/{s['id']}")).status_code == 200
            [row] = (await sup.post(f"/api/v1/course-sessions/{s['id']}/roster",
                                    json={"user_ids": [str(learner.id)]})).json()
            link = await sup.post(f"/api/v1/course-sessions/{s['id']}/materials/link",
                                  json={"url": "https://example.com/deck"})
            assert link.status_code == 201, link.text
            marked = await sup.post(f"/api/v1/course-sessions/{s['id']}/results", json={
                "results": [{"enrolment_id": row["id"], "result": "passed"}], "complete": True})
            assert marked.status_code == 200, marked.text
            assert (await sup.get(f"/api/v1/course-sessions/{s['id']}")).json()["status"] == "completed"

    async def test_another_area_supervisor_does_not_run_it(
            self, hse_manager, worker, test_engine, db_session):
        _, hse = hse_manager
        learner, _ = worker
        course = await _course(hse)
        _, sup = await _client(test_engine, db_session, "area_supervisor")
        _, other = await _client(test_engine, db_session, "area_supervisor")
        async with sup, other:
            s = (await _schedule(sup, course["id"])).json()
            # Seen (the training register), not changed.
            assert (await other.get(f"/api/v1/course-sessions/{s['id']}")).status_code == 200
            refused = await other.post(f"/api/v1/course-sessions/{s['id']}/roster",
                                       json={"user_ids": [str(learner.id)]})
            assert refused.status_code == 403
            allowed = await sup.post(f"/api/v1/course-sessions/{s['id']}/roster",
                                     json={"user_ids": [str(learner.id)]})
            assert allowed.status_code == 201
            # Cancelling stays HSE's.
            assert (await sup.post(f"/api/v1/course-sessions/{s['id']}/cancel")).status_code == 403
        assert (await hse.post(f"/api/v1/course-sessions/{s['id']}/cancel")).status_code == 200
