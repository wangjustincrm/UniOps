"""Key text and value formats on the wire (API contract §2.3; DSC §1.9, §1.22). Frozen: golden samples in
tests/golden/keys_formats.json must match byte for byte."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from platform_core.kernel import BusinessError


def _part_text(value: Any) -> str:
    if isinstance(value, bool) or value is None or isinstance(value, float):
        raise TypeError(f"no key text for {type(value).__name__}")
    if isinstance(value, int):
        return str(value)
    if isinstance(value, uuid.UUID):
        return str(value)  # lower case, hyphenated
    if isinstance(value, str):
        return value
    raise TypeError(f"no key text for {type(value).__name__}")


def key_text(value: Any) -> str:
    """int → decimal digits; UUID → lower hyphenated; str unchanged; a composite (tuple) → each part with
    "%"→"%25" then ","→"%2C", joined by ",". An entity gives its ``get_keys()``."""
    get_keys = getattr(value, "get_keys", None)
    if callable(get_keys):
        keys = get_keys()
        value = keys[0] if len(keys) == 1 else tuple(keys)
    if isinstance(value, tuple):
        return ",".join(_part_text(p).replace("%", "%25").replace(",", "%2C") for p in value)
    return _part_text(value)


def _parse_part(text: str, typ: type) -> Any:
    if typ is int:
        if not text.isascii() or not text.isdigit() or (len(text) > 1 and text[0] == "0"):
            raise ValueError
        return int(text)
    if typ is uuid.UUID:
        u = uuid.UUID(text)
        if str(u) != text:
            raise ValueError  # only the canonical lower hyphenated form
        return u
    if typ is str:
        return text
    raise TypeError(f"no key parser for {typ!r}")


def parse_key_text(text: str, types: Sequence[type]) -> tuple[Any, ...]:
    """Inverse of ``key_text``. A wrong part count or form → BusinessError field.invalid."""
    parts = text.split(",") if len(types) > 1 else [text]
    if len(parts) != len(types):
        raise BusinessError("field.invalid", {"field": "key"})
    try:
        return tuple(_parse_part(p.replace("%2C", ",").replace("%25", "%") if len(types) > 1 else p, t)
                     for p, t in zip(parts, types))
    except ValueError:
        raise BusinessError("field.invalid", {"field": "key"}) from None


def format_instant(value: datetime) -> str:
    """"YYYY-MM-DDTHH:MM:SS[.ffffff]Z" in UTC; the fraction is omitted when 0, else 6 digits."""
    if value.tzinfo is None or value.utcoffset() is None:
        raise TypeError("an instant must be timezone-aware")
    utc = value.astimezone(UTC)
    base = utc.strftime("%Y-%m-%dT%H:%M:%S")
    return f"{base}.{utc.microsecond:06d}Z" if utc.microsecond else f"{base}Z"


def canonical_decimal(value: Decimal) -> str:
    """Minimal scale, plain notation, no exponent, "-0" → "0": "3.5", "100", "0"."""
    if not isinstance(value, Decimal) or not value.is_finite():
        raise TypeError("canonical_decimal takes a finite Decimal")
    if value.is_zero():
        return "0"
    text = format(value.normalize(), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text
