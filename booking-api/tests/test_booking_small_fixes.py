"""ISS-0359, ISS-0395 and ISS-0407: email organiser, day view hours, room admin,
emptied fields. SMTP is always the recorder from test_notifications (no real mail)."""
from __future__ import annotations

import io
import smtplib
import uuid
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from app.crud.config import get_or_create_config
from app.models.booking import Booking
from app.models.room import MeetingRoom
from tests.conftest import make_user
from tests.test_notifications import _SMTPRecorder, _configure_smtp, _extract_ics

TZ = ZoneInfo("America/Toronto")


def _dt(h: int, m: int = 0, days_ahead: int = 1) -> datetime:
    d = datetime.now(TZ).date() + timedelta(days=days_ahead)
    return datetime(d.year, d.month, d.day, h, m, tzinfo=TZ)


async def _room(db_session, **kw) -> MeetingRoom:
    data = dict(name=f"Room {uuid.uuid4().hex[:6]}", code=f"SF-{uuid.uuid4().hex[:6]}",
                floor="1", capacity=10, equipment=[], room_type="standard")
    room = MeetingRoom(**{**data, **kw})
    db_session.add(room)
    await db_session.flush()
    return room


async def _booking(db_session, room, starts, ends, *, organizer_id=None, **kw) -> Booking:
    b = Booking(room_id=room.id, title="Test Meeting", organizer_id=organizer_id or uuid.uuid4(),
                attendee_ids=kw.pop("attendee_ids", []),
                starts_at=starts.astimezone(timezone.utc), ends_at=ends.astimezone(timezone.utc),
                status="confirmed", calendar_uid=f"sf-{uuid.uuid4()}@test", **kw)
    db_session.add(b)
    await db_session.flush()
    return b


async def _set_rules(db_session, **rules) -> None:
    config = await get_or_create_config(db_session)
    config.rules = {**config.rules, **rules}
    await db_session.flush()


def _body_line(msg, label: str) -> str:
    for part in msg.walk():
        if part.get_content_type() == "text/plain":
            text = part.get_payload(decode=True).decode("utf-8")
            return next(line for line in text.splitlines() if line.startswith(label))
    raise AssertionError("no text/plain part")


# ── ISS-0359 ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("mode", ["system", "initiator"])
async def test_email_names_the_person_who_booked(test_engine, db_session, monkeypatch, mode):
    """BK-NOTIF-03 / BK-BOOK-01: the body's organiser is the booker in both modes;
    the invitation's organiser and the sender stay as BK-CAL-08 says."""
    from app.services.notifications import enqueue
    _SMTPRecorder.instances.clear()
    monkeypatch.setattr(smtplib, "SMTP", _SMTPRecorder)

    email = f"alice-{uuid.uuid4().hex[:6]}@test.com"
    booker = await make_user(test_engine, email=email, full_name="Alice Booker")
    room = await _room(db_session)
    booking = await _booking(db_session, room, _dt(10), _dt(11), organizer_id=booker.id)
    config = await _configure_smtp(db_session)
    config.organizer_mode = mode
    await db_session.flush()

    await enqueue(db_session, [booking], "created")
    msg = _SMTPRecorder.instances[0].sent_messages[0]

    assert _body_line(msg, "Organizer:") == "Organizer:  Alice Booker"
    assert msg["From"] == "booking@example.com"
    ics = _extract_ics(msg).replace("\r\n ", "")
    organizer = next(line for line in ics.splitlines() if line.startswith("ORGANIZER"))
    if mode == "system":
        assert "UniOps Booking" in organizer and "booking@example.com" in organizer
    else:
        assert "Alice Booker" in organizer and email in organizer


# ── ISS-0395 point 4: hours shown ─────────────────────────────────────────────

async def test_day_view_starts_with_the_earliest_room(requester, db_session):
    """BK-SUM-01: a room open 06:00-22:00 makes the day run 06:00-22:00."""
    _, client = requester
    await _set_rules(db_session, default_open_start="08:00", default_open_end="20:00")
    room = await _room(db_session, open_time_start=time(6, 0), open_time_end=time(22, 0))
    await _booking(db_session, room, _dt(6, 30), _dt(7, 0))

    r = await client.get("/api/v1/bookings/day", params={"date": _dt(6).date().isoformat()})
    assert r.status_code == 200, r.text
    assert (r.json()["open_start"], r.json()["open_end"]) == ("06:00", "22:00")
    assert str(room.id) in {b["room_id"] for b in r.json()["bookings"]}


