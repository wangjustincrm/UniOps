"""Viewer grants, employee history, reminders (PRD PR-ROL-03, PR-TRK-08, §12)."""
from datetime import date, datetime, timedelta, timezone

import pytest
import sqlalchemy as sa

from app.core import clock
from app.models.external import Task
from app.services import reminders

pytestmark = pytest.mark.asyncio
P = "/api/v1/performance"


@pytest.fixture
async def people(world):
    gm = await world.employee("000001", "Gina Manager", "General Manager")
    sup = await world.employee("000010", "Sam Supervisor", "Production Supervisor", parent=gm)
    op = await world.employee("000030", "Ola Operator", "Machine Operator", parent=sup)
    exec_ = await world.employee("000050", "Eve Executive", "Plant Director")
    other = await world.employee("000060", "Otto Other", "Clerk")
    hr = await world.employee("000099", "Sana Shah", "HR Generalist", parent=gm)
    await world.grant(hr, "hr_performance")
    admin = await world.employee("000098", "Ada Admin", "IT", role="system_admin")
    await world.head(gm)
    return {"gm": gm, "sup": sup, "op": op, "exec": exec_, "other": other, "hr": hr, "admin": admin, "dept": world.dept}


ANSWERS = {"ratings": {k: 2 for k in ("safety", "continuous_improvement", "initiative", "technical_skill")},
           "overall": 2, "comments": {"strengths": "s", "improvement": "i", "goals": "g"}}


async def closed_probation(hr, sup, op, people):
    r = await hr.post(f"{P}/reviews/probation", json={"employee_id": str(people["op"]["employee_id"]),
                                                       "start_date": "2026-11-02", "reason": "new_hire"})
    rid = r.json()["id"]
    await sup.post(f"{P}/reviews/{rid}/notes", json={"body": "private thing", "shared": False})
    for seq in (1, 2, 3):
        await sup.put(f"{P}/reviews/{rid}/rounds/{seq}/answers", json={"answers": ANSWERS})
        await sup.post(f"{P}/reviews/{rid}/rounds/{seq}/submit")
        await sup.post(f"{P}/reviews/{rid}/rounds/{seq}/share", json={"meeting_date": "2027-01-11", "mode": "system"})
        await op.post(f"{P}/reviews/{rid}/rounds/{seq}/acknowledge", json={})
    return rid


# ── Viewer grants ────────────────────────────────────────────────────────────

async def test_viewer_sees_closed_results_in_scope_only(as_user, people):
    hr, sup, op, ex = [await as_user(people[w]) for w in ("hr", "sup", "op", "exec")]
    r = await hr.post(f"{P}/reviews/probation", json={"employee_id": str(people["op"]["employee_id"]),
                                                       "start_date": "2026-11-02", "reason": "new_hire"})
    open_id = r.json()["id"]
    g = await hr.post(f"{P}/grants", json={"grantee_user_id": str(people["exec"]["id"]), "department_ids": [str(people["dept"])]})
    assert g.status_code == 201
    assert (await ex.get(f"{P}/reviews/{open_id}")).status_code == 404            # open: not a result yet
    assert (await ex.get(f"{P}/me")).json()["has_grants"] is True

    await hr.post(f"{P}/reviews/{open_id}/withdraw", json={"reason": "restart"})
    rid = await closed_probation(hr, sup, op, people)
    await sup.post(f"{P}/reviews/{rid}/outcome", json={"outcome": "confirm"})
    d = (await ex.get(f"{P}/reviews/{rid}")).json()
    assert d["my_roles"] == ["viewer"] and d["can_assess"] is False and d["can_view_history"] is True
    assert (await ex.get(f"{P}/employees/{people['op']['employee_id']}/history")).status_code == 200
    assert d["rounds"][2]["answers"]["overall"] == 2
    assert d["notes"] == [] and d["events"] == [] and d["files"] == []            # results only
    assert [i["id"] for i in (await ex.get(f"{P}/shared")).json()["items"]] == [rid]
    assert (await ex.put(f"{P}/reviews/{rid}/rounds/1/answers", json={"answers": {}})).status_code == 403
    events = (await hr.get(f"{P}/reviews/{rid}")).json()["events"]
    assert any(e["action"] == "viewed" and e["actor"] == "Eve Executive" for e in events)   # PR-PRV-03

    gid = g.json()["id"]
    assert (await hr.post(f"{P}/grants/{gid}/revoke")).status_code == 200
    assert (await ex.get(f"{P}/reviews/{rid}")).status_code == 404


