"""UAT 22 → round 23 (agent A): the dashboards.

The corner numbers open only what they count; the near misses closed each
month; the hazard charts (by "judged on", created and eliminated, not
eliminated any year); the Annual Corrective Action Closure Rate in DART's
place; the food safety near misses outstanding; and the panel library.

Each dashboard test works in a year nothing else writes to, so a figure is
exactly what the test made — and the list it opens has to say the same.
"""
import uuid
from datetime import date, datetime, time, timedelta

import pytest

from app.models.action import Action
from app.models.change_log import ChangeLogEntry
from app.models.food_safety import FoodSafetyAssessment
from app.models.hazard import Hazard
from app.models.incident import Incident
from app.models.risk import RiskAssessment
from app.services import statutory


@pytest.fixture(autouse=True)
async def _config(db_session):
    from app.models.config import EhsConfig
    if await db_session.get(EhsConfig, 1) is None:
        db_session.add(EhsConfig(id=1))
        await db_session.commit()


def _at(y: int, m: int, d: int = 10, h: int = 12) -> datetime:
    return datetime.combine(date(y, m, d), time(h), tzinfo=statutory.ONTARIO)


def _incident(db, when, *, form="medical", kind=None, injury=None, status="submitted",
              closed=None, mol=False) -> Incident:
    i = Incident(id=uuid.uuid4(), incident_no=f"INC-T-{uuid.uuid4().hex[:8]}", form_kind=form,
                 title="t", status=status, occurred_at=when, injury_class=injury,
                 extra={"incident_type": kind} if kind else {}, submitted_at=when,
                 closed_at=closed, mol_reportable=mol)
    db.add(i)
    return i


def _hazard(db, *, created, status="open", judged_on=None) -> Hazard:
    h = Hazard(id=uuid.uuid4(), hazard_no=f"HZ-T-{uuid.uuid4().hex[:8]}", title="h",
               status=status, created_at=created)
    db.add(h)
    return h


async def _judged(db, hazard: Hazard, judged_on: str) -> None:
    """Its current risk assessment, judged on `judged_on`."""
    r = RiskAssessment(id=uuid.uuid4(), source_type="hazard", source_id=hazard.id,
                       consequence_type=judged_on, likelihood_code="A", severity_level=1,
                       rating="low", assessed_at=hazard.created_at)
    db.add(r)
    await db.flush()
    hazard.risk_assessment_id = r.id
    hazard.current_rating = "low"
    await db.flush()


def _eliminated_at(db, hazard: Hazard, when: datetime) -> None:
    db.add(ChangeLogEntry(id=uuid.uuid4(), table_name="ehs_hazards", row_id=str(hazard.id),
                          row_ref=hazard.hazard_no, action="update", field="status",
                          old_value="open", new_value="eliminated", changed_at=when))


def _action(db, *, created, status="open", closed=None) -> Action:
    a = Action(id=uuid.uuid4(), action_no=f"ACT-T-{uuid.uuid4().hex[:8]}", source_type="incident",
               source_id=uuid.uuid4(), title="x", status=status, due_date=created.date(),
               created_at=created, closed_at=closed)
    db.add(a)
    return a


async def _register(client, **params) -> dict:
    got = await client.get("/api/v1/hazards/register", params={"limit": 200, **params})
    assert got.status_code == 200, got.text
    return got.json()


# ── 8. Hazards by what they were judged on ─────────────────────────────────

async def test_judged_on_slices_count_the_year_and_open_the_same_hazards(hse_manager, db_session):
    _, hse = hse_manager
    y = 2061
    for created, status, judged in ((_at(y, 2), "open", "downtime"),
                                    (_at(y, 3), "eliminated", "downtime"),
                                    (_at(y, 4), "closed", "people"),
                                    (_at(y, 5), "open", None),                     # not assessed
                                    (_at(y - 1, 12, 31, 20), "open", "people")):   # 31 Dec, 8pm: last year
        h = _hazard(db_session, created=created, status=status)
        await db_session.flush()
        if judged:
            await _judged(db_session, h, judged)

    d = (await hse.get("/api/v1/dashboard", params={"year": y})).json()
    slices = {r["id"]: r for r in d["hazards_judged_on"]}
    assert {k: r["count"] for k, r in slices.items()} == {"downtime": 2, "people": 1, "none": 1}
    assert slices["downtime"]["label"] == "Unplanned downtime"
    assert slices["none"]["label"] == "Not assessed yet"
    assert d["hazards_judged_on"][-1]["id"] == "none", "not assessed is the last slice"

    for code, row in slices.items():
        reg = await _register(hse, judged_on=code, recorded_from=f"{y}-01-01", recorded_to=f"{y}-12-31")
        assert reg["total"] == row["count"], code


