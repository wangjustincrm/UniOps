"""Clock and Locale (CORE_DESIGN §4.0)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Protocol, runtime_checkable
from zoneinfo import ZoneInfo

from .time import validate_zone


@runtime_checkable
class Clock(Protocol):
    """now() is aware UTC; zone is the business zone; today() is now() in the business zone."""

    zone: ZoneInfo

    def now(self) -> datetime: ...

    def today(self) -> date: ...


class SystemClock:
    def __init__(self, business_zone: str):
        self.zone = validate_zone(business_zone)

    def now(self) -> datetime:
        return datetime.now(UTC)

    def today(self) -> date:
        return self.now().astimezone(self.zone).date()


class FixedClock:
    """A settable clock for tests; still returns aware UTC."""

    def __init__(self, instant: datetime, business_zone: str):
        self.zone = validate_zone(business_zone)
        self.set(instant)

    def set(self, instant: datetime) -> None:
        if instant.tzinfo is None:
            raise ValueError("FixedClock needs an aware instant")
        self._now = instant.astimezone(UTC)

    def now(self) -> datetime:
        return self._now

    def today(self) -> date:
        return self._now.astimezone(self.zone).date()


@dataclass(frozen=True)
class Locale:
    language: str
    zone: str  # validated IANA key, no default
    date_style: str = "iso"

    def __post_init__(self) -> None:
        validate_zone(self.zone)
        if not self.language:
            raise ValueError("Locale.language is required")
