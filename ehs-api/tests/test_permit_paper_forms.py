"""Round 20: HSE's paper confined space (HSE-CS001) and group LOTO
(ENG-F600.01 / ENG-F601.01) permits.

What HSE said, and what each test holds the system to:
* "at least 2 rescuers + a rescue team lead + CS supervisor + first aid
  attendant" before "CS supervisor makes the permit live";
* "An entrant cannot be the first aider." "Attendant never enters.";
* the certificates per role (as changed in round 21, see test_uat20_c.py);
  "Staff picker limited to certified people";
* each entry and exit is its own row and who is inside now is shown;
* LOTO removal in reverse order; "If no one is signed on, the LOTO is not
  valid"; a continuation is linked to its master (round 21: no building or
  date document number, no page numbers).
"""
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest

from app.models.permit import PermitType
from app.models.training import TrainingRecord
from app.services import permit_forms as forms
from tests.conftest import authed_client, make_token, make_user

SIG = "data:image/png;base64,iVBORw0KGgo="
CS = "Confined Space"
LOTO = "Lock Out Tag Out (LOTO)"
FA = "Standard First Aid and CPR Level C"
GOOD_AIR = {"oxygen_pct": 20.9, "lel_pct": 0, "h2s_ppm": 0, "co_ppm": 0,
            "place": "near", "initials": "GT"}


def _now():
    return datetime.now(timezone.utc)


# ── Pure rules ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name,key,ok", [
    ("Confined Space", "confined_space", True),
    ("Confined space entry (refresher)", "confined_space", True),
    ("Space heater safety", "confined_space", False),
    ("Standard First Aid and CPR Level C", "first_aid_cpr_c", True),
    # ★ The plain course is not what HSE asked of the first aid attendant.
    ("First Aid", "first_aid_cpr_c", False),
    ("Emergency First Aid and CPR Level A", "first_aid_cpr_c", False),
    ("Lock Out Tag Out (LOTO)", "loto", True),
    ("Lockout Tagout", "loto", True),
    ("Lockout/Tagout", "loto", True),
    ("Good Manufacturing Processes (GMP)", "loto", False),
    ("Slotting", "loto", False),
])
def test_certificate_names(name, key, ok):
    assert forms.name_meets(key, name) is ok


def test_roster_rules():
    line = forms.RosterLine
    full = [line("rescue_lead", "1", "A", True), line("rescuer", "2", "B", True),
            line("rescuer", "3", "C", True), line("first_aid", "4", "D", True),
            line("cs_supervisor", "5", "E", True), line("dept_supervisor", "6", "F", True),
            line("attendant", "7", "G", True), line("worker", "8", "H", True)]
    assert forms.cs_roster_problems(full) == []
    one_rescuer = [x for x in full if x.name != "C"]
    assert any("Rescuer: 2 needed, 1 named" in p for p in forms.cs_roster_problems(one_rescuer))
    first_aider_enters = full + [line("worker", "4", "D", True)]
    assert any("first aid" in p for p in forms.cs_roster_problems(first_aider_enters))
    attendant_enters = full + [line("worker", "7", "G", True)]
    assert any("attendant does not enter" in p for p in forms.cs_roster_problems(attendant_enters))
    # One person may hold several roles otherwise (HSE).
    assert forms.cs_roster_problems(full + [line("rescuer", "5", "E", True)]) == []


# ── Fixtures ────────────────────────────────────────────────────────────────

async def _type(db, code, *, gas):
    row = PermitType(id=uuid.uuid4(), code=code, name=code.title(), precautions=[
        {"key": "sources", "label": "All energy sources identified"}],
        requires_gas_test=gas, required_signatures=["issuer", "receiver", "attendant"],
        max_duration_hours=168)
    db.add(row)
    await db.commit()
    return row


async def _cert(db, user, label, *, expires=365):
    db.add(TrainingRecord(id=uuid.uuid4(), user_id=user.id, user_name=user.full_name,
                          course_label=label, completed_on=date.today() - timedelta(days=30),
                          expires_on=date.today() + timedelta(days=expires)))
    await db.commit()


