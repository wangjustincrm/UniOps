"""IntegrationService (CLASS_STRUCTURE §3) and the owner's two stage-3 acceptance tests: (a) a module that is not a
caller can neither obtain nor call an ``@internal_only`` method; (b) such a method never gets an HTTP route."""

from __future__ import annotations

import inspect
import uuid
from dataclasses import replace
from typing import Protocol

import pytest
from sqlalchemy.exc import DBAPIError

import apps
from modules.catalog.application.lookup import CategoryLookupService
from modules.catalog.application.services import CategoryAppService
from modules.catalog.contracts import CategoryLookup, CategoryRefDto
from modules.catalog.domain.entities import Category
from modules.catalog.module import MODULE as CATALOG
from modules.notes.module import MODULE as NOTES
from platform_core.access import EffectivePermissions, PermissionChecker
from platform_core.auditing import AuditSink
from platform_core.data import ConstraintCodes, UnitOfWorkFactory, default_data_hooks, make_engine, make_sessionmaker
from platform_core.http import PlatformRouter, crud_routes
from platform_core.identity import UserNames
from platform_core.kernel import BusinessError, ConfigError, PermissionDenied, PlatformError
from platform_core.services import (ApplicationService, IntegrationService, ServiceDeps, authorize, connect,
                                    internal_only)
from platform_core.wiring import AppSettings, ModuleDef, create_app

from ..access.test_permissions import admin, user_id_of
from ..conftest import db_url, make_ctx, run_manage

pytestmark = pytest.mark.db


def settings() -> AppSettings:
    return AppSettings(database_url=db_url(), base_url="https://testserver")


def uows(engine) -> UnitOfWorkFactory:
    return UnitOfWorkFactory(make_sessionmaker(engine), default_data_hooks())


def deps(engine, **integrations) -> ServiceDeps:
    return ServiceDeps(PermissionChecker(EffectivePermissions(engine), AuditSink(engine)), UserNames(engine),
                       ConstraintCodes(()), **integrations)


async def category(engine, *, active: bool = True) -> uuid.UUID:
    async with uows(engine)(make_ctx()) as uow:
        row = Category(code=f"L{uuid.uuid4().hex[:8].upper()}", name="Lookup")
        uow.session.add(row)
        await uow.flush()
        if not active:
            row.deactivate(uow)
        await uow.commit()
        return row.id


# ── who may call ──────────────────────────────────────────────────────────────────────────────────
def test_a_method_that_does_not_say_who_may_call_it_is_refused():
    with pytest.raises(TypeError, match="Open.read: integration.unauthorized"):
        class Open(IntegrationService):
            async def read(self) -> int: return 1
    with pytest.raises(TypeError, match="integration.unauthorized"):
        class Sync(IntegrationService):
            @internal_only(callers=("a",), reason="r")
            def read(self) -> int: return 1
    with pytest.raises(TypeError, match="Child.get_many: integration.unauthorized"):  # an override says it again
        class Child(CategoryLookupService):
            async def get_many(self, ids): return {}
    with pytest.raises(TypeError, match="callers and a reason"):
        internal_only(callers=("a",), reason="")


def test_a_module_that_is_not_a_caller_cannot_be_wired(engine):
    def app(**kw) -> None:
        create_app(settings(), [CATALOG, ModuleDef(name="stranger", **kw)], engines={"platform": engine})
    with pytest.raises(ConfigError) as e:
        app(uses={CategoryLookup: ("get_many",)})
    assert (e.value.code, dict(e.value.params)) == ("integration.caller_not_allowed", {
        "caller": "stranger", "method": "CategoryLookupService.get_many"})
    with pytest.raises(ConfigError, match="integration.provided_twice"):
        app(provides={CategoryLookup: CategoryLookupService})
    with pytest.raises(ConfigError, match="integration.incomplete"):  # a method the protocol does not have
        create_app(settings(), [CATALOG, replace(NOTES, uses={CategoryLookup: ("drop",)})], engines={"platform": engine})
    with pytest.raises(ConfigError, match="integration.not_provided"):
        create_app(settings(), [NOTES], engines={"platform": engine})
    with pytest.raises(ConfigError, match="integration.caller_not_allowed"):  # notes may read names, nothing more
        create_app(settings(), [CATALOG, replace(NOTES, uses={CategoryLookup: ("require_active",)})],
                   engines={"platform": engine})
    create_app(settings(), [CATALOG, NOTES], engines={"platform": engine})  # positive control


async def test_a_direct_call_without_a_listed_caller_is_refused(engine):
    known = await category(engine)
    async with uows(engine)(make_ctx()) as uow:
        for caller in (None, "stranger", "catalog"):
            with pytest.raises(PlatformError) as e:
                await CategoryLookupService(uow, deps(engine), caller=caller).get_many([known])
            assert e.value.code == "integration.caller_not_allowed"
        found = await CategoryLookupService(uow, deps(engine), caller="notes").get_many([known, uuid.uuid4()])
        assert {k: (type(v), v.name, v.active) for k, v in found.items()} == {known: (CategoryRefDto, "Lookup", True)}


