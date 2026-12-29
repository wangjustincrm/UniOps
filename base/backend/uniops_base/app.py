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

Network zones (P1.1b §10): `network` (ZoneResolver, from the environment) names the zones; a key, a module or a role
may count only from some. The request's network is resolved once (the auditing middleware), attached to the actor
(`Actor.network`) and composed in the same gate: a key whose zone the request is not in does not count — for the API,
`/me` (and so the pages and the menu) and the no-escalation checks alike. No zones configured: every zoned key is held
by nobody, said at start.

Features a module defines (`ModuleDef.features`, e.g. identity's IDENTITY_IMPERSONATION) are answered by the base's
FeatureManager from the environment, whatever the app's own `feature_on` says: an env-ceiling switch is off unless the
server's environment turns it on. `ModuleDef.actor_resolvers` may change the person a request acts as, after the
network is known (identity's Login-as): they run in `actor_here`, so every route and `/me` see the same actor.
"""
from __future__ import annotations

import os
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from contextlib import asynccontextmanager
import logging
from dataclasses import dataclass, replace
from typing import Any

from fastapi import APIRouter, Depends, FastAPI, Request
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from uniops_base.actors import Actor
from uniops_base.audit import AuditTrail
from uniops_base.auditing import AuditingMiddleware
from uniops_base.crud_router import resource_router
from uniops_base.data_filter import Unrestricted, use_scope_policy
from uniops_base.deletion import use_references
from uniops_base.directory import missing as directory_missing
from uniops_base.db import CONNECT_ARGS, SESSION_OPTIONS
from uniops_base import schema_check
from uniops_base.errors import install_error_handlers
from uniops_base.features import EnvFlags, FeatureDefinition, FeatureManager
from uniops_base.network import ZoneResolver, RequestNetwork, network_of, zoned_key_warning
from uniops_base.permissions import PermissionDefinitionProvider, PermissionDefinitions
from uniops_base.request_log import note_actor
from uniops_base.records import finalize_record_types, record_types_of, validate_record_types
from uniops_base.uow import Prepare, UnitOfWorkFactory

# (session, actor, key) -> granted to this person, before the definitions' chain and features are applied
Grants = Callable[[Any, Actor, str], Awaitable[bool]]
# a module's hand-written routes, built with the application's unit of work dependency
RouterBuilder = Callable[[Callable[..., Any]], APIRouter]
# a module's routes that need the application itself (its permission definitions, its session factory)
AppRouterBuilder = Callable[["BaseApp"], APIRouter]
# (request, the person with their network) -> the actor the request acts as; built once with the application
ActorResolver = Callable[[Request, Actor], Awaitable[Actor]]
ActorResolverBuilder = Callable[["BaseApp"], ActorResolver]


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
    # a floor on every key the module defines: they count only from these network zones (None: from anywhere)
    zones: tuple[str, ...] | None = None
    # switches the module's keys may require; answered from the environment (see the module docstring)
    features: tuple[FeatureDefinition, ...] = ()
    actor_resolvers: tuple[ActorResolverBuilder, ...] = ()
    # the data filter's policy (data_filter.ScopePolicy), installed when the application is built, and what it reads
    # per unit of work (built with the application; run by every unit of work once its scope context is set)
    scope_policy: Any = None
    # who the people and roles are (uniops_base.directory.Directory): one module gives it (identity); a module that
    # names people or roles (tasks, notifications) sets needs_directory and the app is refused without one
    directory: Any = None
    needs_directory: bool = False
    scope_prepare: Callable[[BaseApp], Prepare] | None = None
    # its tables whose rows name a record of any type (deletion.Reference: tasks, a received file's links): a record
    # they point at is not deleted
    references: tuple[Any, ...] = ()
    # its tables (a declarative base's metadata): checked against the database at start-up (schema_check.py)
    tables: Any = None
    # its migration chains (uniops_base.migrations.Chain, phase-2 gap 1): at start-up, each chain's tables are checked
    # in place of `tables`, and a database whose chain is not at the code's head refuses to start
    chains: tuple[Any, ...] = ()
    # what the module may tell people about (notifications.NotificationEvent); without notifications_module nobody is told
    notification_events: tuple[Any, ...] = ()
    # what the module may ask people to do (tasks.TaskKind); its code opens and closes them (tasks_module writes them)
    task_kinds: tuple[Any, ...] = ()
    # run once, when the application is built: event handlers, start-up and shutdown hooks
    setup: Callable[[BaseApp], None] | None = None
    # what each of its roles is meant to hold on a fresh install (starting_roles.StartingRole): the seed and the Roles
    # screen read this one declaration
    starting_roles: tuple[Any, ...] = ()


def _zones(actor: Actor) -> frozenset[str]:
    net = actor.network
    return net.zones if net is not None else frozenset()


class BaseApp:
    def __init__(self, *, name: str, database_url: str, audit_model: type, modules: Sequence[ModuleDef],
                 actor: Callable[..., Awaitable[Actor]], grants: Grants,
                 feature_on: Callable[[str], bool] = lambda _name: True, api_prefix: str = "/api/v1",
                 network: ZoneResolver | None = None, environ: Mapping[str, str] | None = None,
                 roles: Callable[[Any, Actor], Awaitable[list[str]]] | None = None,
                 schema_advice: str | None = None, api_docs: bool = False) -> None:
        """`schema_advice`: what the start-up schema check says to do about a database older than the code.
        `api_docs`: serve FastAPI's /docs, /redoc and /openapi.json (unauthenticated: the whole API's shape). Off
        unless the application turns it on from a server setting (security read 2026-12-23)."""
        names = [m.name for m in modules]
        if len(set(names)) != len(names):
            raise ValueError(f"app.module_duplicate: {names}")
        self.name = name
        self.modules = tuple(modules)
        self.audit_model, self.schema_advice = audit_model, schema_advice
        self.api_prefix = api_prefix
        self.api_docs = api_docs
        with_keys = [m for m in modules if m.permissions is not None]
        self.permissions = PermissionDefinitions([m.permissions for m in with_keys],
                                                 zone_floors=[m.zones for m in with_keys])
        self.network = network or ZoneResolver()
        self._check_zones()
        self._check_workflows()
        self._check_actions()
        self.starting_roles = self._check_starting_roles()
        self.engine = create_async_engine(database_url, connect_args=CONNECT_ARGS)
        self.session_factory = async_sessionmaker(self.engine, **SESSION_OPTIONS)
        self._grants = grants
        self._roles = roles  # /me's role names in plain words (identity.role_names); None: /me lists none
        # run once when the app starts, after the record types are checked (e.g. the security log's start-up row)
        self.startup: list[Callable[[], Awaitable[None]]] = []
        # run when the app stops, newest first, before the engine is disposed (a loop started at start-up ends here)
        self.shutdown: list[Callable[[], Awaitable[None]]] = []
        self._actor = actor
        defined = [f for m in modules for f in m.features]
        self.features = FeatureManager(defined, EnvFlags(os.environ if environ is None else environ))
        own = {f.name for f in defined}

        def feature_on_here(name: str) -> bool:
            return self.features.effective(name) if name in own else feature_on(name)

        self._feature_on = feature_on_here
        # public: what a screen may show (the permission tree hides a key whose feature is off)
        self.feature_on = feature_on_here
        policies = [m.scope_policy for m in modules if m.scope_policy is not None]
        if len(policies) > 1:
            raise ValueError("app.scope_policy_duplicate: one module gives the data filter's policy")
        # Always set (D5, 2026-12-24): an app whose modules give no policy must not keep the last app's.
        use_scope_policy(policies[0] if policies else Unrestricted())
        use_references(r for m in modules for r in m.references)  # always set, as the policy
        prepare = [m.scope_prepare(self) for m in modules if m.scope_prepare is not None]
        self.uow_factory = UnitOfWorkFactory(self.session_factory, audit=AuditTrail(audit_model),
                                             permissions=self.check_permission, explain=self.zones_where,
                                             prepare=prepare)
        factory = self.uow_factory
        config = self.network

        # The person, with where the request comes from (resolved once per request: network_of keeps it in the scope).
        # Depends in the default: under `from __future__ import annotations` an Annotated[...] naming a local is a
        # string FastAPI cannot resolve
        async def actor_here(request: Request, person: Actor = Depends(actor)) -> Actor:  # noqa: B008
            who = replace(person, network=network_of(request.scope, config))
            for resolve in self._resolvers:
                who = await resolve(request, who)
            note_actor(who)
            return who

        async def get_uow(person: Actor = Depends(actor_here)):  # noqa: B008
            async with factory(person) as uow:
                yield uow

        self.actor_here = actor_here
        self.get_uow = get_uow
        self._resolvers = [build(self) for m in modules for build in m.actor_resolvers]
        directories = [m.directory for m in modules if m.directory is not None]
        if len(directories) > 1:
            raise ValueError("app.directory_duplicate: one module gives the directory (people and roles)")
        if not directories and (needing := [m.name for m in modules if m.needs_directory]):
            raise directory_missing(needing)
        # set before any setup: the engines that need it take it at build (never a lookup later)
        self.directory = directories[0] if directories else None
        for m in modules:
            if m.setup is not None:
                m.setup(self)

    def _check_workflows(self) -> None:
        """At start: every workflow transition's key is a declared permission (a typo would refuse everyone)."""
        from uniops_base.resource import resolve
        for m in self.modules:
            for svc in m.services:
                if (wf := resolve(svc).flow()) is not None:
                    wf.check_keys(self.permissions.keys())

    def _check_actions(self) -> None:
        """At start: every record action's key is a declared permission, as the workflows' (a typo would refuse
        everyone, in silence). An action's `also` keys depend on its input: checked when it runs (unknown: denied)."""
        from uniops_base.resource import resolve
        declared = set(self.permissions.keys())
        for m in self.modules:
            for svc in m.services:
                reg = resolve(svc).action_registry()
                for a in (reg.actions.values() if reg is not None else ()):
                    if a.permission not in declared:
                        raise ValueError(f"record action {a.id!r} of {svc.__name__} (module {m.name}): its key "
                                         f"{a.permission!r} is not declared by any module")

    def _check_starting_roles(self) -> dict[str, Any]:
        """At start: every starting role's keys are declared permissions, and no role is declared twice."""
        declared = set(self.permissions.keys())
        out: dict[str, Any] = {}
        for m in self.modules:
            for r in m.starting_roles:
                if r.key in out:
                    raise ValueError(f"starting role {r.key!r} is declared twice (module {m.name})")
                unknown = sorted(set(r.keys) - declared)
                if unknown:
                    raise ValueError(f"starting role {r.key!r} of module {m.name}: not a permission: {unknown}")
                unknown = sorted(set(r.move_leaves_out or ()) - declared)
                if unknown:
                    raise ValueError(f"starting role {r.key!r} of module {m.name}: move_leaves_out names no "
                                     f"permission: {unknown}")
                out[r.key] = r
        return out

    def _check_zones(self) -> None:
        """At start: a zone the code names but a configured NETWORK_ZONES lacks is a typo (refused); with no zones
        configured at all, every zoned key is held by nobody — said, not refused (fail closed)."""
        zoned = self.permissions.zoned()
        if self.network.names:
            unknown = sorted({z for zs in zoned.values() for z in zs} - self.network.names)
            if unknown:
                raise ValueError(f"network zones: the code names {unknown}, NETWORK_ZONES does not define them")
        if warning := zoned_key_warning(self.network, zoned):
            logging.getLogger(self.name).warning(warning)

    async def check_permission(self, session: Any, actor: Actor, key: str) -> bool:
        """Whether `key` counts for `actor`: defined by a module, every key of its parent chain granted, each one's
        feature on. The system actor never goes through grants (a service says where it may act: `system=True`)."""
        if actor.user_id is None:
            return False
        memo: dict = session.info.setdefault("_grants", {}) if session is not None else {}
        zones = _zones(actor)

        async def granted(k: str) -> bool:
            mk = (actor.user_id, zones, k)
            if mk not in memo:
                memo[mk] = await self._grants(session, actor, k)
            return memo[mk]

        return await self.permissions.is_granted(key, granted=granted, feature_on=self._feature_on,
                                                 external=getattr(actor, "external", False), zones=zones)

    async def zones_where(self, session: Any, actor: Actor, key: str) -> list[str]:
        """The configured zones from which `key` WOULD count for `actor` and does not from here — why a key is
        missing (asked only on a refusal and by /me, never by the gate's yes/no)."""
        if actor.user_id is None or await self.check_permission(session, actor, key):
            return []
        here: RequestNetwork | None = actor.network
        out = []
        for z in sorted(self.network.names):
            there = replace(actor, network=RequestNetwork(here.ip if here else None, frozenset({z})))
            if await self.check_permission(session, there, key):
                out.append(z)
        return out

    def check_record_types(self) -> None:
        """Every record type's declarations, once before the first request: a problem stops the start."""
        finalize_record_types()
        problems = validate_record_types(record_types_of(), self.permissions.keys(),
                                         {d.key: d.parent for d in self.permissions})
        from uniops_base.data_rules import check_relations  # the related fields of data rules (P1.2 §4, §6)
        problems += check_relations()
        from uniops_base.field_access import check_access_fields  # declared access fields (P1.4 §2)
        problems += check_access_fields()
        from uniops_base.documents.printing import check_printing  # "Print / PDF" (record-pdf.md §4.2)
        problems += check_printing([s for m in self.modules for s in m.services])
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
                keys, elsewhere = [], {}
                for k in sorted(base.permissions.keys()):
                    if await base.check_permission(session, person, k):
                        keys.append(k)
                    elif zs := await base.zones_where(session, person, k):
                        elsewhere[k] = zs  # granted, but not from this network: the screens say where it counts
                roles = await base._roles(session, person) if base._roles and person.user_id is not None else []
            net = person.network.as_dict() if person.network else {"ip": None, "zones": []}
            return {"user_id": str(person.user_id), "name": person.name, "permissions": keys, "roles": roles,
                    "network": net, "elsewhere": elsewhere, "impersonator": person.impersonation}

        return r

    def routers(self) -> Iterable[APIRouter]:
        yield self.me_router(self.actor_here)
        for m in self.modules:
            for service in m.services:
                yield resource_router(service, uow=self.get_uow)
            for build in m.routers:
                yield build(self.get_uow)
            for build_app in m.app_routers:
                yield build_app(self)

    def schema_tables(self) -> list[Any]:
        """What the start-up check compares (each has `.tables`): the audit model's metadata (the application's own
        base), and per module its chains' tables (a chain sees only its own: the provider's tables are checked only
        where the provider's chain is mounted) or else its metadata."""
        out: list[Any] = []
        for md in (getattr(self.audit_model, "metadata", None), *(s for m in self.modules
                                                                   for s in (m.chains or (m.tables,)))):
            if md is not None and all(md is not o for o in out):
                out.append(md)
        return out

    def chains(self) -> list[Any]:
        """The modules' migration chains, once each by name, in module order."""
        out: dict[str, Any] = {}
        for m in self.modules:
            for c in m.chains:
                out.setdefault(c.name, c)
        return list(out.values())

    def create(self) -> FastAPI:
        @asynccontextmanager
        async def lifespan(_app: FastAPI):
            # a database older than the code (a column added since) refuses to start here, not at the first request
            await schema_check.check(self.engine, self.schema_tables(), self.schema_advice)
            await schema_check.check_heads(self.engine, self.chains(), self.schema_advice)
            self.check_record_types()
            for hook in self.startup:
                await hook()
            try:
                yield
            finally:
                for hook in reversed(self.shutdown):
                    try:
                        await hook()
                    except Exception:  # noqa: BLE001 — every hook runs, and the engine is disposed
                        logging.getLogger(__name__).exception("a shutdown hook failed")
                await self.engine.dispose()

        docs = {} if self.api_docs else {"docs_url": None, "redoc_url": None, "openapi_url": None}
        app = FastAPI(title=self.name, lifespan=lifespan, **docs)
        app.add_middleware(AuditingMiddleware, logger=f"{self.name}.request", network=self.network)
        install_error_handlers(app)
        for r in self.routers():
            app.include_router(r, prefix=self.api_prefix)
        return app
