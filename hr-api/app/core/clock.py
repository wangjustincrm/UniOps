"""One "today" for hr-api: the plant's calendar day, not UTC's.

The server runs in UTC. From 20:00 (EDT) / 19:00 (EST) Toronto time UTC is
already on the next day, so a UTC date would mark a step overdue a day early,
send the Monday reminders on Sunday evening, and end a viewer grant on the
evening before its end date. Every date-only decision (overdue, reminders,
grant end dates, printed dates) uses today() from here.
"""
from datetime import date, datetime, time, timezone
from zoneinfo import ZoneInfo

from app.core.config import settings


def now() -> datetime:
    """The current instant (UTC). Tests replace this to move the clock."""
    return datetime.now(timezone.utc)


def today() -> date:
    """The company's calendar day (settings.COMPANY_TIMEZONE, America/Toronto)."""
    return local_date(now())


def local_date(at: datetime) -> date:
    """The company's calendar day of an instant (a naive value is taken as UTC)."""
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    return at.astimezone(ZoneInfo(settings.COMPANY_TIMEZONE)).date()


def day_start(d: date) -> datetime:
    """The instant the company's calendar day d begins (local midnight)."""
    return local_at(d, time(0))


def local_at(d: date, t: time) -> datetime:
    """The instant of the company's local time t on calendar day d."""
    return datetime.combine(d, t, tzinfo=ZoneInfo(settings.COMPANY_TIMEZONE))