async def _person(test_engine, db, *labels, role="requester"):
    user = await make_user(test_engine, role=role)
    for label in labels:
        await _cert(db, user, label)
    return user


async def _raise(client, kind, **extra):
    got = await client.post("/api/v1/permits", json={
        "type_id": str(kind.id), "work_description": "Clean the silo",
        "valid_from": (_now() - timedelta(minutes=5)).isoformat(),
        "valid_to": (_now() + timedelta(hours=6)).isoformat(), **extra})
    assert got.status_code == 201, got.text
    return got.json()


async def _sign(client, pid, capacity, user):
    return await client.post(f"/api/v1/permits/{pid}/signatures", json={
        "capacity": capacity, "user_id": str(user.id), "person_name": user.full_name,
        "signature": SIG})


CS_BOXES = {
    "space_name": "Silo 3", "ventilation": "mechanical", "periodic_detection": True,
    "detection_interval_min": 30, "entrant_wears_detector": True, "calibration_days": 40,
    "oxygen_monitor_no": "4",
    "training": {k: True for k, _ in forms.TRAINING_CHECKS},
    "risk_items": ["spotter", "mech_vent"], "hazards": ["atmospheric"],
    "ppe": ["head", "gas_detector"],
    "rescue_method": {"non_entry_retrieval": "yes", "rescue_staff_onsite": "yes"},
    "attendant_requirement": {"trained_non_entry": "yes", "summon_rescue": "yes"},
    "entrant_comm": ["radio"], "entry_watch": ["visual"], "backup_comm": ["radio_ch1"],
}


@pytest.fixture
async def cs_type(db_session):
    return await _type(db_session, "CONFINED_SPACE", gas=True)


@pytest.fixture
async def loto_type(db_session):
    return await _type(db_session, "LOTO", gas=False)


@pytest.fixture
async def crew(test_engine, db_session, hse_manager):
    """A full, certified crew. The HSE manager is the CS supervisor, so the
    same session can make the permit live."""
    sup, _ = hse_manager
    for label in (CS, LOTO):
        await _cert(db_session, sup, label)
    people = {"cs_supervisor": sup}
    for role in ("rescue_lead", "rescuer1", "rescuer2", "dept_supervisor", "attendant",
                 "worker", "tester"):
        people[role] = await _person(test_engine, db_session, CS, LOTO)
    people["first_aid"] = await _person(test_engine, db_session, CS, LOTO, FA)
    return people


async def _ready_cs(hse, cs_type, crew):
    permit = await _raise(hse, cs_type, space_name="Silo 3")
    pid = permit["id"]
    assert (await hse.put(f"/api/v1/permits/{pid}/details", json=CS_BOXES)).status_code == 200
    for capacity, key in (("rescue_lead", "rescue_lead"), ("rescuer", "rescuer1"),
                          ("rescuer", "rescuer2"), ("first_aid", "first_aid"),
                          ("cs_supervisor", "cs_supervisor"),
                          ("dept_supervisor", "dept_supervisor"),
                          ("attendant", "attendant"), ("worker", "worker"),
                          ("gas_tester", "tester")):
        got = await _sign(hse, pid, capacity, crew[key])
        assert got.status_code == 201, got.text
    # ★ Round 21: all three initial readings before entry.
    for place in forms.INITIAL_GAS_PLACES:
        got = await hse.post(f"/api/v1/permits/{pid}/gas", json={**GOOD_AIR, "place": place})
        assert got.status_code == 201, got.text
    await hse.patch(f"/api/v1/permits/{pid}", json={"precautions_confirmed": {"sources": True}})
    return pid


# ── Confined space ──────────────────────────────────────────────────────────

