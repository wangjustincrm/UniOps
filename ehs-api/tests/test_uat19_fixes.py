"""UAT 19 (HSE, round 19), batch A.

- TC-06: "a failed inspection and a usage reported on safety equipment does
  not put a corrective action on the HSE my actions dashboard."
- TC-07 (retest): Back in service still cancels the open actions, the
  HSE-owned failed-check ones included.
- TC-09: "while not a checkbox, the reviewed button on the my actions does the
  same thing."
- TC-10: "can not retire a scheduled task on a form ... and can not change a
  spelling mistake on the form name."
- Hazards: "mark this item closed."
- JHSC: the recommendation awaiting HSE verification goes on HSE's My Actions
  and HSE is told.
- Emails: the incident category in the subject, the kind and the category in
  the body.
"""
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select, text

from app.models.action import Action
from app.models.change_log import ChangeLogEntry
from app.models.communication import Communication
from app.models.mirrors import Task
from app.models.schedule import FormSchedule, FormScheduleRun
from app.services import tasks as task_service
from app.services.day_range import plant_today
from tests.conftest import authed_client, make_token, make_user
from tests.test_jhsc_answer import _answer, _codes, _sent, asked, states  # noqa: F401
from tests.conftest import hazard_on_file, post_hazard


@pytest.fixture(autouse=True)
async def _config(db_session):
    from app.models.config import EhsConfig
    if await db_session.get(EhsConfig, 1) is None:
        db_session.add(EhsConfig(id=1))
        await db_session.commit()


def _due(days=7):
    return (plant_today() + timedelta(days=days)).isoformat()


async def _checklist(hse, *, name="Walkabout check"):
    t = (await hse.post("/api/v1/forms/templates", json={
        "code": f"u19-{uuid.uuid4().hex[:6]}", "name": name, "category": "inspection"})).json()
    assert (await hse.put(f"/api/v1/forms/templates/{t['id']}/schema", json={"schema": [
        {"key": "clear", "type": "yes_no_na", "label": "Is the exit clear?",
         "fail_on": {"equals": "no"}}]})).status_code in (200, 201)
    assert (await hse.post(f"/api/v1/forms/templates/{t['id']}/publish",
                           json={"change_note": "v1"})).status_code in (200, 201)
    return t


async def _value(db, column, row_id):
    """A column read fresh from the database (the test's objects are expired)."""
    return (await db.execute(select(column).where(
        column.class_.id == row_id).execution_options(populate_existing=True))).scalar()


async def _hse_owner(db):
    from app.crud.asset import hse_action_owner
    return await hse_action_owner(db)


# ── TC-06 ────────────────────────────────────────────────────────────────────

async def test_the_hse_owner_is_whose_job_it_is_before_an_additional_holder(
        hse_manager, test_engine, db_session):
    """On dev3 the first by name was Lena Fortin — procurement, holding HSE
    Manager in addition — ahead of Marie Tremblay, whose job it is."""
    extra = await make_user(test_engine, role="procurement_officer",
                            full_name="Aaaaaaa Additional Holder")
    await db_session.execute(text(
        "INSERT INTO user_roles (user_id, role_code) VALUES (:u, 'ehs_manager')"),
        {"u": extra.id})
    await db_session.flush()
    owner = await _hse_owner(db_session)
    assert owner is not None and owner.id != extra.id
    assert owner.role == "ehs_manager", "the role held as somebody's job comes first"


async def test_an_additional_holder_when_nobody_holds_it_as_their_job(db_session):
    """The admission beside the denial: holding it in addition still counts
    when nobody holds it as their job."""
    from app.crud import asset as asset_crud

    class U:
        def __init__(self, name, role):
            self.id, self.full_name, self.role = uuid.uuid4(), name, role

    extra, coord = U("Bea Extra", "procurement_officer"), U("Cal Coord", "ehs_coordinator")

    async def fake_by_roles(db, roles):  # noqa: ARG001
        return [extra] if roles == ("ehs_manager",) else [coord]

    import app.services.notify as notify
    original = notify.by_roles
    notify.by_roles = fake_by_roles
    try:
        assert (await asset_crud.hse_action_owner(db_session)) is extra
    finally:
        notify.by_roles = original


