"""UAT 19: every dashboard bar opens the records it counts; the hazard
register's figures open their hazards; positions retired once empty; a course
session filled by position; how likely as a number; the hours lost and the
Estimated Incident Cost.

Each dashboard test works in a year nothing else writes to, so a bar's figure
is exactly what the test made — and the list it opens has to say the same.
"""
import uuid
from datetime import date, datetime, time, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import text

from app.models.action import Action
from app.models.hazard import Hazard
from app.models.incident import Incident
from app.models.mirrors import User
from app.models.training import Course, TrainingRecord
from app.models.worker import JobPosition, PositionRequirement, WorkerPosition
from app.services import statutory
from app.services.day_range import plant_today
from tests.conftest import make_user

TODAY = plant_today()


def _at(y: int, m: int, d: int = 10, h: int = 12) -> datetime:
    return datetime.combine(date(y, m, d), time(h), tzinfo=statutory.ONTARIO)


def _incident(db, when, *, form="medical", injury=None, status="submitted", reporter=None,
              closed_after_days=None) -> Incident:
    i = Incident(id=uuid.uuid4(), incident_no=f"INC-T-{uuid.uuid4().hex[:8]}", form_kind=form,
                 title="t", status=status, occurred_at=when, injury_class=injury,
                 submitted_at=when, reported_by=reporter, extra={})
    if closed_after_days is not None:
        i.closed_at = when + timedelta(days=closed_after_days)
    db.add(i)
    return i


def _action(db, *, created, closed=None, status="open", source="incident") -> Action:
    a = Action(id=uuid.uuid4(), action_no=f"ACT-T-{uuid.uuid4().hex[:8]}", source_type=source,
               source_id=uuid.uuid4(), title="x", status=status, due_date=created.date(),
               created_at=created, closed_at=closed)
    db.add(a)
    return a


def _hazard(db, *, created=None, rating=None, status="open", by=None) -> Hazard:
    h = Hazard(id=uuid.uuid4(), hazard_no=f"HZ-T-{uuid.uuid4().hex[:8]}", title="h",
               status=status, current_rating=rating, created_by=by)
    if created is not None:
        h.created_at = created
    db.add(h)
    return h


async def _incidents(client, params) -> list:
    got = await client.get("/api/v1/incidents", params=params)
    assert got.status_code == 200, got.text
    return got.json()


def _month(y: int, m: int) -> list[tuple[str, str]]:
    last = (date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)).day
    return [("occurred_from", f"{y}-{m:02d}-01"), ("occurred_to", f"{y}-{m:02d}-{last}"),
            ("sent_only", "true")]


# ── 1. Every bar opens what it counts ────────────────────────────────────────

async def test_injury_and_near_miss_bars_open_exactly_their_incidents(hse_manager, db_session):
    """A draft is counted by no bar; the register lists drafts unless told not
    to, so the drill-down says sent_only — without it the rows outnumber the bar."""
    _, hse = hse_manager
    y = 2043
    _incident(db_session, _at(y, 3), injury="first_aid")
    _incident(db_session, _at(y, 3, 20), injury="first_aid")
    _incident(db_session, _at(y, 3), injury="lost_time")
    _incident(db_session, _at(y, 3), injury="first_aid", status="draft")      # not counted
    _incident(db_session, _at(y, 3), form="near_miss")
    _incident(db_session, _at(y, 3), form="near_miss", status="draft")       # not counted
    _incident(db_session, _at(y - 1, 3), form="near_miss")                   # last year's bar
    _incident(db_session, _at(y, 3, 31, 22), injury="first_aid")            # 31 March, 10pm here
    _incident(db_session, _at(y, 3, 5), injury="medical_aid", status="closed", closed_after_days=2)
    await db_session.flush()

    d = (await hse.get("/api/v1/dashboard", params={"year": y})).json()
    march = d["medical_events"][2]
    assert (march["first_aid"], march["medical_aid"], march["lost_time"]) == (3, 1, 1)
    for cls in ("first_aid", "medical_aid", "lost_time"):
        rows = await _incidents(hse, _month(y, 3) + [("injury_class", cls)])
        assert len(rows) == march[cls], cls

    nm = d["near_misses"][2]
    assert (nm["this_year"], nm["last_year"]) == (1, 1)
    assert len(await _incidents(hse, _month(y, 3) + [("form_kind", "near_miss")])) == nm["this_year"]
    assert len(await _incidents(hse, _month(y - 1, 3) + [("form_kind", "near_miss")])) == nm["last_year"]

    # The average days bar is over the month's closed incidents; it opens those.
    res = d["resolution"][2]
    assert len(await _incidents(hse, _month(y, 3) + [("status", "closed")])) == res["closed"] == 1


