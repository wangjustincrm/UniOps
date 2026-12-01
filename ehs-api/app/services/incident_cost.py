"""Lost-time hours and the Estimated Incident Cost (SF-15).

★ UAT 19: "the lost-time hours and incident cost was answered on the last
round. whats preventing implementation?" Nothing any more. HSE's formula from
round 10 was (B×F) + ((A×C)×F) + (D×E) + (G×D); in round 18 we asked whether it
meant the hours away × the employee's wage, plus the time spent investigating ×
the investigator's wage, plus G × D as the office cost of every incident, and
whether the investigation's hours are a number in Rules or entered on each
incident. HSE: "rules", "our math correct", "every incident office cost". So,
for every incident sent (a draft is not an incident yet):

    hours lost      = B + A × C          (lost-time injuries, entered by HSE)
    estimated cost  = hours lost × E     (the employee's wage)
                    + I × F              (investigation hours × the investigator's wage)
                    + G × D              (office hours × the office rate)

where A (hours a shift), B (hours missed on the first day) and C (full shifts
missed) are entered on the incident by HSE, and D, E, F, G and I are HSE's
numbers under Settings → Rules. The inputs are kept on the incident's `extra`
(`lost_time`) and the rates in `ehs_config.lost_time_rules` (`cost`), so no
column was needed; `ehs_incidents.lost_time_hours` holds B + A × C, kept with
the inputs, so every reader of hours lost reads the same number.

The cost is worked out when it is shown, never stored: the rates are HSE's to
change, and a cost saved at last year's wage would quietly disagree with one
worked out today.
"""
from __future__ import annotations

from decimal import Decimal

# The rates under Rules, in the order the page shows them, with HSE's letters.
RATES = (
    ("employee_wage", "E"),
    ("investigator_wage", "F"),
    ("investigation_hours", "I"),
    ("office_rate", "D"),
    ("office_hours", "G"),
)

# The three entered on a lost-time injury.
INPUTS = ("hours_per_shift", "first_day_hours_missed", "shifts_missed")


def _num(v) -> Decimal | None:
    if v is None or v == "" or isinstance(v, bool):
        return None
    try:
        d = Decimal(str(v))
    except Exception:  # noqa: BLE001 — anything not a number is "not set"
        return None
    return d if d >= 0 else None


def rates(lost_time_rules: dict | None) -> dict[str, Decimal] | None:
    """HSE's rates, or None while any of them is not set — a cost worked out
    with a rate missing would read as the whole cost and be short of it."""
    raw = (lost_time_rules or {}).get("cost") or {}
    out = {key: _num(raw.get(key)) for key, _ in RATES}
    if any(v is None for v in out.values()):
        return None
    return out  # type: ignore[return-value]


def missing_rates(lost_time_rules: dict | None) -> list[str]:
    raw = (lost_time_rules or {}).get("cost") or {}
    return [key for key, _ in RATES if _num(raw.get(key)) is None]


def check_rates(raw: dict | None) -> None:
    """Refuse a rate that is not a number of zero or more. Blank is allowed:
    it means not set yet."""
    for key, value in (raw or {}).items():
        if key not in dict(RATES):
            raise ValueError(f"Unknown rate '{key}'")
        if value not in (None, "") and _num(value) is None:
            raise ValueError(f"'{key}' must be a number of zero or more")


def hours_lost(entry: dict | None) -> Decimal | None:
    """B + A × C, or None until all three have been entered."""
    entry = entry or {}
    a, b, c = (_num(entry.get(k)) for k in INPUTS)
    if a is None or b is None or c is None:
        return None
    return b + a * c


def per_incident(r: dict[str, Decimal]) -> Decimal:
    """What every incident costs before any time is lost: I × F + G × D."""
    return r["investigation_hours"] * r["investigator_wage"] + r["office_hours"] * r["office_rate"]


def estimate(r: dict[str, Decimal] | None, lost: Decimal | None) -> Decimal | None:
    """One incident's Estimated Incident Cost, or None without the rates."""
    if r is None:
        return None
    return per_incident(r) + (lost or Decimal(0)) * r["employee_wage"]
