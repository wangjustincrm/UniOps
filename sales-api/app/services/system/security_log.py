"""The security log (≈ ABP SecurityLog, user 2026-11-23). Logins, MFA and role changes are identity-api's; Sales
records what it decides itself:

- a data filter turned off by a person (platform/data_filter.disabled), with the reason, in a session of its own;
- every refusal (PermissionDenied → 403): a `sales_log` row, step "security", with the person, the permission, the
  route and the request id, in a session of its own (the refused request's unit of work rolls back);
- at startup, the switches the server runs with (values) and which SALES_SECRET_* variables are set (names only —
  never a value), on stdout and as a `sales_log` row.
"""
from __future__ import annotations

import json
import logging
import os
from typing import Any

from app.platform.authorization import on_denied
from app.platform import correlation
from app.platform.request_log import current_route
from app.platform.security import SecurityEvent, SecurityLogStore
from app.services.system import oplog

STEP = "security"
SWITCHES = ("SALES_PARTNER_WRITES_ENABLED", "SALES_EXTERNAL_EMAIL_ENABLED", "SALES_SCHEDULER_ENABLED")
logger = logging.getLogger("sales.security")


class SalesLogSecurityStore:
    """The Sales-local store: a `sales_log` row, step "security", in a session of its own (the refused request's unit
    of work rolls back). The refusal is also on the request's audit log (its error code and message, platform/exceptions).
    Swap for identity's security log only when the project decides it (nothing shared is written)."""

    async def save(self, e: SecurityEvent, uow: Any) -> None:
        factory = getattr(uow, "_session_factory", None)
        if factory is None:
            return
        async with factory() as s:
            if e.action == "data_filter_disabled":
                text = (f"data filter off: {e.user_name} ({e.role or 'no role'}) turned \"{e.detail.get('filter')}\" off — "
                        f"{e.detail.get('reason')}")
            else:
                what = f"needs {e.permission}" if e.permission else f"{e.action.replace('_', ' ')} (token refused)"
                text = f"refused: {e.user_name} ({e.role or 'no role'}) {what}"
            await oplog.write(s, "WARNING", STEP, text + (f" on {e.route}" if e.route else ""),
                              context={"user_id": e.user_id, "user_name": e.user_name, "role": e.role, "action": e.action,
                                       "permission": e.permission, "route": e.route, **e.detail})
            await s.commit()


STORE: SecurityLogStore = SalesLogSecurityStore()


@on_denied
async def log_refusal(uow: Any, key: str) -> None:
    a = uow.actor
    await STORE.save(SecurityEvent(action="permission_denied", user_id=str(a.user_id) if a.user_id else None,
                                   user_name=a.name, role=a.role, permission=key, route=current_route(),
                                   correlation_id=correlation.current()), uow)


def inactive_listener(session_factory):
    """A token refused because its user is no longer active (platform/principal.py): a security event, in its own
    session (the composition root registers it with the session factory)."""
    class _Uow:  # the store reads the session factory off its unit of work
        _session_factory = session_factory

    async def listen(user_id: Any, state: str, payload: Any) -> None:
        p = payload or {}
        await STORE.save(SecurityEvent(action=f"user_{state}", user_id=str(user_id), user_name=p.get("full_name") or p.get("email") or str(user_id),
                                       role=p.get("role"), route=current_route(), correlation_id=correlation.current(),
                                       detail={"refused": "a valid token of a user who is not active"}), _Uow())
    return listen


def filter_disabled_listener(session_factory):
    """A person turned a data filter off (platform/data_filter.disabled): a security event with the reason, in a session
    and transaction of its own — the caller's rolling back keeps the record (the composition root registers it)."""
    class _Uow:
        _session_factory = session_factory

    async def listen(actor: Any, name: str, reason: str) -> None:
        await STORE.save(SecurityEvent(action="data_filter_disabled", user_id=str(actor.user_id) if actor and actor.user_id else None,
                                       user_name=actor.name if actor else "no actor", role=actor.role if actor else None,
                                       route=current_route(), correlation_id=correlation.current(),
                                       detail={"filter": name, "reason": reason}), _Uow())
    return listen


def switches(settings: Any, environ: dict[str, str] | None = None) -> dict[str, Any]:
    """What the server runs with: the switches' values, and the names (only) of the secrets that are set."""
    env = os.environ if environ is None else environ
    return {**{k: bool(getattr(settings, k, False)) for k in SWITCHES},
            "secrets_set": sorted(k for k, v in env.items() if k.startswith("SALES_SECRET_") and v)}


async def log_startup(settings: Any, session_factory) -> None:
    line = switches(settings)
    logger.info(json.dumps({"event": "startup_switches", **line}, separators=(",", ":")))
    try:
        async with session_factory() as s:
            on = ", ".join(f"{k}={'on' if line[k] else 'off'}" for k in SWITCHES)
            await oplog.write(s, "INFO", STEP, f"server started: {on}; secrets set: {', '.join(line['secrets_set']) or 'none'}",
                              context=line)
            await s.commit()
    except Exception:  # noqa: BLE001 — a log row never stops the server starting
        logger.exception("could not write the startup switches to sales_log")