async def test_day_view_includes_meetings_outside_the_hours(requester, db_session):
    """The hours may have been shortened after a meeting was booked: it still shows."""
    _, client = requester
    await _set_rules(db_session, default_open_start="08:00", default_open_end="20:00")
    room = await _room(db_session)
    await _booking(db_session, room, _dt(5, 30), _dt(6, 0))
    await _booking(db_session, room, _dt(21, 0), _dt(23, 15))

    data = (await client.get("/api/v1/bookings/day",
                             params={"date": _dt(6).date().isoformat()})).json()
    assert (data["open_start"], data["open_end"]) == ("05:00", "24:00")


async def test_day_view_keeps_the_default_hours(requester, db_session):
    """Nothing early or late: the default hours, as before. A disabled room is not
    in the list, so its hours do not count."""
    _, client = requester
    await _set_rules(db_session, default_open_start="08:00", default_open_end="20:00")
    room = await _room(db_session, open_time_start=time(9, 0), open_time_end=time(17, 0))
    await _room(db_session, status="disabled", open_time_start=time(1, 0), open_time_end=time(23, 0))
    await _booking(db_session, room, _dt(10), _dt(11))

    data = (await client.get("/api/v1/bookings/day",
                             params={"date": _dt(6).date().isoformat()})).json()
    assert (data["open_start"], data["open_end"]) == ("08:00", "20:00")


async def test_room_detail_gives_the_hours_that_apply(requester, db_session):
    """BK-SRCH-06 / BK-ROOM-04: own hours, or the configured default for a blank one."""
    _, client = requester
    await _set_rules(db_session, default_open_start="07:00", default_open_end="21:00")
    blank = await _room(db_session)
    own = await _room(db_session, open_time_start=time(6, 30), open_time_end=time(18, 0))
    half = await _room(db_session, open_time_start=time(10, 0))

    async def hours(room):
        d = (await client.get(f"/api/v1/rooms/{room.id}")).json()
        return d["hours_start"], d["hours_end"]

    assert await hours(blank) == ("07:00", "21:00")
    assert await hours(own) == ("06:30", "18:00")
    assert await hours(half) == ("10:00", "21:00")


# ── ISS-0395 point 5: status filter ───────────────────────────────────────────

async def test_admin_room_list_filters_by_status(admin, db_session):
    """BK-ROOM-09, with the parameter the page sends (?status=)."""
    _, client = admin
    floor = f"F{uuid.uuid4().hex[:6]}"
    by_status = {s: str((await _room(db_session, floor=floor, status=s)).id)
                 for s in ("available", "disabled", "maintenance")}

    async def ids(**params):
        r = await client.get("/api/v1/admin/rooms", params={"floor": floor, **params})
        assert r.status_code == 200, r.text
        return {x["id"] for x in r.json()}

    assert await ids() == set(by_status.values())
    for s, room_id in by_status.items():
        assert await ids(status=s) == {room_id}


# ── ISS-0395 point 6: emptied fields ──────────────────────────────────────────

async def test_emptied_description_of_a_single_booking_is_saved(requester, db_session):
    """BK-CHG-02; a change without a description still keeps the old one."""
    user, client = requester
    room = await _room(db_session)
    b = await _booking(db_session, room, _dt(10), _dt(11), organizer_id=user.id,
                       description="Old agenda")

    r = await client.patch(f"/api/v1/bookings/{b.id}", json={"title": "New title"})
    assert r.status_code == 200, r.text
    assert r.json()["description"] == "Old agenda"

    r = await client.patch(f"/api/v1/bookings/{b.id}", json={"description": None})
    assert r.status_code == 200, r.text
    assert r.json()["description"] is None


async def test_emptied_advance_booking_days_is_saved(admin, db_session):
    """BK-ROOM-04: null clears it (the page used to leave the field out)."""
    _, client = admin
    room = await _room(db_session, advance_booking_days=60)
    r = await client.patch(f"/api/v1/admin/rooms/{room.id}", json={"advance_booking_days": None})
    assert r.status_code == 200, r.text
    assert r.json()["advance_booking_days"] is None


# ── ISS-0395 point 2: suggestions follow the number of people on edit too ─────