async def test_corrective_action_bars_open_the_actions_they_count(hse_manager, db_session):
    """Raised by when raised, closed by when closed and only if closed — in
    Reports, narrowed to the bar's month, with the records listed."""
    _, hse = hse_manager
    y = 2044
    _action(db_session, created=_at(y, 4, 2))
    _action(db_session, created=_at(y, 4, 30, 22))                          # 30 April, 10pm here
    _action(db_session, created=_at(y, 3, 2), closed=_at(y, 4, 3), status="closed")
    _action(db_session, created=_at(y, 3, 2), closed=_at(y, 4, 4), status="closed", source="hazard")
    _action(db_session, created=_at(y, 3, 2), closed=_at(y, 4, 5), status="cancelled")  # not closed
    _hazard(db_session, created=_at(y, 4, 6))
    _hazard(db_session, created=_at(y, 4, 7), status="eliminated")
    _hazard(db_session, created=_at(y, 5, 1, 1))
    await db_session.flush()

    d = (await hse.get("/api/v1/dashboard", params={"year": y})).json()
    april = d["capa"][3]
    assert (april["created"], april["resolved"]) == (2, 2)

    async def records(entity, *filters):
        got = await hse.get("/api/v1/reports/records", params=[
            ("entity", entity), ("filter", f"month:{y}-04"), *(("filter", f) for f in filters)])
        assert got.status_code == 200, got.text
        return got.json()["total"]

    assert await records("action") == april["created"]
    assert await records("action_closed") == april["resolved"]

    assess = d["assessments"][3]
    assert (assess["count"], assess["capa_resolved"]) == (2, 1)
    assert await records("action_closed", "source:hazard") == assess["capa_resolved"]
    # The hazards recorded in April, eliminated ones included, on the register.
    reg = (await hse.get("/api/v1/hazards/register", params={
        "recorded_from": f"{y}-04-01", "recorded_to": f"{y}-04-30"})).json()
    assert reg["total"] == assess["count"]


async def test_a_supervisor_column_opens_its_records(hse_manager, db_session, test_engine):
    """The chart by supervisor and the records under a part of it come from the
    same query; an anonymous near miss stays out of its reporter's column."""
    _, hse = hse_manager
    sup = await make_user(test_engine, role="supervisor")
    me = User(id=uuid.uuid4(), full_name="Team member", email=f"tm-{uuid.uuid4().hex[:6]}@t.com",
              role="requester", is_active=True, supervisor_id=sup.id)
    db_session.add(me)
    await db_session.flush()
    y, m = 2045, 6
    _incident(db_session, _at(y, m), form="near_miss", reporter=me.id)
    _incident(db_session, _at(y, m, 12), form="near_miss", reporter=me.id)
    anon = _incident(db_session, _at(y, m, 13), form="near_miss", reporter=me.id)
    anon.is_anonymous = True
    _hazard(db_session, created=_at(y, m, 14), by=me.id)
    await db_session.flush()

    chart = (await hse.get("/api/v1/dashboard/supervisor-activity", params={"month": f"{y}-{m:02d}"})).json()
    col = next(r for r in chart["rows"] if r["supervisor_id"] == str(sup.id))
    assert (col["near_miss"], col["hazard_assessment"]) == (2, 1)
    for part in ("near_miss", "hazard_assessment"):
        got = await hse.get("/api/v1/dashboard/supervisor-activity/records", params={
            "month": f"{y}-{m:02d}", "part": part, "supervisor": str(sup.id)})
        assert got.status_code == 200, got.text
        assert len(got.json()) == col[part]
    unassigned = (await hse.get("/api/v1/dashboard/supervisor-activity/records", params={
        "month": f"{y}-{m:02d}", "part": "near_miss", "supervisor": "none"})).json()
    assert [r["id"] for r in unassigned] == [str(anon.id)]
    assert len(unassigned) == chart["unassigned"]["near_miss"]


