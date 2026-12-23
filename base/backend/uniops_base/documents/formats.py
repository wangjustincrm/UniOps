"""How a document writes a value (no renderer): amounts with thousands separators, quantities as people write them,
a date as stored (a `date` is never shifted by a time zone)."""
from __future__ import annotations

from datetime import date
from decimal import Decimal


def money(v: Decimal | None) -> str:
    return "" if v is None else f"{v:,.2f}"


def qty(v: object) -> str:
    """A quantity as people write it: 1,200 · 12.5 (no trailing zeros)."""
    if v is None or v == "":
        return ""
    d = v if isinstance(v, Decimal) else Decimal(str(v))
    s = f"{d.normalize():,f}"
    return s.rstrip("0").rstrip(".") if "." in s else s


def day(v: date | None) -> str:
    return v.strftime("%d-%b-%Y") if v else ""


__all__ = ["day", "money", "qty"]
