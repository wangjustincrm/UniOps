"""Recurring series expansion logic.

Produces:
  SeriesSpec      — Pydantic model describing a recurrence rule.
  expand_series   — Expand a series into (starts_at, ends_at) occurrence tuples.
  keep_end_after_start — Repair a local window a clock change made empty.
  build_rrule_string — Build an iCal-compatible RRULE string for storage.

Consumed by:
  - app/api/v1/bookings.py  (Task 7)
  - app/api/v1/precheck.py  (Task 7 wiring)
  - Tasks 8, 14, 15
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, field_validator, model_validator


# ─────────────────────────────────────────────────────────────────────────────
# SeriesSpec
# ─────────────────────────────────────────────────────────────────────────────

class SeriesSpec(BaseModel):
    """Recurring series parameters.

    Exactly one of ``count`` or ``until`` must be provided.
    ``interval`` must be >= 1 (default 1).
    ``freq`` is "daily" or "weekly".
    """
    freq: Literal["daily", "weekly"]
    interval: int = 1
    count: int | None = None
    until: date | None = None

    @field_validator("interval")
    @classmethod
    def _interval_positive(cls, v: int) -> int:
        if v < 1:
            raise ValueError("interval must be >= 1")
        return v

    @model_validator(mode="after")
    def _exactly_one_of_count_or_until(self) -> "SeriesSpec":
        has_count = self.count is not None
        has_until = self.until is not None
        if has_count and has_until:
            raise ValueError("Provide exactly one of 'count' or 'until', not both")
        if not has_count and not has_until:
            raise ValueError("One of 'count' or 'until' is required")
        return self


# ─────────────────────────────────────────────────────────────────────────────
# expand_series
# ─────────────────────────────────────────────────────────────────────────────

def keep_end_after_start(
    start: datetime, end: datetime, duration: timedelta,
) -> tuple[datetime, datetime]:
    """Return (start, end) unless the end is not after the start, as real time.

    That only happens on the day the clocks change, around the change itself:
    02:30-03:30 on the March Sunday starts and ends at the same instant, because
    02:30 does not exist and is read as 03:30. The meeting then keeps its
    ``duration``. Compared in UTC: two datetimes of the same ZoneInfo compare by
    what the clock shows, not by the instant.
    """
    start_utc = start.astimezone(timezone.utc)
    if end.astimezone(timezone.utc) > start_utc:
        return start, end
    return start, (start_utc + duration).astimezone(start.tzinfo)


def expand_series(
    starts_at: datetime,
    ends_at: datetime,
    spec: SeriesSpec,
    *,
    advance_days: int,
    tz: ZoneInfo,
) -> tuple[list[tuple[datetime, datetime]], bool]:
    """Expand a series spec into a list of (starts_at, ends_at) occurrence tuples.

    Rules:
    - First occurrence = given starts_at / ends_at (preserved as-is).
    - ``weekly`` recurs on the same weekday as starts_at, every ``interval`` weeks.
    - ``daily`` recurs every ``interval`` days.
    - Every occurrence keeps the first one's local start and end time in ``tz``,
      also when the clocks change in between (ISS-0373). A local time skipped by
      the change is read with the offset before it (02:30 becomes 03:30), one
      that occurs twice is the first of the two: the zoneinfo default, and what
      RFC 5545 prescribes for the invitation's RRULE.
    - ``until`` is inclusive (local date in ``tz``): include occurrence if its
      local date <= until.
    - Occurrences beyond now + advance_days are silently dropped AFTER the
      count/until cap is applied.
    - Raises ValueError if the total candidate occurrences (before advance-window
      trimming) would exceed 60.

    Args:
        starts_at:    First occurrence start (timezone-aware).
        ends_at:      First occurrence end (timezone-aware).
        spec:         SeriesSpec describing freq/interval/count/until.
        advance_days: Maximum days into the future; occurrences beyond are dropped.
        tz:           Company time zone: the local times and dates are in it.

    Returns:
        Tuple of (occurrences, truncated) where:
        - occurrences: list of (starts_at, ends_at) tuples, chronological order.
        - truncated: True when the advance-window cap dropped at least one
          occurrence (i.e. the series was shortened relative to count/until).
    """
    duration = ends_at.astimezone(timezone.utc) - starts_at.astimezone(timezone.utc)
    local_start = starts_at.astimezone(tz)
    local_end = ends_at.astimezone(tz)
    now = datetime.now(tz)
    cutoff = now + timedelta(days=advance_days)

    step_days = spec.interval * (7 if spec.freq == "weekly" else 1)

    # First pass: generate all candidate occurrences (ignoring advance-window).
    # This is used to enforce the >60 guard BEFORE any advance-window trimming.
    candidates: list[tuple[datetime, datetime]] = []

    while True:
        # Days are added to the local time, not to the UTC instant: the local
        # day of a clock change is 23 or 25 hours long.
        offset = timedelta(days=len(candidates) * step_days)

        # until: check local date (inclusive)
        if spec.until is not None and (local_start + offset).date() > spec.until:
            break

        # count: check iteration limit
        if spec.count is not None and len(candidates) >= spec.count:
            break

        if not candidates:
            candidates.append((starts_at, ends_at))
        else:
            occ_start, occ_end = keep_end_after_start(
                local_start + offset, local_end + offset, duration,
            )
            # Back to the zone the request came in, as the first occurrence.
            candidates.append((
                occ_start.astimezone(starts_at.tzinfo), occ_end.astimezone(starts_at.tzinfo),
            ))

        # Guard: >60 candidates → raise
        if len(candidates) > 60:
            raise ValueError(
                "Recurring series would generate more than 60 occurrences. "
                "Reduce count or shorten the until date."
            )

    # Second pass: apply advance-window cap (silently drop beyond now+advance_days).
    # truncated=True signals to the caller that the series was shortened; the
    # caller surfaces this as series_truncated=True in BookingCreatedOut so the
    # client knows the response does not cover the full requested series.
    occurrences = [
        (s, e) for s, e in candidates if s <= cutoff
    ]
    truncated = len(occurrences) < len(candidates)

    return occurrences, truncated


# ─────────────────────────────────────────────────────────────────────────────
# build_rrule_string
# ─────────────────────────────────────────────────────────────────────────────

def build_rrule_string(spec: SeriesSpec, actual_count: int) -> str:
    """Build an iCal-compatible RRULE string for storage.

    Always emits COUNT based on the *actual* number of occurrences created, so
    the stored RRULE exactly describes the DB rows.  UNTIL is never used because
    a UTC UNTIL value (``T235959Z``) is semantically wrong for local-time series
    (off-by-hours in non-UTC zones) and would advertise more occurrences than
    the DB holds when the advance-window cap truncates the series.

    Format: ``FREQ=...;INTERVAL=...;COUNT={actual_count}``

    Args:
        spec:         SeriesSpec (freq/interval retained; count/until ignored).
        actual_count: The exact number of occurrence rows committed to the DB.

    Returns:
        RRULE string, e.g. ``"FREQ=WEEKLY;INTERVAL=1;COUNT=4"``.
    """
    parts = [
        f"FREQ={spec.freq.upper()}",
        f"INTERVAL={spec.interval}",
        f"COUNT={actual_count}",
    ]
    return ";".join(parts)
