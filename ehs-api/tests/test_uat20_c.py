"""Round 21 (HSE's answers to round 20): the paper confined space and group
LOTO permits.

* c20-gas: "use CO under 25 ppm (O. Reg. 833) and LEL under 10% for every
  permit. all three initial readings … must be taken before entry. keep the
  120 minutes."
* c20-certs / c20-roles: the certificates each role needs; the department
  supervisor for awareness only; any number of rescuers; a rescuer replaced
  while the permit runs; contractors as workers and rescuers.
* c20-running: names only while draft or suspended (but the rescuer swap);
  a No on the last five closing questions stops the close; the 4-gas alarm
  needs a note only; rescuers are not logged as entrants.
* c20-other: the sign-off order.
* c20-loto: no building number, no date document number, no page numbers;
  the lock number at sign-on stays required.

Every refusal has its matching allowance beside it, so a rule that refused
everybody could not pass.
"""
import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.models.incident import Incident
from app.services import permit as rules
from app.services import permit_forms as forms
from tests.conftest import authed_client, make_token, make_user
from tests.test_permit_paper_forms import (  # noqa: F401 — fixtures
    CS, CS_BOXES, FA, GOOD_AIR, LOTO, SIG, _now, _person, _raise, _ready_cs, _ready_loto, _sign,
    crew, cs_type, loto_crew, loto_type,
)


# ── c20-gas ──────────────────────────────────────────────────────────────────

def test_the_limits_are_the_same_for_every_permit():
    """No hot-work 5% LEL variant: 9.9% passes and 10% fails whatever the job."""
    base = {"oxygen_pct": Decimal("20.9"), "h2s_ppm": Decimal("0"), "co_ppm": Decimal("0")}
    assert rules.assess_gas(**base, lel_pct=Decimal("5")).acceptable is True
    assert rules.assess_gas(**base, lel_pct=Decimal("9.9")).acceptable is True
    assert rules.assess_gas(**base, lel_pct=Decimal("10")).acceptable is False
    # ★ Round 22, HSE: "25 is a fail. 24.9 is a pass" (test_uat21_c).
    assert rules.assess_gas(**{**base, "co_ppm": Decimal("24.9")}, lel_pct=Decimal("0")).acceptable
    assert not rules.assess_gas(**{**base, "co_ppm": Decimal("25")}, lel_pct=Decimal("0")).acceptable
    assert not rules.assess_gas(**{**base, "co_ppm": Decimal("30")},
                                lel_pct=Decimal("0")).acceptable
    assert rules.GAS_READING_VALID_MINUTES == 120


def test_initial_readings_rule():
    now = _now()
    row = forms.GasRow
    ok = [row(p, now, True) for p in forms.INITIAL_GAS_PLACES]
    assert forms.initial_gas_problems(ok) == []
    missing = forms.initial_gas_problems(ok[:2])
    assert missing == ["No initial gas reading: After ventilation."]
    # A row read again counts by its latest reading.
    failed_then_passed = ok + [row("after_vent", now - timedelta(minutes=5), False, ("x",))]
    assert forms.initial_gas_problems(failed_then_passed) == []
    # "Before ventilation" only has to be taken: a failing one never blocks…
    bad_before = [r if r.place != "before_vent" else row("before_vent", now, False, ("CO 40",))
                  for r in ok]
    assert forms.initial_gas_problems(bad_before) == []
    # …but after ventilation must pass.
    bad_after = [r if r.place != "after_vent" else row("after_vent", now, False, ("CO 40",))
                 for r in ok]
    assert forms.initial_gas_problems(bad_after) == [
        "The initial gas reading 'After ventilation' failed: CO 40."]
    passed_then_failed = ok + [row("near", now + timedelta(minutes=1), False, ("CO high",))]
    assert forms.initial_gas_problems(passed_then_failed) == [
        "The initial gas reading 'Near the enclosed space' failed: CO high."]
    # Subsequent readings are not initial readings. ★ Round 22: only "after
    # ventilation" is required (test_uat21_c).
    assert forms.initial_gas_problems([row("subsequent", now, True)]) == [
        "No initial gas reading: After ventilation."]


async def _issue(client, pid):
    return await client.post(f"/api/v1/permits/{pid}/issue", json={})


