"""Security events (≈ ABP's SecurityLog, user 2026-11-23): what the module decides about who may do what — a refusal
today — as one event shape, saved by a SecurityLogStore (the Strategy pattern) the composition root chooses. Logins,
MFA and role changes are identity's. The module's store is its own (nothing shared is written); a store writing to
identity's security log is the swap when the project decides it."""
import logging
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from typing import Any, Protocol

from uniops_base import correlation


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
_event_log = logging.getLogger("uniops_base.identity.security")  # the name the sign-in events always had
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


async def emit(action: str, *, user_id: Any = None, user_name: str | None = None, ip: str | None = None,
               **detail: Any) -> None:
    """The one way a module raises a security event (sign-in, sessions, keys, roles...): the logger line, then the
    installed sink (record). Modules depend on this port, never on identity's sign-in internals."""
    await send(event_of(action, user_id=user_id, user_name=user_name, ip=ip, **detail))


def event_of(action: str, *, user_id: Any = None, user_name: str | None = None, ip: str | None = None,
             **detail: Any) -> SecurityEvent:
    """The event as `emit` would raise it now (its correlation id is this request's), to `send` later: after a commit
    (uow.after_committed), so a change undone later in the request leaves no event."""
    return SecurityEvent(action=action, user_id=str(user_id) if user_id else None, user_name=user_name,
                         correlation_id=correlation.current(), client_ip=ip, detail=detail)


def send_after_commit(session: Any, e: SecurityEvent, after: list[SecurityEvent] | None = None) -> None:
    """`e`, said once the caller's transaction is committed: collected in `after` (a connection's caller sends it
    once its block has ended without an error), else after the unit of work's commit (uow.after_committed, which
    refuses any other session: never queued unsent)."""
    if after is not None:
        after.append(e)
        return
    from uniops_base.uow import after_committed
    after_committed(session, lambda: send(e))


async def send(e: SecurityEvent) -> None:
    _event_log.warning("security event %s", asdict(e))
    await record(e)
