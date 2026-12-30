"""Comparing document currencies."""

# Invoices store the yuan as RMB, purchase orders as CNY (same alias as
# finance-api services/fx_rates.py CURRENCY_ALIASES).
_ALIASES = {"RMB": "CNY"}


def currency_key(code: str | None) -> str:
    """The code to compare by; a document without one is in CAD."""
    c = (code or "CAD").strip().upper()
    return _ALIASES.get(c, c)


def same_currency(a: str | None, b: str | None) -> bool:
    return currency_key(a) == currency_key(b)