async def _ready_without_gas(hse, cs_type, crew):
    """A complete permit with no gas readings yet."""
    pid = (await _raise(hse, cs_type, space_name="Silo 3"))["id"]
    assert (await hse.put(f"/api/v1/permits/{pid}/details", json=CS_BOXES)).status_code == 200
    for capacity, key in (("rescue_lead", "rescue_lead"), ("rescuer", "rescuer1"),
                          ("rescuer", "rescuer2"), ("first_aid", "first_aid"),
                          ("cs_supervisor", "cs_supervisor"),
                          ("dept_supervisor", "dept_supervisor"),
                          ("attendant", "attendant"), ("worker", "worker"),
                          ("gas_tester", "tester")):
        assert (await _sign(hse, pid, capacity, crew[key])).status_code == 201
    await hse.patch(f"/api/v1/permits/{pid}", json={"precautions_confirmed": {"sources": True}})
    return pid


async def test_all_three_initial_readings_before_going_live(hse_manager, cs_type, crew):
    _, hse = hse_manager
    pid = await _ready_without_gas(hse, cs_type, crew)
    for place in ("near", "before_vent"):
        assert (await hse.post(f"/api/v1/permits/{pid}/gas",
                               json={**GOOD_AIR, "place": place})).status_code == 201
    refused = await _issue(hse, pid)
    assert refused.status_code == 422 and "After ventilation" in refused.text
    assert (await hse.post(f"/api/v1/permits/{pid}/gas",
                           json={**GOOD_AIR, "place": "after_vent"})).status_code == 201
    live = await _issue(hse, pid)
    assert live.status_code == 200, live.text


async def test_a_failing_before_ventilation_reading_does_not_block(
        hse_manager, cs_type, crew):
    """The space as found may fail — that is why it is ventilated."""
    _, hse = hse_manager
    pid = await _ready_without_gas(hse, cs_type, crew)
    old = (_now() - timedelta(minutes=30)).isoformat()
    for place, co in (("near", 0), ("before_vent", 40)):
        await hse.post(f"/api/v1/permits/{pid}/gas",
                       json={**GOOD_AIR, "place": place, "co_ppm": co, "taken_at": old})
    await hse.post(f"/api/v1/permits/{pid}/gas", json={**GOOD_AIR, "place": "after_vent"})
    live = await _issue(hse, pid)
    assert live.status_code == 200, live.text


async def test_near_and_after_ventilation_must_pass(hse_manager, cs_type, crew):
    _, hse = hse_manager
    pid = await _ready_without_gas(hse, cs_type, crew)
    old = (_now() - timedelta(minutes=30)).isoformat()
    for place in ("near", "before_vent"):
        await hse.post(f"/api/v1/permits/{pid}/gas",
                       json={**GOOD_AIR, "place": place, "taken_at": old})
    await hse.post(f"/api/v1/permits/{pid}/gas", json={
        **GOOD_AIR, "place": "after_vent", "co_ppm": 40, "taken_at": old})
    # The latest reading overall passes, so only the initial-row rule refuses.
    await hse.post(f"/api/v1/permits/{pid}/gas", json={**GOOD_AIR, "place": "subsequent"})
    refused = await _issue(hse, pid)
    assert refused.status_code == 422 and "'After ventilation' failed" in refused.text
    # Read again and passing, the row counts.
    await hse.post(f"/api/v1/permits/{pid}/gas", json={**GOOD_AIR, "place": "after_vent"})
    assert (await _issue(hse, pid)).status_code == 200


async def test_the_120_minutes_count_from_the_latest_reading(hse_manager, cs_type, crew):
    _, hse = hse_manager
    pid = await _ready_without_gas(hse, cs_type, crew)
    old = (_now() - timedelta(minutes=180)).isoformat()
    for place in forms.INITIAL_GAS_PLACES:
        await hse.post(f"/api/v1/permits/{pid}/gas",
                       json={**GOOD_AIR, "place": place, "taken_at": old})
    refused = await _issue(hse, pid)
    assert refused.status_code == 422 and "120 minutes old" in refused.text
    # A fresh, passing subsequent reading describes the space now.
    await hse.post(f"/api/v1/permits/{pid}/gas", json={**GOOD_AIR, "place": "subsequent"})
    assert (await _issue(hse, pid)).status_code == 200