# ── 2. The hazard register's figures open their hazards ─────────────────────

async def test_each_rating_figure_opens_the_hazards_it_counts(hse_manager, db_session):
    _, hse = hse_manager
    _hazard(db_session, rating="critical")
    _hazard(db_session, rating="critical", status="controlled")
    _hazard(db_session, rating="critical", status="eliminated")              # not counted
    _hazard(db_session, rating="moderate")
    _hazard(db_session)                                                       # not assessed
    await db_session.flush()

    summary = (await hse.get("/api/v1/hazards/summary")).json()
    assert {r["rating"]: r["count"] for r in summary}["critical"] >= 2
    for figure in summary:
        reg = (await hse.get("/api/v1/hazards/register", params=[
            ("rating", figure["value"]), ("status", "open"), ("status", "controlled"),
            ("limit", "1")])).json()
        assert reg["total"] == figure["count"], figure


# ── 3. Positions ─────────────────────────────────────────────────────────────

async def test_a_position_is_retired_only_once_nobody_holds_it(hse_manager, worker, db_session):
    _, hse = hse_manager
    holder, _ = worker
    p = JobPosition(id=uuid.uuid4(), code=f"P{uuid.uuid4().hex[:6]}", name="Sanitation lead")
    db_session.add(p)
    await db_session.flush()
    held = WorkerPosition(id=uuid.uuid4(), user_id=holder.id, position_id=p.id,
                          effective_from=TODAY - timedelta(days=10))
    db_session.add(held)
    await db_session.flush()

    refused = await hse.post(f"/api/v1/positions/{p.id}/retire")
    assert refused.status_code == 409, refused.text
    assert "1 person holds" in refused.json()["detail"]

    assert (await hse.delete(f"/api/v1/positions/{p.id}/holders/{held.id}")).status_code == 204
    retired = await hse.post(f"/api/v1/positions/{p.id}/retire")
    assert retired.status_code == 200, retired.text
    assert retired.json()["is_active"] is False

    listed = {r["id"] for r in (await hse.get("/api/v1/positions")).json()}
    assert str(p.id) not in listed
    with_retired = {r["id"] for r in (await hse.get("/api/v1/positions?include_retired=true")).json()}
    assert str(p.id) in with_retired

    # Nobody is put in a retired position; restored, they can be.
    again = await hse.post(f"/api/v1/positions/{p.id}/holders", json={"user_id": str(holder.id)})
    assert again.status_code == 409
    assert (await hse.post(f"/api/v1/positions/{p.id}/restore")).json()["is_active"] is True
    assert (await hse.post(f"/api/v1/positions/{p.id}/holders",
                           json={"user_id": str(holder.id)})).status_code == 201


# ── 4. A course session filled by position ───────────────────────────────────