async def test_failed_checks_on_a_form_are_raised_for_hse_and_the_worker_sees_them(
        hse_manager, worker, test_engine, db_session):
    _, hse = hse_manager
    me, w = worker
    t = await _checklist(hse)
    sub = (await w.post(f"/api/v1/forms/templates/{t['id']}/submissions", json={})).json()
    assert (await w.put(f"/api/v1/forms/submissions/{sub['id']}/answers",
                        json={"values": {"clear": "no"}})).status_code == 200
    done = await w.post(f"/api/v1/forms/submissions/{sub['id']}/submit", json={})
    assert done.status_code == 200, done.text

    db_session.expire_all()
    [action] = (await db_session.execute(select(Action).where(
        Action.source_type == "inspection",
        Action.source_id == uuid.UUID(sub["id"])))).scalars().all()
    owner = await _hse_owner(db_session)
    assert action.owner_id == owner.id != me.id, "HSE's, not the worker's who submitted it"
    assert action.raised_by == me.id

    # ★ The worker's form said "The failed checks raised nothing" — the list
    # narrowed to their own actions, and this one is HSE's.
    listed = await w.get("/api/v1/actions", params={
        "source_type": "inspection", "source_id": sub["id"]})
    assert listed.status_code == 200, listed.text
    assert [a["id"] for a in listed.json()] == [str(action.id)]


async def test_a_submitted_form_lists_every_action_raised_on_it(
        hse_manager, worker, test_engine, db_session):
    """The list itself, apart from who owns the action: somebody else's action
    on a form the caller may open is listed on that form."""
    _, hse = hse_manager
    _, w = worker
    t = await _checklist(hse)
    sub = (await w.post(f"/api/v1/forms/templates/{t['id']}/submissions", json={})).json()
    await w.put(f"/api/v1/forms/submissions/{sub['id']}/answers", json={"values": {"clear": "yes"}})
    assert (await w.post(f"/api/v1/forms/submissions/{sub['id']}/submit", json={})).status_code == 200
    other = await make_user(test_engine, full_name="Theo Theirs")
    made = (await hse.post("/api/v1/actions", json={
        "source_type": "inspection", "source_id": sub["id"], "title": "Re-paint the line",
        "owner_id": str(other.id), "due_date": _due()})).json()
    listed = (await w.get("/api/v1/actions", params={
        "source_type": "inspection", "source_id": sub["id"]})).json()
    assert [a["id"] for a in listed] == [made["id"]]


async def test_an_incident_s_actions_still_narrow_to_your_own(
        hse_manager, worker, test_engine, db_session):
    """The denial beside the admission: only a form's (or an item's) actions
    are widened; somebody else's action on an incident is not listed."""
    from tests.test_incident_anonymity_and_edit import _report
    _, hse = hse_manager
    _, w = worker
    _, iid = await _report(test_engine, db_session, anonymous=False)
    other = await make_user(test_engine, full_name="Ola Other")
    made = await hse.post("/api/v1/actions", json={
        "source_type": "incident", "source_id": iid, "title": "Dry the floor",
        "owner_id": str(other.id), "due_date": _due()})
    assert made.status_code in (200, 201), made.text
    assert any(a["id"] == made.json()["id"] for a in (await hse.get("/api/v1/actions", params={
        "source_type": "incident", "source_id": iid})).json())
    listed = (await w.get("/api/v1/actions", params={
        "source_type": "incident", "source_id": iid})).json()
    assert listed == []


async def test_somebody_else_s_draft_form_does_not_list_its_actions(
        hse_manager, worker, test_engine, db_session):
    """A form the caller may not open (another person's draft) is not widened."""
    _, hse = hse_manager
    _, w = worker
    t = await _checklist(hse)
    other = await make_user(test_engine)
    async with authed_client(make_token(other.id, other.role), db_session) as o:
        sub = (await o.post(f"/api/v1/forms/templates/{t['id']}/submissions", json={})).json()
    ghost = await hse.post("/api/v1/actions", json={
        "source_type": "inspection", "source_id": sub["id"], "title": "Sweep up",
        "owner_id": str(other.id), "due_date": _due()})
    assert ghost.status_code in (200, 201), ghost.text
    assert (await w.get("/api/v1/actions", params={
        "source_type": "inspection", "source_id": sub["id"]})).json() == []


