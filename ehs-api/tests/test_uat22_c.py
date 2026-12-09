"""UAT round 22 → round 23, agent C: several pieces of equipment on a permit.

HSE (c22-other): "on the loto permit, add a way to add multiple pieces of
equipment."

* A permit names machines from the equipment register, in the order picked;
  the first is also kept in `equipment_id` (reports by equipment, downgrade).
* A new pick must be in the register and in service; one the permit already
  names is kept, even once retired.
* A machine named anywhere on a permit's list cannot be deleted from the
  register; one nothing names can.
* The phone sign on/off page says what is locked out.
* A caller still sending the single `equipment_id` is read as a list of one.

Every refusal has its matching allowance.
"""
import uuid

from app.models.equipment import Equipment
from tests.conftest import authed_client, make_token
from tests.test_permit_paper_forms import (  # noqa: F401 — fixtures
    SIG, _raise, _ready_loto, cs_type, loto_crew, loto_type,
)


async def _machine(db, name="Mixer", asset_no=None, active=True):
    e = Equipment(id=uuid.uuid4(), asset_no=asset_no if asset_no is not None
                  else f"EQ-{uuid.uuid4().hex[:6]}", name=name, is_active=active)
    db.add(e)
    await db.flush()
    return e


async def test_a_loto_names_several_machines_in_order(hse_manager, loto_type, db_session):
    _, hse = hse_manager
    a = await _machine(db_session, "Mixer")
    b = await _machine(db_session, "Pump", asset_no="")
    c = await _machine(db_session, "Conveyor")
    made = await _raise(hse, loto_type, equipment_ids=[str(a.id), str(b.id), str(c.id),
                                                      str(a.id)])
    assert [i["id"] for i in made["equipment_items"]] == [str(a.id), str(b.id), str(c.id)]
    assert [i["label"] for i in made["equipment_items"]] == [
        f"{a.asset_no} — Mixer", "Pump", f"{c.asset_no} — Conveyor"]
    assert made["equipment_id"] == str(a.id), "the first is kept as the single machine"

    # Changed while it is being prepared: one dropped, the order changed.
    saved = await hse.patch(f"/api/v1/permits/{made['id']}",
                            json={"equipment_ids": [str(c.id), str(b.id)]})
    assert saved.status_code == 200, saved.text
    assert [i["id"] for i in saved.json()["equipment_items"]] == [str(c.id), str(b.id)]
    assert saved.json()["equipment_id"] == str(c.id)

    # Emptied.
    cleared = await hse.patch(f"/api/v1/permits/{made['id']}", json={"equipment_ids": []})
    assert cleared.json()["equipment_items"] == [] and cleared.json()["equipment_id"] is None

    # A patch that does not mention equipment leaves it alone.
    await hse.patch(f"/api/v1/permits/{made['id']}", json={"equipment_ids": [str(a.id)]})
    other = await hse.patch(f"/api/v1/permits/{made['id']}",
                            json={"work_description": "Clean the mixer"})
    assert [i["id"] for i in other.json()["equipment_items"]] == [str(a.id)]


async def test_a_retired_or_unknown_machine_is_refused_and_a_kept_one_is_not(
        hse_manager, loto_type, db_session):
    _, hse = hse_manager
    live = await _machine(db_session, "Mixer")
    retired = await _machine(db_session, "Old pump", active=False)
    refused = await hse.post("/api/v1/permits", json={
        "type_id": str(loto_type.id), "work_description": "x",
        "equipment_ids": [str(live.id), str(retired.id)]})
    assert refused.status_code == 422 and "retired" in refused.text
    unknown = await hse.post("/api/v1/permits", json={
        "type_id": str(loto_type.id), "work_description": "x",
        "equipment_ids": [str(uuid.uuid4())]})
    assert unknown.status_code == 422
    allowed = await _raise(hse, loto_type, equipment_ids=[str(live.id)])
    assert [i["id"] for i in allowed["equipment_items"]] == [str(live.id)]

    # Retired after it was named: the permit keeps it, with its wording, and
    # can still be changed around it.
    second = await _machine(db_session, "Filler")
    await hse.patch(f"/api/v1/permits/{allowed['id']}",
                    json={"equipment_ids": [str(live.id), str(second.id)]})
    second.is_active = False
    second.name = "Renamed filler"
    await db_session.flush()
    kept = await hse.patch(f"/api/v1/permits/{allowed['id']}",
                           json={"equipment_ids": [str(second.id), str(live.id)]})
    assert kept.status_code == 200, kept.text
    assert kept.json()["equipment_items"][0]["label"].endswith("— Filler")


async def test_the_single_equipment_field_still_works(hse_manager, cs_type, db_session):
    _, hse = hse_manager
    a = await _machine(db_session)
    made = await _raise(hse, cs_type, space_name="Silo 3", equipment_id=str(a.id))
    assert made["equipment_id"] == str(a.id)
    assert [i["id"] for i in made["equipment_items"]] == [str(a.id)]
    none = await _raise(hse, cs_type, space_name="Silo 4")
    assert none["equipment_items"] == [] and none["equipment_id"] is None


async def test_a_machine_second_on_a_permit_cannot_be_deleted(hse_manager, loto_type, db_session):
    _, hse = hse_manager
    first = await _machine(db_session, "Mixer")
    second = await _machine(db_session, "Pump")
    spare = await _machine(db_session, "Spare")
    await _raise(hse, loto_type, equipment_ids=[str(first.id), str(second.id)])
    refused = await hse.delete(f"/api/v1/equipment/{second.id}")
    assert refused.status_code == 409 and "work permit" in refused.text
    assert (await hse.delete(f"/api/v1/equipment/{first.id}")).status_code == 409
    assert (await hse.delete(f"/api/v1/equipment/{spare.id}")).status_code == 204


async def test_the_phone_page_says_what_is_locked_out(
        hse_manager, loto_type, loto_crew, db_session):
    _, hse = hse_manager
    a = await _machine(db_session, "Mixer")
    b = await _machine(db_session, "Pump")
    permit, _ = await _ready_loto(hse, loto_type, loto_crew)
    saved = await hse.patch(f"/api/v1/permits/{permit['id']}",
                            json={"equipment_ids": [str(a.id), str(b.id)]})
    assert saved.status_code == 200, saved.text
    named = loto_crew["prepared_by"]
    async with authed_client(make_token(named.id, "requester"), db_session) as phone:
        me = (await phone.get(f"/api/v1/permits/{permit['id']}/loto-me")).json()
    assert me["equipment"] == [f"{a.asset_no} — Mixer", f"{b.asset_no} — Pump"]
    assert me["work_description"] == permit["work_description"]


async def test_too_many_machines_is_refused(hse_manager, loto_type, db_session):
    _, hse = hse_manager
    a = await _machine(db_session)
    refused = await hse.post("/api/v1/permits", json={
        "type_id": str(loto_type.id), "work_description": "x",
        "equipment_ids": [str(uuid.uuid4()) for _ in range(31)]})
    assert refused.status_code == 422
    allowed = await _raise(hse, loto_type, equipment_ids=[str(a.id)])
    assert len(allowed["equipment_items"]) == 1
