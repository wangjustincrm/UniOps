"""Day counts on the plant calendar (UI-DATE-003, ISS-0448).

"Days waiting", "N days ago" and reminder day counts are whole PLANT CALENDAR
days, not 24-hour periods: a step that started yesterday at 17:00 has waited
1 day this morning, one that started today 0. The lists and the dashboard (the
web apps' Shell plantDaysSince), the approval timeline, the manual reminder and
the Assistant all count this one way, so they show the same number.
"""
from __future__ import annotations

from datetime import date, datetime

from app.core.plant_time import plant_today, to_plant


def plant_day(value: date | datetime) -> date:
    """The plant calendar date of a value. A datetime is an instant (a naive
    one is UTC, as the app stores it); a date is already a calendar date."""
    if isinstance(value, datetime):
        return to_plant(value).date()
    return value


def plant_days_since(value: date | datetime | None, today: date | None = None) -> int:
    """Whole plant calendar days from `value` to today (never below 0; 0 for
    None)."""
    if value is None:
        return 0
    return max(0, ((today or plant_today()) - plant_day(value)).days)