async def test_a_check_failed_by_hand_is_raised_for_hse(hse_manager, test_engine, db_session):
    sup = await make_user(test_engine, role="area_supervisor")
    async with authed_client(make_token(sup.id, sup.role), db_session) as s:
        _, hse = hse_manager
        a = (await hse.post("/api/v1/safety-assets", json={"name": "Eyewash 19"})).json()
        failed = await s.post(f"/api/v1/safety-assets/{a['id']}/inspections",
                              json={"result": "failed", "notes": "No flow"})
        assert failed.status_code == 201, failed.text
    db_session.expire_all()
    [action] = (await db_session.execute(select(Action).where(
        Action.asset_id == uuid.UUID(a["id"])))).scalars().all()
    assert action.owner_id == (await _hse_owner(db_session)).id != sup.id


# ── TC-07 retest ─────────────────────────────────────────────────────────────

async def test_back_in_service_cancels_the_hse_owned_failed_check_actions(
        hse_manager, db_session):
    _, hse = hse_manager
    t = await _checklist(hse, name="Eyewash weekly")
    a = (await hse.post("/api/v1/safety-assets", json={
        "name": "Eyewash 20", "inspection_template_id": t["id"]})).json()
    sid = (await hse.post(f"/api/v1/safety-assets/{a['id']}/inspection-form/start")).json()[
        "submission_id"]
    await hse.put(f"/api/v1/forms/submissions/{sid}/answers", json={"values": {"clear": "no"}})
    assert (await hse.post(f"/api/v1/forms/submissions/{sid}/submit", json={})).status_code == 200
    db_session.expire_all()
    [action] = (await db_session.execute(select(Action).where(
        Action.asset_id == uuid.UUID(a["id"])))).scalars().all()
    assert action.owner_id == (await _hse_owner(db_session)).id and action.status == "open"
    action_id = action.id

    back = await hse.post(f"/api/v1/safety-assets/{a['id']}/return-to-service",
                          json={"reason": "Flushed and tested"})
    assert back.status_code == 200, back.text
    assert await _value(db_session, Action.status, action_id) == "cancelled"
    left = (await db_session.execute(select(Task.id).where(
        Task.document_id == action_id, Task.is_completed.is_(False)))).all()
    assert left == []


# ── TC-09 ────────────────────────────────────────────────────────────────────

async def test_hse_ticks_the_review_with_none_asked_for(hse_manager, worker, db_session):
    who, hse = hse_manager
    _, w = worker
    h = (await post_hazard(hse, {"title": "Loose grating"})).json()
    url = f"/api/v1/actions/reviews/ehs_haz/{h['id']}"
    before = (await hse.get(url)).json()
    assert before["asked"] is False and before["may_mark"] is True
    assert (await w.post(url)).status_code == 403, "the review is HSE's"

    ticked = await hse.post(url)
    assert ticked.status_code == 200, ticked.text
    got = ticked.json()
    assert got["asked"] is False and got["reviewed_by_name"] == who.full_name
    db_session.expire_all()
    [entry] = (await db_session.execute(select(ChangeLogEntry).where(
        ChangeLogEntry.row_id == h["id"], ChangeLogEntry.field == "HSE review"))).scalars().all()
    assert (entry.old_value, entry.new_value) == ("Not asked for", "Completed")
    # Nothing left open on My Actions.
    assert (await db_session.execute(select(Task.id).where(
        Task.document_id == uuid.UUID(h["id"]), Task.is_completed.is_(False)))).all() == []

    # On a safety equipment item too.
    a = (await hse.post("/api/v1/safety-assets", json={"name": "Extinguisher 19"})).json()
    assert (await hse.post(f"/api/v1/actions/reviews/ehs_asset/{a['id']}")).status_code == 200


# ── Hazards: closed, read-only, reopened with a reason ───────────────────────