# ── c20-certs ────────────────────────────────────────────────────────────────

def test_the_certificates_each_role_needs():
    labels = {k: {forms.CERTS[c].label for c in forms.certs_for_cs_role(k)}
              for k in forms.SIGNOFF_ORDER}
    cs, loto, fa = "Confined Space", "Lockout/Tagout (LOTO)", "Standard First Aid and CPR Level C"
    assert labels == {
        "cs_supervisor": {cs, loto}, "dept_supervisor": set(), "first_aid": {fa, cs},
        "gas_tester": {cs}, "attendant": {cs, loto}, "rescue_lead": {cs}, "rescuer": {cs},
        "worker": {cs, loto},
    }


@pytest.mark.parametrize("role,refused_with,allowed_with", [
    ("rescuer", [LOTO], [CS]),
    ("rescue_lead", [LOTO], [CS]),
    ("worker", [CS], [CS, LOTO]),
    ("first_aid", [FA, LOTO], [FA, CS]),
    ("first_aid", [CS, LOTO, "First Aid"], [FA, CS]),
    ("dept_supervisor", None, []),
])
async def test_each_role_is_checked_for_its_own_certificates(
        hse_manager, cs_type, test_engine, db_session, role, refused_with, allowed_with):
    _, hse = hse_manager
    pid = (await _raise(hse, cs_type))["id"]
    if refused_with is not None:
        lacking = await _person(test_engine, db_session, *refused_with)
        got = await _sign(hse, pid, role, lacking)
        assert got.status_code == 422, got.text
    holder = await _person(test_engine, db_session, *allowed_with)
    got = await _sign(hse, pid, role, holder)
    assert got.status_code == 201, got.text


async def test_the_department_supervisor_is_picked_from_the_staff_list(
        hse_manager, cs_type, test_engine, db_session):
    _, hse = hse_manager
    pid = (await _raise(hse, cs_type))["id"]
    typed = await hse.post(f"/api/v1/permits/{pid}/signatures", json={
        "capacity": "dept_supervisor", "person_name": "Somebody", "signature": SIG})
    assert typed.status_code == 422
    tag = uuid.uuid4().hex[:6]
    nobody = await make_user(test_engine, full_name=f"Aware {tag}")
    offered = await hse.get("/api/v1/permit-staff",
                            params={"form": "cs", "capacity": "dept_supervisor", "search": tag})
    assert [p["full_name"] for p in offered.json()] == [f"Aware {tag}"]
    assert (await _sign(hse, pid, "dept_supervisor", nobody)).status_code == 201
    paper = (await hse.get(f"/api/v1/permits/{pid}/paper")).json()
    assert paper["roster"][0]["certs"] == []


# ── c20-roles ────────────────────────────────────────────────────────────────

async def test_the_attendant_may_hold_another_role_but_never_enters(
        hse_manager, cs_type, crew):
    _, hse = hse_manager
    pid = (await _raise(hse, cs_type))["id"]
    assert (await _sign(hse, pid, "attendant", crew["attendant"])).status_code == 201
    assert (await _sign(hse, pid, "rescuer", crew["attendant"])).status_code == 201
    assert (await _sign(hse, pid, "dept_supervisor", crew["attendant"])).status_code == 201
    refused = await _sign(hse, pid, "worker", crew["attendant"])
    assert refused.status_code == 409 and "never enters" in refused.text


async def test_more_than_three_rescuers(hse_manager, cs_type, test_engine, db_session):
    _, hse = hse_manager
    pid = (await _raise(hse, cs_type))["id"]
    for _ in range(5):
        person = await _person(test_engine, db_session, CS)
        assert (await _sign(hse, pid, "rescuer", person)).status_code == 201
    blockers = (await hse.get(f"/api/v1/permits/{pid}")).json()["blockers"]
    assert not any(b.startswith("Rescuer") for b in blockers)
    # One lead only, still.
    lead = await _person(test_engine, db_session, CS)
    assert (await _sign(hse, pid, "rescue_lead", lead)).status_code == 201
    other = await _person(test_engine, db_session, CS)
    assert (await _sign(hse, pid, "rescue_lead", other)).status_code == 409


