"""IntegrationService (CLASS_STRUCTURE §3): a service ANOTHER module calls in process.

The owning module publishes a ``Protocol`` in its ``contracts`` and implements it here. Every public method says who
may call it, or the class is refused: ``@authorize(key)`` checks the caller's user like any service;
``@internal_only(callers=…, reason=…)`` names the modules allowed to call it, whatever the user holds. A permission
in the calling module never implies one in the owning module: the owner decides.

A call keeps the caller's ``ExecutionContext`` and runs in a unit of work of the OWNING module (D0-4), opened read
only and never committed: there is no shared transaction and no lock across modules, so an answer is true at the
instant of the call. Writing methods are a later step; until then the database refuses a write made here.
"""

from __future__ import annotations

import functools
import inspect
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any, ClassVar, TypeVar

from platform_core.data import UnitOfWork, UnitOfWorkFactory
from platform_core.kernel import ConfigError, ExecutionContext, PlatformError

from .crud import ApplicationService, ServiceDeps

F = TypeVar("F", bound=Callable[..., Awaitable[Any]])


@dataclass(frozen=True)
class Access:
    """Who may call one published method: a permission of the user, or a list of modules."""

    permission: str | None = None
    callers: frozenset[str] = frozenset()
    reason: str = ""


def authorize(permission: str) -> Callable[[F], F]:
    """The caller's user needs ``permission`` (a key of the owning module)."""
    if not permission:
        raise TypeError("authorize needs a permission key")
    return _declare(Access(permission=permission))


def internal_only(*, callers: Iterable[str], reason: str) -> Callable[[F], F]:
    """Only the named modules, whatever the user holds. ``reason`` says why the owner allows it."""
    names = frozenset([callers] if isinstance(callers, str) else callers)
    if not names or not reason:
        raise TypeError("internal_only needs callers and a reason")
    return _declare(Access(callers=names, reason=reason))


def _declare(access: Access) -> Callable[[F], F]:
    def mark(fn: F) -> F:
        fn.__platform_access__ = access  # type: ignore[attr-defined]
        return fn
    return mark


class IntegrationService(ApplicationService):
    """Base of a service other modules call. ``caller`` is the calling module, set by the composition root."""

    published: ClassVar[Mapping[str, Access]] = {}

    def __init_subclass__(cls, **kw: Any) -> None:
        super().__init_subclass__(**kw)
        published = dict(cls.published)
        for name, fn in list(cls.__dict__.items()):
            if name.startswith("_") or not callable(fn) and not isinstance(fn, (staticmethod, classmethod, property)):
                continue
            access = getattr(fn, "__platform_access__", None)
            if access is None or not inspect.iscoroutinefunction(fn):
                raise TypeError(f"{cls.__name__}.{name}: integration.unauthorized (an async method with @authorize "
                                "or @internal_only)")
            published[name] = access
            setattr(cls, name, _checked(fn, name, access))
        cls.published = published

    def __init__(self, uow: UnitOfWork, deps: ServiceDeps, *, caller: str | None = None) -> None:
        super().__init__(uow, deps)
        self.caller = caller


def _checked(fn: Callable[..., Awaitable[Any]], name: str, access: Access) -> Callable[..., Awaitable[Any]]:
    @functools.wraps(fn)
    async def call(self: IntegrationService, *args: Any, **kw: Any) -> Any:
        if access.permission is not None:
            await self.authorize(access.permission)
        elif self.caller not in access.callers:
            raise PlatformError("integration.caller_not_allowed", {"method": name, "caller": self.caller})
        return await fn(self, *args, **kw)
    return call


# ── wiring (used by the composition root) ─────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Connection:
    """One module's right to use one protocol of another: what ``ServiceDeps.integrations`` holds."""

    service: type[IntegrationService]
    uows: UnitOfWorkFactory
    deps: ServiceDeps
    caller: str
    methods: frozenset[str]

    def client(self, ctx: ExecutionContext) -> Any:
        return _Client(self, ctx)


def connect(protocol: type, service: type[IntegrationService], *, methods: Iterable[str], caller: str,
            uows: UnitOfWorkFactory, deps: ServiceDeps) -> Connection:
    """Refused when the service lacks a method of the protocol, when ``methods`` names one the protocol lacks, or
    when the owner does not list ``caller`` for one of them."""
    offered = {n for n, v in vars(protocol).items() if not n.startswith("_") and callable(v)}
    names = frozenset(methods)
    missing = sorted((offered - set(service.published)) | (names - offered))
    if missing or not names:
        raise ConfigError("integration.incomplete", {"service": service.__name__, "methods": ",".join(missing)})
    for name in sorted(names):
        access = service.published[name]
        if access.permission is None and caller not in access.callers:
            raise ConfigError("integration.caller_not_allowed",
                              {"caller": caller, "method": f"{service.__name__}.{name}"})
    return Connection(service, uows, deps, caller, names)


class _Client:
    """What the calling service holds: the methods its module declared and nothing else of the owning module."""

    def __init__(self, connection: Connection, ctx: ExecutionContext) -> None:
        self._connection = connection
        self._ctx = ctx

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_") or name not in self._connection.methods:
            raise AttributeError(name)
        return functools.partial(self._call, name)

    async def _call(self, name: str, /, *args: Any, **kw: Any) -> Any:
        c = self._connection
        async with c.uows(self._ctx, join="other_module") as uow:
            await uow.session.connection(execution_options={"postgresql_readonly": True})
            return await getattr(c.service(uow, c.deps, caller=c.caller), name)(*args, **kw)
