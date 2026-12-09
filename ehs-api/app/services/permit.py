"""Permit rules: what a safe atmosphere is, and when a permit stops being one.

Both of the things in this file are decisions the system must make rather than
accept. They are pure functions for the same reason the statutory clocks are:
these are the calculations that must not be wrong, and a pure function is one a
test can put a standard's own numbers into.

The gas limits are the standard's, not the plant's, and are deliberately not in
`ehs_config`. An employer may add precautions; an employer may not decide that
18.9% oxygen is fine today. Anything the plant genuinely wants to tune goes on
the permit type instead.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal

# ── Atmospheric limits, with the authority for each ─────────────────────────
# CSA Z1006 / Ontario Reg 632 (confined spaces). An atmosphere outside any of
# these is not enterable without respiratory protection, and this module does
# not model "enter anyway with an SCBA" — that is a different plan, not a
# looser threshold.

OXYGEN_MIN_PCT = Decimal("19.5")
OXYGEN_MAX_PCT = Decimal("23.0")
OXYGEN_AUTHORITY = "O. Reg. 632/05 — oxygen 19.5%–23.0%"

LEL_MAX_PCT = Decimal("10.0")
LEL_AUTHORITY = "O. Reg. 632/05 — combustible gas below 10% LEL"

# Occupational exposure limits, Reg 833. CO must be under 25 ppm (25 fails);
# H2S fails only above 10 ppm.
H2S_MAX_PPM = Decimal("10.0")
CO_MAX_PPM = Decimal("25.0")
TOXIC_AUTHORITY = "O. Reg. 833 — occupational exposure limits"

# A gas test goes stale. Reg 632 requires testing "as often as necessary"; the
# plant's working rule is that a reading older than this does not authorise
# entry, and the permit says so rather than leaving it to judgement.
GAS_READING_VALID_MINUTES = 120

# Kinds of permit whose atmospheric test is only a test when all four gases
# were measured. A tank can read 20.9% oxygen and hold hydrogen sulphide; "not
# measured" passed as "fine" for every gas but oxygen (UAT 16 check).
ALL_GASES_REQUIRED_TYPES = frozenset({"CONFINED_SPACE"})


def requires_all_gases(type_code: str | None) -> bool:
    return type_code in ALL_GASES_REQUIRED_TYPES


def unmeasured(
    *, oxygen_pct: Decimal | None, lel_pct: Decimal | None,
    h2s_ppm: Decimal | None, co_ppm: Decimal | None,
) -> list[str]:
    """Which of the four gases have no reading, oxygen excepted — that one
    fails everywhere and `assess_gas` says so itself."""
    return [f"{name} was not measured" for name, value in (
        ("combustible gas (LEL)", lel_pct),
        ("hydrogen sulphide", h2s_ppm),
        ("carbon monoxide", co_ppm),
    ) if value is None]


@dataclass(frozen=True)
class GasVerdict:
    acceptable: bool
    failed: list[str]


def assess_gas(
    *, oxygen_pct: Decimal | None, lel_pct: Decimal | None,
    h2s_ppm: Decimal | None, co_ppm: Decimal | None,
    require_oxygen: bool = True, require_all: bool = False,
) -> GasVerdict:
    """Whether this atmosphere may be entered, and what failed if not.

    A missing oxygen reading fails rather than passes. "We did not measure it"
    and "it was fine" must not produce the same verdict on a confined space —
    that substitution is the recurring feature of confined-space fatalities.
    The other gases are optional because not every job warrants them — a
    hot-work permit outdoors legitimately has none — except where
    `require_all` says the kind of permit needs every one.
    """
    failed: list[str] = []

    if oxygen_pct is None:
        if require_oxygen:
            failed.append("oxygen was not measured")
    elif oxygen_pct < OXYGEN_MIN_PCT:
        failed.append(f"oxygen {oxygen_pct}% is below {OXYGEN_MIN_PCT}%")
    elif oxygen_pct > OXYGEN_MAX_PCT:
        failed.append(f"oxygen {oxygen_pct}% is above {OXYGEN_MAX_PCT}% — enriched")

    if lel_pct is not None and lel_pct >= LEL_MAX_PCT:
        failed.append(f"combustible gas {lel_pct}% LEL is at or above {LEL_MAX_PCT}%")
    if h2s_ppm is not None and h2s_ppm > H2S_MAX_PPM:
        failed.append(f"hydrogen sulphide {h2s_ppm} ppm is above {H2S_MAX_PPM} ppm")
    # ★ UAT 21, HSE: "25 is a fail. 24.9 is a pass" — under 25 ppm, strictly,
    # the same way combustible gas must be under 10% LEL.
    if co_ppm is not None and co_ppm >= CO_MAX_PPM:
        failed.append(f"carbon monoxide {co_ppm} ppm is at or above {CO_MAX_PPM} ppm")

    if require_all:
        failed.extend(unmeasured(oxygen_pct=oxygen_pct, lel_pct=lel_pct,
                                 h2s_ppm=h2s_ppm, co_ppm=co_ppm))

    return GasVerdict(acceptable=not failed, failed=failed)


def reading_is_fresh(taken_at: datetime, now: datetime | None = None) -> bool:
    """Whether a gas reading is recent enough to authorise entry."""
    now = now or datetime.now(timezone.utc)
    return (now - taken_at) <= timedelta(minutes=GAS_READING_VALID_MINUTES)


def effective_status(
    stored_status: str, valid_to: datetime | None, now: datetime | None = None,
    valid_from: datetime | None = None,
) -> str:
    """What the permit actually is, as opposed to what the row last said.

    Computed on every read rather than trusted from the column. A permit that
    ran out at 18:00 is expired at 18:01 whether or not any sweep has run, and
    "the board still says ACTIVE" is exactly how a crew re-enters a space on
    yesterday's authorisation. The sweep reconciles the stored value; it is not
    what anybody is shown.

    The other end is the same rule: a permit issued for this afternoon does not
    authorise anybody this morning. It reads `scheduled` until it starts.
    """
    if stored_status not in ("issued", "suspended"):
        return stored_status
    now = now or datetime.now(timezone.utc)
    if valid_to is not None and now > valid_to:
        return "expired"
    if stored_status == "issued" and valid_from is not None and now < valid_from:
        return "scheduled"
    return stored_status


def missing_precautions(required: list, confirmed: dict) -> list[str]:
    """Which of the type's precautions have not been ticked.

    Returns labels rather than keys: this is shown to whoever is trying to
    issue, and a list of keys tells them nothing about what to go and do.
    """
    out: list[str] = []
    for item in required or []:
        key = item.get("key") if isinstance(item, dict) else str(item)
        if not key:
            continue
        if not confirmed.get(key):
            label = item.get("label") if isinstance(item, dict) else str(item)
            out.append(label or key)
    return out