async def test_judged_on_narrows_the_register_and_without_it_every_hazard_is_listed(
        hse_manager, db_session):
    """The refusal and its pair: judged on downtime leaves the people one out;
    asked for people, it is the one listed."""
    _, hse = hse_manager
    y = 2062
    down = _hazard(db_session, created=_at(y, 2))
    people = _hazard(db_session, created=_at(y, 2))
    await db_session.flush()
    await _judged(db_session, down, "downtime")
    await _judged(db_session, people, "people")
    span = {"recorded_from": f"{y}-01-01", "recorded_to": f"{y}-12-31"}
    got = {h["id"] for h in (await _register(hse, judged_on="downtime", **span))["items"]}
    assert got == {str(down.id)}
    got = {h["id"] for h in (await _register(hse, judged_on="people", **span))["items"]}
    assert got == {str(people.id)}
    assert (await _register(hse, **span))["total"] == 2


# ── 9. Hazards created and eliminated each month ───────────────────────────

async def test_created_and_eliminated_bars_open_the_hazards_they_count(hse_manager, db_session):
    _, hse = hse_manager
    y = 2063
    _hazard(db_session, created=_at(y, 3, 2))
    a = _hazard(db_session, created=_at(y, 3, 5), status="eliminated")
    b = _hazard(db_session, created=_at(y, 1, 5), status="eliminated")
    back = _hazard(db_session, created=_at(y, 1, 6), status="open")   # eliminated, then taken back
    await db_session.flush()
    _eliminated_at(db_session, a, _at(y, 4, 30, 22))                  # 30 April, 10pm here
    _eliminated_at(db_session, b, _at(y, 3, 1))
    _eliminated_at(db_session, b, _at(y, 4, 2))                       # the last one counts
    _eliminated_at(db_session, back, _at(y, 4, 3))
    await db_session.flush()

    d = (await hse.get("/api/v1/dashboard", params={"year": y})).json()
    months = d["hazards_by_month"]
    assert [m["created"] for m in months[:4]] == [2, 0, 2, 0]
    assert [m["eliminated"] for m in months[:5]] == [0, 0, 0, 2, 0]

    april = await _register(hse, eliminated_from=f"{y}-04-01", eliminated_to=f"{y}-04-30")
    assert {h["id"] for h in april["items"]} == {str(a.id), str(b.id)}
    assert april["total"] == months[3]["eliminated"]
    # March: b's earlier elimination is not when it was eliminated.
    assert (await _register(hse, eliminated_from=f"{y}-03-01", eliminated_to=f"{y}-03-31"))["total"] == 0
    march = await _register(hse, recorded_from=f"{y}-03-01", recorded_to=f"{y}-03-31")
    assert march["total"] == months[2]["created"]


async def test_not_eliminated_counts_every_year_and_opens_the_same(hse_manager, db_session):
    _, hse = hse_manager
    before = (await hse.get("/api/v1/dashboard")).json()["hazards_not_eliminated"]
    kept = [_hazard(db_session, created=_at(2064, 1), status=s) for s in ("open", "controlled", "closed")]
    gone = _hazard(db_session, created=_at(2064, 1), status="eliminated")
    await db_session.flush()
    d = (await hse.get("/api/v1/dashboard")).json()
    assert d["hazards_not_eliminated"] == before + 3
    reg = await _register(hse, not_eliminated="true")
    assert reg["total"] == d["hazards_not_eliminated"]
    listed = {h["id"] for h in (await _register(hse, not_eliminated="true", search="HZ-T-"))["items"]}
    assert {str(h.id) for h in kept} <= listed, "open, controlled and closed are listed"
    assert str(gone.id) not in listed, "an eliminated one is not"


