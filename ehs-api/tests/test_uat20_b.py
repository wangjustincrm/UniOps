"""UAT 20, agent B: the dashboard's bar colours for days to resolve, the chart
by supervisor's fallbacks, the outstanding corrective actions, and the
investigation's measured and confirmed time with the cost that uses it.

Each dashboard test works in a year nothing else writes to.
"""
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import text

from app.models.config import EhsConfig
from app.models.hazard import Hazard
from app.models.incident import Incident
from app.models.mirrors import User
from app.services import incident_cost
from tests.conftest import authed_client, make_token, make_user
from tests.test_uat19_features import _action, _at, _incident


# ── 1. Each bar of days to resolve wears its own colour ──────────────────────

async def test_each_resolution_bar_takes_its_own_months_colour(hse_manager, db_session):
    """HSE's numbers on dev3: green below 5, red above 11. September 13.5 is
    red, October 8.1 yellow, November 2.8 green — not all green."""
    _, hse = hse_manager
    if await db_session.get(EhsConfig, 1) is None:
        db_session.add(EhsConfig(id=1))
        await db_session.flush()
    put = await hse.put("/api/v1/dashboard/settings",
                        json={"thresholds": {"resolution_days": {"good": 5, "bad": 11}}})
    assert put.status_code == 200, put.text
    y = 2048
    _incident(db_session, _at(y, 9), closed_after_days=13.5).status = "closed"
    _incident(db_session, _at(y, 10), closed_after_days=8.1).status = "closed"
    _incident(db_session, _at(y, 11), closed_after_days=2.8).status = "closed"
    await db_session.flush()

    rows = (await hse.get("/api/v1/dashboard", params={"year": y})).json()["resolution"]
    got = {r["month"]: (r["average_days"], r["tone"]) for r in rows if r["average_days"] is not None}
    assert got == {"09": (13.5, "bad"), "10": (8.1, "warn"), "11": (2.8, "good")}
    # A month with nothing closed has no colour.
    assert next(r for r in rows if r["month"] == "01")["tone"] is None


# ── 2. The chart by supervisor ───────────────────────────────────────────────

async def _person(db, *, role="requester", name=None, supervisor=None) -> User:
    u = User(id=uuid.uuid4(), full_name=name or f"P {uuid.uuid4().hex[:5]}",
             email=f"p-{uuid.uuid4().hex[:8]}@t.com", role=role, is_active=True,
             supervisor_id=supervisor)
    db.add(u)
    await db.flush()
    return u


def _haz(db, *, by, owner=None, created) -> Hazard:
    h = Hazard(id=uuid.uuid4(), hazard_no=f"HZ-B-{uuid.uuid4().hex[:8]}", title="h",
               status="open", created_by=by, owner_id=owner, created_at=created)
    db.add(h)
    return h


async def _chart(hse, month):
    got = await hse.get("/api/v1/dashboard/supervisor-activity", params={"month": month})
    assert got.status_code == 200, got.text
    return got.json()


async def _opened(hse, month, part, column):
    got = await hse.get("/api/v1/dashboard/supervisor-activity/records", params={
        "month": month, "part": part, "supervisor": column})
    assert got.status_code == 200, got.text
    return [r["id"] for r in got.json()]


async def test_hse_recorded_hazard_owned_by_a_supervisor_is_the_supervisors(hse_manager, db_session):
    """HAZ-2026-0032: recorded by HSE (no supervisor, not one), owned by Ken
    (a supervisor). It goes in Ken's column, and opening Ken's column lists it."""
    _, hse = hse_manager
    y, m = 2049, 3
    month = f"{y}-{m:02d}"
    ken = await _person(db_session, role="dept_manager", name="Ken B")
    marie = await _person(db_session, role="ehs_manager", name="Marie T")
    h = _haz(db_session, by=marie.id, owner=ken.id, created=_at(y, m))
    await db_session.flush()

    chart = await _chart(hse, month)
    col = next(r for r in chart["rows"] if r["supervisor_id"] == str(ken.id))
    assert col["hazard_assessment"] == 1 and col["name"] == "Ken B" and col["own"] is False
    assert chart["unassigned"] is None
    assert await _opened(hse, month, "hazard_assessment", str(ken.id)) == [str(h.id)]
    assert await _opened(hse, month, "hazard_assessment", "none") == []


async def test_nobody_with_no_supervisor_lands_in_no_supervisor_set(hse_manager, db_session):
    """Marie records a hazard she owns, and reports a near miss; she has no
    supervisor and nobody reports to her. Both go under her own name. An
    anonymous near miss still goes in "No supervisor set"."""
    _, hse = hse_manager
    y, m = 2049, 4
    month = f"{y}-{m:02d}"
    marie = await _person(db_session, role="ehs_manager", name="Marie T")
    h = _haz(db_session, by=marie.id, owner=marie.id, created=_at(y, m))
    near = _incident(db_session, _at(y, m), form="near_miss", reporter=marie.id)
    anon = _incident(db_session, _at(y, m, 11), form="near_miss", reporter=marie.id)
    anon.is_anonymous = True
    await db_session.flush()

    chart = await _chart(hse, month)
    col = next(r for r in chart["rows"] if r["supervisor_id"] == str(marie.id))
    assert (col["name"], col["own"], col["hazard_assessment"], col["near_miss"]) == ("Marie T", True, 1, 1)
    assert chart["unassigned"]["near_miss"] == 1 and chart["unassigned"]["hazard_assessment"] == 0
    assert await _opened(hse, month, "hazard_assessment", str(marie.id)) == [str(h.id)]
    assert await _opened(hse, month, "near_miss", str(marie.id)) == [str(near.id)]
    assert await _opened(hse, month, "near_miss", "none") == [str(anon.id)]