async def test_a_confined_space_permit_follows_the_paper(hse_manager, cs_type):
    _, hse = hse_manager
    permit = await _raise(hse, cs_type, space_name="Silo 3")
    assert permit["details"]["form"] == forms.FORM_CS
    assert permit["details"]["space_name"] == "Silo 3"
    blockers = " ".join(permit["blockers"])
    for expected in ("Ventilation method", "Rescue Team Lead", "Rescuer: 2 needed",
                     "First Aid Attendant", "Confined Space Supervisor", "gas tester",
                     "Training not confirmed", "Not answered Yes or N/A"):
        assert expected in blockers, expected
    # The type's generic capacities are not asked of a paper-form permit.
    assert "No signature from the receiver" not in blockers


async def test_the_crew_must_hold_their_certificates(hse_manager, cs_type, test_engine, db_session):
    _, hse = hse_manager
    pid = (await _raise(hse, cs_type))["id"]
    nobody = await _person(test_engine, db_session)
    refused = await _sign(hse, pid, "rescuer", nobody)
    assert refused.status_code == 422 and "Confined Space" in refused.text

    no_loto = await _person(test_engine, db_session, CS)
    # ★ Round 21: a worker needs LOTO; a rescuer and the gas tester Confined
    # Space only.
    refused = await _sign(hse, pid, "worker", no_loto)
    assert refused.status_code == 422 and "LOTO" in refused.text
    assert (await _sign(hse, pid, "rescuer", no_loto)).status_code == 201
    assert (await _sign(hse, pid, "gas_tester", no_loto)).status_code == 201

    plain_first_aid = await _person(test_engine, db_session, CS, LOTO, "First Aid")
    refused = await _sign(hse, pid, "first_aid", plain_first_aid)
    assert refused.status_code == 422 and "CPR Level C" in refused.text

    expired = await _person(test_engine, db_session, LOTO)
    db_session.add(TrainingRecord(id=uuid.uuid4(), user_id=expired.id, user_name=expired.full_name,
                                  course_label=CS, completed_on=date.today() - timedelta(days=900),
                                  expires_on=date.today() - timedelta(days=1)))
    await db_session.commit()
    assert (await _sign(hse, pid, "rescuer", expired)).status_code == 422

    # A typed-in name cannot be checked, so it is refused.
    typed = await hse.post(f"/api/v1/permits/{pid}/signatures", json={
        "capacity": "rescuer", "person_name": "Somebody", "signature": SIG})
    assert typed.status_code == 422


async def test_the_staff_picker_offers_only_certified_people(
        hse_manager, test_engine, db_session):
    _, hse = hse_manager
    tag = uuid.uuid4().hex[:6]
    ok = await make_user(test_engine, full_name=f"Okay {tag}")
    for label in (CS, LOTO, FA):
        await _cert(db_session, ok, label)
    half = await make_user(test_engine, full_name=f"Half {tag}")
    await _cert(db_session, half, CS)
    await _cert(db_session, half, LOTO)

    def names(resp):
        assert resp.status_code == 200, resp.text
        return {p["full_name"] for p in resp.json()}

    q = {"form": "cs", "search": tag}
    assert names(await hse.get("/api/v1/permit-staff", params={**q, "capacity": "rescuer"})) == {
        f"Okay {tag}", f"Half {tag}"}
    assert names(await hse.get("/api/v1/permit-staff", params={**q, "capacity": "first_aid"})) == {
        f"Okay {tag}"}
    got = (await hse.get("/api/v1/permit-staff", params={**q, "capacity": "first_aid"})).json()[0]
    # ★ Round 21: Standard First Aid and CPR Level C, and Confined Space.
    assert {c["label"] for c in got["certs"]} == {"Confined Space",
                                                   "Standard First Aid and CPR Level C"}
    assert all(c["valid"] for c in got["certs"])