async def test_grants_are_hr_only_and_need_a_scope(as_user, people, world):
    hr, ex, admin = [await as_user(people[w]) for w in ("hr", "exec", "admin")]
    body = {"grantee_user_id": str(people["exec"]["id"]), "department_ids": [str(people["dept"])]}
    assert (await ex.post(f"{P}/grants", json=body)).status_code == 403
    assert (await admin.post(f"{P}/grants", json=body)).status_code == 403
    assert (await hr.post(f"{P}/grants", json={"grantee_user_id": str(people["exec"]["id"])})).status_code == 422
    past = (clock.today() - timedelta(days=1)).isoformat()
    assert (await hr.post(f"{P}/grants", json=body | {"ends_on": past})).status_code == 422


async def test_an_expired_grant_opens_nothing(as_user, people, world):
    hr, sup, op, ex = [await as_user(people[w]) for w in ("hr", "sup", "op", "exec")]
    rid = await closed_probation(hr, sup, op, people)
    await sup.post(f"{P}/reviews/{rid}/outcome", json={"outcome": "confirm"})
    await hr.post(f"{P}/grants", json={"grantee_user_id": str(people["exec"]["id"]), "employee_ids": [str(people["op"]["employee_id"])],
                                       "ends_on": clock.today().isoformat()})
    assert (await ex.get(f"{P}/reviews/{rid}")).status_code == 200
    await world.run("update hr_viewer_grants set ends_on = :d", d=clock.today() - timedelta(days=1))
    assert (await ex.get(f"{P}/reviews/{rid}")).status_code == 404


# ── Employee history ─────────────────────────────────────────────────────────

async def test_history_for_hr_and_the_current_reviewer_only(as_user, people):
    hr, sup, op, other, admin = [await as_user(people[w]) for w in ("hr", "sup", "op", "other", "admin")]
    rid = await closed_probation(hr, sup, op, people)
    await sup.post(f"{P}/reviews/{rid}/outcome", json={"outcome": "confirm"})
    url = f"{P}/employees/{people['op']['employee_id']}/history"
    h = (await hr.get(url)).json()
    assert h["employee"]["name"] == "Ola Operator"
    assert h["items"][0]["result"] == {"label": "Meets Expectations", "score": 2, "checkpoint": "16 weeks"}
    assert (await sup.get(url)).status_code == 200
    for c in (op, other, admin):                                                    # self, outsider, plain admin
        assert (await c.get(url)).status_code == 404


async def test_history_ignores_withdrawn_and_shows_results_of_closed_reviews_only(as_user, people):
    hr, sup, op = [await as_user(people[w]) for w in ("hr", "sup", "op")]
    rid = await closed_probation(hr, sup, op, people)
    await sup.post(f"{P}/reviews/{rid}/outcome", json={"outcome": "confirm"})
    url = f"{P}/employees/{people['op']['employee_id']}/history"
    # A later review with HR as reviewer, withdrawn: it is not the "latest".
    r = await hr.post(f"{P}/reviews/probation", json={"employee_id": str(people["op"]["employee_id"]), "start_date": "2027-03-01",
                                                       "reason": "promotion", "reviewer_employee_id": str(people["hr"]["employee_id"])})
    wid = r.json()["id"]
    assert (await hr.post(f"{P}/reviews/{wid}/withdraw", json={"reason": "Started by mistake"})).status_code == 200
    assert (await sup.get(url)).status_code == 200
    assert (await sup.get(f"{P}/reviews/{rid}")).json()["can_view_history"] is True
    # A later open review with a draft: no result shown for it yet.
    oid = (await hr.post(f"{P}/reviews/probation", json={"employee_id": str(people["op"]["employee_id"]),
                                                          "start_date": "2027-04-01", "reason": "transfer"})).json()["id"]
    await sup.put(f"{P}/reviews/{oid}/rounds/1/answers", json={"answers": ANSWERS})
    items = {i["id"]: i for i in (await hr.get(url)).json()["items"]}
    assert items[oid]["result"] is None and items[wid]["result"] is None
    assert items[rid]["result"]["label"] == "Meets Expectations"
    assert {i["id"]: i["result"] for i in (await sup.get(url)).json()["items"]}[oid] is None
    # Reassigned to HR: Sam is not on the latest review any more: no history, no button.
    await hr.post(f"{P}/reviews/{oid}/reviewer", json={"reviewer_employee_id": str(people["hr"]["employee_id"]), "reason": "x"})
    assert (await sup.get(url)).status_code == 404
    assert (await sup.get(f"{P}/reviews/{rid}")).json()["can_view_history"] is False
    assert (await hr.get(f"{P}/reviews/{rid}")).json()["can_view_history"] is True
    assert (await op.get(f"{P}/reviews/{rid}")).json()["can_view_history"] is False


