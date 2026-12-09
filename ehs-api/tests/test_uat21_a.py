"""UAT 21 (agent A): the department of an injury, the plant-department charts,
the open count on each food-safety band, and the investigations on HSE 360.

Each dashboard test works in a year nothing else writes to, so its figures are
exactly what it made."""
import uuid
from datetime import date, datetime, time

import pytest
from sqlalchemy import select, text

from app.models.food_safety import FoodSafetyAssessment
from app.models.incident import Incident, IncidentInvestigation, IncidentPerson
from app.services import statutory


@pytest.fixture(autouse=True)
async def _config(db_session):
    from app.models.config import EhsConfig
    if await db_session.get(EhsConfig, 1) is None:
        db_session.add(EhsConfig(id=1))
        await db_session.commit()


def _at(y: int, m: int, d: int = 10) -> datetime:
    return datetime.combine(date(y, m, d), time(12), tzinfo=statutory.ONTARIO)


async def _loc(db, name, level, parent=None):
    lid = uuid.uuid4()
    path = f"{parent[1]}/{name}" if parent else name
    await db.execute(text(
        "insert into locations (id, code, name, parent_id, level, path, depth, is_active)"
        " values (:id, :code, :name, :parent, :level, :path, :depth, true)"),
        {"id": lid, "code": f"L-{str(lid)[:8]}", "name": name, "parent": parent[0] if parent else None,
         "level": level, "path": path, "depth": path.count("/")})
    await db.flush()
    return lid, path


async def _plant(db):
    """Production (area) / Dryer (department) / 4.5 Meter (room); Packaging
    (department) / Line 1 (line); Parking Lot (area, in no department)."""
    tag = uuid.uuid4().hex[:4]
    prod = await _loc(db, f"Production {tag}", "area")
    dryer = await _loc(db, "Dryer", "department", prod)
    meter = await _loc(db, "4.5 Meter", "room", dryer)
    pack = await _loc(db, "104 – Packaging", "department", prod)
    line = await _loc(db, "Line 1", "line", pack)
    parking = await _loc(db, f"Parking Lot {tag}", "area")
    return {"prod": prod[0], "dryer": dryer[0], "meter": meter[0], "pack": pack[0],
            "line": line[0], "parking": parking[0]}


def _incident(db, when, *, form="medical", kind=None, injury=None, status="submitted",
              location_id=None) -> Incident:
    i = Incident(id=uuid.uuid4(), incident_no=f"INC-T-{uuid.uuid4().hex[:8]}", form_kind=form,
                 title="t", status=status, occurred_at=when, injury_class=injury,
                 location_id=location_id, extra={"incident_type": kind} if kind else {},
                 submitted_at=when)
    db.add(i)
    return i


# ── 3. The department of an injury comes from the staff record ─────────────

async def test_an_employee_hurt_gives_the_incident_their_department_from_their_record(
        hse_manager, worker, db_session):
    """★ 40 of the 52 "Not recorded": the browser sent no department. The
    server reads it from the staff record when it is not sent."""
    _, hse = hse_manager
    hurt, _ = worker
    dept = (await db_session.execute(text(
        "insert into departments (id, code, name, is_active)"
        " values (gen_random_uuid(), :c, 'Production', true) returning id"),
        {"c": f"P{uuid.uuid4().hex[:4]}"})).scalar()
    await db_session.execute(text("update users set department_id = :d where id = :u"),
                             {"d": dept, "u": hurt.id})
    await db_session.flush()
    made = await hse.post("/api/v1/incidents", json={
        "form_kind": "medical", "title": "cut finger", "occurred_at": _at(2026, 11).isoformat(),
        "persons": [{"role": "injured", "person_name": hurt.full_name, "user_id": str(hurt.id)}]})
    assert made.status_code == 201, made.text
    incident = await db_session.get(Incident, uuid.UUID(made.json()["id"]))
    assert incident.department_id == dept
    person = (await db_session.execute(select(IncidentPerson).where(
        IncidentPerson.incident_id == incident.id))).scalar_one()
    assert person.department_id == dept


