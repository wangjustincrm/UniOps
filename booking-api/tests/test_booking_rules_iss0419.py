"""ISS-0419: Booking Rules accepted an empty / negative value and Min > Max;
every booking then failed with a 500. BK-ADM-01 lists the rules and defaults."""
from __future__ import annotations

import pytest

from app.crud.config import effective_rules, get_or_create_config, rules_errors
from app.models.booking_config import DEFAULT_RULES
from tests.test_booking_small_fixes import _dt, _room

GOOD = {k: DEFAULT_RULES[k] for k in ("slot_minutes", "min_duration_minutes",
                                      "max_duration_minutes", "advance_days",
                                      "default_open_start", "default_open_end")}


@pytest.mark.parametrize("change,message", [
    ({"min_duration_minutes": None}, "Min Duration (minutes) is required."),
    ({"max_duration_minutes": None}, "Max Duration (minutes) is required."),
    ({"advance_days": None}, "Advance Booking Days is required."),
    ({"default_open_start": None}, "Default Open Start is required."),
    ({"default_open_end": ""}, "Default Open End is required."),
    ({"slot_minutes": None}, "Slot Minutes is required."),
    ({"min_duration_minutes": -15}, "Min Duration (minutes) must be at least 1."),
    ({"advance_days": -1}, "Advance Booking Days cannot be negative."),
    ({"max_duration_minutes": 2.5}, "Max Duration (minutes) must be a whole number."),
    ({"min_duration_minutes": 300, "max_duration_minutes": 240},
     "Min Duration (minutes) cannot be greater than Max Duration (minutes)."),
    ({"default_open_start": "20:00", "default_open_end": "08:00"},
     "Default Open Start must be before Default Open End."),
    ({"default_open_start": "8am"}, "Default Open Start must be a time (HH:MM)."),
])
async def test_save_refuses_a_bad_rule_and_names_the_field(admin, change, message):
    _, client = admin
    before = (await client.get("/api/v1/admin/config")).json()["rules"]
    r = await client.put("/api/v1/admin/config", json={"rules": {**GOOD, **change}})
    assert r.status_code == 422, r.text
    assert message in r.json()["detail"]
    assert (await client.get("/api/v1/admin/config")).json()["rules"] == before


async def test_good_rules_still_save(admin):
    _, client = admin
    r = await client.put("/api/v1/admin/config", json={"rules": {
        **GOOD, "min_duration_minutes": 30, "max_duration_minutes": 30, "advance_days": 0}})
    assert r.status_code == 200, r.text
    assert r.json()["rules"]["min_duration_minutes"] == 30
    assert rules_errors({**GOOD}) == []


def test_effective_rules_reads_bad_values_as_defaults():
    got = effective_rules({"min_duration_minutes": None, "max_duration_minutes": -5,
                           "advance_days": "x", "default_open_start": "",
                           "default_open_end": "21:00", "slot_minutes": 30})
    assert (got["min_duration_minutes"], got["max_duration_minutes"], got["advance_days"],
            got["default_open_start"], got["default_open_end"], got["slot_minutes"]) == (
        15, 240, 30, "08:00", "21:00", 30)
    assert effective_rules(None)["max_duration_minutes"] == 240


async def test_a_stored_empty_rule_does_not_break_booking(requester, db_session):
    """Values stored before the check (or written elsewhere) are read as their
    defaults; the stored row itself is not changed."""
    _, client = requester
    config = await get_or_create_config(db_session)
    config.rules = {**config.rules, "min_duration_minutes": None, "max_duration_minutes": None,
                    "advance_days": None, "default_open_start": None}
    await db_session.flush()
    room = await _room(db_session)
    r = await client.post("/api/v1/bookings", json={
        "room_id": str(room.id), "title": "Rules check",
        "starts_at": _dt(9).isoformat(), "ends_at": _dt(10).isoformat()})
    assert r.status_code == 201, r.text
    assert (await get_or_create_config(db_session)).rules["min_duration_minutes"] is None
