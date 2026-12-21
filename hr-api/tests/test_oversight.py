"""Viewer grants, employee history, reminders (PRD PR-ROL-03, PR-TRK-08, §12)."""
import uuid
from datetime import date, datetime, time, timedelta, timezone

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


async def _unsent(world, doc_type="hr_review"):
    """Open tasks of this kind the notifier would e-mail now."""
    await world.db.flush()
    return (await world.db.execute(sa.select(sa.func.count()).select_from(Task).where(
        Task.document_type == doc_type, Task.is_completed.is_(False), Task.notified_at.is_(None)))).scalar_one()


def _next_monday(d):
    return d + timedelta(days=(7 - d.weekday()) % 7 or 7)              # strictly after d


def _at(monkeypatch, d, hour=8, minute=0):
    """Move the clock to this local time on day d (Monday sends start at 07:00)."""
    at = clock.local_at(d, time(hour, minute)).astimezone(timezone.utc)
    monkeypatch.setattr(clock, "now", lambda: at)


async def _probation_due(hr, people, who, due):
    """A probation review whose 4-week checkpoint is due on `due`."""
    r = await hr.post(f"{P}/reviews/probation", json={
        "employee_id": str(people[who]["employee_id"]), "start_date": (due - timedelta(weeks=4)).isoformat(),
        "reason": "new_hire", "reviewer_employee_id": str(people["sup"]["employee_id"])})
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def test_reminders_go_out_on_mondays_only_for_overdue_and_due_within_7_days(as_user, people, world, monkeypatch):
    """UAT round 1, answer B: no "N days before" or "first day overdue" sends on
    other days; each Monday every open step overdue or due within 7 days, once."""
    hr = await as_user(people["hr"])
    monday = _next_monday(clock.today())
    await _probation_due(hr, people, "op", monday + timedelta(days=2))        # due within 7 days
    await _probation_due(hr, people, "exec", monday - timedelta(days=10))     # overdue
    await _probation_due(hr, people, "other", monday + timedelta(days=10))    # not yet
    await _age_tasks(world)

    for day in range(6, 0, -1):                                                # Tuesday to Sunday before it
        d = monday - timedelta(days=day)
        assert d.weekday() != 0
        assert (await reminders.run(world.db, d))["monday"] == 0
        assert await _unsent(world) == 0
    assert await _unsent(world, "hr_overdue") == 0                             # HR's count: in the Inbox, no e-mail yet

    _at(monkeypatch, monday)
    sent = await reminders.run(world.db, monday)
    assert sent["monday"] == 2 and sent["overdue_reviews"] == 1
    assert await _unsent(world) == 2 and await _unsent(world, "hr_overdue") == 1   # HR's count re-sent too
    await world.run("update tasks set notified_at = now()")
    assert (await reminders.run(world.db, monday))["monday"] == 0              # the same Monday: once
    assert await _unsent(world) == 0 and await _unsent(world, "hr_overdue") == 0
    kinds = set((await world.db.execute(sa.text("select distinct kind from hr_reminders"))).scalars())
    assert kinds == {f"monday:{monday.isoformat()}"}

    _at(monkeypatch, monday + timedelta(days=7))
    sent = await reminders.run(world.db, monday + timedelta(days=7))           # next Monday: the third is due in 3 days
    assert sent["monday"] == 3


async def test_old_schedule_rows_neither_block_nor_trigger_and_a_same_day_reminder_counts(as_user, people, world, monkeypatch):
    """Rows of the schedule this replaced ('overdue', 'before:<date>', 'week:...')
    from earlier days do not stop the Monday reminder. A reminder already
    recorded earlier that Monday (HR's Remind, or the old schedule on the day
    this goes live) counts as that Monday's."""
    hr = await as_user(people["hr"])
    monday = _next_monday(clock.today())
    a = await _probation_due(hr, people, "op", monday - timedelta(days=3))
    b = await _probation_due(hr, people, "exec", monday - timedelta(days=3))
    await _age_tasks(world)
    task_of = {r.document_id: r.id for r in (await world.db.execute(sa.select(Task.document_id, Task.id).where(
        Task.document_type == "hr_review", Task.is_completed.is_(False)))).all()}
    last_week = clock.day_start(monday - timedelta(days=7))
    for kind in ("overdue", f"overdue:{(monday - timedelta(days=3)).isoformat()}", "week:2026-W01"):
        await world.run("insert into hr_reminders(task_id, kind, sent_at) values (:t, :k, :s)",
                        t=task_of[uuid.UUID(a)], k=kind, s=last_week)
    await world.run("insert into hr_reminders(task_id, kind, sent_at) values (:t, 'manual:x', :s)",
                    t=task_of[uuid.UUID(b)], s=clock.day_start(monday) + timedelta(hours=6))   # 06:00, before the send

    _at(monkeypatch, monday)
    assert (await reminders.run(world.db, monday))["monday"] == 1              # a: reminded; b: already today
    assert (await world.db.execute(sa.select(Task.document_id).where(
        Task.document_type == "hr_review", Task.notified_at.is_(None)))).scalars().all() == [uuid.UUID(a)]
    await world.run("update tasks set notified_at = now()")
    assert (await reminders.run(world.db, monday))["monday"] == 0
    _at(monkeypatch, monday + timedelta(days=7))
    assert (await reminders.run(world.db, monday + timedelta(days=7)))["monday"] == 2   # both, the next Monday