async def test_an_entrant_is_never_the_first_aider_or_the_attendant(
        hse_manager, cs_type, crew):
    _, hse = hse_manager
    pid = (await _raise(hse, cs_type))["id"]
    assert (await _sign(hse, pid, "first_aid", crew["first_aid"])).status_code == 201
    clash = await _sign(hse, pid, "worker", crew["first_aid"])
    assert clash.status_code == 409 and "first aid" in clash.text
    assert (await _sign(hse, pid, "worker", crew["worker"])).status_code == 201
    clash = await _sign(hse, pid, "attendant", crew["worker"])
    assert clash.status_code == 409 and "never enters" in clash.text
    # ★ Round 21: "there can be more than 3 rescuers".
    for key in ("rescuer1", "rescuer2", "rescue_lead", "attendant"):
        assert (await _sign(hse, pid, "rescuer", crew[key])).status_code == 201


async def test_only_the_cs_supervisor_on_the_permit_makes_it_live(
        hse_manager, cs_type, crew, test_engine, db_session):
    _, hse = hse_manager
    pid = await _ready_cs(hse, cs_type, crew)
    other = await make_user(test_engine, role="ehs_manager")
    async with authed_client(make_token(other.id, other.role), db_session) as c:
        refused = await c.post(f"/api/v1/permits/{pid}/issue", json={})
        assert refused.status_code == 403 and "Confined Space Supervisor" in refused.text
    live = await hse.post(f"/api/v1/permits/{pid}/issue", json={})
    assert live.status_code == 200, live.text
    assert live.json()["status"] == "issued"


async def test_a_certificate_that_lapsed_after_naming_blocks_going_live(
        hse_manager, cs_type, crew, db_session):
    _, hse = hse_manager
    pid = await _ready_cs(hse, cs_type, crew)
    from sqlalchemy import select
    for row in (await db_session.execute(select(TrainingRecord).where(
            TrainingRecord.user_id == crew["rescuer1"].id))).scalars():
        row.expires_on = date.today() - timedelta(days=1)
    await db_session.commit()
    refused = await hse.post(f"/api/v1/permits/{pid}/issue", json={})
    assert refused.status_code == 422 and crew["rescuer1"].full_name in refused.text


async def test_a_gas_reading_on_the_paper_has_its_place_and_initials(hse_manager, cs_type):
    _, hse = hse_manager
    pid = (await _raise(hse, cs_type))["id"]
    no_place = {k: v for k, v in GOOD_AIR.items() if k != "place"}
    assert (await hse.post(f"/api/v1/permits/{pid}/gas", json=no_place)).status_code == 422
    no_initials = {**GOOD_AIR, "initials": " "}
    assert (await hse.post(f"/api/v1/permits/{pid}/gas", json=no_initials)).status_code == 422
    got = await hse.post(f"/api/v1/permits/{pid}/gas", json={**GOOD_AIR, "place": "before_vent"})
    assert got.status_code == 201 and got.json()["place"] == "before_vent"
    # The limits did not move: CO above 25 ppm still fails (HSE's 35 is a question).
    got = await hse.post(f"/api/v1/permits/{pid}/gas", json={**GOOD_AIR, "co_ppm": 30})
    assert got.json()["is_acceptable"] is False


