"""Authorization at the service (design §13.5, STEP 1 2026-10-29).

Every application service declares the permission each operation needs and
checks it itself, at the start of the operation — before anything is read
for it or written — so the same rule holds whether the caller is an HTTP
endpoint, a job or another service:

    class PartnerService(CrudService[...]):
        read_permission = "mod.read"
        write_permission = "mod.config"

    class OrderService:
        @requires("mod.operate")
        async def release_hold(self, ...): ...

        @requires("mod.operate", system=True)   # the scheduler may run it
        async def auto_release(self, ...): ...

A person passes when the unit of work's permission checker says so (the
business code wires the UniOps role matrix there). The system actor passes
only where the declaration says `system=True`; everywhere else it is refused
like a person without the key. HTTP routers enforce nothing of their own.
"""
from __future__ import annotations

import functools
import logging
from collections.abc import Awaitable, Callable
from typing import Any, TypeVar

from uniops_base.actors import Actor
from uniops_base.errors import BusinessError

# (session, actor, permission key) → allowed?
PermissionChecker = Callable[[Any, Actor, str], Awaitable[bool]]

F = TypeVar("F", bound=Callable[..., Awaitable[Any]])


class PermissionDenied(BusinessError):
    status_code = 403

    def __init__(self, key: str, actor: Actor) -> None:
        who = "the system actor" if actor.is_system else "you"
        super().__init__("auth.forbidden", f"{who} may not do this (needs {key})", {"permission": key})


class NetworkZoneDenied(PermissionDenied):
    """Granted, but not from this network (P1.1b §10): said with the zones it counts from and the address the server
    saw, so the person (or IT, for a NAT hairpin) can tell why."""

    def __init__(self, key: str, actor: Actor, zones: list[str]) -> None:
        net = getattr(actor, "network", None)
        ip = str(net.ip) if net is not None and net.ip is not None else None
        ingress = getattr(net, "ingress", None)
        via = f" via {ingress}" if ingress else ""
        BusinessError.__init__(
            self, "auth.network_zone",
            f"available only from {' or '.join(zones)}; this connection came from {ip or 'an unknown address'}{via}",
            {"permission": key, "zones": zones, "ip": ip, "ingress": ingress})


# Who hears of a refusal (≈ ABP SecurityLog): the module registers its listener (e.g. a security log row). A listener
# failing never changes the answer; it runs before the refusal is raised, outside the caller's unit of work.
DeniedListener = Callable[[Any, str], Awaitable[None]]
_denied_listeners: list[DeniedListener] = []
_log = logging.getLogger(__name__)


def on_denied(listener: DeniedListener) -> DeniedListener:
    if listener not in _denied_listeners:
        _denied_listeners.append(listener)
    return listener


def off_denied(listener: DeniedListener) -> None:
    """No longer told (an app's security log replaced by the next one's)."""
    if listener in _denied_listeners:
        _denied_listeners.remove(listener)


async def _refuse(uow: Any, key: str, actor: Actor) -> PermissionDenied:
    for listener in _denied_listeners:
        try:
            await listener(uow, key)  # a listener reads uow.actor.network for the zones (a security event's detail)
        except Exception:  # noqa: BLE001 — the refusal stands whatever the log does
            _log.exception("a refusal listener failed")
    explain = getattr(uow, "explain", None)
    if explain is not None and not actor.is_system:
        zones = await explain(uow.session, actor, key)
        if zones:
            return NetworkZoneDenied(key, actor, zones)
    return PermissionDenied(key, actor)


async def authorize(uow: Any, key: str, *, system: bool = False) -> None:
    """Raises PermissionDenied unless the unit of work's actor may use `key`."""
    actor: Actor = uow.actor
    if actor.is_system:
        if system:
            return
        raise await _refuse(uow, key, actor)
    checker: PermissionChecker | None = getattr(uow, "permissions", None)
    if checker is None:
        raise RuntimeError("no permission checker is wired into the unit of work factory")
    granted: dict[str, bool] | None = getattr(uow, "granted", None)
    if granted is None:
        ok = await checker(uow.session, actor, key)
    elif key in granted:
        ok = granted[key]
    else:
        ok = granted[key] = await checker(uow.session, actor, key)
    if not ok:
        raise await _refuse(uow, key, actor)


async def may(uow: Any, key: str) -> bool:
    """Whether the actor may use `key`: a question, not a refusal (no security event, nothing raised) — for what a page
    offers. Never true for the system actor. The operation itself still calls `authorize`."""
    actor: Actor = uow.actor
    checker: PermissionChecker | None = getattr(uow, "permissions", None)
    if actor.is_system or checker is None:
        return False
    granted: dict[str, bool] | None = getattr(uow, "granted", None)
    if granted is None:
        return await checker(uow.session, actor, key)
    if key not in granted:
        granted[key] = await checker(uow.session, actor, key)
    return granted[key]


def note_action(service: str, method: str) -> None:
    from uniops_base.auditing.scope import current_scope
    scope = current_scope()
    if scope is not None:
        scope.add_action(service, method)


def requires(key: str, *, system: bool = False) -> Callable[[F], F]:
    """Method decorator for application services (`self.uow` is the unit of
    work): checks `key` before the method body runs."""
    def decorate(fn: F) -> F:
        @functools.wraps(fn)
        async def wrapper(self: Any, *args: Any, **kwargs: Any) -> Any:
            await authorize(self.uow, key, system=system)
            note_action(type(self).__name__, fn.__name__)  # ≈ AuditLogAction: the service method that runs
            return await fn(self, *args, **kwargs)
        wrapper.__requires__ = (key, system)  # type: ignore[attr-defined]
        return wrapper  # type: ignore[return-value]
    return decorate