def test_no_http_route_serves_an_integration_service(engine):
    app = create_app(settings(), apps.modules(), engines={"platform": engine})
    served = [m.service for m in app.state.route_metas if m.service is not None]
    assert CategoryAppService in served
    assert not [s for s in served if issubclass(s, IntegrationService)]
    with pytest.raises((TypeError, AttributeError)):
        crud_routes(PlatformRouter(), CategoryLookupService, ops=("get",))  # type: ignore[arg-type]


async def test_authorize_checks_the_callers_user(engine):
    class Prices(Protocol):
        async def latest(self) -> int: ...

    class PriceService(IntegrationService):
        @authorize("catalog.category.read")
        async def latest(self) -> int: return 7

    assert run_manage("seed").returncode == 0
    subject = f"i-{uuid.uuid4().hex[:8]}"
    admin(subject, "catalog.viewer")
    link = connect(Prices, PriceService, methods=("latest",), caller="anyone", uows=uows(engine), deps=deps(engine))
    assert await link.client(make_ctx(actor_id=await user_id_of(engine, subject))).latest() == 7
    with pytest.raises(PermissionDenied):
        await link.client(make_ctx(actor_id=str(uuid.uuid4()))).latest()


# ── where it runs ─────────────────────────────────────────────────────────────────────────────────
async def test_a_call_runs_in_the_owners_own_read_only_unit_of_work(engine):
    seen: dict = {}

    class Peek(Protocol):
        async def look(self) -> None: ...
        async def write(self) -> None: ...

    class PeekService(IntegrationService):
        @internal_only(callers=("notes",), reason="test")
        async def look(self) -> None:
            seen.update(actor=self.current_actor, uow=self.uow)

        @internal_only(callers=("notes",), reason="test")
        async def write(self) -> None:
            self.uow.session.add(Category(code=f"W{uuid.uuid4().hex[:6]}", name="no"))
            await self.uow.flush()

    mine, theirs = uows(engine), uows(engine)
    link = connect(Peek, PeekService, methods=("look", "write"), caller="notes", uows=theirs, deps=deps(engine))
    async with mine(make_ctx()) as uow:
        peek = ApplicationService(uow, deps(engine, integrations={Peek: link})).integration(Peek)
        await peek.look()
        assert seen["actor"] is uow.ctx.actor and seen["uow"].factory is theirs
        assert seen["uow"].state == "closed" and uow.is_open
        with pytest.raises(DBAPIError, match="read-only transaction"):
            await peek.write()
        assert uow.is_open and not uow.poisoned  # the caller's own work is untouched
        for name in ("uow", "deps", "_read", "authorize"):
            with pytest.raises(AttributeError):
                getattr(peek, name)
        with pytest.raises(PlatformError, match="integration.not_wired"):
            ApplicationService(uow, deps(engine)).integration(Peek)


async def test_the_connection_is_writable_again_after_a_read_only_call(engine):
    pooled = make_engine(db_url(), pool_size=1, max_overflow=0)  # the next unit of work gets the same connection
    try:
        link = connect(CategoryLookup, CategoryLookupService, methods=("get_many",), caller="notes",
                       uows=uows(pooled), deps=deps(engine))
        assert await link.client(make_ctx()).get_many([uuid.uuid4()]) == {}
        assert await category(pooled)
    finally:
        await pooled.dispose()


async def test_the_chain_of_units_never_holds_two_of_one_module(engine):
    a, b = uows(engine), uows(engine)
    async with a(make_ctx()) as first:
        for join in ("require_new", "join"):  # only the explicit word opens another module's unit of work
            with pytest.raises(PlatformError, match="uow.nested"):
                b(make_ctx(), join=join)
        async with b(make_ctx(), join="other_module") as second:
            assert second.session is not first.session
            for factory in (a, b):
                with pytest.raises(PlatformError, match="uow.nested"):
                    factory(make_ctx(), join="other_module")
        assert a(make_ctx(), join="join").session is first.session


async def test_require_active_names_the_callers_field(engine):
    on, off = await category(engine), await category(engine, active=False)
    async with uows(engine)(make_ctx()) as uow:
        lookup = CategoryLookupService(uow, deps(engine), caller="requests")
        await lookup.require_active([on, on], field="category_id")
        for bad in (off, uuid.uuid4()):
            with pytest.raises(BusinessError) as e:
                await lookup.require_active([on, bad], field="category_id")
            assert (e.value.code, e.value.field) == ("catalog.category.inactive", "category_id")


def test_the_protocol_and_its_implementation_have_the_same_signatures():
    for name in ("get_many", "require_active"):
        assert inspect.signature(getattr(CategoryLookup, name)) == \
            inspect.signature(getattr(CategoryLookupService, name))