# ── 6. Near misses closed each month ───────────────────────────────────────

async def test_near_misses_closed_bar_counts_by_the_close_and_opens_the_same(hse_manager, db_session):
    _, hse = hse_manager
    y = 2065
    _incident(db_session, _at(y, 2), form="near_miss", status="closed", closed=_at(y, 3, 4))
    _incident(db_session, _at(y, 3), form="near_miss", status="closed", closed=_at(y, 3, 31, 22))
    _incident(db_session, _at(y, 3), form="near_miss", status="submitted")
    _incident(db_session, _at(y, 3), form="medical", injury="first_aid", status="closed", closed=_at(y, 3, 5))
    await db_session.flush()

    d = (await hse.get("/api/v1/dashboard", params={"year": y})).json()
    march = d["near_misses"][2]
    assert (march["this_year"], march["closed"]) == (2, 2)
    assert d["near_misses"][1]["closed"] == 0
    got = await hse.get("/api/v1/reports/records", params=[
        ("entity", "near_miss_closed"), ("filter", f"month:{y}-03")])
    assert got.status_code == 200, got.text
    assert got.json()["total"] == march["closed"]


# ── 11. Annual Corrective Action Closure Rate ──────────────────────────────

async def test_closure_rate_is_closed_over_raised_in_the_year_without_the_cancelled(
        hse_manager, db_session):
    _, hse = hse_manager
    y = 2066
    _action(db_session, created=_at(y, 2), status="closed", closed=_at(y + 1, 1, 5))
    _action(db_session, created=_at(y, 3), status="closed", closed=_at(y, 4))
    _action(db_session, created=_at(y, 4), status="pending_verification")
    _action(db_session, created=_at(y, 5))
    _action(db_session, created=_at(y, 6), status="cancelled")
    _action(db_session, created=_at(y - 1, 12, 31, 20), status="closed", closed=_at(y, 1, 2))  # last year's
    await db_session.flush()

    h = (await hse.get("/api/v1/dashboard", params={"year": y})).json()["headline"]
    assert (h["capa_closed"], h["capa_total"], h["capa_closure_rate"]) == (2, 4, 50.0)

    async def total(*filters):
        got = await hse.get("/api/v1/reports/records", params=[
            ("entity", "action_counted"), ("filter", f"year:{y}"), *(("filter", f) for f in filters)])
        assert got.status_code == 200, got.text
        return got.json()["total"]
    assert await total() == h["capa_total"]
    assert await total("status:closed") == h["capa_closed"]


async def test_closure_rate_is_none_for_a_year_with_no_actions_and_dart_is_still_worked_out(
        hse_manager, db_session):
    _, hse = hse_manager
    y = 2067
    _incident(db_session, _at(y, 2), injury="medical_aid")
    _incident(db_session, _at(y, 2), injury="lost_time")
    _incident(db_session, _at(y, 2), injury="first_aid", mol=True)
    _incident(db_session, _at(y, 2), injury="first_aid")
    await db_session.flush()
    h = (await hse.get("/api/v1/dashboard", params={"year": y, "hours_worked": 200000})).json()["headline"]
    assert (h["capa_total"], h["capa_closure_rate"]) == (0, None)
    # Recordable counts the first aid reported to the Ministry; DART does not.
    assert (h["recordable"], h["dart"]) == (3, 2)
    assert (h["rir"], h["dart_rate"]) == (3.0, 2.0)


# ── 7 and 1. Food safety: outstanding, and the corner opens the open ones ──

async def test_food_safety_outstanding_counts_any_year_not_closed(hse_manager, db_session):
    _, hse = hse_manager
    before = (await hse.get("/api/v1/dashboard/food-safety")).json()["outstanding"]
    _incident(db_session, _at(2050, 1), form="near_miss", kind="near_miss_food_safety")
    _incident(db_session, _at(2050, 1), form="near_miss", kind="near_miss_food_safety", status="closed")
    _incident(db_session, _at(2050, 1), form="near_miss", kind="near_miss_food_safety", status="draft")
    _incident(db_session, _at(2050, 1), form="near_miss")                   # not food safety
    await db_session.flush()
    assert (await hse.get("/api/v1/dashboard/food-safety")).json()["outstanding"] == before + 1