async def test_entries_and_exits_and_who_is_inside(hse_manager, cs_type, crew):
    _, hse = hse_manager
    pid = await _ready_cs(hse, cs_type, crew)
    # Not before it is live.
    early = await hse.post(f"/api/v1/permits/{pid}/entries",
                           json={"user_id": str(crew["worker"].id), "lock_applied": True})
    assert early.status_code == 409
    assert (await hse.post(f"/api/v1/permits/{pid}/issue", json={})).status_code == 200

    for who in ("attendant", "first_aid", "rescuer1"):
        refused = await hse.post(f"/api/v1/permits/{pid}/entries",
                                 json={"user_id": str(crew[who].id), "lock_applied": True})
        assert refused.status_code in (409, 422), who

    first = await hse.post(f"/api/v1/permits/{pid}/entries",
                           json={"user_id": str(crew["worker"].id), "lock_applied": True})
    assert first.status_code == 201, first.text
    assert (await hse.post(f"/api/v1/permits/{pid}/entries", json={
        "user_id": str(crew["worker"].id), "lock_applied": True})).status_code == 409
    assert (await hse.get(f"/api/v1/permits/{pid}")).json()["inside_now"] == [crew["worker"].full_name]

    # Closing with somebody inside is refused.
    close = {"closeout_note": "Done", "signature": {
        "capacity": "cs_supervisor", "user_id": str(crew["cs_supervisor"].id),
        "person_name": crew["cs_supervisor"].full_name, "signature": SIG},
        "closing": {"gas_alarm": "no", "barriers_reinstalled": "yes", "feeds_reconnected": "na",
                    "loto_removed": "yes", "crew_accounted": "yes", "equipment_removed": "yes",
                    "work_completed_at": _now().isoformat()}}
    refused = await hse.post(f"/api/v1/permits/{pid}/close", json=close)
    assert refused.status_code == 409 and "Still inside" in refused.text

    out = await hse.post(f"/api/v1/permits/{pid}/entries/{first.json()['id']}/out", json={})
    assert out.status_code == 200 and out.json()["time_out"]
    again = await hse.post(f"/api/v1/permits/{pid}/entries",
                           json={"user_id": str(crew["worker"].id), "lock_applied": False})
    assert again.status_code == 201
    await hse.post(f"/api/v1/permits/{pid}/entries/{again.json()['id']}/out", json={})
    paper = (await hse.get(f"/api/v1/permits/{pid}/paper")).json()
    assert len(paper["entries"]) == 2 and all(e["time_out"] for e in paper["entries"])
    assert [r["capacity"] for r in paper["roster"]].count("rescuer") == 2
    assert all(c["valid"] for r in paper["roster"] for c in r["certs"])

    # A "No" on a restoring step keeps it open; so does a signer who is not
    # a CS supervisor on the permit.
    no = {**close, "closing": {**close["closing"], "equipment_removed": "no"}}
    assert (await hse.post(f"/api/v1/permits/{pid}/close", json=no)).status_code == 422
    stranger = {**close, "signature": {**close["signature"], "user_id": str(crew["worker"].id),
                                       "person_name": crew["worker"].full_name}}
    assert (await hse.post(f"/api/v1/permits/{pid}/close", json=stranger)).status_code == 422
    unanswered = {k: v for k, v in close.items() if k != "closing"}
    assert (await hse.post(f"/api/v1/permits/{pid}/close", json=unanswered)).status_code == 422

    done = await hse.post(f"/api/v1/permits/{pid}/close", json=close)
    assert done.status_code == 200, done.text
    assert done.json()["details"]["closing"]["crew_accounted"] == "yes"


async def test_an_entrant_who_is_not_on_the_roster_cannot_enter(
        hse_manager, cs_type, crew, test_engine, db_session):
    _, hse = hse_manager
    pid = await _ready_cs(hse, cs_type, crew)
    assert (await hse.post(f"/api/v1/permits/{pid}/issue", json={})).status_code == 200
    walk_in = await _person(test_engine, db_session, CS, LOTO)
    refused = await hse.post(f"/api/v1/permits/{pid}/entries",
                             json={"user_id": str(walk_in.id), "lock_applied": True})
    assert refused.status_code == 422


async def test_details_are_checked_against_the_paper(hse_manager, cs_type):
    _, hse = hse_manager
    pid = (await _raise(hse, cs_type))["id"]
    assert (await hse.put(f"/api/v1/permits/{pid}/details",
                          json={"ppe": ["jetpack"]})).status_code == 422
    assert (await hse.put(f"/api/v1/permits/{pid}/details",
                          json={"ventilation": "wind"})).status_code == 422
    got = await hse.put(f"/api/v1/permits/{pid}/details", json={
        "attendant_requirement": {"summon_rescue": "na"}})
    assert got.status_code == 200
    assert any("summon additional rescue" in b for b in got.json()["blockers"])
    # Merged, not replaced.
    got = await hse.put(f"/api/v1/permits/{pid}/details", json={
        "attendant_requirement": {"trained_non_entry": "yes"}})
    assert got.json()["details"]["attendant_requirement"] == {
        "summon_rescue": "na", "trained_non_entry": "yes"}


