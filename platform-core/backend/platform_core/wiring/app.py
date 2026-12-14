"""create_app and Wiring (CORE §4.8 *Composition root*; CLASS_STRUCTURE §2.6), stage-1 subset.

The composition root builds every runtime object once and passes it explicitly; nothing is discovered. One engine
and one ``UnitOfWorkFactory`` per module (D0-1): in stage 1 they may share a URL; separate database roles per
module come with the role grants. The platform engine serves identity, access and the AuditSink.
Module UoWs carry ``AuditWriter``, so a write and its success row share one transaction.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, AsyncIterator

import hashlib
import secrets

import httpx
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncEngine

from platform_core.access import EffectivePermissions, PermissionChecker, PermissionDef
from platform_core.auditing import AuditSink, AuditWriter, HistoryHook, HistoryWriter
from platform_core.data import (ConstraintCode, ConstraintCodes, DataFilterDef, UnitOfWorkFactory, default_data_hooks,
                                make_engine, make_sessionmaker, scoped_classes)
from platform_core.http import (ActorTags, AuthSettings, CorrelationMiddleware, HttpRuntime, ModuleRuntime,
                                PlatformRouter, Principal, RequestContexts, app_config_router, auth_router,
                                build_openapi, health_router, include_api, install_problem_handlers, openapi_json)
from platform_core.query import DEFAULT_PAGE_SIZE
from platform_core.identity import Csrf, OidcClient, OidcSettings, SessionConfig, Sessions, UserNames
from platform_core.kernel import Clock, ConfigError, Locale, SystemClock
from platform_core.records import ScopePolicy, UowView
from platform_core.services import Connection, IntegrationService, ServiceDeps, connect


@dataclass(frozen=True)
class ModuleDef:
    """What a module hands to the composition root (its ``module.py``)."""

    name: str  # = its schema
    routers: Sequence[PlatformRouter] = ()
    constraint_codes: Sequence[ConstraintCode] = ()
    permissions: Sequence[PermissionDef] = ()
    provides: Mapping[type, type[IntegrationService]] = field(default_factory=dict)  # protocol → implementation
    uses: Mapping[type, Sequence[str]] = field(default_factory=dict)  # other modules' protocol → methods called
    base: type | None = None  # the module's declarative Base: what it maps (scope check, wiring report)
    # which rows of its Scoped records an actor may read or change; required when it maps one (AllScope() = all rows)
    scope_policy: ScopePolicy | None = None
    data_filters: Sequence[DataFilterDef] = ()  # the module's own filters, beside the platform's soft delete


@dataclass(frozen=True)
class AppSettings:
    database_url: str = field(repr=False)
    base_url: str
    service_name: str = "platform"
    api_prefix: str = "/api/v1"
    compat: int = 1
    allowed_origins: tuple[str, ...] = ()
    module_database_urls: Mapping[str, str] = field(default_factory=dict, repr=False)  # default: database_url
    oidc: OidcSettings | None = None
    sessions: SessionConfig = SessionConfig()
    business_zone: str = "America/Toronto"
    max_json_bytes: int = 1 << 20
    # X-Actor (contract §8.2): one deployment-wide secret shared by every service behind the origin. None → a
    # random key per process (tests and single-process dev only: a restart then fences every open tab once).
    actor_tag_key: bytes | None = field(default=None, repr=False)


@dataclass
class Wiring:
    settings: AppSettings
    platform_engine: AsyncEngine
    engines: dict[str, AsyncEngine]
    contexts: RequestContexts
    sink: AuditSink
    checker: PermissionChecker
    principal: Principal
    runtime: HttpRuntime
    modules: tuple[ModuleDef, ...]
    owned_engines: list[AsyncEngine] = field(default_factory=list)

    def openapi(self, app: FastAPI) -> dict[str, Any]:
        from platform_core.access import PLATFORM_PERMISSIONS
        perms = [*PLATFORM_PERMISSIONS, *(p for m in self.modules for p in m.permissions)]
        return build_openapi(app.state.route_metas, service_name=self.settings.service_name,
                             api_prefix=self.settings.api_prefix, compat=self.settings.compat, permissions=perms)


class CheckerPermissions:
    """``PermissionCheck`` for data and domain over the app's permission checker (the UoW's actor)."""

    def __init__(self, checker: PermissionChecker):
        self.checker = checker

    async def has(self, uow: UowView, key: str) -> bool:
        return await self.checker.has(uow.ctx.actor, key)

    async def denied(self, uow: UowView, action: str, safe: Mapping[str, Any]) -> None:
        await self.checker.sink.audit(uow.ctx, action=action, result="denied", safe_meta=safe)


def check_modules(modules: Sequence[ModuleDef]) -> None:
    """Refuses to start (``scope.policy_missing``) when a module maps a Scoped record and names no policy: a missing
    policy must never mean "every row"."""
    missing = [m.name for m in modules if m.base is not None and scoped_classes(m.base) and m.scope_policy is None]
    if missing:
        raise ConfigError("scope.policy_missing", {"modules": ",".join(missing)})


def check_app(app: FastAPI) -> list[dict[str, Any]]:
    """The wiring report: per module, its Scoped records, its scope policy, its filters and its unit of work hooks."""
    wiring: Wiring = app.state.wiring
    out = []
    for m in wiring.modules:
        uows = wiring.runtime.modules[m.name].uows
        out.append({
            "module": m.name,
            "scoped": sorted(c.__name__ for c in scoped_classes(m.base)) if m.base is not None else [],
            "scope_policy": type(m.scope_policy).__name__ if m.scope_policy is not None else None,
            "filters": [f.name for f in uows.statement_filters] + list(uows.data_filters.names),
            "hooks": [h.name for h in uows.hooks],
        })
    return out


def connect_modules(modules: Sequence[ModuleDef], runtimes: Mapping[str, ModuleRuntime],
                    connections: Mapping[str, dict[type, Connection]]) -> None:
    """Gives each module the protocols its ``uses`` names, or refuses to start (``integration.*``)."""
    owners: dict[type, ModuleDef] = {}
    for m in modules:
        for protocol in m.provides:
            if protocol in owners:
                raise ConfigError("integration.provided_twice", {"protocol": protocol.__name__})
            owners[protocol] = m
    for m in modules:
        for protocol, methods in m.uses.items():
            owner = owners.get(protocol)
            if owner is None or owner is m:
                raise ConfigError("integration.not_provided", {"protocol": protocol.__name__, "caller": m.name})
            runtime = runtimes[owner.name]
            connections[m.name][protocol] = connect(protocol, owner.provides[protocol], methods=methods,
                                                    caller=m.name, uows=runtime.uows, deps=runtime.deps)


def create_app(settings: AppSettings, modules: Sequence[ModuleDef], *,
               engines: Mapping[str, AsyncEngine] | None = None, clock: Clock | None = None,
               idp_transport: httpx.AsyncBaseTransport | None = None) -> FastAPI:
    """``engines`` (tests) maps ``"platform"`` and module names to engines the caller owns and disposes."""
    given = dict(engines or {})
    owned: list[AsyncEngine] = []

    def engine_for(name: str, url: str) -> AsyncEngine:
        if name not in given:
            given[name] = make_engine(url, pool_pre_ping=True)
            owned.append(given[name])
        return given[name]

    platform = engine_for("platform", settings.database_url)
    clock = clock or SystemClock(settings.business_zone)
    contexts = RequestContexts(clock, Locale("en", settings.business_zone))
    sink = AuditSink(platform)
    checker = PermissionChecker(EffectivePermissions(platform), sink)
    principal = Principal(Sessions(platform, sink, settings.sessions),
                          Csrf(settings.base_url, settings.allowed_origins), contexts,
                          ActorTags(settings.actor_tag_key or secrets.token_bytes(32)))
    names = UserNames(platform)
    check_modules(modules)
    permissions = CheckerPermissions(checker)
    runtimes: dict[str, ModuleRuntime] = {}
    connections: dict[str, dict[type, Connection]] = {m.name: {} for m in modules}
    for m in modules:
        engine = engine_for(m.name, settings.module_database_urls.get(m.name, settings.database_url))
        uows = UnitOfWorkFactory(make_sessionmaker(engine), [*default_data_hooks(), HistoryHook(), HistoryWriter(),
                                                                AuditWriter()],
                                 data_filters=m.data_filters, scope_policy=m.scope_policy, permissions=permissions)
        runtimes[m.name] = ModuleRuntime(m.name, uows, ServiceDeps(
            checker, names, ConstraintCodes(m.constraint_codes), connections[m.name]))
    connect_modules(modules, runtimes, connections)
    runtime = HttpRuntime(principal, runtimes, settings.api_prefix, settings.max_json_bytes)
    wiring = Wiring(settings, platform, {k: v for k, v in given.items() if k != "platform"}, contexts, sink, checker,
                    principal, runtime, tuple(modules), owned)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            for e in owned:
                await e.dispose()

    # No /docs and no /openapi.json route: the document is published by `manage.py export-openapi` (§8 row 53:
    # an admin-only route arrives with the platform admin permissions).
    app = FastAPI(title=settings.service_name, lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.wiring = wiring
    app.state.runtime = runtime
    app.state.route_metas = []
    app.state.api_compat = settings.compat
    app.add_middleware(CorrelationMiddleware, api_prefix=settings.api_prefix, compat=settings.compat)
    install_problem_handlers(app)
    app.include_router(health_router(lambda: platform))
    if settings.oidc is not None:
        app.include_router(auth_router(oidc=OidcClient(settings.oidc, transport=idp_transport), principal=principal,
                                       sink=sink, engine=platform, settings=AuthSettings(base_url=settings.base_url)))
    document_hash: list[str] = []

    def doc_hash() -> str:  # the build's document; computed once, after every router is included
        if not document_hash:
            document_hash.append(hashlib.sha256(openapi_json(wiring.openapi(app)).encode()).hexdigest())
        return document_hash[0]

    include_api(app, app_config_router(permissions_of=checker.permissions.of, business_zone=settings.business_zone,
                                       document_hash=doc_hash,
                                       settings={"platform.list.default_page_size": DEFAULT_PAGE_SIZE}),
                settings.api_prefix)
    for m in modules:
        for router in m.routers:
            include_api(app, router, settings.api_prefix)
    app.openapi = lambda: wiring.openapi(app)  # type: ignore[method-assign]
    return app


__all__ = ["AppSettings", "CheckerPermissions", "ModuleDef", "Wiring", "check_app", "check_modules", "create_app"]