async def test_a_contractor_written_in_has_no_department_and_one_sent_is_kept(
        hse_manager, db_session):
    _, hse = hse_manager
    made = await hse.post("/api/v1/incidents", json={
        "form_kind": "medical", "title": "visitor slipped", "occurred_at": _at(2026, 11).isoformat(),
        "persons": [{"role": "injured", "person_name": "A Visitor", "external_company": "Acme"}]})
    assert made.status_code == 201, made.text
    assert (await db_session.get(Incident, uuid.UUID(made.json()["id"]))).department_id is None

    sent = (await db_session.execute(text(
        "insert into departments (id, code, name, is_active)"
        " values (gen_random_uuid(), :c, 'Engineering', true) returning id"),
        {"c": f"E{uuid.uuid4().hex[:4]}"})).scalar()
    await db_session.flush()
    made = await hse.post("/api/v1/incidents", json={
        "form_kind": "medical", "title": "pinched", "occurred_at": _at(2026, 11).isoformat(),
        "department_id": str(sent),
        "persons": [{"role": "injured", "person_name": "A Contractor", "department_id": str(sent)}]})
    assert (await db_session.get(Incident, uuid.UUID(made.json()["id"]))).department_id == sent


# ── 3. Injuries by the plant department where they happened ────────────────

async def test_injuries_by_plant_department_count_what_their_bars_open(hse_manager, db_session):
    _, hse = hse_manager
    y = 2043
    plant = await _plant(db_session)
    _incident(db_session, _at(y, 3), injury="first_aid", location_id=plant["meter"])   # Dryer
    _incident(db_session, _at(y, 4), injury="lost_time", location_id=plant["dryer"])   # Dryer
    _incident(db_session, _at(y, 5), injury="first_aid", location_id=plant["line"])    # Packaging
    _incident(db_session, _at(y, 5), injury="first_aid", location_id=plant["parking"])  # none
    _incident(db_session, _at(y, 6), injury="first_aid", location_id=plant["prod"])     # none: above
    _incident(db_session, _at(y, 6), injury="first_aid")                               # none: no place
    _incident(db_session, _at(y, 6), injury=None, location_id=plant["dryer"])          # nobody hurt
    _incident(db_session, _at(y, 6), injury="first_aid", location_id=plant["dryer"],
              status="draft")                                                       # a draft
    await db_session.flush()
    # ★ HSE's suspicion: the rename. A bar goes by the area, not its name.
    await db_session.execute(text("update locations set name = 'Packaging' where id = :i"),
                             {"i": plant["pack"]})
    await db_session.flush()

    d = (await hse.get("/api/v1/dashboard", params={"year": y})).json()
    rows = {r["label"]: r for r in d["injured_plant_departments"]}
    assert {k: r["count"] for k, r in rows.items()} == {
        "Dryer": 2, "Packaging": 1, "Not in a department": 3}

    base = {"injured_only": "true", "sent_only": "true",
            "occurred_from": f"{y}-01-01", "occurred_to": f"{y}-12-31"}
    for label, r in rows.items():
        extra = {"plant_department_id": r["id"]} if r["id"] else {"no_plant_department": "true"}
        listed = (await hse.get("/api/v1/incidents", params={**base, **extra})).json()
        assert len(listed) == r["count"], label
    # The filter narrows: without it, all six injuries of the year.
    assert len((await hse.get("/api/v1/incidents", params=base)).json()) == 6


# ── 7, 8. Food safety: open per band; near misses by department ─────────────

async def test_food_safety_open_per_band_and_by_department_open_what_they_count(
        hse_manager, db_session):
    _, hse = hse_manager
    y = 2044
    plant = await _plant(db_session)

    def fs(location_id, status="submitted"):
        return _incident(db_session, _at(y, 6), form="near_miss", kind="near_miss_food_safety",
                         status=status, location_id=location_id)
    a = fs(plant["meter"])                      # Dryer, critical, open
    b = fs(plant["dryer"], status="closed")     # Dryer, critical, closed
    c = fs(plant["dryer"])                      # Dryer, high
    e = fs(plant["line"], status="closed")      # Packaging, low, closed
    f = fs(None)                                # no place, medium
    fs(plant["dryer"])                          # not assessed
    _incident(db_session, _at(y, 6), form="near_miss", kind="near_miss",
              location_id=plant["dryer"])       # not food safety
    await db_session.flush()
    for inc, band in ((a, "critical"), (b, "critical"), (c, "high"), (e, "low"), (f, "medium")):
        db_session.add(FoodSafetyAssessment(
            id=uuid.uuid4(), incident_id=inc.id, probability=1, severity=1, detectability=1,
            rpn=1, band=band, assessed_at=_at(y, 6, 11)))
    await db_session.flush()

    d = (await hse.get("/api/v1/dashboard/food-safety", params={"year": y})).json()
    assert d["bands"] == {"critical": 2, "high": 1, "medium": 1, "low": 1}
    assert d["bands_open"] == {"critical": 1, "high": 1, "medium": 1, "low": 0}
    by = {r["label"]: r for r in d["by_department"]}
    assert set(by) == {"Dryer", "104 – Packaging", "Not in a department"}
    assert {k: by["Dryer"][k] for k in ("critical", "high", "medium", "low")} == \
        {"critical": 2, "high": 1, "medium": 0, "low": 0}
    assert by["Not in a department"]["medium"] == 1
    assert d["by_department"][-1]["id"] is None, "the bar with no department comes last"

    # Each number opens exactly those near misses in the risk register.
    period = {"occurred_from": f"{y}-01-01", "occurred_to": f"{y}-12-31"}
    for r in d["by_department"]:
        for band in ("critical", "high", "medium", "low"):
            extra = {"plant_department_id": r["id"]} if r["id"] else {"no_plant_department": "true"}
            got = (await hse.get("/api/v1/food-safety/register",
                                 params={**period, "band": band, **extra})).json()
            assert got["total"] == r[band], (r["label"], band)
    # Without the department, the band holds them all.
    assert (await hse.get("/api/v1/food-safety/register",
                          params={**period, "band": "critical"})).json()["total"] == 2