async def _hazard_with_a_closed_action(hse, owner, db):
    # ★ UAT 20: on file with no action of its own, so the one below is its only one.
    h = await hazard_on_file(db, hse, {"title": f"Pinch point {uuid.uuid4().hex[:4]}"})
    act = (await hse.post("/api/v1/actions", json={
        "source_type": "hazard", "source_id": h["id"], "title": "Guard it",
        "owner_id": str(owner.id), "due_date": _due()})).json()
    await hse.post(f"/api/v1/actions/{act['id']}/updates",
                   json={"body": "Guard fitted", "new_status": "pending_verification"})
    ok = await hse.post(f"/api/v1/actions/{act['id']}/verify",
                        json={"is_effective": True, "evidence": "Checked"})
    assert ok.status_code == 200, ok.text
    return h


async def test_reviewed_with_every_action_done_closes_the_hazard(
        hse_manager, test_engine, db_session):
    who, hse = hse_manager
    h = await _hazard_with_a_closed_action(hse, who, db_session)
    db_session.expire_all()
    review = (await db_session.execute(select(Task).where(
        Task.type == task_service.TASK_REVIEW_CAPAS,
        Task.document_id == uuid.UUID(h["id"]), Task.is_completed.is_(False)))).scalar_one()
    assert (await hse.post(f"/api/v1/actions/tasks/{review.id}/reviewed")).status_code == 204
    got = (await hse.get(f"/api/v1/hazards/{h['id']}")).json()
    assert got["status"] == "closed"

    # Read-only: no edit, no assessment, no more actions.
    assert (await hse.patch(f"/api/v1/hazards/{h['id']}",
                            json={"description": "x"})).status_code == 409
    more = await hse.post("/api/v1/actions", json={
        "source_type": "hazard", "source_id": h["id"], "title": "Another",
        "owner_id": str(who.id), "due_date": _due()})
    assert more.status_code == 409, more.text
    assert (await hse.put(f"/api/v1/hazards/{h['id']}/causes",
                          json={"causes": []})).status_code == 409
    # Not counted with the hazards still to deal with.
    listed = (await hse.get("/api/v1/hazards/register", params={
        "status": ["open", "controlled"], "search": h["hazard_no"]})).json()
    assert listed["total"] == 0

    # Reopened by HSE, with a reason, which goes on its history.
    coord = await make_user(test_engine, role="ehs_coordinator")
    async with authed_client(make_token(coord.id, coord.role), db_session) as c:
        assert (await c.post(f"/api/v1/hazards/{h['id']}/reopen",
                             json={"reason": "Guard came loose"})).status_code == 403
    assert (await hse.post(f"/api/v1/hazards/{h['id']}/reopen", json={})).status_code == 422
    back = await hse.post(f"/api/v1/hazards/{h['id']}/reopen",
                          json={"reason": "Guard came loose again"})
    assert back.status_code == 200, back.text
    assert back.json()["status"] == "open"
    db_session.expire_all()
    reasons = (await db_session.execute(select(ChangeLogEntry.new_value).where(
        ChangeLogEntry.row_id == h["id"], ChangeLogEntry.field == "Reopened because"))).scalars().all()
    assert reasons == ["Guard came loose again"]
    again = await hse.post("/api/v1/actions", json={
        "source_type": "hazard", "source_id": h["id"], "title": "Weld the guard",
        "owner_id": str(who.id), "due_date": _due()})
    assert again.status_code in (200, 201), again.text


async def test_a_review_with_an_action_still_open_leaves_the_hazard_open(hse_manager):
    who, hse = hse_manager
    h = (await post_hazard(hse, {"title": "Wet floor by the dryer"})).json()
    await hse.post("/api/v1/actions", json={
        "source_type": "hazard", "source_id": h["id"], "title": "Fix the leak",
        "owner_id": str(who.id), "due_date": _due()})
    assert (await hse.post(f"/api/v1/actions/reviews/ehs_haz/{h['id']}")).status_code == 200
    assert (await hse.get(f"/api/v1/hazards/{h['id']}")).json()["status"] == "open"


# ── TC-10: schedules and the form's name ─────────────────────────────────────

