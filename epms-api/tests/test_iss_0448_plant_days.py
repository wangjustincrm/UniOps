"""ISS-0448: days waiting / "N days ago" are plant calendar days, counted the
same way by the dashboard, the manual reminder and the Assistant view."""
from datetime import date, datetime, timezone
from types import SimpleNamespace

import pytest

from app.core import plant_days
from app.core.plant_days import plant_day, plant_days_since
from app.core.plant_time import set_plant_tz

TODAY = date(2026, 12, 22)


@pytest.fixture(autouse=True)
def toronto(monkeypatch):
    set_plant_tz("America/Toronto")
    monkeypatch.setattr(plant_days, "plant_today", lambda: TODAY)
    yield
    set_plant_tz("America/Toronto")


def test_yesterday_17h_is_one_day_today():
    # 21 Dec 17:00 EST = 22:00 UTC; under 24 hours before 22 Dec 16:30
    assert plant_days_since(datetime(2026, 12, 21, 22, 0, tzinfo=timezone.utc)) == 1


def test_started_today_is_zero():
    assert plant_days_since(datetime(2026, 12, 22, 5, 5, tzinfo=timezone.utc)) == 0


def test_late_evening_utc_is_still_the_plant_day_before():
    # 03:00 UTC on 22 Dec is 21 Dec 22:00 at the plant
    assert plant_day(datetime(2026, 12, 22, 3, 0, tzinfo=timezone.utc)) == date(2026, 12, 21)
    assert plant_days_since(datetime(2026, 12, 22, 3, 0, tzinfo=timezone.utc)) == 1


def test_naive_datetime_is_utc_and_dates_are_calendar_dates():
    assert plant_days_since(datetime(2026, 12, 22, 3, 0)) == 1
    assert plant_days_since(date(2026, 12, 12)) == 10
    assert plant_days_since(None) == 0
    assert plant_days_since(date(2026, 12, 30)) == 0


def test_dashboard_and_reminder_use_the_same_count():
    from app.crud.dashboard import _days_ago
    from app.services.manual_reminder import _days_waiting
    since = datetime(2026, 12, 21, 22, 0, tzinfo=timezone.utc)
    assert _days_ago(since) == 1
    assert _days_waiting(SimpleNamespace(created_at=since)) == 1
    assert _days_ago(None) == 0
