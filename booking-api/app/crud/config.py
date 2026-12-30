"""CRUD for BookingConfig — singleton row pattern."""
from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.booking_config import BookingConfig, DEFAULT_RULES


async def get_or_create_config(db: AsyncSession) -> BookingConfig:
    """Return the singleton BookingConfig row, creating it with defaults if absent."""
    result = await db.execute(select(BookingConfig).limit(1))
    config = result.scalar_one_or_none()
    if config is None:
        config = BookingConfig(
            smtp_settings={},
            rules=dict(DEFAULT_RULES),
            organizer_mode="system",
        )
        db.add(config)
        await db.flush()
        await db.refresh(config)
    return config


# ── Booking rules: checks on save, safe values on read (ISS-0419) ───────────
# BK-ADM-01 lists the rules and their defaults. An empty value used to be
# saved, and every booking then failed with a 500 (None compared with a number).

# key -> (label on Settings > Booking Rules, smallest allowed value)
_INT_RULES: dict[str, tuple[str, int]] = {
    "slot_minutes": ("Slot Minutes", 1),
    "min_duration_minutes": ("Min Duration (minutes)", 1),
    "max_duration_minutes": ("Max Duration (minutes)", 1),
    "advance_days": ("Advance Booking Days", 0),
}
_TIME_RULES: dict[str, str] = {
    "default_open_start": "Default Open Start",
    "default_open_end": "Default Open End",
}
_HHMM = re.compile(r"^([01][0-9]|2[0-3]):[0-5][0-9]$")


def _as_int(v) -> int | None:
    """A whole number (5 or 5.0); None for anything else, booleans included."""
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, float) and v.is_integer():
        return int(v)
    return None


def _as_hhmm(v) -> str | None:
    return v if isinstance(v, str) and _HHMM.match(v) else None


def rules_errors(rules: dict) -> list[str]:
    """What is wrong with a set of booking rules, one message per field."""
    errors: list[str] = []
    for key, (label, lowest) in _INT_RULES.items():
        v = rules.get(key)
        n = _as_int(v)
        if v is None or v == "":
            errors.append(f"{label} is required.")
        elif n is None:
            errors.append(f"{label} must be a whole number.")
        elif n < lowest:
            errors.append(f"{label} cannot be negative." if lowest == 0
                          else f"{label} must be at least {lowest}.")
    for key, label in _TIME_RULES.items():
        v = rules.get(key)
        if v is None or v == "":
            errors.append(f"{label} is required.")
        elif _as_hhmm(v) is None:
            errors.append(f"{label} must be a time (HH:MM).")
    lo, hi = _as_int(rules.get("min_duration_minutes")), _as_int(rules.get("max_duration_minutes"))
    if lo is not None and hi is not None and lo >= 1 and hi >= 1 and lo > hi:
        errors.append("Min Duration (minutes) cannot be greater than Max Duration (minutes).")
    start, end = _as_hhmm(rules.get("default_open_start")), _as_hhmm(rules.get("default_open_end"))
    if start and end and start >= end:
        errors.append("Default Open Start must be before Default Open End.")
    return errors


def effective_rules(rules: dict | None) -> dict:
    """The stored rules for use: a missing or unusable value reads as its
    default (BK-ADM-01), so a bad stored value cannot crash a booking. The
    stored row is not changed."""
    out = {**DEFAULT_RULES, **(rules or {})}
    for key, (_label, lowest) in _INT_RULES.items():
        n = _as_int(out.get(key))
        out[key] = n if n is not None and n >= lowest else DEFAULT_RULES[key]
    for key in _TIME_RULES:
        out[key] = _as_hhmm(out.get(key)) or DEFAULT_RULES[key]
    return out