def _contractor(capacity, name="Sam Contract", **extra):
    return {"capacity": capacity, "person_name": name, "external_company": "Acme Rescue",
            "signature": SIG, "contractor_training_seen": True,
            "contractor_training_note": "CS entry & rescue card, Acme, 2026-03", **extra}


async def test_a_contractor_is_named_as_a_worker_or_rescuer(
        hse_manager, cs_type, crew, test_engine, db_session):
    _, hse = hse_manager   # the HSE manager is the CS supervisor in `crew`
    pid = (await _raise(hse, cs_type))["id"]
    url = f"/api/v1/permits/{pid}/signatures"
    # The CS supervisor must be on the permit first: they confirm the training.
    early = await hse.post(url, json=_contractor("worker"))
    assert early.status_code == 403
    assert (await _sign(hse, pid, "cs_supervisor", crew["cs_supervisor"])).status_code == 201

    assert (await hse.post(url, json=_contractor("worker", contractor_training_note=""))
            ).status_code == 422
    assert (await hse.post(url, json=_contractor("worker", external_company=None))
            ).status_code == 422
    assert (await hse.post(url, json=_contractor("first_aid"))).status_code == 422
    # Another permit issuer, not the CS supervisor named, cannot attest.
    other = await make_user(test_engine, role="ehs_manager")
    async with authed_client(make_token(other.id, other.role), db_session) as c:
        assert (await c.post(url, json=_contractor("worker"))).status_code == 403

    worker = await hse.post(url, json=_contractor("worker"))
    assert worker.status_code == 201, worker.text
    rescuer = await hse.post(url, json=_contractor("rescuer", name="Rae Rescue"))
    assert rescuer.status_code == 201, rescuer.text
    line = next(r for r in (await hse.get(f"/api/v1/permits/{pid}/paper")).json()["roster"]
                if r["person_name"] == "Sam Contract")
    assert line["external_company"] == "Acme Rescue" and line["user_id"] is None
    seen = line["contractor_training"]
    assert seen["seen_by"] == crew["cs_supervisor"].full_name and "Acme" in seen["note"]
    assert set(seen["certs"]) == {"Confined Space", "Lockout/Tagout (LOTO)"}
    blockers = " ".join((await hse.get(f"/api/v1/permits/{pid}")).json()["blockers"])
    assert "Sam Contract" not in blockers and "Rae Rescue" not in blockers


async def test_a_contractor_worker_enters_and_leaves(hse_manager, cs_type, crew):
    _, hse = hse_manager
    pid = await _ready_cs(hse, cs_type, crew)
    line = (await hse.post(f"/api/v1/permits/{pid}/signatures",
                           json=_contractor("worker"))).json()
    assert (await _issue(hse, pid)).status_code == 200
    went_in = await hse.post(f"/api/v1/permits/{pid}/entries",
                             json={"signature_id": line["id"], "lock_applied": True})
    assert went_in.status_code == 201, went_in.text
    assert went_in.json()["person_name"] == "Sam Contract"
    again = await hse.post(f"/api/v1/permits/{pid}/entries",
                           json={"signature_id": line["id"], "lock_applied": True})
    assert again.status_code == 409
    assert (await hse.post(f"/api/v1/permits/{pid}/entries/{went_in.json()['id']}/out",
                           json={})).status_code == 200


# ── The rescuer swap, while live ────────────────────────────────────────────