async def _schedule(hse, template_id, **kw):
    made = await hse.post("/api/v1/forms/schedules", json={
        "template_id": template_id, "name": "Monthly walk", "frequency": "monthly",
        "next_due_on": plant_today().isoformat(), "assigned_role": "ehs_coordinator", **kw})
    assert made.status_code == 201, made.text
    return made.json()


async def _run(db, sched_id, template_id, *, status="pending", days_ago=0, submission_id=None):
    run = FormScheduleRun(id=uuid.uuid4(), schedule_id=uuid.UUID(sched_id),
                          template_id=uuid.UUID(template_id),
                          due_on=plant_today() - timedelta(days=days_ago), status=status,
                          submission_id=submission_id)
    db.add(run)
    await db.flush()
    await task_service.open_task(
        db, task_type=task_service.TASK_DO_FORM, doc_type=task_service.DOC_RUN, doc_id=run.id,
        doc_number="RUN", title="Fill it in", assigned_role="ehs_coordinator")
    await db.flush()
    return run


async def test_pause_resume_and_edit_a_schedule(hse_manager, worker, db_session):
    _, hse = hse_manager
    _, w = worker
    t = await _checklist(hse)
    s = await _schedule(hse, t["id"])
    url = f"/api/v1/forms/schedules/{s['id']}"
    assert (await w.post(f"{url}/active", json={"is_active": False})).status_code == 403
    paused = await hse.post(f"{url}/active", json={"is_active": False})
    assert paused.status_code == 200 and paused.json()["is_active"] is False
    resumed = await hse.post(f"{url}/active", json={"is_active": True})
    assert resumed.json()["is_active"] is True

    # ★ UAT 20: an Area Supervisor round needs its plant area.
    area = uuid.uuid4()
    await db_session.execute(text(
        "insert into locations (id, code, name, level, path, depth, is_active)"
        " values (:id, :code, 'Walk area', 'area', :path, 0, true)"),
        {"id": area, "code": f"L-{str(area)[:8]}", "path": f"Walk {str(area)[:6]}"})
    await db_session.flush()
    edited = await hse.patch(url, json={
        "template_id": t["id"], "name": "Monthly walkabout", "frequency": "quarterly",
        "next_due_on": _due(30), "assigned_role": "area_supervisor", "lead_days": 3,
        "location_ids": [str(area)], "is_active": True})
    assert edited.status_code == 200, edited.text
    got = edited.json()
    assert (got["name"], got["frequency"], got["assigned_role"], got["lead_days"]) == (
        "Monthly walkabout", "quarterly", "area_supervisor", 3)
    assert "assigned_user_id" in got


async def test_retiring_a_schedule_with_nothing_on_the_record_deletes_it(
        hse_manager, worker, db_session):
    _, hse = hse_manager
    _, w = worker
    t = await _checklist(hse)
    s = await _schedule(hse, t["id"])
    run = await _run(db_session, s["id"], t["id"])
    run_id = run.id
    assert (await w.delete(f"/api/v1/forms/schedules/{s['id']}")).status_code == 403
    gone = await hse.delete(f"/api/v1/forms/schedules/{s['id']}")
    assert gone.status_code == 200, gone.text
    assert gone.json() == {"deleted": True, "cancelled_rounds": 1, "kept_rounds": 0}
    db_session.expire_all()
    assert await db_session.get(FormSchedule, uuid.UUID(s["id"])) is None
    open_ = (await db_session.execute(select(Task.id).where(
        Task.document_id == run_id, Task.is_completed.is_(False)))).all()
    assert open_ == [], "nobody is asked to fill in a retired schedule"