async def test_fresh_tasks_are_not_reminded_and_overdue_task_closes(as_user, people, world, monkeypatch):
    hr = await as_user(people["hr"])
    monday = _next_monday(clock.today())
    r = await hr.post(f"{P}/reviews/probation", json={"employee_id": str(people["op"]["employee_id"]),
                                                       "start_date": (monday - timedelta(weeks=5)).isoformat(), "reason": "new_hire"})
    _at(monkeypatch, monday)                                                   # Monday 08:00
    await world.db.flush()                                                     # a raw UPDATE does not flush pending rows itself
    # Created and e-mailed Sunday 21:00, 11 hours before: not reminded yet.
    await world.run("update tasks set created_at = :c, notified_at = now()", c=clock.now() - timedelta(hours=11))
    world.db.expire_all()                                                      # the raw UPDATEs, into the session
    sent = await reminders.run(world.db)
    assert sent["monday"] == 0 and sent["overdue_reviews"] == 1
    # Created early on Monday, swept that evening (more than 12 hours later): still not reminded that day.
    await world.run("update tasks set created_at = :c", c=clock.day_start(monday) + timedelta(minutes=5))
    world.db.expire_all()
    _at(monkeypatch, monday, 20)
    assert (await reminders.run(world.db))["monday"] == 0
    await world.run("update tasks set created_at = :c", c=clock.local_at(monday, time(8)) - timedelta(hours=13))
    world.db.expire_all()
    _at(monkeypatch, monday)                                                   # created Sunday 19:00, 13 hours before
    assert (await reminders.run(world.db))["monday"] == 1
    await hr.post(f"{P}/reviews/{r.json()['id']}/withdraw", json={"reason": "x"})
    assert (await reminders.run(world.db, monday))["overdue_reviews"] == 0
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
    await world.db.flush()
    await world.run("update tasks set created_at = '2026-12-01T12:00:00Z', notified_at = now()")   # before the faked clock

    sunday_evening = datetime(2026, 12, 7, 2, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(clock, "now", lambda: sunday_evening)
    assert clock.today() == date(2026, 12, 6) and clock.today().weekday() == 6
    g = await hr.post(f"{P}/grants", json={"grantee_user_id": str(people["exec"]["id"]),
                                           "employee_ids": [str(people["op"]["employee_id"])], "ends_on": "2026-12-06"})
    assert g.status_code == 201, g.text                                          # today, not yesterday
    assert (await ex.get(f"{P}/reviews/{rid}")).status_code == 200                 # still open until midnight
    assert (await reminders.run(world.db))["monday"] == 0                          # Sunday: nothing sent
    assert await _unsent(world) == 0

    monday_morning = datetime(2026, 12, 7, 13, 0, tzinfo=timezone.utc)             # 08:00 Toronto
    monkeypatch.setattr(clock, "now", lambda: monday_morning)
    assert (await ex.get(f"{P}/reviews/{rid}")).status_code == 404                 # the grant ended yesterday
    assert (await reminders.run(world.db))["monday"] >= 1                          # Monday: sent


async def test_monday_sends_wait_for_7_in_the_morning(as_user, people, world, monkeypatch):
    """Monday 06:55 sends nothing (the summary tasks appear without an e-mail);
    Monday 07:05 sends the step reminder and both summaries."""
    hr = await as_user(people["hr"])
    monday = _next_monday(clock.today())
    await _probation_due(hr, people, "op", monday - timedelta(days=3))
    await _age_tasks(world)
    kinds = ("hr_review", "hr_overdue", "hr_deptdue")
    _at(monkeypatch, monday, 6, 55)
    sent = await reminders.run(world.db)
    assert sent["monday"] == 0 and sent["overdue_reviews"] == 1 and sent["dept_managers"] == 1
    assert [await _unsent(world, k) for k in kinds] == [0, 0, 0]
    _at(monkeypatch, monday, 7, 5)
    assert (await reminders.run(world.db))["monday"] == 1
    assert [await _unsent(world, k) for k in kinds] == [1, 1, 1]
    await world.run("update tasks set notified_at = now()")
    _at(monkeypatch, monday, 7, 10)
    assert (await reminders.run(world.db))["monday"] == 0                      # once that Monday
    assert [await _unsent(world, k) for k in kinds] == [0, 0, 0]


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


async def test_team_marks_the_overdue_reviews(as_user, people):
    """My team → Overdue in my department lists these (UAT round 1, answer A)."""
    hr, gm, sup = await as_user(people["hr"]), await as_user(people["gm"]), await as_user(people["sup"])
    today = clock.today()
    late = await _probation_due(hr, people, "op", today - timedelta(days=3))
    soon = await _probation_due(hr, people, "exec", today + timedelta(days=3))
    items = {i["id"]: i for i in (await gm.get(f"{P}/team")).json()["items"]}
    assert items[late]["as_dept_manager"] and items[late]["overdue"] is True
    assert items[soon]["as_dept_manager"] and items[soon]["overdue"] is False
    mine = {i["id"]: i for i in (await sup.get(f"{P}/team")).json()["items"]}
    assert mine[late]["overdue"] is True and not mine[late]["as_dept_manager"]   # the same flag for the reviewer


async def _dept_tasks(world):
    await world.db.flush()
    return (await world.db.execute(sa.select(Task).where(Task.document_type == "hr_deptdue", Task.is_completed.is_(False))
                                   .execution_options(populate_existing=True))).scalars().all()


async def test_a_department_manager_gets_one_weekly_task_counting_overdue_reviews(as_user, people, world, monkeypatch):
    """UAT round 1, answer A: one task per department manager (as My team's
    "My department"), a count and no names, e-mailed on Mondays while there
    are any, completed when there are none."""
    hr = await as_user(people["hr"])
    # A second department, headed by Eve, with one review that is not overdue.
    dept2 = uuid.uuid4()
    await world.run("insert into departments(id, code, name) values (:id, '0200', 'Maintenance')", id=dept2)
    await world.run("update employees set department_id = :d where employee_number = '000060'", d=dept2)
    await world.run("insert into org_units(id, department_id, head_employee_id) values (:id, :d, :h)",
                    id=uuid.uuid4(), d=dept2, h=people["exec"]["employee_id"])
    monday = _next_monday(clock.today())
    friday = monday - timedelta(days=3)
    op = await _probation_due(hr, people, "op", monday - timedelta(days=10))
    r = await hr.post(f"{P}/reviews/probation", json={"employee_id": str(people["sup"]["employee_id"]),
                                                       "start_date": (monday - timedelta(days=10, weeks=4)).isoformat(),
                                                       "reason": "promotion"})
    assert r.status_code == 201, r.text
    sup_review = r.json()["id"]
    await _probation_due(hr, people, "other", monday + timedelta(days=20))     # Eve's department: not overdue
    await _age_tasks(world)

    sent = await reminders.run(world.db, friday)
    assert sent["dept_managers"] == 1
    [task] = await _dept_tasks(world)
    assert task.assigned_user_id == people["gm"]["id"] and task.assigned_role == "hr_review_person"
    assert task.type == "chase_dept_overdue_hr_reviews" and task.document_id == people["gm"]["id"]
    assert task.title == "Overdue performance reviews in your department: 2"     # a count, no names
    assert task.notified_at is not None                                          # Friday: in the inbox, no e-mail yet
    assert not [t for t in await _dept_tasks(world) if t.assigned_user_id == people["exec"]["id"]]

    _at(monkeypatch, monday)
    await reminders.run(world.db, monday)
    [task] = await _dept_tasks(world)
    assert task.notified_at is None                                              # Monday: e-mailed
    await world.run("update tasks set notified_at = now()")
    await reminders.run(world.db, monday)
    [task] = await _dept_tasks(world)
    assert task.notified_at is not None                                          # once that Monday

    await hr.post(f"{P}/reviews/{op}/withdraw", json={"reason": "x"})
    await reminders.run(world.db, monday + timedelta(days=1))
    [same] = await _dept_tasks(world)
    assert same.id == task.id and same.title == "Overdue performance reviews in your department: 1"
    assert same.notified_at is not None                                          # Tuesday: no e-mail

    await hr.post(f"{P}/reviews/{sup_review}/withdraw", json={"reason": "x"})
    assert (await reminders.run(world.db, monday + timedelta(days=2)))["dept_managers"] == 0
    assert await _dept_tasks(world) == []
    closed = (await world.db.execute(sa.select(Task).where(Task.id == task.id)
                                     .execution_options(populate_existing=True))).scalar_one()
    assert closed.is_completed


async def test_a_department_manager_s_own_overdue_review_is_not_in_their_count(as_user, people, world):
    """As on My team, the manager's own review is not theirs to chase: it is left
    out of their count, while another employee's overdue review is counted."""
    hr = await as_user(people["hr"])
    today = clock.today()
    own = await _probation_due(hr, people, "gm", today - timedelta(days=5))
    other = await _probation_due(hr, people, "op", today - timedelta(days=5))
    # The head's own review has no department manager when it starts; give it
    # one (e.g. the review started before they headed the department).
    await world.run("update hr_reviews set dept_manager_user_id = :u", u=people["gm"]["id"])
    await _age_tasks(world)
    assert (await reminders.run(world.db, today))["dept_managers"] == 1
    [task] = await _dept_tasks(world)
    assert task.assigned_user_id == people["gm"]["id"]
    assert task.title == "Overdue performance reviews in your department: 1"     # op's, not their own
    await hr.post(f"{P}/reviews/{other}/withdraw", json={"reason": "x"})
    sent = await reminders.run(world.db, today)
    assert sent["dept_managers"] == 0 and sent["overdue_reviews"] == 1            # only their own is left: HR's count has it
    assert await _dept_tasks(world) == []
    assert own


async def test_hr_is_told_which_departments_have_no_manager_to_tell(as_user, people, world):
    """UAT round 2, answer C: HR's weekly task and Overdue name the departments
    whose overdue reviews reach no department manager, and only those."""
    async def told():
        await world.db.flush()
        await reminders.run(world.db, today)
        await world.db.flush()
        task = (await world.db.execute(sa.select(Task).where(Task.document_type == "hr_overdue", Task.is_completed.is_(False))
                                       .execution_options(populate_existing=True))).scalar_one()
        page = (await hr.get(f"{P}/overdue")).json()
        return task, page["no_manager"]

    hr = await as_user(people["hr"])
    today = clock.today()
    await _probation_due(hr, people, "gm", today - timedelta(days=5))            # the head's own review: no manager by design
    await _probation_due(hr, people, "op", today - timedelta(days=5))
    task, page = await told()
    assert "no manager" not in task.description and page == []                    # op's manager is told
    await world.run("update users set is_active = false where id = :i", i=people["gm"]["id"])
    same, page = await told()
    assert same.id == task.id and same.title == "Overdue performance reviews: 2"
    assert same.description.endswith("Departments with no manager to receive the weekly summary: Quality Assurance (1).")
    assert page == [{"department": "Quality Assurance", "reviews": 1}]
    await world.run("update users set is_active = true where id = :i", i=people["gm"]["id"])
    task, page = await told()
    assert "no manager" not in task.description and page == []


async def test_a_department_manager_without_an_active_sign_in_gets_no_task(as_user, people, world):
    """HR's own overdue task still counts the review; the manager's closes."""
    hr = await as_user(people["hr"])
    today = clock.today()
    await _probation_due(hr, people, "op", today - timedelta(days=5))
    await _age_tasks(world)
    sent = await reminders.run(world.db, today)
    assert sent["dept_managers"] == 1 and len(await _dept_tasks(world)) == 1
    await world.run("update users set is_active = false where id = :i", i=people["gm"]["id"])
    sent = await reminders.run(world.db, today)
    assert sent["dept_managers"] == 0 and sent["overdue_reviews"] == 1
    assert await _dept_tasks(world) == []
    # A review with no department manager at all (nobody heads the department).
    await world.run("update hr_reviews set dept_manager_user_id = null")
    await world.run("update users set is_active = true where id = :i", i=people["gm"]["id"])
    assert (await reminders.run(world.db, today))["dept_managers"] == 0