async def test_edit_conflict_ranks_rooms_for_the_attendees(requester, db_session):
    """BK-SUG-03 / BK-SUG-05: 5 people, so the room for 6 comes before 3 and 30."""
    user, client = requester
    floor = f"F{uuid.uuid4().hex[:6]}"
    room = await _room(db_session, floor=floor)
    busy = await _room(db_session, floor=floor)
    for cap in (3, 30):
        await _room(db_session, floor=floor, capacity=cap)
    fits = await _room(db_session, floor=floor, capacity=6)
    people = [str(uuid.uuid4()) for _ in range(5)]
    b = await _booking(db_session, room, _dt(10), _dt(11), organizer_id=user.id, attendee_ids=people)
    await _booking(db_session, busy, _dt(10), _dt(11))

    for body in ({"room_id": str(busy.id)}, {"room_id": str(busy.id), "attendee_ids": people}):
        r = await client.patch(f"/api/v1/bookings/{b.id}", json=body)
        assert r.status_code == 400, r.text
        rooms = r.json()["suggestions"]["alternative_rooms"]
        assert rooms[0]["id"] == str(fits.id), [x["capacity"] for x in rooms]


# ── ISS-0407 point 3: reversed opening hours ──────────────────────────────────

def _new_room(**kw) -> dict:
    return {"name": "Hours", "code": f"HR-{uuid.uuid4().hex[:6]}", "capacity": 4, **kw}


@pytest.mark.parametrize("start,end", [("18:00", "08:00"), ("08:00", "08:00")])
async def test_reversed_opening_hours_are_refused(admin, db_session, start, end):
    _, client = admin
    r = await client.post("/api/v1/admin/rooms",
                          json=_new_room(open_time_start=start, open_time_end=end))
    assert r.status_code == 422, r.text
    assert r.json()["detail"] == "Open Time Start must be earlier than Open Time End."

    room = await _room(db_session, open_time_start=time(8, 0), open_time_end=time(18, 0))
    r = await client.patch(f"/api/v1/admin/rooms/{room.id}",
                           json={"open_time_start": start, "open_time_end": end})
    assert r.status_code == 422, r.text
    # One side only: compared with the other one that is saved.
    r = await client.patch(f"/api/v1/admin/rooms/{room.id}", json={"open_time_start": "19:00"})
    assert r.status_code == 422, r.text


async def test_normal_and_blank_opening_hours_still_save(admin, db_session):
    _, client = admin
    for hours in ({}, {"open_time_start": "08:00", "open_time_end": "18:00"},
                  {"open_time_start": "09:00"}, {"open_time_end": "17:00"}):
        r = await client.post("/api/v1/admin/rooms", json=_new_room(**hours))
        assert r.status_code == 201, r.text
    # A room saved the wrong way round earlier can be read, put right, or changed
    # in a field that has nothing to do with the hours.
    room = await _room(db_session, open_time_start=time(18, 0), open_time_end=time(8, 0))
    assert (await client.get("/api/v1/admin/rooms")).status_code == 200
    r = await client.patch(f"/api/v1/admin/rooms/{room.id}", json={"notes": "x"})
    assert r.status_code == 200, r.text
    r = await client.patch(f"/api/v1/admin/rooms/{room.id}",
                           json={"open_time_start": "08:00", "open_time_end": None})
    assert r.status_code == 200, r.text


async def test_import_lists_a_row_with_reversed_hours_as_an_error(admin):
    import openpyxl
    _, client = admin
    wb = openpyxl.Workbook()
    wb.active.append(["name", "code", "capacity", "open_time_start", "open_time_end"])
    wb.active.append(["Bad", f"IM-{uuid.uuid4().hex[:6]}", 4, "18:00", "08:00"])
    wb.active.append(["Good", f"IM-{uuid.uuid4().hex[:6]}", 4, "08:00", "18:00"])
    buf = io.BytesIO()
    wb.save(buf)
    r = await client.post("/api/v1/admin/rooms/import", content=buf.getvalue())
    assert r.status_code == 200, r.text
    assert r.json() == {"created": 1, "errors": [
        {"row": 2, "message": "Open Time Start must be earlier than Open Time End."}]}


# ── ISS-0407 point 4: the note box is pre-filled, so emptying it must save ────

async def test_status_change_note_is_replaced_kept_or_emptied(admin, db_session):
    """BK-ROOM-05. No note in the request: the room's note stays."""
    _, client = admin
    room = await _room(db_session, notes="TEST original note")

    async def change(**body):
        r = await client.post(f"/api/v1/admin/rooms/{room.id}/status", json=body)
        assert r.status_code == 200, r.text
        return r.json()["room"]["notes"]

    assert await change(status="disabled") == "TEST original note"
    assert await change(status="maintenance", notes="TEST original note. Lamp repair") \
        == "TEST original note. Lamp repair"
    assert await change(status="available", notes="") is None