async def test_a_risk_box_corner_opens_only_the_open_ones_and_the_box_all(hse_manager, db_session):
    _, hse = hse_manager
    y = 2068
    made = []
    for status in ("submitted", "under_investigation", "closed"):
        inc = _incident(db_session, _at(y, 6), form="near_miss", kind="near_miss_food_safety", status=status)
        made.append(inc)
    await db_session.flush()
    for inc in made:
        db_session.add(FoodSafetyAssessment(
            id=uuid.uuid4(), incident_id=inc.id, probability=1, severity=1, detectability=1,
            rpn=1, band="high", assessed_at=_at(y, 6, 11)))
    await db_session.flush()

    d = (await hse.get("/api/v1/dashboard/food-safety", params={"year": y})).json()
    assert (d["bands"]["high"], d["bands_open"]["high"]) == (3, 2)
    span = {"band": "high", "occurred_from": f"{y}-01-01", "occurred_to": f"{y}-12-31"}
    corner = (await hse.get("/api/v1/food-safety/register", params={**span, "open_only": "true"})).json()
    assert corner["total"] == d["bands_open"]["high"]
    assert str(made[2].id) not in {r["incident_id"] for r in corner["items"]}, "the closed one is refused"
    box = (await hse.get("/api/v1/food-safety/register", params=span)).json()
    assert box["total"] == d["bands"]["high"]
    assert str(made[2].id) in {r["incident_id"] for r in box["items"]}, "and listed without open_only"


# ── 1. Corner numbers: this month's figures open this month's records ──────

async def test_this_months_near_miss_corner_matches_the_register(hse_manager, db_session):
    """The near misses corner counts this month's near misses by when they
    happened, drafts out — the register narrowed to the month says the same."""
    from app.services.day_range import plant_today
    _, hse = hse_manager
    today = plant_today()
    _incident(db_session, _at(today.year, today.month, 1), form="near_miss")
    _incident(db_session, _at(today.year, today.month, 1), form="near_miss", status="draft")
    await db_session.flush()
    d = (await hse.get("/api/v1/dashboard")).json()
    last = (date(today.year, today.month, 28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    rows = (await hse.get("/api/v1/incidents", params=[
        ("form_kind", "near_miss"), ("sent_only", "true"), ("limit", "200"),
        ("occurred_from", f"{today:%Y-%m}-01"), ("occurred_to", last.isoformat())])).json()
    assert len(rows) == d["month_change"]["this"]["near_misses"]


# ── The panel library ──────────────────────────────────────────────────────

async def test_the_layout_offers_the_hazard_charts_and_the_new_wording(hse_manager):
    _, hse = hse_manager
    got = (await hse.get("/api/v1/dashboard/layout")).json()
    labels = {p["key"]: p["label"] for p in got["available"]}
    assert {"hazards_judged_on", "hazards_by_month"} <= set(labels)
    assert labels["capa"] == "Corrective actions raised and implemented"
    assert {"hazards_judged_on", "hazards_by_month"} <= set(got["panels"])


async def test_a_saved_layout_gets_the_new_panels_appended(hse_manager, db_session):
    from app.api.v1.dashboard import DEFAULT_PANELS
    me, hse = hse_manager
    old_library = [k for k in DEFAULT_PANELS if k not in ("hazards_judged_on", "hazards_by_month")]
    saved = await hse.put("/api/v1/dashboard/layout", json={"panels": ["capa", "injuries_by_month"]})
    assert saved.status_code == 200
    # As if saved before this round: the library then did not have them.
    from sqlalchemy import text
    await db_session.execute(text(
        "update ehs_dashboard_layouts set known = cast(:k as jsonb) where user_id = :u"),
        {"k": __import__("json").dumps(old_library), "u": me.id})
    await db_session.flush()
    got = (await hse.get("/api/v1/dashboard/layout")).json()["panels"]
    assert got[:2] == ["capa", "injuries_by_month"]
    assert set(got[2:]) == {"hazards_judged_on", "hazards_by_month"}