async def test_retiring_a_schedule_keeps_its_past_rounds_and_forms(hse_manager, db_session):
    _, hse = hse_manager
    t = await _checklist(hse)
    s = await _schedule(hse, t["id"])
    sub = (await hse.post(f"/api/v1/forms/templates/{t['id']}/submissions", json={})).json()
    done = await _run(db_session, s["id"], t["id"], status="completed", days_ago=30,
                      submission_id=uuid.UUID(sub["id"]))
    started = await _run(db_session, s["id"], t["id"], status="pending", days_ago=1,
                         submission_id=uuid.UUID(sub["id"]))
    owed = await _run(db_session, s["id"], t["id"], status="pending")
    done_id, started_id, owed_id = done.id, started.id, owed.id
    retired = await hse.delete(f"/api/v1/forms/schedules/{s['id']}")
    assert retired.status_code == 200, retired.text
    assert retired.json() == {"deleted": False, "cancelled_rounds": 1, "kept_rounds": 2}
    assert await _value(db_session, FormSchedule.is_active, uuid.UUID(s["id"])) is False
    # ★ UAT 20: retired, not paused — out of the list, and no Resume or Edit.
    assert await _value(db_session, FormSchedule.retired_at, uuid.UUID(s["id"])) is not None
    listed = [x["id"] for x in (await hse.get("/api/v1/forms/schedules")).json()]
    assert s["id"] not in listed
    shown = (await hse.get("/api/v1/forms/schedules", params={"include_retired": True})).json()
    assert [x["retired_at"] for x in shown if x["id"] == s["id"]][0]
    assert (await hse.post(f"/api/v1/forms/schedules/{s['id']}/active",
                           json={"is_active": True})).status_code == 409
    assert await _value(db_session, FormScheduleRun.status, done_id) == "completed"
    assert await _value(db_session, FormScheduleRun.status, started_id) == "pending", \
        "a round somebody has started is theirs to finish"
    assert await _value(db_session, FormScheduleRun.status, owed_id) == "cancelled"
    assert (await hse.get(f"/api/v1/forms/submissions/{sub['id']}")).status_code == 200


async def test_a_form_is_renamed_and_keeps_its_code(hse_manager, worker):
    _, hse = hse_manager
    _, w = worker
    t = await _checklist(hse, name="Warehouse Monthly Rackign Inspection")
    url = f"/api/v1/forms/templates/{t['id']}"
    assert (await w.patch(url, json={"name": "x"})).status_code == 403
    assert (await hse.patch(url, json={"name": "   "})).status_code == 422
    done = await hse.patch(url, json={"name": "Warehouse Monthly Racking Inspection",
                                      "description": "Racking and beams"})
    assert done.status_code == 200, done.text
    got = done.json()
    assert (got["name"], got["description"], got["code"]) == (
        "Warehouse Monthly Racking Inspection", "Racking and beams", t["code"])


# ── JHSC: waiting for HSE's verification ─────────────────────────────────────

async def test_awaiting_hse_verification_is_on_hse_s_my_actions_and_hse_is_told(
        hse_manager, asked, states, db_session):  # noqa: F811
    _codes(states)
    await db_session.flush()
    _, hse = hse_manager
    person, client = asked
    _, rec = await _sent(hse, [person])
    answered = await client.post(f"/api/v1/jhsc/recommendations/{rec['id']}/answer",
                                 json=_answer(person))
    assert answered.status_code == 200, answered.text
    action_id = answered.json()["action"]["id"]
    row = await db_session.get(Action, uuid.UUID(action_id))
    row.status = "pending_verification"
    await db_session.flush()
    assert (await hse.post(f"/api/v1/actions/{action_id}/verify",
                           json={"is_effective": True, "evidence": "Fitted"})).status_code == 200

    db_session.expire_all()
    [task] = (await db_session.execute(select(Task).where(
        Task.document_id == uuid.UUID(rec["id"]),
        Task.type == task_service.TASK_REVIEW_CAPAS))).scalars().all()
    assert task.assigned_role == "ehs_manager" and not task.is_completed
    assert task.title.startswith("Verify JHSC recommendation")
    task_id = task.id
    [told] = (await db_session.execute(select(Communication).where(
        Communication.doc_id == uuid.UUID(rec["id"]),
        Communication.template_key == "jhsc_hse_verification"))).scalars().all()
    assert "awaiting HSE verification" in told.subject and "Guard the auger" in told.body_text

    # Listed as not completed until HSE verifies it, then completed.
    listed = {r["id"]: r for r in (await hse.get("/api/v1/jhsc/recommendations")).json()}
    assert listed[rec["id"]]["hse_verified_at"] is None
    assert listed[rec["id"]]["completed_before_verification"] is False
    assert (await hse.post(f"/api/v1/jhsc/recommendations/{rec['id']}/verify")).status_code == 200
    assert await _value(db_session, Task.is_completed, task_id) is True