async def test_a_rescuer_is_replaced_while_the_permit_is_live(
        hse_manager, cs_type, crew, test_engine, db_session):
    _, hse = hse_manager
    pid = await _ready_cs(hse, cs_type, crew)
    assert (await _issue(hse, pid)).status_code == 200
    roster = (await hse.get(f"/api/v1/permits/{pid}/paper")).json()["roster"]
    leaving = next(r for r in roster if r["user_id"] == str(crew["rescuer1"].id))
    worker_line = next(r for r in roster if r["capacity"] == "worker")
    url = f"/api/v1/permits/{pid}/signatures/{leaving['id']}/replace"

    # ★ c20-running: names are still added only while draft or suspended…
    newcomer = await _person(test_engine, db_session, CS)
    assert (await _sign(hse, pid, "rescuer", newcomer)).status_code == 409
    # …and the swap is the exception, for a rescuer only, and checked.
    body = {"user_id": str(newcomer.id), "person_name": newcomer.full_name, "signature": SIG}
    refused = await hse.post(f"/api/v1/permits/{pid}/signatures/{worker_line['id']}/replace",
                             json=body)
    assert refused.status_code == 422
    untrained = await _person(test_engine, db_session, LOTO)
    refused = await hse.post(url, json={**body, "user_id": str(untrained.id),
                                        "person_name": untrained.full_name})
    assert refused.status_code == 422
    # A refused swap leaves the one who was there on the team.
    roster = (await hse.get(f"/api/v1/permits/{pid}/paper")).json()["roster"]
    assert next(r for r in roster if r["id"] == leaving["id"])["replaced_at"] is None
    async with authed_client(make_token(crew["worker"].id, "requester"), db_session) as w:
        assert (await w.post(url, json=body)).status_code == 403

    came = await hse.post(url, json=body)
    assert came.status_code == 201, came.text
    assert came.json()["replaces_id"] == leaving["id"]
    roster = (await hse.get(f"/api/v1/permits/{pid}/paper")).json()["roster"]
    left = next(r for r in roster if r["id"] == leaving["id"])
    assert left["replaced_at"] is not None
    active = [r for r in roster if r["capacity"] == "rescuer" and r["replaced_at"] is None]
    assert {r["person_name"] for r in active} == {crew["rescuer2"].full_name, newcomer.full_name}
    assert (await hse.get(f"/api/v1/permits/{pid}")).json()["status"] == "issued"
    assert (await hse.post(url, json=body)).status_code == 409   # already left

    # A contractor may take a rescuer's place too, confirmed by the CS supervisor.
    second = next(r for r in active if r["person_name"] == crew["rescuer2"].full_name)
    swap = await hse.post(f"/api/v1/permits/{pid}/signatures/{second['id']}/replace",
                          json=_contractor("rescuer", name="Rae Rescue"))
    assert swap.status_code == 201, swap.text
    assert swap.json()["contractor_training"]["seen_by"] == crew["cs_supervisor"].full_name


async def test_no_swap_on_a_closed_permit(hse_manager, cs_type, crew, test_engine, db_session):
    _, hse = hse_manager
    pid = await _ready_cs(hse, cs_type, crew)
    assert (await _issue(hse, pid)).status_code == 200
    roster = (await hse.get(f"/api/v1/permits/{pid}/paper")).json()["roster"]
    lead = next(r for r in roster if r["capacity"] == "rescue_lead")
    newcomer = await _person(test_engine, db_session, CS)
    body = {"user_id": str(newcomer.id), "person_name": newcomer.full_name, "signature": SIG}
    closed = await hse.post(f"/api/v1/permits/{pid}/close", json=_close(crew))
    assert closed.status_code == 200, closed.text
    assert (await hse.post(f"/api/v1/permits/{pid}/signatures/{lead['id']}/replace",
                           json=body)).status_code == 409


# ── c20-running ──────────────────────────────────────────────────────────────

def _close(crew, **answers):
    return {"closeout_note": "Done", "signature": {
        "capacity": "cs_supervisor", "user_id": str(crew["cs_supervisor"].id),
        "person_name": crew["cs_supervisor"].full_name, "signature": SIG},
        "closing": {"gas_alarm": "no", "barriers_reinstalled": "yes", "feeds_reconnected": "na",
                    "loto_removed": "yes", "crew_accounted": "yes", "equipment_removed": "yes",
                    "work_completed_at": _now().isoformat(), **answers}}


async def test_a_no_on_any_of_the_last_five_stops_the_close(hse_manager, cs_type, crew):
    """★ Round 22: except questions 2 and 3, where a No is accepted
    (test_uat21_c)."""
    _, hse = hse_manager
    pid = await _ready_cs(hse, cs_type, crew)
    assert (await _issue(hse, pid)).status_code == 200
    for key, _label in forms.CLOSING_CHECKS[1:]:
        if key in forms.CLOSING_NO_ACCEPTED:
            continue
        got = await hse.post(f"/api/v1/permits/{pid}/close", json=_close(crew, **{key: "no"}))
        assert got.status_code == 422, key
    assert (await hse.post(f"/api/v1/permits/{pid}/close", json=_close(crew))).status_code == 200