# ── Group LOTO ──────────────────────────────────────────────────────────────

@pytest.fixture
async def loto_crew(test_engine, db_session, hse_manager):
    sup, _ = hse_manager
    await _cert(db_session, sup, LOTO)
    people = {"approved_by": sup}
    for key in ("prepared_by", "completed_by", "verified_by", "w1", "w2"):
        people[key] = await _person(test_engine, db_session, "Lockout Tagout")
    # ★ Round 22: the one who completes an isolation does not verify it, so a
    # second person who runs permits initials the verifications.
    checker = await make_user(test_engine, role="ehs_manager")
    people["_checker"] = authed_client(make_token(checker.id, checker.role), db_session)
    async with people["_checker"]:
        yield people


async def _ready_loto(hse, loto_type, crew, **extra):
    permit = await _raise(hse, loto_type, building_number="103", **extra)
    pid = permit["id"]
    for role in forms.LOTO_ROLES:
        got = await _sign(hse, pid, role, crew[role])
        assert got.status_code == 201, got.text
    ids = []
    for n in (1, 2, 3):
        got = await hse.post(f"/api/v1/permits/{pid}/loto-points", json={
            "device": f"Breaker {n}", "isolation_position": "Off", "lock_no": f"L{n}"})
        assert got.status_code == 201 and got.json()["seq"] == n
        ids.append(got.json()["id"])
    for pt in ids:
        assert (await hse.post(f"/api/v1/permits/{pid}/loto-points/{pt}/completed",
                               json={"initials": "PB"})).status_code == 200
        assert (await crew["_checker"].post(f"/api/v1/permits/{pid}/loto-points/{pt}/verified",
                                            json={"initials": "VB"})).status_code == 200
    await hse.patch(f"/api/v1/permits/{pid}", json={"precautions_confirmed": {"sources": True}})
    return permit, ids


async def test_a_loto_permit_is_known_by_its_permit_number(hse_manager, loto_type):
    """★ Round 21, HSE: "we can eliminate the building number … remove the
    number is the building number + year, month, day. as each permit has a
    unique number." """
    _, hse = hse_manager
    permit = await _raise(hse, loto_type, building_number="106")
    assert "document_no" not in permit
    assert "building_number" not in permit["details"]
    assert permit["details"]["form"] == forms.FORM_LOTO
    blockers = " ".join(permit["blockers"])
    assert "No isolation points" in blockers and "LOTO prepared by: not signed" in blockers
    assert "building number" not in blockers and "document number" not in blockers


async def test_isolation_points_in_order(hse_manager, loto_type, loto_crew):
    _, hse = hse_manager
    permit = await _raise(hse, loto_type, building_number="103")
    pid = permit["id"]
    pt = (await hse.post(f"/api/v1/permits/{pid}/loto-points", json={"device": "Valve"})).json()
    # No lock, no completion; no completion, no verification.
    assert (await hse.post(f"/api/v1/permits/{pid}/loto-points/{pt['id']}/completed",
                           json={"initials": "X"})).status_code == 422
    assert (await hse.post(f"/api/v1/permits/{pid}/loto-points/{pt['id']}/verified",
                           json={"initials": "X"})).status_code == 409
    assert (await hse.patch(f"/api/v1/permits/{pid}/loto-points/{pt['id']}",
                            json={"lock_no": "L9"})).status_code == 200
    second = (await hse.post(f"/api/v1/permits/{pid}/loto-points", json={"device": "Pump"})).json()
    assert (await hse.delete(f"/api/v1/permits/{pid}/loto-points/{pt['id']}")).status_code == 204
    points = (await hse.get(f"/api/v1/permits/{pid}/paper")).json()["points"]
    assert [(p["seq"], p["device"]) for p in points] == [(1, "Pump")]
    assert second["seq"] == 2


