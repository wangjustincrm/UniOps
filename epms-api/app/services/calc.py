"""Arithmetic for the Assistant's answers, done here and never by the model.

On production (2026-11-13) every figure the model worked out itself was at risk:
October against September in USD was 852.8 %, and two askings answered 852.9 %
and 852.7 %. Totals, counts and averages from the query were right both times.
So differences, changes in percent and shares of a total are computed here from
the query's own figures, and the reply shows the figures used and the formula.

Display (PRD draft AST-055): amounts with thousands separators and two decimal
places; percentages rounded half up to one decimal place; no percentage of a
zero base (the Budget pages show it blank, BUDGET BBVA-002).

Pure functions, no I/O: the same in the built-in Assistant and in assistant-api.
"""
from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

_ONE_DECIMAL = Decimal("0.1")
_CENTS = Decimal("0.01")


def number(value) -> Decimal:
    """A figure from a query row (string, int, float, Decimal or None) as a Decimal."""
    if value is None or value == "":
        return Decimal(0)
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return Decimal(0)


def percent(part, whole) -> Decimal | None:
    """part ÷ whole × 100, rounded half up to one decimal; None for a zero base."""
    whole = number(whole)
    if whole == 0:
        return None
    return (number(part) / whole * 100).quantize(_ONE_DECIMAL, rounding=ROUND_HALF_UP)


def change(current, earlier) -> dict:
    """The change from `earlier` to `current`: figures as strings, the percent
    against `earlier` (None when it is zero)."""
    a, b = number(current), number(earlier)
    diff = a - b
    pct = percent(diff, b)
    return {"current": str(a), "earlier": str(b), "change": str(diff),
            "change_pct": str(pct) if pct is not None else None}


def money(value) -> str:
    """2,345.60 — thousands separators, two decimals, rounded half up."""
    return f"{number(value).quantize(_CENTS, rounding=ROUND_HALF_UP):,.2f}"


def quantity(value) -> str:
    """A count or quantity without trailing zeros: 12, 12.5."""
    d = number(value).normalize()
    return f"{d:f}" if d == d.to_integral() else f"{d:f}".rstrip("0").rstrip(".")


def signed(text: str, value) -> str:
    """'+' before a positive figure; a negative one already has its '−'."""
    return f"+{text}" if number(value) > 0 else text


def change_formula(current, earlier, fmt=money, unit: str = "") -> str:
    """"9,528.00 − 1,000.00 = +8,528.00 (+852.8%)", the percent only over a non-zero base."""
    c = change(current, earlier)
    u = f"{unit} " if unit else ""
    text = f"{u}{fmt(c['current'])} − {u}{fmt(c['earlier'])} = {signed(u + fmt(c['change']), c['change'])}"
    if c["change_pct"] is not None:
        text += f" ({signed(c['change_pct'], c['change_pct'])}%)"
    return text


def shares(rows: list[dict], metric: str, total) -> list[dict]:
    """Each row's share of `total` for `metric`: [{**row, 'share_pct': '45.2' | None}]."""
    return [{**r, "share_pct": (str(p) if (p := percent(r.get(metric), total)) is not None else None)}
            for r in rows]


__all__ = ["number", "percent", "change", "money", "quantity", "signed", "change_formula", "shares"]
