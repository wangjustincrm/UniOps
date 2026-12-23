"""When a scheduled thing is due (phase 2 gap 5, ported from the first module's `domain/schedule.py`): every N
minutes, unless paused, inside an optional active window, in business time (clock.py: Toronto), so the window
follows daylight saving.

The window: `active_from`–`active_to` on `active_days` (empty = every day). An end before the start crosses
midnight, and belongs to the day it started: Fri 22:00–02:00 covers Saturday 01:00 (and not Sunday 01:00 when
Saturday is not listed).

Unchanged from the original but for the clock's import and `window_of` (any object with the three fields)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timedelta
from typing import Any

from uniops_base.clock import clock

DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def parse_days(raw: str | None) -> tuple[str, ...]:
    """'Mon,Wed' → ('Mon', 'Wed') in week order; empty → () (every day). Raises ValueError on an unknown day."""
    days = {d.strip().capitalize()[:3] for d in (raw or "").split(",") if d.strip()}
    bad = days - set(DAYS)
    if bad:
        raise ValueError(f"not a day: {', '.join(sorted(bad))} (Mon … Sun)")
    return tuple(d for d in DAYS if d in days)


def format_days(days: Any) -> str | None:
    return ",".join(d for d in DAYS if d in set(days)) or None


@dataclass(frozen=True)
class Window:
    start: time | None = None
    end: time | None = None
    days: tuple[str, ...] = ()

    def contains(self, at: datetime) -> bool:
        local = clock().to_business(at)
        day, t = local.date(), local.time()
        if self.start is not None and self.end is not None and self.start != self.end:
            if self.start < self.end:
                if not self.start <= t < self.end:
                    return False
            elif t >= self.start:
                pass  # the evening part: today's window
            elif t < self.end:
                day -= timedelta(days=1)  # the early-morning part belongs to yesterday's window
            else:
                return False
        return not self.days or DAYS[day.weekday()] in self.days


def window_of(row: Any) -> Window:
    """The window of a row with `active_from`, `active_to` and `active_days` (a connection). A stored day that no
    longer parses counts as no day at all: the row is never due rather than due every day."""
    try:
        days = parse_days(getattr(row, "active_days", None))
    except ValueError:
        return Window(days=("never",))
    return Window(getattr(row, "active_from", None), getattr(row, "active_to", None), days)


def is_due(now: datetime, *, next_run_at: datetime | None, paused: bool, window: Window) -> bool:
    """Not paused, inside the window, and its next run time reached (none yet: now)."""
    return not paused and window.contains(now) and (next_run_at is None or now >= next_run_at)


def overdue_after(minutes: int) -> timedelta:
    """How late a run may be before it counts as overdue: 2 intervals, at least 10 minutes."""
    return timedelta(minutes=max(2 * minutes, 10))


def is_overdue(now: datetime, *, next_run_at: datetime | None, minutes: int, active: bool, paused: bool,
               window: Window) -> bool:
    """A job that should have run and did not: active, not paused, inside its window now, and its next run more than
    overdue_after(minutes) ago. (Whether the scheduler runs at all is the caller's question.)"""
    return (active and not paused and next_run_at is not None and window.contains(now)
            and now > next_run_at + overdue_after(minutes))


def next_run(started_at: datetime, minutes: int) -> datetime:
    """The cadence runs from the start of the last run."""
    return started_at + timedelta(minutes=minutes)


def describe(minutes: int, window: Window, paused: bool = False) -> str:
    """"every 5 min, Mon–Fri 06:00–22:00" (a list's Schedule column says the same)."""
    out = f"every {minutes} min"
    if window.days and len(window.days) < 7 and all(d in DAYS for d in window.days):
        idx = [DAYS.index(d) for d in window.days]
        run = idx == list(range(idx[0], idx[-1] + 1)) and len(idx) > 2
        out += ", " + (f"{window.days[0]}–{window.days[-1]}" if run else " ".join(window.days))
    if window.start is not None and window.end is not None:
        out += f" {window.start:%H:%M}–{window.end:%H:%M}"
    return out + (" (paused)" if paused else "")


__all__ = ["DAYS", "Window", "describe", "format_days", "is_due", "is_overdue", "next_run", "overdue_after",
           "parse_days", "window_of"]
