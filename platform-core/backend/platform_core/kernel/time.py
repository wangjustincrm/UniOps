"""Zones and local-to-instant conversion (CORE_DESIGN §4.0, §4.1 Time model)."""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, time
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .errors import BusinessError


# Fixed-offset keys are refused (§1 rule 12, §4.0: "never with a fixed offset"): Etc/GMT±N, UTC±N, GMT±N and the
# legacy fixed abbreviations. Plain UTC (and its aliases) is a valid IANA zone and stays allowed.
_FIXED_OFFSET = re.compile(r"^(Etc/)?(GMT|UTC|UCT|UT)[+-]\d", re.IGNORECASE)
_FIXED_LEGACY = frozenset({"EST", "MST", "HST", "ETC/GMT+0", "ETC/GMT-0", "GMT+0", "GMT-0"})


def validate_zone(key: str) -> ZoneInfo:
    """Every IANA key is validated; there is no default zone and no fixed-offset zone."""
    if not isinstance(key, str) or not key or key.startswith(("+", "-")) or _FIXED_OFFSET.match(key) \
            or key.upper() in _FIXED_LEGACY:
        raise BusinessError("time.zone_invalid", {"zone": str(key)[:64]})
    try:
        return ZoneInfo(key)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise BusinessError("time.zone_invalid", {"zone": key[:64]}) from exc


def to_instant(local: datetime, zone: str, *, on_gap: Literal["raise", "shift_forward"] = "raise",
               on_fold: Literal["earlier", "later"] = "earlier") -> datetime:
    """The only local -> UTC conversion. Uses zoneinfo ``fold`` and checks the round trip.

    gap (a wall-clock time that does not exist): ``raise`` -> 422 time.nonexistent_local;
    ``shift_forward`` -> the instant that many minutes after the transition (02:30 -> 03:30).
    fold (a wall-clock time that occurs twice): ``earlier`` or ``later`` instant.
    """
    if local.tzinfo is not None:
        raise ValueError("to_instant takes a naive local datetime")
    if on_gap not in ("raise", "shift_forward") or on_fold not in ("earlier", "later"):
        raise ValueError("invalid on_gap/on_fold policy")
    tz = validate_zone(zone)
    candidates = [local.replace(tzinfo=tz, fold=f).astimezone(UTC) for f in (0, 1)]
    round_trips = [c for c in candidates if c.astimezone(tz).replace(tzinfo=None) == local]
    if not round_trips:  # gap
        if on_gap == "raise":
            raise BusinessError("time.nonexistent_local", {"local": local.isoformat(), "zone": zone})
        return max(candidates)
    distinct = sorted(set(round_trips))
    if len(distinct) == 1:
        return distinct[0]
    return distinct[0] if on_fold == "earlier" else distinct[-1]


def start_of_day(d: date, zone: str) -> datetime:
    """Aware UTC instant of local midnight (a midnight inside a gap shifts forward)."""
    return to_instant(datetime.combine(d, time()), zone, on_gap="shift_forward", on_fold="earlier")
