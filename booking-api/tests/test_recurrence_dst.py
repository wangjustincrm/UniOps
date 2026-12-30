"""ISS-0373: every occurrence of a series keeps the local start and end time of
the company time zone when the clocks change (PRD BOOKING.md 1.3: recurring
dates follow the company time zone; BK-REC-01)."""
from __future__ import annotations

import smtplib
import uuid
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from dateutil.rrule import rrulestr
from icalendar import Calendar
from sqlalchemy import select

from app.crud.config import get_or_create_config
from app.models.booking import Booking
from app.models.room import MeetingRoom
from app.services.recurrence import SeriesSpec, expand_series
from tests.test_notifications import _SMTPRecorder, _configure_smtp, _extract_ics

TZ = ZoneInfo("America/Toronto")
UTC = timezone.utc
ANY = 100_000  # advance_days: never cuts anything off


def _utc(day: date, h: int, m: int = 0, tz: ZoneInfo = TZ) -> datetime:
    """Local time as the page sends it: converted to UTC."""
    return datetime(day.year, day.month, day.day, h, m, tzinfo=tz).astimezone(UTC)


def _local(dt: datetime, tz: ZoneInfo = TZ) -> str:
    return dt.astimezone(UTC).astimezone(tz).strftime("%Y-%m-%d %H:%M")


def _expand(start, end, tz=TZ, **spec):
    occurrences, _ = expand_series(start, end, SeriesSpec(**spec), advance_days=ANY, tz=tz)
    return occurrences


# ── expand_series ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("first, h, spec, days", [
    # Tracker example 1: Wednesdays 10:00 from 2027-MAR-03, 4 times (change: MAR-14)
    (date(2027, 3, 3), 10, dict(freq="weekly", count=4), [3, 10, 17, 24]),
    # Tracker example 2: Mondays 14:00 from 2027-MAR-08, 3 times
    (date(2027, 3, 8), 14, dict(freq="weekly", count=3), [8, 15, 22]),
    (date(2027, 3, 3), 10, dict(freq="weekly", interval=2, count=2), [3, 17]),
    (date(2027, 3, 12), 9, dict(freq="daily", count=5), [12, 13, 14, 15, 16]),
    (date(2027, 3, 10), 9, dict(freq="daily", interval=3, count=3), [10, 13, 16]),
    (date(2027, 3, 3), 10, dict(freq="weekly", until=date(2027, 3, 24)), [3, 10, 17, 24]),
    (date(2027, 3, 12), 9, dict(freq="daily", until=date(2027, 3, 15)), [12, 13, 14, 15]),
])
def test_march_change_keeps_local_time(first, h, spec, days):
    occ = _expand(_utc(first, h), _utc(first, h + 1), **spec)
    assert [_local(s) for s, _ in occ] == [f"2027-03-{d:02d} {h:02d}:00" for d in days]
    assert [_local(e) for _, e in occ] == [f"2027-03-{d:02d} {h + 1:02d}:00" for d in days]


@pytest.mark.parametrize("first, spec, days", [
    (date(2027, 11, 3), dict(freq="weekly", count=3), [3, 10, 17]),   # change: NOV-07
    (date(2027, 11, 3), dict(freq="weekly", interval=2, count=2), [3, 17]),
    (date(2027, 11, 5), dict(freq="daily", count=4), [5, 6, 7, 8]),
    (date(2027, 11, 5), dict(freq="daily", until=date(2027, 11, 9)), [5, 6, 7, 8, 9]),
])
def test_november_change_keeps_local_time(first, spec, days):
    occ = _expand(_utc(first, 18, 30), _utc(first, 20), **spec)
    assert [_local(s) for s, _ in occ] == [f"2027-11-{d:02d} 18:30" for d in days]
    assert [_local(e) for _, e in occ] == [f"2027-11-{d:02d} 20:00" for d in days]


def test_until_date_is_still_inclusive_late_in_the_evening():
    """23:30 plus exactly 7 x 24 hours was 00:30 the next day after the March
    change, so the last date of an "ends on" series was lost."""
    first = date(2027, 3, 10)
    occ = _expand(_utc(first, 23, 30), _utc(first, 23, 45), freq="weekly", until=date(2027, 3, 24))
    assert [_local(s) for s, _ in occ] == ["2027-03-10 23:30", "2027-03-17 23:30", "2027-03-24 23:30"]


