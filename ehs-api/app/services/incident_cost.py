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
                    + I × F              (investigation hours × the investigator's wage,
                                          ★ round 21: only if it was investigated)
                    + G × D              (office hours × the office rate)

where A (hours a shift), B (hours missed on the first day) and C (full shifts
missed) are entered on the incident by HSE, and D, E, F, G and I are HSE's
numbers under Settings → Rules. The inputs are kept on the incident's `extra`
(`lost_time`) and the rates in `ehs_config.lost_time_rules` (`cost`), so no
column was needed; `ehs_incidents.lost_time_hours` holds B + A × C, kept with
the inputs, so every reader of hours lost reads the same number.

★ UAT 20 (c20-cost): "the investigation cost count on every incident that
were investigated … measure the time from when a worker clicks on the 'start
the investigation' button to when they sign and click on the 'save and sign'
button as a starting point … an editable field for the HSE role to confirm".
So I × F is now charged only on an incident that was investigated (signed, or
given hours by HSE), and I is that incident's own hours — HSE's, confirmed or
not, else the measured ones. The Rules figure I stays, for an investigated
incident with no measured time: those signed before the start was recorded,
or whose start was never pressed. An incident not investigated costs no
investigation at all.

★ UAT 22 (c21-clock): "if the investigation is opened again before it is
marked HSE reviewed, track that time also and add the total time together."
The measured time is the first start to the first signature, plus each
reopening to the signature that followed it — those reopened while the
incident did not carry HSE's review (`counted`). A reopening not signed
again yet adds nothing until it is. HSE's hours still replace the lot.

The cost is worked out when it is shown, never stored: the rates are HSE's to
change, and a cost saved at last year's wage would quietly disagree with one
worked out today.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal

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


def office_cost(r: dict[str, Decimal]) -> Decimal:
    """What every incident sent costs the office: G × D."""
    return r["office_hours"] * r["office_rate"]


@dataclass(frozen=True)
class InvestigationTime:
    """An incident's investigation hours, and where they came from."""
    investigated: bool
    # Start to first signature, wall clock — nights and weekends included —
    # plus every counted reopening to its signature (UAT 22).
    measured: Decimal | None
    # HSE's figure, when they have entered one.
    entered: Decimal | None
    # What the cost uses: HSE's, else measured; None for "the Rules figure".
    hours: Decimal | None
    source: str  # entered | measured | rules | none


def measured_hours(started: datetime | None, signed: datetime | None) -> Decimal | None:
    """Hours from the start of the investigation to its first signature, to
    the hundredth. None without both, or with a signature before the start —
    an investigation signed before this was recorded and started again."""
    if started is None or signed is None or signed < started:
        return None
    return _hours(signed - started)


def _hours(delta) -> Decimal:
    secs = Decimal(str(delta.total_seconds()))
    return (secs / Decimal(3600)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _when(v) -> datetime | None:
    if v is None or isinstance(v, datetime):
        return v
    try:
        return datetime.fromisoformat(str(v))
    except ValueError:
        return None


@dataclass(frozen=True)
class Reopening:
    """One reopening of a signed investigation (UAT 22)."""
    at: datetime
    by_name: str | None
    signed_at: datetime | None
    counted: bool
    # Reopened to signed again; None while it is open.
    hours: Decimal | None


def reopenings(raw: list | None) -> list[Reopening]:
    out = []
    for r in raw or []:
        at, signed = _when(r.get("at")), _when(r.get("signed_at"))
        if at is None:
            continue
        hours = _hours(signed - at) if signed is not None and signed >= at else None
        out.append(Reopening(at, r.get("by_name"), signed, bool(r.get("counted", True)), hours))
    return out


def investigation_time(*, started: datetime | None, signed: datetime | None,
                       entered: Decimal | None, reopened: list | None = None) -> InvestigationTime:
    measured = measured_hours(started, signed)
    if measured is not None:
        measured += sum((r.hours for r in reopenings(reopened) if r.counted and r.hours is not None),
                        Decimal(0))
    entered = _num(entered)
    investigated = signed is not None or entered is not None
    if entered is not None:
        return InvestigationTime(investigated, measured, entered, entered, "entered")
    if measured is not None:
        return InvestigationTime(investigated, measured, None, measured, "measured")
    return InvestigationTime(investigated, None, None, None,
                             "rules" if investigated else "none")


def of_incident(incident) -> InvestigationTime:
    return investigation_time(started=incident.investigation_started_at,
                              signed=incident.investigation_signed_at,
                              entered=incident.investigation_hours,
                              reopened=incident.investigation_reopenings)


def investigation_cost(r: dict[str, Decimal], t: InvestigationTime) -> Decimal:
    """I × F, with this incident's I; nothing for one not investigated."""
    if not t.investigated:
        return Decimal(0)
    hours = t.hours if t.hours is not None else r["investigation_hours"]
    return hours * r["investigator_wage"]


def estimate(r: dict[str, Decimal] | None, lost: Decimal | None,
             t: InvestigationTime) -> Decimal | None:
    """One incident's Estimated Incident Cost, or None without the rates."""
    if r is None:
        return None
    return office_cost(r) + investigation_cost(r, t) + (lost or Decimal(0)) * r["employee_wage"]