# ── 9. HSE 360: the investigations of every incident but food safety ───────

async def test_hse_360_investigations_leave_out_food_safety_and_open_what_they_count(
        hse_manager, db_session):
    _, hse = hse_manager
    y = 2045
    opened = _incident(db_session, _at(y, 2), injury="first_aid")
    signed = _incident(db_session, _at(y, 3), form="equipment", status="under_investigation")
    _incident(db_session, _at(y, 4), form="near_miss", kind="near_miss", status="closed")
    # A near miss with no type and no category is not food safety either.
    _incident(db_session, _at(y, 4), form="near_miss", status="submitted")
    _incident(db_session, _at(y, 5), form="near_miss", kind="near_miss_food_safety")      # food safety
    _incident(db_session, _at(y, 5), form="near_miss", kind="near_miss_food_safety",
              status="closed")                                                           # food safety
    _incident(db_session, _at(y, 5), injury="first_aid", status="draft")                 # a draft
    await db_session.flush()
    db_session.add(IncidentInvestigation(id=uuid.uuid4(), incident_id=signed.id,
                                         completed_at=_at(y, 3, 12)))
    await db_session.flush()

    d = (await hse.get("/api/v1/dashboard", params={"year": y})).json()
    assert d["investigations"] == {"open": 2, "under_investigation": 1, "closed": 1}
    fs = (await hse.get("/api/v1/dashboard/food-safety", params={"year": y})).json()
    assert fs["investigations"] == {"open": 1, "under_investigation": 0, "closed": 1}

    base = [("not_food_safety", "true"), ("sent_only", "true"),
            ("occurred_from", f"{y}-01-01"), ("occurred_to", f"{y}-12-31")]
    not_closed = base + [("status", s) for s in ("submitted", "under_investigation", "pending_closure")]
    got_open = (await hse.get("/api/v1/incidents", params=not_closed + [("investigation_signed", "false")])).json()
    got_under = (await hse.get("/api/v1/incidents", params=not_closed + [("investigation_signed", "true")])).json()
    got_closed = (await hse.get("/api/v1/incidents", params=base + [("status", "closed")])).json()
    assert (len(got_open), len(got_under), len(got_closed)) == (2, 1, 1)
    assert str(opened.id) in {i["id"] for i in got_open}
    # Without the filter the food safety ones are there too.
    everything = (await hse.get("/api/v1/incidents", params=base[1:])).json()
    assert len(everything) == 6


async def test_the_dashboard_layout_offers_the_new_panels(hse_manager):
    _, hse = hse_manager
    got = (await hse.get("/api/v1/dashboard/layout")).json()
    keys = [p["key"] for p in got["available"]]
    assert {"injured_plant_departments", "investigations", "injured_departments"} <= set(keys)


async def test_a_plant_department_chart_style_is_accepted_and_an_unknown_one_refused(hse_manager):
    _, hse = hse_manager
    ok = await hse.put("/api/v1/dashboard/settings",
                       json={"chart_styles": {"injured_plant_departments": "circle"}})
    assert ok.status_code == 200, ok.text
    assert ok.json()["chart_styles"]["injured_plant_departments"] == "circle"
    bad = await hse.put("/api/v1/dashboard/settings",
                        json={"chart_styles": {"injured_plant_departments": "body"}})
    assert bad.status_code == 422
