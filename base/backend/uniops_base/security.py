"""Security events (≈ ABP's SecurityLog, user 2026-11-23): what the module decides about who may do what — a refusal
today — as one event shape, saved by a SecurityLogStore (the Strategy pattern) the composition root chooses. Logins,
MFA and role changes are identity's. The module's store is its own (nothing shared is written); a store writing to
identity's security log is the swap when the project decides it."""
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass
class SecurityEvent:
    action: str                     # e.g. "permission_denied"
    user_id: str | None = None
    user_name: str | None = None
    role: str | None = None
    permission: str | None = None
    route: str | None = None
    correlation_id: str | None = None
    client_ip: str | None = None
    detail: dict[str, Any] = field(default_factory=dict)


def login_as(actor: Any) -> dict[str, Any]:
    """For an event's detail: the real person, where the actor is acting as another (Login-as). Nothing otherwise."""
    real = getattr(actor, "impersonator_id", None)
    return {} if real is None else {"login_as_by": actor.impersonator_name, "login_as_by_id": str(real)}


class SecurityLogStore(Protocol):
    async def save(self, event: SecurityEvent, uow: Any) -> None: ...


# Where the platform's own events (identity: sign-in, sign-out, sessions revoked, Login-as, accounts linked) are also
# saved: the installed security log (security_log.SecurityLog.install), or nowhere. The logger line stays either way.
Sink = Callable[[SecurityEvent, str], Awaitable[None]]
_sink: Sink | None = None
_log = logging.getLogger(__name__)
# the rest are WARNING
INFO_ACTIONS = frozenset({"login_succeeded", "logout", "idp_sign_in_succeeded", "idp_code_sent",
                          "idp_session_ended", "idp_password_expired", "idp_password_changed",
                          "idp_reset_completed", "idp_key_created", "idp_key_dropped"})


def use_sink(sink: Sink | None) -> None:
    global _sink
    _sink = sink


def current_sink() -> Sink | None:
    return _sink


async def record(event: SecurityEvent) -> None:
    """Save an event through the installed sink, in its own transaction; a failure is logged, never raised (signing in
    or out never fails because the log could not be written)."""
    if _sink is None:
        return
    try:
        await _sink(event, "INFO" if event.action in INFO_ACTIONS else "WARNING")
    except Exception:  # noqa: BLE001
        _log.exception("could not save the security event %s", event.action)
