"""The composition root an application is built with: modules say what they bring, the base wires the rest.

Made generic from the wiring every module had to write for itself (one engine and session factory whose sessions go
through the data filter; one unit of work factory with the audit trail and the permission check; the request log and
the error shape; every service's routes; the record types checked before the first request). A module brings:

    ModuleDef(name="contacts", services=(ContactService,), permissions=ContactPermissions())

and the application:

    app = BaseApp(name="demo", database_url=..., audit_model=AuditRecord, modules=[contacts],
                  actor=current_actor, grants=role_grants).create()

Who the person is (`actor`, a FastAPI dependency) and what they were granted (`grants`) are the application's: phase 1
brings them from the base's identity. A key is checked against the modules' permission definitions first: an
unknown key, a broken parent chain or a feature switched off denies (fail closed).
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

from fastapi import APIRouter, Depends, FastAPI
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from uniops_base.actors import Actor
from uniops_base.audit import AuditTrail
from uniops_base.auditing import AuditingMiddleware
from uniops_base.crud_router import resource_router
from uniops_base.db import CONNECT_ARGS, SESSION_OPTIONS
from uniops_base.errors import install_error_handlers
from uniops_base.permissions import PermissionDefinitionProvider, PermissionDefinitions
from uniops_base.records import finalize_record_types, record_types_of, validate_record_types
from uniops_base.uow import UnitOfWorkFactory

# (session, actor, key) -> granted to this person, before the definitions' chain and features are applied
Grants = Callable[[Any, Actor, str], Awaitable[bool]]
# a module's hand-written routes, built with the application's unit of work dependency
RouterBuilder = Callable[[Callable[..., Any]], APIRouter]
# a module's routes that need the application itself (its permission definitions, its session factory)
AppRouterBuilder = Callable[["BaseApp"], APIRouter]


@dataclass(frozen=True)
class ModuleDef:
    """What a module brings. Every service with a resource path gets its routes (list, meta, export, history,
    actions, create / update / deactivate for a CrudService); `routers` are its hand-written ones, `app_routers` the
    hand-written ones that need the application (they take it, and read `get_uow`, `permissions`… from it)."""
    name: str
    services: tuple[type, ...] = ()
    routers: tuple[RouterBuilder, ...] = ()
    app_routers: tuple[AppRouterBuilder, ...] = ()
    permissions: PermissionDefinitionProvider | None = None


class BaseApp:
    def __init__(self, *, name: str, database_url: str, audit_model: type, modules: Sequence[ModuleDef],
                 actor: Callable[..., Awaitable[Actor]], grants: Grants,
                 feature_on: Callable[[str], bool] = lambda _name: True, api_prefix: str = "/api/v1") -> None:
        names = [m.name for m in modules]
        if len(set(names)) != len(names):
            raise ValueError(f"app.module_duplicate: {names}")
        self.name = name
        self.modules = tuple(modules)
        self.api_prefix = api_prefix
        self.permissions = PermissionDefinitions([m.permissions for m in modules if m.permissions is not None])
        self.engine = create_async_engine(database_url, connect_args=CONNECT_ARGS)
        self.session_factory = async_sessionmaker(self.engine, **SESSION_OPTIONS)
        self._grants = grants
        self._actor = actor
        self._feature_on = feature_on
        # public: what a screen may show (the permission tree hides a key whose feature is off)
        self.feature_on = feature_on
        self.uow_factory = UnitOfWorkFactory(self.session_factory, audit=AuditTrail(audit_model),
                                             permissions=self.check_permission)
        factory = self.uow_factory

        # Depends in the default: under `from __future__ import annotations` an Annotated[...] naming a local is a
        # string FastAPI cannot resolve
        async def get_uow(person: Actor = Depends(actor)):  # noqa: B008
            async with factory(person) as uow:
                yield uow

        self.get_uow = get_uow

    async def check_permission(self, session: Any, actor: Actor, key: str) -> bool:
        """Whether `key` counts for `actor`: defined by a module, every key of its parent chain granted, each one's
        feature on. The system actor never goes through grants (a service says where it may act: `system=True`)."""
        if actor.user_id is None:
            return False
        memo: dict = session.info.setdefault("_grants", {}) if session is not None else {}

        async def granted(k: str) -> bool:
            mk = (actor.user_id, k)
            if mk not in memo:
                memo[mk] = await self._grants(session, actor, k)
            return memo[mk]

        return await self.permissions.is_granted(key, granted=granted, feature_on=self._feature_on,
                                                 external=getattr(actor, "external", False))

    def check_record_types(self) -> None:
        """Every record type's declarations, once before the first request: a problem stops the start."""
        finalize_record_types()
        problems = validate_record_types(record_types_of(), self.permissions.keys())
        if problems:
            raise RuntimeError(f"{self.name} record types: " + "; ".join(problems))

    def me_router(self, actor: Callable[..., Awaitable[Actor]]) -> APIRouter:
        """GET /me: who is asking and every defined key that counts for them (what the screens' PermissionProvider
        shows and hides by; the server still checks each request on its own)."""
        r = APIRouter(tags=["me"])
        base = self

        @r.get("/me")
        async def me(person: Actor = Depends(actor)):  # noqa: B008
            async with base.session_factory() as session:
                keys = [k for k in sorted(base.permissions.keys()) if await base.check_permission(session, person, k)]
            return {"user_id": str(person.user_id), "name": person.name, "permissions": keys}

        return r

    def routers(self) -> Iterable[APIRouter]:
        yield self.me_router(self._actor)
        for m in self.modules:
            for service in m.services:
                yield resource_router(service, uow=self.get_uow)
            for build in m.routers:
                yield build(self.get_uow)
            for build_app in m.app_routers:
                yield build_app(self)

    def create(self) -> FastAPI:
        @asynccontextmanager
        async def lifespan(_app: FastAPI):
            self.check_record_types()
            yield
            await self.engine.dispose()

        app = FastAPI(title=self.name, lifespan=lifespan)
        app.add_middleware(AuditingMiddleware, logger=f"{self.name}.request")
        install_error_handlers(app)
        for r in self.routers():
            app.include_router(r, prefix=self.api_prefix)
        return app
