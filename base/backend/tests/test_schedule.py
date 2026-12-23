"""The schedule's rules (uniops_base/schedule.py, phase 2 gap 5; ported with the first module's tests): due needs its
time, no pause and the window; a window across midnight belongs to the day it starts; Toronto time across daylight
saving; days in week order, unknown ones refused; the description; a stored day that no longer parses is never due."""
from datetime import datetime, time, timedelta, timezone
from types import SimpleNamespace

import pytest

from uniops_base.schedule import Window, describe, is_due, is_overdue, next_run, overdue_after, parse_days, window_of

UTC = timezone.utc


def at(s: str) -> datetime:  # a UTC instant
    return datetime.fromisoformat(s).replace(tzinfo=UTC)


def test_due_needs_its_time_no_pause_and_the_window():
    now = at("2026-11-04 15:00")  # Wednesday 10:00 in Toronto
    every = Window()
    assert is_due(now, next_run_at=None, paused=False, window=every)  # never ran: now
    assert is_due(now, next_run_at=now, paused=False, window=every)
    assert not is_due(now, next_run_at=now + timedelta(seconds=1), paused=False, window=every)
    assert not is_due(now, next_run_at=None, paused=True, window=every)
    office = Window(time(6), time(22), parse_days("Mon,Tue,Wed,Thu,Fri"))
    assert is_due(now, next_run_at=None, paused=False, window=office)
    assert not is_due(at("2026-11-04 03:30"), next_run_at=None, paused=False, window=office)  # 22:30 Tue
    assert not is_due(at("2026-11-07 15:00"), next_run_at=None, paused=False, window=office)  # Saturday
    assert next_run(now, 5) == now + timedelta(minutes=5)


def test_a_window_across_midnight_belongs_to_the_day_it_starts():
    night = Window(time(22), time(2), ("Fri",))
    assert night.contains(at("2026-11-07 03:30"))      # Fri 22:30 Toronto (EST: UTC-5)
    assert night.contains(at("2026-11-07 06:30"))      # Sat 01:30: Friday's window
    assert not night.contains(at("2026-11-07 07:30"))  # Sat 02:30
    assert not night.contains(at("2026-11-08 03:30"))  # Sat 22:30: Saturday is not listed
    assert not night.contains(at("2026-11-06 06:30"))  # Fri 01:30: Thursday's window


def test_the_window_is_toronto_time_across_daylight_saving():
    morning = Window(time(6), time(22))
    assert not morning.contains(at("2026-03-07 10:30"))  # 05:30 EST before the change
    assert morning.contains(at("2026-03-09 10:30"))      # 06:30 EDT after it (same UTC time)
    assert morning.contains(at("2026-11-02 11:30"))      # 06:30 EST after the fall change


def test_days_are_read_in_week_order_and_unknown_days_refused():
    assert parse_days("fri, mon ,Wed") == ("Mon", "Wed", "Fri") and parse_days("") == ()
    with pytest.raises(ValueError):
        parse_days("Mon,Funday")
    assert describe(5, Window(time(6), time(22), parse_days("Mon,Tue,Wed,Thu,Fri"))) == "every 5 min, Mon–Fri 06:00–22:00"
    assert describe(10, Window()) == "every 10 min"
    assert describe(10, Window(days=("Mon", "Wed")), paused=True) == "every 10 min, Mon Wed (paused)"


def test_overdue_is_two_intervals_late_at_least_ten_minutes():
    now = at("2026-11-04 15:00")
    assert overdue_after(2) == timedelta(minutes=10) and overdue_after(30) == timedelta(minutes=60)
    late = dict(minutes=5, active=True, paused=False, window=Window())
    assert is_overdue(now, next_run_at=now - timedelta(minutes=11), **late)
    assert not is_overdue(now, next_run_at=now - timedelta(minutes=9), **late)
    assert not is_overdue(now, next_run_at=now - timedelta(minutes=11), **{**late, "paused": True})
    assert not is_overdue(now, next_run_at=None, **late)


def test_a_row_whose_stored_days_no_longer_parse_is_never_due():
    row = SimpleNamespace(active_from=None, active_to=None, active_days="Mon,Funday")
    assert not is_due(at("2026-11-04 15:00"), next_run_at=None, paused=False, window=window_of(row))
    ok = SimpleNamespace(active_from=time(6), active_to=time(22), active_days="Wed")
    assert window_of(ok) == Window(time(6), time(22), ("Wed",))