async def test_somebody_with_staff_is_a_supervisor_and_a_worker_still_goes_to_theirs(
        hse_manager, db_session):
    """HSE's test of a supervisor is having staff report to them. A lead with
    no supervisory role but a report of their own keeps their records; their
    worker's hazard goes to the lead, not to the hazard's owner."""
    _, hse = hse_manager
    y, m = 2049, 5
    month = f"{y}-{m:02d}"
    owner = await _person(db_session, role="dept_manager", name="Owner O")
    lead = await _person(db_session, role="requester", name="Lead L")
    member = await _person(db_session, supervisor=lead.id)
    _haz(db_session, by=lead.id, owner=owner.id, created=_at(y, m))
    _haz(db_session, by=member.id, owner=owner.id, created=_at(y, m, 12))
    await db_session.flush()

    chart = await _chart(hse, month)
    by = {r["supervisor_id"]: r for r in chart["rows"]}
    assert by[str(lead.id)]["hazard_assessment"] == 2 and by[str(lead.id)]["own"] is False
    assert str(owner.id) not in by


# ── 3. Corrective actions outstanding ────────────────────────────────────────

async def test_outstanding_counts_every_action_not_closed_or_cancelled(hse_manager, db_session):
    _, hse = hse_manager
    before = (await hse.get("/api/v1/dashboard", params={"year": 2050})).json()["capa_outstanding"]
    old = _at(2031, 2)          # raised long before the year shown: still outstanding
    _action(db_session, created=old)
    _action(db_session, created=old, status="in_progress")
    _action(db_session, created=old, status="pending_verification")
    _action(db_session, created=old, status="closed", closed=old)
    _action(db_session, created=old, status="cancelled")
    await db_session.flush()

    got = (await hse.get("/api/v1/dashboard", params={"year": 2050})).json()["capa_outstanding"]
    assert got == before + 3
    # The figure opens the same records, through Reports.
    rec = await hse.get("/api/v1/reports/records", params={"entity": "action_open"})
    assert rec.status_code == 200, rec.text
    assert rec.json()["total"] == got


# ── 4. The investigation's time ──────────────────────────────────────────────

async def _supervisor_client(test_engine, db_session):
    sup = await make_user(test_engine, role="area_supervisor")
    return sup, authed_client(make_token(sup.id, sup.role), db_session)


async def test_start_and_sign_measure_the_time_and_hse_confirms_it(
        hse_manager, worker, test_engine, db_session):
    _, hse = hse_manager
    reporter, worker_client = worker
    inc = _incident(db_session, _at(2051, 1), reporter=reporter.id)
    await db_session.flush()
    sup, sup_client = await _supervisor_client(test_engine, db_session)
    async with sup_client:
        # Not the reporter's to start; the investigator's.
        assert (await worker_client.post(f"/api/v1/incidents/{inc.id}/investigation/start")).status_code == 403
        started = await sup_client.post(f"/api/v1/incidents/{inc.id}/investigation/start")
        assert started.status_code == 200, started.text
        first = started.json()["started_at"]
        assert first and started.json()["source"] == "none" and not started.json()["investigated"]
        # Pressing it again does not move the start.
        again = await sup_client.post(f"/api/v1/incidents/{inc.id}/investigation/start")
        assert again.json()["started_at"] == first

        # Three and a half hours later it is signed.
        await db_session.execute(text(
            "update ehs_incidents set investigation_started_at = now() - interval '3 hours 30 minutes'"
            " where id = :i"), {"i": inc.id})
        await db_session.refresh(inc)
        assert (await sup_client.put(f"/api/v1/incidents/{inc.id}/investigation",
                                     json={"sequence_of_events": "x"})).status_code == 200
        signed = await sup_client.post(f"/api/v1/incidents/{inc.id}/investigation/sign",
                                       json={"signature": "data:image/png;base64,AA"})
        assert signed.status_code == 200, signed.text

        t = (await worker_client.get(f"/api/v1/incidents/{inc.id}/investigation-time")).json()
        assert t["investigated"] and t["source"] == "measured"
        assert Decimal("3.49") <= Decimal(t["measured_hours"]) <= Decimal("3.51")
        assert t["confirmed_at"] is None

        # HSE's alone to edit and confirm: the investigator and the reporter are refused.
        for c in (sup_client, worker_client):
            assert (await c.put(f"/api/v1/incidents/{inc.id}/investigation-time",
                                json={"hours": 2, "confirm": True})).status_code == 403
        edited = await hse.put(f"/api/v1/incidents/{inc.id}/investigation-time", json={"hours": 2})
        assert edited.status_code == 200, edited.text
        assert (edited.json()["source"], Decimal(edited.json()["hours"])) == ("entered", 2)
        assert edited.json()["confirmed_at"] is None
        ok = await hse.put(f"/api/v1/incidents/{inc.id}/investigation-time",
                           json={"hours": 2, "confirm": True})
        assert ok.json()["confirmed_at"] and ok.json()["confirmed_by_name"]
        # Changing the hours takes the confirmation off.
        moved = await hse.put(f"/api/v1/incidents/{inc.id}/investigation-time", json={"hours": 2.5})
        assert moved.json()["confirmed_at"] is None

        # A re-sign after an edit does not move the measured time.
        assert (await sup_client.put(f"/api/v1/incidents/{inc.id}/investigation",
                                     json={"sequence_of_events": "y"})).status_code == 200
        await sup_client.post(f"/api/v1/incidents/{inc.id}/investigation/sign",
                              json={"signature": "data:image/png;base64,AA"})
        assert (await hse.get(f"/api/v1/incidents/{inc.id}/investigation-time")).json()[
            "measured_hours"] == t["measured_hours"]