async def test_a_positions_people_who_need_the_course_are_offered(
        hse_manager, db_session, test_engine):
    _, hse = hse_manager
    never = await make_user(test_engine, role="requester", full_name="A Never")
    lapsed = await make_user(test_engine, role="requester", full_name="B Lapsed")
    current = await make_user(test_engine, role="requester", full_name="C Current")
    coordinator = await make_user(test_engine, role="requester")
    course = Course(id=uuid.uuid4(), code=f"CS{uuid.uuid4().hex[:5]}", name="Confined space",
                    is_statutory=True, applies_to_all=False, validity_months=12)
    p = JobPosition(id=uuid.uuid4(), code=f"P{uuid.uuid4().hex[:6]}", name="Tank cleaner")
    db_session.add_all([course, p])
    await db_session.flush()
    db_session.add(PositionRequirement(id=uuid.uuid4(), position_id=p.id,
                                       requirement_type="training", course_id=course.id))
    for u in (never, lapsed, current):
        db_session.add(WorkerPosition(id=uuid.uuid4(), user_id=u.id, position_id=p.id,
                                      effective_from=TODAY - timedelta(days=5)))
    db_session.add_all([
        TrainingRecord(id=uuid.uuid4(), user_id=lapsed.id, user_name=lapsed.full_name,
                       course_id=course.id, course_label=course.name,
                       completed_on=TODAY - timedelta(days=400), expires_on=TODAY - timedelta(days=35)),
        TrainingRecord(id=uuid.uuid4(), user_id=current.id, user_name=current.full_name,
                       course_id=course.id, course_label=course.name,
                       completed_on=TODAY - timedelta(days=30), expires_on=TODAY + timedelta(days=335)),
    ])
    await db_session.flush()

    offered = (await hse.get(f"/api/v1/training/courses/{course.id}/by-position")).json()
    mine = next(r for r in offered if r["position_id"] == str(p.id))
    assert mine["requires"] is True
    assert [(x["name"], x["need"]) for x in mine["people"]] == [
        ("A Never", "missing"), ("B Lapsed", "expired"), ("C Current", "current")]

    # On the session: its coordinator, who holds no training permission, sees it
    # too, and who is already on the roster is said.
    session = (await hse.post("/api/v1/course-sessions", json={
        "course_id": str(course.id), "session_date": (TODAY + timedelta(days=7)).isoformat(),
        "coordinator_id": str(coordinator.id)})).json()
    await hse.post(f"/api/v1/course-sessions/{session['id']}/roster", json={"user_ids": [str(never.id)]})
    from tests.conftest import authed_client, make_token
    async with authed_client(make_token(coordinator.id, coordinator.role), db_session) as c:
        got = await c.get(f"/api/v1/course-sessions/{session['id']}/by-position")
    assert got.status_code == 200, got.text
    people = next(r for r in got.json() if r["position_id"] == str(p.id))["people"]
    assert {x["name"]: x["enrolled"] for x in people} == {
        "A Never": True, "B Lapsed": False, "C Current": False}


# ── 5. How likely as a number ────────────────────────────────────────────────

@pytest.fixture
async def five_likelihoods(db_session):
    from app.models.risk import RiskLikelihood, RiskSeverity
    labels = ["Virtually Impossible", "Only Slightly Possible", "Possible", "Predicted", "Expected"]
    db_session.add_all([RiskLikelihood(code=c, label=lbl, sort_order=n * 10,
                                       ratings={"2": "acceptable", "3": "moderate"})
                        for n, (c, lbl) in enumerate(zip("ABCDE", labels))])
    db_session.add_all([RiskSeverity(level=2, people="Medical aid"), RiskSeverity(level=3, people="Lost time")])
    await db_session.commit()


async def test_how_likely_reads_as_a_number_from_nought(hse_manager, db_session, five_likelihoods):
    """0 Virtually impossible, 1 Only slightly possible … — the matrix's order,
    shown, while the letter stays what is stored."""
    _, hse = hse_manager
    matrix = (await hse.get("/api/v1/risk/matrix")).json()
    assert [(l["code"], l["number"]) for l in matrix["likelihood"]] == [
        ("A", 0), ("B", 1), ("C", 2), ("D", 3), ("E", 4)]
    incident = _incident(db_session, _at(TODAY.year, TODAY.month, 1), injury="first_aid")
    await db_session.flush()
    made = await hse.post("/api/v1/risk/assessments", json={
        "source_type": "incident", "source_id": str(incident.id), "consequence_type": "people",
        "likelihood_code": "C", "severity_level": 3,
        "residual_likelihood_code": "A", "residual_severity_level": 2})
    assert made.status_code == 201, made.text
    assert (made.json()["likelihood_number"], made.json()["residual_likelihood_number"]) == (2, 0)
    listed = (await hse.get("/api/v1/risk/assessments", params={
        "source_type": "incident", "source_id": str(incident.id)})).json()
    assert listed[0]["likelihood_code"] == "C" and listed[0]["likelihood_number"] == 2