async def test_the_loto_is_not_valid_with_nobody_signed_on(
        hse_manager, loto_type, loto_crew, test_engine, db_session):
    _, hse = hse_manager
    permit, ids = await _ready_loto(hse, loto_type, loto_crew)
    pid = permit["id"]
    # Before it is issued nobody signs on.
    early = await hse.post(f"/api/v1/permits/{pid}/loto-workers", json={
        "user_id": str(loto_crew["w1"].id), "signature": SIG, "lock_no": "P1",
        "verified_initials": "W1"})
    assert early.status_code == 409
    issued = await hse.post(f"/api/v1/permits/{pid}/issue", json={})
    assert issued.status_code == 200, issued.text
    now = (await hse.get(f"/api/v1/permits/{pid}")).json()
    assert now["status"] == "issued" and now["loto_valid"] is False and now["signed_on"] == 0

    untrained = await _person(test_engine, db_session, CS)
    refused = await hse.post(f"/api/v1/permits/{pid}/loto-workers", json={
        "user_id": str(untrained.id), "signature": SIG, "lock_no": "P9",
        "verified_initials": "U"})
    assert refused.status_code == 422 and "LOTO" in refused.text

    on = await hse.post(f"/api/v1/permits/{pid}/loto-workers", json={
        "user_id": str(loto_crew["w1"].id), "signature": SIG, "lock_no": "P1",
        "verified_initials": "W1"})
    assert on.status_code == 201, on.text
    assert (await hse.get(f"/api/v1/permits/{pid}")).json()["loto_valid"] is True

    # A worker signs themself on (shift hand-over: the relief signs on and verifies).
    async with authed_client(make_token(loto_crew["w2"].id, "requester"), db_session) as w2:
        relief = await w2.post(f"/api/v1/permits/{pid}/loto-workers", json={
            "user_id": str(loto_crew["w2"].id), "signature": SIG, "lock_no": "P2",
            "verified_initials": "W2"})
        assert relief.status_code == 201, relief.text
        # …but not somebody else.
        assert (await w2.post(f"/api/v1/permits/{pid}/loto-workers/{on.json()['id']}/sign-off",
                              json={"signature": SIG})).status_code == 403

    # Isolation stays while anybody is signed on.
    blocked = await hse.post(f"/api/v1/permits/{pid}/loto-points/{ids[2]}/removed",
                             json={"initials": "R"})
    assert blocked.status_code == 409 and "signed off" in blocked.text
    close = {"closeout_note": "Done", "signature": {
        "capacity": "approved_by", "user_id": str(loto_crew["approved_by"].id),
        "person_name": loto_crew["approved_by"].full_name, "signature": SIG}}
    assert (await hse.post(f"/api/v1/permits/{pid}/close", json=close)).status_code == 409

    for row in (on.json(), relief.json()):
        assert (await hse.post(f"/api/v1/permits/{pid}/loto-workers/{row['id']}/sign-off",
                               json={"signature": SIG})).status_code == 200
    assert (await hse.get(f"/api/v1/permits/{pid}")).json()["loto_valid"] is False

    # ★ "Removal (Initial) (Reverse Order)".
    wrong = await hse.post(f"/api/v1/permits/{pid}/loto-points/{ids[0]}/removed",
                           json={"initials": "R"})
    assert wrong.status_code == 409 and "reverse order" in wrong.text
    assert (await hse.post(f"/api/v1/permits/{pid}/close", json=close)).status_code == 409
    for pt in reversed(ids):
        got = await hse.post(f"/api/v1/permits/{pid}/loto-points/{pt}/removed",
                             json={"initials": "R"})
        assert got.status_code == 200, got.text
    done = await hse.post(f"/api/v1/permits/{pid}/close", json=close)
    assert done.status_code == 200, done.text