async def test_the_first_save_starts_the_clock_and_a_signed_one_is_not_restarted(
        hse_manager, db_session):
    """Should the button's call be lost, the first save starts it. An
    investigation signed before this was recorded is not given a start now."""
    _, hse = hse_manager
    inc = _incident(db_session, _at(2051, 2))
    old = _incident(db_session, _at(2051, 2))
    old.investigation_signed_at = datetime.now(timezone.utc) - timedelta(days=30)
    await db_session.flush()
    assert (await hse.put(f"/api/v1/incidents/{inc.id}/investigation", json={})).status_code == 200
    assert (await hse.get(f"/api/v1/incidents/{inc.id}/investigation-time")).json()["started_at"]
    got = (await hse.post(f"/api/v1/incidents/{old.id}/investigation/start")).json()
    assert got["started_at"] is None and got["source"] == "rules"
    # Nothing to confirm until HSE enters hours.
    assert (await hse.put(f"/api/v1/incidents/{old.id}/investigation-time",
                          json={"confirm": True})).status_code == 422


async def test_investigation_cost_only_on_investigated_incidents(hse_manager, db_session):
    """Office time on every incident; the investigation only on one that was
    investigated, at its own hours — HSE's, else measured, else the Rules
    figure for one never timed."""
    _, hse = hse_manager
    if await db_session.get(EhsConfig, 1) is None:
        db_session.add(EhsConfig(id=1))
        await db_session.flush()
    rules = (await hse.get("/api/v1/settings/config")).json()["lost_time_rules"]
    ok = await hse.put("/api/v1/settings/config", json={"lost_time_rules": {**rules, "cost": {
        "employee_wage": 20, "investigator_wage": 40, "investigation_hours": 5,
        "office_rate": 10, "office_hours": 1}}})
    assert ok.status_code == 200, ok.text
    y = 2052
    signed = datetime(y, 3, 10, 15, tzinfo=timezone.utc)
    _incident(db_session, _at(y, 3))                                     # not investigated: 10
    measured = _incident(db_session, _at(y, 3))                          # 2 h measured: 10 + 80
    measured.investigation_started_at = signed - timedelta(hours=2)
    measured.investigation_signed_at = signed
    entered = _incident(db_session, _at(y, 3))                           # HSE's 1 h: 10 + 40
    entered.investigation_started_at = signed - timedelta(hours=30)
    entered.investigation_signed_at = signed
    entered.investigation_hours = Decimal("1")
    untimed = _incident(db_session, _at(y, 3))                           # Rules' 5 h: 10 + 200
    untimed.investigation_signed_at = signed
    lost = _incident(db_session, _at(y, 3), injury="lost_time")          # not investigated
    await db_session.flush()

    head = (await hse.get("/api/v1/dashboard", params={"year": y})).json()["headline"]
    assert head["cost_total"] == 5 * 10 + 80 + 40 + 200
    # The incident's own figure is worked out by the same rules.
    put = await hse.put(f"/api/v1/incidents/{lost.id}/lost-time", json={
        "hours_per_shift": 8, "first_day_hours_missed": 2, "shifts_missed": 0})
    assert Decimal(put.json()["estimated_cost"]) == 10 + 2 * 20
    lost.investigation_hours = Decimal("3")
    await db_session.flush()
    one = (await hse.get(f"/api/v1/incidents/{lost.id}/lost-time")).json()
    assert Decimal(one["estimated_cost"]) == 10 + 2 * 20 + 3 * 40


def test_measured_hours_need_a_start_before_the_signature():
    now = datetime(2050, 1, 1, tzinfo=timezone.utc)
    assert incident_cost.measured_hours(now - timedelta(minutes=90), now) == Decimal("1.50")
    assert incident_cost.measured_hours(None, now) is None
    assert incident_cost.measured_hours(now, now - timedelta(hours=1)) is None
    t = incident_cost.investigation_time(started=None, signed=None, entered=None)
    assert (t.investigated, t.source) == (False, "none")
