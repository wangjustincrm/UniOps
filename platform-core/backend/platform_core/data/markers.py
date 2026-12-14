"""Unforgeable execution-option markers (CORE_DESIGN §4.4 Integrity reads, Statement coverage).

A bypass is honoured only when it carries the module-private token object that only this package hands out:
``IntegrityReads`` sets the integrity marker, and ``unscoped(stmt, reason)`` the unscoped one. A bare
``platform_integrity=...`` or ``platform_unscoped=...`` option without its token is forged and refused.
The architecture test lists every caller of ``unscoped``.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

INTEGRITY = "platform_integrity"
UNSCOPED = "platform_unscoped"
_INTEGRITY_TOKEN = object()
_UNSCOPED_TOKEN = object()
_SEEN_TOKEN = object()  # set by the UoW on every statement it inspected; checked by the connection guard
_TOKEN_KEY = {INTEGRITY: "platform_integrity_token", UNSCOPED: "platform_unscoped_token"}
SEEN_KEY = "platform_seen_token"


def integrity_options(reason: str) -> dict[str, Any]:
    return {INTEGRITY: reason, _TOKEN_KEY[INTEGRITY]: _INTEGRITY_TOKEN}


def unscoped(stmt: Any, reason: str) -> Any:
    """Mark a statement as deliberately unscoped (raw SQL text included). Every caller is listed in the
    architecture test (``UNSCOPED_CALLERS``)."""
    if not reason or not isinstance(reason, str):
        raise ValueError("unscoped() needs a reason")
    return stmt.execution_options(**{UNSCOPED: reason, _TOKEN_KEY[UNSCOPED]: _UNSCOPED_TOKEN})


def is_integrity(options: Mapping[str, Any]) -> bool:
    return bool(options.get(INTEGRITY)) and options.get(_TOKEN_KEY[INTEGRITY]) is _INTEGRITY_TOKEN


def is_unscoped(options: Mapping[str, Any]) -> bool:
    return bool(options.get(UNSCOPED)) and options.get(_TOKEN_KEY[UNSCOPED]) is _UNSCOPED_TOKEN


def forged(options: Mapping[str, Any]) -> str | None:
    """The marker name that is present without its token, if any."""
    for name, check in ((INTEGRITY, is_integrity), (UNSCOPED, is_unscoped)):
        if options.get(name) is not None and not check(options):
            return name
    return None


_SUSPENSION_TOKEN = object()
_suspension_claimed = False


def claim_suspension_token() -> object:
    """The token that suspends a data filter. The first call returns it; any later call is refused
    (``data.filter_token_claimed``). Only ``domain.data_filters`` calls it, at import (architecture test)."""
    global _suspension_claimed
    if _suspension_claimed:
        from platform_core.kernel import PlatformError
        raise PlatformError("data.filter_token_claimed")
    _suspension_claimed = True
    return _SUSPENSION_TOKEN


def is_suspension_token(token: object) -> bool:
    return token is _SUSPENSION_TOKEN


def seen_options() -> dict[str, Any]:
    return {SEEN_KEY: _SEEN_TOKEN}


def was_seen(options: Mapping[str, Any] | None) -> bool:
    return bool(options) and options.get(SEEN_KEY) is _SEEN_TOKEN  # type: ignore[union-attr]