# ── Reminders ────────────────────────────────────────────────────────────────

async def _age_tasks(world, hours=24):
    await world.db.flush()                      # a raw UPDATE does not flush pending rows itself
    await world.run("update tasks set created_at = now() - make_interval(hours => :h), notified_at = now()", h=hours)


async def _notified(world):
    await world.db.flush()
    rows = (await world.db.execute(sa.select(Task.type, Task.notified_at).where(Task.is_completed.is_(False))
                                   .execution_options(populate_existing=True))).all()
    return {t: n for t, n in rows}


async def test_reminders_before_due_on_overdue_and_weekly_each_once(as_user, people, world):
    hr = await as_user(people["hr"])
    today = clock.today()
    start = (today - timedelta(weeks=4) + timedelta(days=2)).isoformat()        # 4-week checkpoint due in 2 days
    r = await hr.post(f"{P}/reviews/probation", json={"employee_id": str(people["op"]["employee_id"]),
                                                       "start_date": start, "reason": "new_hire"})
    assert r.status_code == 201, r.text
    await _age_tasks(world)
    sent = await reminders.run(world.db, today)
    assert sent["before"] == 1 and (await _notified(world))["complete_hr_review"] is None
    await world.run("update tasks set notified_at = now()")
    assert (await reminders.run(world.db, today))["before"] == 0                 # once only
    # The due date moves (e.g. a cycle's new dates): reminded again for the new date, once.
    await world.run("update tasks set due_date = due_date + 1")
    assert (await reminders.run(world.db, today))["before"] == 1
    await world.run("update tasks set notified_at = now()")
    assert (await reminders.run(world.db, today))["before"] == 0
    await world.run("update tasks set due_date = due_date - 1")

    overdue_day = today + timedelta(days=3)
    sent = await reminders.run(world.db, overdue_day)
    assert sent["overdue"] == 1 and sent["overdue_reviews"] == 1
    hr_task = (await world.db.execute(sa.select(Task).where(Task.document_type == "hr_overdue"))).scalar_one()
    assert hr_task.title == "Overdue performance reviews: 1" and hr_task.assigned_role == "hr_performance"

    await world.run("update tasks set notified_at = now()")
    monday = overdue_day + timedelta(days=(7 - overdue_day.weekday()) % 7 or 7)
    sent = await reminders.run(world.db, monday)
    assert sent["weekly"] == 1
    assert (await reminders.run(world.db, monday))["weekly"] == 0                # once a week


async def test_a_legacy_undated_reminder_covers_the_current_due_date_only(as_user, people, world):
    """Rows from before the kinds carried a date ('overdue') must not make every
    open task e-mail again; once the due date moves, the new date is reminded."""
    hr = await as_user(people["hr"])
    today = clock.today()
    start = (today - timedelta(weeks=6)).isoformat()                                # 4-week checkpoint overdue
    r = await hr.post(f"{P}/reviews/probation", json={"employee_id": str(people["op"]["employee_id"]),
                                                       "start_date": start, "reason": "new_hire"})
    assert r.status_code == 201, r.text
    await _age_tasks(world)
    [task] = (await world.db.execute(sa.select(Task).where(Task.document_type == "hr_review",
                                                           Task.is_completed.is_(False)))).scalars().all()
    await world.run("insert into hr_reminders(task_id, kind) values (:t, 'overdue')", t=task.id)
    assert (await reminders.run(world.db, today))["overdue"] == 0                  # legacy row covers it
    assert (await reminders.run(world.db, today))["overdue"] == 0
    assert (await _notified(world))["complete_hr_review"] is not None
    await world.run("update tasks set due_date = due_date + 1 where id = :t", t=task.id)
    await world.db.refresh(task)                                                   # the raw UPDATE, into the session
    assert (await reminders.run(world.db, today))["overdue"] == 1                  # moved: reminded once
    await world.run("update tasks set notified_at = now()")
    assert (await reminders.run(world.db, today))["overdue"] == 0