# ── 6. Hours lost and the Estimated Incident Cost ────────────────────────────

async def test_hours_lost_and_the_estimated_cost(hse_manager, worker, db_session):
    """Round 18: hours away × the employee's wage, plus the investigation's
    hours × the investigator's wage, plus the office cost of every incident."""
    _, hse = hse_manager
    _, other = worker
    from app.models.config import EhsConfig
    if await db_session.get(EhsConfig, 1) is None:
        db_session.add(EhsConfig(id=1))
    y = 2046
    injured = _incident(db_session, _at(y, 2), injury="lost_time", reporter=None)
    _incident(db_session, _at(y, 2), form="near_miss")
    _incident(db_session, _at(y, 2), injury="lost_time")                    # hours not entered
    _incident(db_session, _at(y, 2), injury="first_aid", status="draft")    # not an incident yet
    await db_session.flush()

    # A = 8 hours a shift, B = 4 missed on the first day, C = 1 full shift: 12 hours.
    put = await hse.put(f"/api/v1/incidents/{injured.id}/lost-time", json={
        "hours_per_shift": 8, "first_day_hours_missed": 4, "shifts_missed": 1})
    assert put.status_code == 200, put.text
    assert Decimal(put.json()["hours_lost"]) == 12
    assert put.json()["estimated_cost"] is None            # no rates yet
    assert set(put.json()["rates_missing"]) == {
        "employee_wage", "investigator_wage", "investigation_hours", "office_rate", "office_hours"}

    head = (await hse.get("/api/v1/dashboard", params={"year": y})).json()["headline"]
    assert head["lost_time_hours"] == 12 and head["lost_time_hours_missing"] == 1
    assert head["cost_note"]

    # E = F = D = $25, an investigation 2 hours, G = 1 hour.
    rules = (await hse.get("/api/v1/settings/config")).json()["lost_time_rules"]
    bad = await hse.put("/api/v1/settings/config", json={"lost_time_rules": {
        **rules, "cost": {"employee_wage": "lots"}}})
    assert bad.status_code == 422
    ok = await hse.put("/api/v1/settings/config", json={"lost_time_rules": {**rules, "cost": {
        "employee_wage": 25, "investigator_wage": 25, "investigation_hours": 2,
        "office_rate": 25, "office_hours": 1}}})
    assert ok.status_code == 200, ok.text

    one = (await hse.get(f"/api/v1/incidents/{injured.id}/lost-time")).json()
    # ★ UAT 20 (c20-cost): none of these was investigated, so no investigation
    # cost — the office time and the hours lost only.
    assert Decimal(one["estimated_cost"]) == 12 * 25 + 1 * 25     # 325
    head = (await hse.get("/api/v1/dashboard", params={"year": y})).json()["headline"]
    # Three incidents sent, each 25 of office time; 12 hours lost at 25.
    assert head["cost_total"] == 3 * 25 + 12 * 25
    assert head["cost_known_count"] == head["incidents"] == 3 and head["cost_note"] is None

    # HSE's alone: off the incident for anybody else, and not theirs to set.
    await db_session.execute(text("update ehs_incidents set reported_by = :u where id = :i"),
                             {"u": worker[0].id, "i": injured.id})
    seen = (await other.get(f"/api/v1/incidents/{injured.id}")).json()
    assert "lost_time" not in seen.get("extra", {}) and seen.get("lost_time_hours") is None
    assert (await other.put(f"/api/v1/incidents/{injured.id}/lost-time",
                            json={"hours_per_shift": 1})).status_code == 403
    # Only on a lost-time injury.
    near = _incident(db_session, _at(y, 2), form="near_miss")
    await db_session.flush()
    assert (await hse.put(f"/api/v1/incidents/{near.id}/lost-time",
                          json={"hours_per_shift": 8})).status_code == 409