def test_local_time_that_does_not_exist_moves_one_hour_later():
    """2027-MAR-14 02:30 is skipped. Python's zoneinfo (and RFC 5545) reads it
    with the offset before the change: 03:30. The meeting keeps its length when
    its end would otherwise not be after its start."""
    first = date(2027, 3, 13)
    occ = _expand(_utc(first, 2, 30), _utc(first, 3, 30), freq="daily", count=3)
    assert [(_local(s), _local(e)) for s, e in occ] == [
        ("2027-03-13 02:30", "2027-03-13 03:30"),
        ("2027-03-14 03:30", "2027-03-14 04:30"),
        ("2027-03-15 02:30", "2027-03-15 03:30"),
    ]


def test_local_time_that_occurs_twice_uses_the_first():
    """2027-NOV-07 01:00-01:59 occurs twice; zoneinfo (and RFC 5545) take the
    first one, still in daylight saving time."""
    first = date(2027, 11, 6)
    occ = _expand(_utc(first, 1, 15), _utc(first, 1, 45), freq="daily", count=3)
    assert occ[1] == (datetime(2027, 11, 7, 5, 15, tzinfo=UTC), datetime(2027, 11, 7, 5, 45, tzinfo=UTC))
    assert [_local(s) for s, _ in occ] == ["2027-11-06 01:15", "2027-11-07 01:15", "2027-11-08 01:15"]


@pytest.mark.parametrize("zone, first", [
    ("America/Toronto", date(2027, 5, 3)),     # no change inside the series
    ("America/Toronto", date(2027, 11, 8)),
    ("Asia/Shanghai", date(2027, 2, 22)),      # zones without clock changes
    ("America/Phoenix", date(2027, 2, 22)),
])
@pytest.mark.parametrize("spec", [
    dict(freq="daily", count=30), dict(freq="daily", interval=4, count=8),
    dict(freq="weekly", count=8), dict(freq="weekly", interval=3, count=4),
])
def test_without_a_clock_change_nothing_changes(zone, first, spec):
    """Same result as before the fix: the first occurrence plus N x 24 hours,
    in the time zone the request came in."""
    tz = ZoneInfo(zone)
    start, end = _utc(first, 9, 15, tz), _utc(first, 10, 45, tz)
    step = timedelta(days=spec.get("interval", 1) * (7 if spec["freq"] == "weekly" else 1))
    expected = [(start + i * step, end + i * step) for i in range(spec["count"])]
    occ = _expand(start, end, tz=tz, **spec)
    assert occ == expected
    assert {s.utcoffset() for s, _ in occ} == {timedelta(0)}


# ── Through the API ──────────────────────────────────────────────────────────

def _before_change(month: int) -> date:
    """The Wednesday 11 days before the next March / November change, so that
    weekly occurrences 1-2 are before it and 3-4 after it."""
    year = datetime.now(TZ).year
    while True:
        sunday = date(year, month, 1)
        sunday += timedelta(days=(6 - sunday.weekday()) % 7 + (7 if month == 3 else 0))
        day = sunday - timedelta(days=11)
        if day > datetime.now(TZ).date():
            return day
        year += 1


@pytest.fixture
async def room(db_session, monkeypatch):
    _SMTPRecorder.instances.clear()
    monkeypatch.setattr(smtplib, "SMTP", _SMTPRecorder)
    await _configure_smtp(db_session)
    config = await get_or_create_config(db_session)
    config.rules = {**config.rules, "advance_days": 800}
    r = MeetingRoom(name="DST Room", code=f"DST-{uuid.uuid4().hex[:8]}", capacity=8, equipment=[])
    db_session.add(r)
    await db_session.flush()
    return r


def _payload(room, day, h=10, **series):
    return {
        "room_id": str(room.id), "title": "Weekly",
        "starts_at": _utc(day, h).isoformat(), "ends_at": _utc(day, h + 1).isoformat(),
        "series": {"freq": "weekly", "interval": 1, **(series or {"count": 4})},
    }


async def _rows(db_session, series_id):
    return list((await db_session.execute(
        select(Booking).where(Booking.series_id == uuid.UUID(str(series_id))).order_by(Booking.starts_at)
        .execution_options(populate_existing=True)
    )).scalars())


def _last_event(tz=TZ):
    msg = _SMTPRecorder.instances[-1].sent_messages[-1]
    cal = Calendar.from_ical(_extract_ics(msg))
    return next(c for c in cal.walk() if c.name == "VEVENT")


def _ics_dates(event) -> list[str]:
    """Local start times a calendar builds from DTSTART + RRULE."""
    start = event["DTSTART"].dt.replace(tzinfo=None)
    rule = event["RRULE"].to_ical().decode()
    return [d.strftime("%Y-%m-%d %H:%M") for d in rrulestr(rule, dtstart=start)]