async def test_set_to_awaiting_hse_verification_by_hand_asks_hse_too(
        hse_manager, asked, states, db_session):  # noqa: F811
    _codes(states)
    await db_session.flush()
    _, hse = hse_manager
    person, _ = asked
    _, rec = await _sent(hse, [person])
    ids = {s.code: s.id for s in states}
    waiting_id, back_id = ids["hse_verification"], ids["in_progress"]
    moved = await hse.put(f"/api/v1/jhsc/recommendations/{rec['id']}/status",
                          json={"item_id": str(waiting_id)})
    assert moved.status_code == 200, moved.text
    db_session.expire_all()
    open_ = (await db_session.execute(select(Task).where(
        Task.document_id == uuid.UUID(rec["id"]), Task.type == task_service.TASK_REVIEW_CAPAS,
        Task.is_completed.is_(False)))).scalars().all()
    assert len(open_) == 1
    # Moved back off it, the request is withdrawn.
    assert (await hse.put(f"/api/v1/jhsc/recommendations/{rec['id']}/status",
                          json={"item_id": str(back_id)})).status_code == 200
    db_session.expire_all()
    assert (await db_session.execute(select(Task.id).where(
        Task.document_id == uuid.UUID(rec["id"]), Task.type == task_service.TASK_REVIEW_CAPAS,
        Task.is_completed.is_(False)))).all() == []


# ── Emails carry the incident's kind and category ────────────────────────────

async def test_hse_s_own_wording_is_sent_as_written(
        hse_manager, test_engine, db_session):
    """HSE reworded five of these emails on the dev system, without them.
    ★ UAT 22 (c22-reopenemail): "remove the — Near Miss as that wording was not
    in the subject code" — HSE's own wording is sent as written; nothing is
    added to it."""
    from tests.test_incident_anonymity_and_edit import _report
    _, hse = hse_manager
    assert (await hse.put("/api/v1/settings/email-templates/incident_reported", json={
        "subject": "Safety incident {incident_no}",
        "body": "Incident {incident_no} was created."})).status_code == 200
    _, iid = await _report(test_engine, db_session, anonymous=False)
    [m] = (await db_session.execute(select(Communication).where(
        Communication.template_key == "incident_reported",
        Communication.doc_id == uuid.UUID(iid)))).scalars().all()
    assert m.subject == f"Safety incident {m.subject.split()[-1]}"
    assert "First Aid Injury" not in m.subject
    assert m.body_text.startswith("Incident ")
    assert "What kind of incident was this" not in m.body_text


async def test_an_action_on_an_incident_carries_its_category_and_others_do_not(
        hse_manager, test_engine, db_session):
    from tests.test_incident_anonymity_and_edit import _report
    _, hse = hse_manager
    _, iid = await _report(test_engine, db_session, anonymous=False, kind="near_miss")
    owner = await make_user(test_engine, full_name="Nia Owner")
    on_incident = (await hse.post("/api/v1/actions", json={
        "source_type": "incident", "source_id": iid, "title": "Mop the floor",
        "owner_id": str(owner.id), "due_date": _due()})).json()
    h = (await post_hazard(hse, {"title": "Spill kit missing"})).json()
    on_hazard = (await hse.post("/api/v1/actions", json={
        "source_type": "hazard", "source_id": h["id"], "title": "Buy a spill kit",
        "owner_id": str(owner.id), "due_date": _due()})).json()
    db_session.expire_all()
    mails = list((await db_session.execute(select(Communication).where(
        Communication.template_key == "action_owner_told"))).scalars())
    [inc_mail] = [m for m in mails if on_incident["action_no"] in m.subject]
    [haz_mail] = [m for m in mails if on_hazard["action_no"] in m.subject]
    assert inc_mail.subject.endswith(" — Near Miss")
    assert "What kind of incident was this: Near Miss" in inc_mail.body_text
    assert "Incident category: Near Miss" in inc_mail.body_text
    assert "—" not in haz_mail.subject.split(on_hazard["action_no"])[1]
    assert "Incident category" not in haz_mail.body_text