async def test_the_gas_alarm_needs_a_note_and_raises_no_incident(
        hse_manager, cs_type, crew, db_session):
    _, hse = hse_manager
    pid = await _ready_cs(hse, cs_type, crew)
    assert (await _issue(hse, pid)).status_code == 200
    before = (await db_session.execute(select(func.count()).select_from(Incident))).scalar()
    refused = await hse.post(f"/api/v1/permits/{pid}/close", json=_close(crew, gas_alarm="yes"))
    assert refused.status_code == 422 and "4 gas alarm" in refused.text
    done = await hse.post(f"/api/v1/permits/{pid}/close", json=_close(
        crew, gas_alarm="yes", gas_alarm_note="Alarm at 10:12, crew out, re-ventilated"))
    assert done.status_code == 200, done.text
    after = (await db_session.execute(select(func.count()).select_from(Incident))).scalar()
    assert after == before


async def test_a_rescuer_is_not_logged_as_an_entrant(hse_manager, cs_type, crew):
    _, hse = hse_manager
    pid = await _ready_cs(hse, cs_type, crew)
    assert (await _issue(hse, pid)).status_code == 200
    roster = (await hse.get(f"/api/v1/permits/{pid}/paper")).json()["roster"]
    rescuer = next(r for r in roster if r["capacity"] == "rescuer")
    worker = next(r for r in roster if r["capacity"] == "worker")
    assert (await hse.post(f"/api/v1/permits/{pid}/entries", json={
        "signature_id": rescuer["id"], "lock_applied": True})).status_code == 422
    assert (await hse.post(f"/api/v1/permits/{pid}/entries", json={
        "signature_id": worker["id"], "lock_applied": True})).status_code == 201


# ── c20-other: the sign-off order ───────────────────────────────────────────

async def test_the_signoff_order(hse_manager):
    _, hse = hse_manager
    roles = (await hse.get("/api/v1/permit-forms")).json()["cs"]["roles"]
    assert [r["key"] for r in roles] == [
        "cs_supervisor", "dept_supervisor", "first_aid", "gas_tester", "attendant",
        "rescue_lead", "rescuer", "worker"]
    by_key = {r["key"]: r for r in roles}
    assert by_key["rescuer"]["max"] is None and by_key["rescuer"]["min"] == 2
    assert by_key["rescuer"]["contractor"] and by_key["worker"]["contractor"]
    assert not by_key["first_aid"]["contractor"]
    assert by_key["rescuer"]["replaceable"] and not by_key["worker"]["replaceable"]
    assert by_key["dept_supervisor"]["certs"] == []


# ── c20-loto ─────────────────────────────────────────────────────────────────

async def test_the_lock_number_is_required_at_sign_on(hse_manager, loto_type, loto_crew):
    _, hse = hse_manager
    permit, _ids = await _ready_loto(hse, loto_type, loto_crew)
    pid = permit["id"]
    assert (await _issue(hse, pid)).status_code == 200
    body = {"user_id": str(loto_crew["w1"].id), "signature": SIG, "verified_initials": "W1"}
    assert (await hse.post(f"/api/v1/permits/{pid}/loto-workers",
                           json={**body, "lock_no": ""})).status_code == 422
    assert (await hse.post(f"/api/v1/permits/{pid}/loto-workers", json=body)).status_code == 422
    assert (await hse.post(f"/api/v1/permits/{pid}/loto-workers",
                           json={**body, "lock_no": "P1"})).status_code == 201


async def test_a_building_number_is_neither_asked_nor_kept(hse_manager, loto_type):
    _, hse = hse_manager
    permit = await _raise(hse, loto_type)
    assert permit["blockers"] and not any("building" in b.lower() or "document number" in b
                                          for b in permit["blockers"])
    got = await hse.put(f"/api/v1/permits/{permit['id']}/details", json={"building_number": "103"})
    assert got.status_code == 200
    assert "building_number" not in got.json()["details"]