async def test_fresh_tasks_are_not_reminded_and_overdue_task_closes(as_user, people, world):
    hr = await as_user(people["hr"])
    today = clock.today()
    r = await hr.post(f"{P}/reviews/probation", json={"employee_id": str(people["op"]["employee_id"]),
                                                       "start_date": (today - timedelta(weeks=5)).isoformat(), "reason": "new_hire"})
    assert (await reminders.run(world.db, today))["overdue"] == 0                # just created: already e-mailed
    assert (await reminders.run(world.db, today))["overdue_reviews"] == 1
    await hr.post(f"{P}/reviews/{r.json()['id']}/withdraw", json={"reason": "x"})
    assert (await reminders.run(world.db, today))["overdue_reviews"] == 0
    assert not (await world.db.execute(sa.select(Task).where(Task.document_type == "hr_overdue",
                                                             Task.is_completed.is_(False)))).first()


async def test_today_is_the_plant_day_at_21h_toronto(as_user, people, world, monkeypatch):
    """Sunday 21:00 in Toronto is Monday 02:00 UTC. It is still Sunday for the
    plant: a grant ending today still opens results, an end date of today is
    not "in the past", and the Monday reminders wait for Monday."""
    hr, sup, op, ex = [await as_user(people[w]) for w in ("hr", "sup", "op", "exec")]
    rid = await closed_probation(hr, sup, op, people)
    await sup.post(f"{P}/reviews/{rid}/outcome", json={"outcome": "confirm"})
    late = await hr.post(f"{P}/reviews/probation", json={"employee_id": str(people["other"]["employee_id"]),
                                                          "start_date": "2026-10-01", "reason": "new_hire",
                                                          "reviewer_employee_id": str(people["sup"]["employee_id"])})
    assert late.status_code == 201, late.text
    await _age_tasks(world)

    sunday_evening = datetime(2026, 12, 7, 2, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(clock, "now", lambda: sunday_evening)
    assert clock.today() == date(2026, 12, 6) and clock.today().weekday() == 6
    g = await hr.post(f"{P}/grants", json={"grantee_user_id": str(people["exec"]["id"]),
                                           "employee_ids": [str(people["op"]["employee_id"])], "ends_on": "2026-12-06"})
    assert g.status_code == 201, g.text                                          # today, not yesterday
    assert (await ex.get(f"{P}/reviews/{rid}")).status_code == 200                 # still open until midnight
    assert (await reminders.run(world.db))["overdue"] >= 1                         # first overdue day: sent
    await world.run("update tasks set notified_at = now()")
    assert (await reminders.run(world.db))["weekly"] == 0                          # Sunday: no weekly send

    monday_morning = datetime(2026, 12, 7, 13, 0, tzinfo=timezone.utc)             # 08:00 Toronto
    monkeypatch.setattr(clock, "now", lambda: monday_morning)
    assert (await ex.get(f"{P}/reviews/{rid}")).status_code == 404                 # the grant ended yesterday
    assert (await reminders.run(world.db))["weekly"] >= 1                          # Monday: sent


async def test_hr_remind_resends_the_review_and_cycle_tasks(as_user, people, world):
    hr = await as_user(people["hr"])
    start = (clock.today() - timedelta(weeks=6)).isoformat()                       # 4-week checkpoint overdue
    rid = (await hr.post(f"{P}/reviews/probation", json={"employee_id": str(people["op"]["employee_id"]),
                                                          "start_date": start, "reason": "new_hire"})).json()["id"]
    await _age_tasks(world)
    sup = await as_user(people["sup"])
    assert (await sup.post(f"{P}/remind", json={"review_ids": [rid]})).status_code == 403
    r = await hr.post(f"{P}/remind", json={"review_ids": [rid]})
    assert r.json() == {"tasks": 1, "reviews": 1}
    assert (await _notified(world))["complete_hr_review"] is None
    overdue = (await hr.get(f"{P}/overdue")).json()["items"]
    assert [i["id"] for i in overdue] == [rid]


async def test_a_step_stuck_on_an_inactive_reviewer_shows_in_overdue(as_user, people, world):
    """PR-ORG-06: HR reassigns or takes over; nothing is reassigned by itself,
    but HR sees the review in Overdue and in its overdue task before it is late."""
    hr = await as_user(people["hr"])
    start = (clock.today() - timedelta(weeks=1)).isoformat()                      # due in 3 weeks: not overdue
    rid = (await hr.post(f"{P}/reviews/probation", json={"employee_id": str(people["op"]["employee_id"]),
                                                          "start_date": start, "reason": "new_hire"})).json()["id"]
    assert (await hr.get(f"{P}/overdue")).json()["items"] == []                   # active reviewer: not listed
    assert (await reminders.run(world.db))["overdue_reviews"] == 0
    assert (await hr.get(f"{P}/reviews/{rid}")).json()["reviewer_inactive"] is False

    await world.run("update users set is_active=false where id=:i", i=people["sup"]["id"])
    [row] = (await hr.get(f"{P}/overdue")).json()["items"]
    assert row["id"] == rid and row["reviewer_inactive"] is True and row["overdue_days"] == 0
    assert (await hr.get(f"{P}/reviews/{rid}")).json()["reviewer_inactive"] is True
    assert (await reminders.run(world.db))["overdue_reviews"] == 1
    hr_task = (await world.db.execute(sa.select(Task).where(Task.document_type == "hr_overdue")
                                      .execution_options(populate_existing=True))).scalar_one()
    assert hr_task.title == "Performance reviews waiting on an inactive reviewer: 1"     # not late: not "overdue"
    assert reminders.overdue_title({1, 2}, {2, 3}) == "Overdue performance reviews: 2; waiting on an inactive reviewer: 2"
    assert reminders.overdue_title({1}, set()) == "Overdue performance reviews: 1"

    r = await hr.post(f"{P}/reviews/{rid}/reviewer", json={"reviewer_employee_id": str(people["gm"]["employee_id"]),
                                                            "reason": "Sam left"})
    assert r.status_code == 200
    assert (await hr.get(f"{P}/overdue")).json()["items"] == []
    assert (await reminders.run(world.db))["overdue_reviews"] == 0


async def test_the_hr_list_reads_sign_ins_once_not_per_row(as_user, people, world):
    """The users table is read the same number of times for 1 review as for 3."""
    from sqlalchemy import event
    hr = await as_user(people["hr"])
    for who in ("op", "exec", "other"):
        r = await hr.post(f"{P}/reviews/probation", json={"employee_id": str(people[who]["employee_id"]),
                                                           "start_date": "2026-11-02", "reason": "new_hire",
                                                           "reviewer_employee_id": str(people["sup"]["employee_id"])})
        assert r.status_code == 201, r.text
    await world.run("update users set is_active=false where id=:i", i=people["sup"]["id"])
    seen = []
    engine = world.db.bind.sync_engine if hasattr(world.db.bind, "sync_engine") else world.db.bind

    def count(conn, cursor, statement, *args):
        if "FROM users" in statement:
            seen.append(statement)
    event.listen(engine, "before_cursor_execute", count)
    try:
        one = (await hr.get(f"{P}/reviews?search=000030")).json()["items"]
        n_one, seen[:] = len(seen), []
        three = (await hr.get(f"{P}/reviews")).json()["items"]
        n_three = len(seen)
    finally:
        event.remove(engine, "before_cursor_execute", count)
    assert len(one) == 1 and len(three) == 3 and n_one == n_three and n_one >= 2   # the listener saw the reads
    assert all(i["reviewer_inactive"] and not i["paper"] for i in three)


async def test_team_marks_what_i_review_and_what_is_my_department(as_user, people):
    hr, gm = await as_user(people["hr"]), await as_user(people["gm"])
    await hr.post(f"{P}/reviews/probation", json={"employee_id": str(people["sup"]["employee_id"]),
                                                   "start_date": "2026-11-02", "reason": "promotion"})
    await hr.post(f"{P}/reviews/probation", json={"employee_id": str(people["op"]["employee_id"]),
                                                   "start_date": "2026-11-02", "reason": "new_hire"})
    items = {i["employee_name"]: i for i in (await gm.get(f"{P}/team")).json()["items"]}
    assert items["Sam Supervisor"]["as_reviewer"] and items["Sam Supervisor"]["as_dept_manager"]
    assert not items["Ola Operator"]["as_reviewer"] and items["Ola Operator"]["as_dept_manager"]