async def test_a_continuation_is_linked_to_its_master(hse_manager, loto_type, loto_crew):
    _, hse = hse_manager
    master, _ = await _ready_loto(hse, loto_type, loto_crew)
    cont = await _raise(hse, loto_type, master_permit_id=master["id"])
    assert cont["master_permit_id"] == master["id"]
    paper = (await hse.get(f"/api/v1/permits/{cont['id']}/paper")).json()
    # ★ Round 21: no page numbers; the link is by permit number.
    assert "page_number" not in paper
    assert paper["master"]["id"] == master["id"]
    assert paper["master"]["permit_no"] == master["permit_no"]
    head = (await hse.get(f"/api/v1/permits/{master['id']}/paper")).json()
    assert [c["permit_no"] for c in head["continuations"]] == [cont["permit_no"]]
    # A continuation of a continuation is attached to the master instead.
    nested = await hse.post("/api/v1/permits", json={
        "type_id": str(loto_type.id), "work_description": "x", "master_permit_id": cont["id"]})
    assert nested.status_code == 422


async def test_who_ticked_a_check_is_recorded(hse_manager, loto_type):
    user, hse = hse_manager
    pid = (await _raise(hse, loto_type, building_number="103"))["id"]
    got = await hse.patch(f"/api/v1/permits/{pid}", json={"precautions_confirmed": {"sources": True}})
    assert got.json()["details"]["ticked_by"]["sources"]["name"] == user.full_name
    got = await hse.patch(f"/api/v1/permits/{pid}", json={"precautions_confirmed": {"sources": False}})
    assert "sources" not in got.json()["details"]["ticked_by"]


async def test_the_paper_lists_are_served(hse_manager):
    _, hse = hse_manager
    got = (await hse.get("/api/v1/permit-forms")).json()
    assert len(got["cs"]["ppe"]) == 14 and len(got["cs"]["training_checks"]) == 5
    assert len(got["cs"]["closing_checks"]) == 6
    assert [r["key"] for r in got["loto"]["roles"]] == list(forms.LOTO_ROLES)


async def test_a_worker_opens_a_live_loto_to_sign_on_but_not_a_draft(
        hse_manager, loto_type, loto_crew, test_engine, db_session):
    """UAT 20: an authorized worker signs themself on, so they must be able to
    open a LOTO somebody else raised once it is live; a draft stays private
    unless they are named on it."""
    _, hse = hse_manager
    draft = await _raise(hse, loto_type, building_number="104")
    permit, _ids = await _ready_loto(hse, loto_type, loto_crew)
    pid = permit["id"]
    stranger = await _person(test_engine, db_session, "Lockout Tagout")
    async with authed_client(make_token(stranger.id, "requester"), db_session) as w:
        assert (await w.get(f"/api/v1/permits/{pid}")).status_code == 403
        assert (await w.get(f"/api/v1/permits/{draft['id']}")).status_code == 403
        assert (await hse.post(f"/api/v1/permits/{pid}/issue", json={})).status_code == 200
        assert (await w.get(f"/api/v1/permits/{pid}")).status_code == 200
        assert (await w.get(f"/api/v1/permits/{pid}/paper")).status_code == 200
        on = await w.post(f"/api/v1/permits/{pid}/loto-workers", json={
            "user_id": str(stranger.id), "signature": SIG, "lock_no": "P7",
            "verified_initials": "ST"})
        assert on.status_code == 201, on.text
        # Reading is all a live permit opens: it is still not theirs to change.
        assert (await w.patch(f"/api/v1/permits/{pid}",
                              json={"work_description": "x"})).status_code == 403
        assert (await w.get(f"/api/v1/permits/{draft['id']}")).status_code == 403
    # Somebody named on a draft may read it.
    async with authed_client(make_token(loto_crew["prepared_by"].id, "requester"), db_session) as n:
        assert (await n.get(f"/api/v1/permits/{permit['id']}")).status_code == 200
        named_draft = await _raise(hse, loto_type, building_number="105")
        assert (await _sign(hse, named_draft["id"], "prepared_by",
                            loto_crew["prepared_by"])).status_code == 201
        assert (await n.get(f"/api/v1/permits/{named_draft['id']}")).status_code == 200