@pytest.mark.parametrize("month", [3, 11])
async def test_series_booking_matches_its_invitation(month, requester, db_session, room):
    _user, client = requester
    day = _before_change(month)
    r = await client.post("/api/v1/bookings", json=_payload(room, day))
    assert r.status_code == 201, r.text
    rows = await _rows(db_session, r.json()["series_id"])
    dates = [(day + timedelta(weeks=i)).isoformat() for i in range(4)]
    assert len({b.starts_at.astimezone(TZ).utcoffset() for b in rows}) == 2   # the change is inside
    assert [_local(b.starts_at) for b in rows] == [f"{d} 10:00" for d in dates]
    assert [_local(b.ends_at) for b in rows] == [f"{d} 11:00" for d in dates]
    event = _last_event()
    assert event["DTSTART"].params["TZID"] == "America/Toronto"
    assert _ics_dates(event) == [_local(b.starts_at) for b in rows]


@pytest.mark.parametrize("month", [3, 11])
async def test_conflicts_are_checked_at_the_local_time(month, requester, db_session, room):
    """10:00-11:00 after the change is taken: refused, on that date. The hour
    the old code would have booked instead is not a conflict."""
    user, client = requester
    day = _before_change(month)
    after = day + timedelta(weeks=2)

    def _busy(h):
        return Booking(
            room_id=room.id, title="Other", organizer_id=user.id, attendee_ids=[],
            starts_at=_utc(after, h), ends_at=_utc(after, h + 1), calendar_uid=f"{uuid.uuid4()}@uniops",
        )
    wrong_hour = _busy(11 if month == 3 else 9)
    db_session.add(wrong_hour)
    await db_session.flush()
    body = _payload(room, day)
    pre = await client.post("/api/v1/bookings/precheck", json={k: body[k] for k in body if k != "title"})
    assert pre.status_code == 200, pre.text
    assert pre.json()["occurrence_conflicts"] == []

    db_session.add(_busy(10))
    await db_session.flush()
    pre = await client.post("/api/v1/bookings/precheck", json={k: body[k] for k in body if k != "title"})
    assert [c["date"] for c in pre.json()["occurrence_conflicts"]] == [after.isoformat()]
    r = await client.post("/api/v1/bookings", json=body)
    assert r.status_code == 400, r.text
    assert [c["date"] for c in r.json()["occurrence_conflicts"]] == [after.isoformat()]


async def test_cancel_one_and_edit_series_across_the_change(requester, db_session, room):
    """RECURRENCE-ID, EXDATE and the edited times all stay on the local time the
    invitation's rule produces."""
    _user, client = requester
    day = _before_change(3)
    dates = [(day + timedelta(weeks=i)).isoformat() for i in range(4)]
    r = await client.post("/api/v1/bookings", json=_payload(room, day))
    assert r.status_code == 201, r.text
    series_id = r.json()["series_id"]
    rows = await _rows(db_session, series_id)

    r = await client.post(f"/api/v1/bookings/{rows[2].id}/cancel")
    assert r.status_code == 200, r.text
    assert _last_event()["RECURRENCE-ID"].dt.strftime("%Y-%m-%d %H:%M") == f"{dates[2]} 10:00"

    r = await client.patch(f"/api/v1/bookings/series/{series_id}",
                           json={"start_time": "13:00", "end_time": "14:30"})
    assert r.status_code == 200, r.text
    rows = await _rows(db_session, series_id)
    assert [_local(b.starts_at) for b in rows] == [f"{d} 13:00" for d in dates]
    assert [_local(b.ends_at) for b in rows] == [f"{d} 14:30" for d in dates]
    event = _last_event()
    assert _ics_dates(event) == [_local(b.starts_at) for b in rows]
    assert [d.dt.strftime("%Y-%m-%d %H:%M") for d in event["EXDATE"].dts] == [f"{dates[2]} 13:00"]


async def test_edit_series_to_a_time_skipped_on_the_change_day(requester, db_session, room):
    """02:30-03:30 does not exist on the March change Sunday: start and end fell
    on the same instant and the edit was refused as a conflict."""
    from datetime import time
    room.open_time_start, room.open_time_end = time(0, 0), time(23, 59)
    await db_session.flush()
    _user, client = requester
    sunday = _before_change(3) + timedelta(days=11)
    r = await client.post("/api/v1/bookings", json=_payload(room, sunday - timedelta(weeks=1), count=2))
    assert r.status_code == 201, r.text
    series_id = r.json()["series_id"]
    r = await client.patch(f"/api/v1/bookings/series/{series_id}",
                           json={"start_time": "02:30", "end_time": "03:30"})
    assert r.status_code == 200, r.text
    rows = await _rows(db_session, series_id)
    assert [(_local(b.starts_at)[11:], _local(b.ends_at)[11:]) for b in rows] == [
        ("02:30", "03:30"), ("03:30", "04:30"),
    ]
