"""BaseApp, the composition root: a module declares services and permissions, the base wires routes, the unit of work,
the audit trail and the permission check (the modules' definitions on top of the grants)."""
import uuid

import pytest
import pytest_asyncio
import sqlalchemy as sa
from fastapi import APIRouter, Depends, Header
from httpx import ASGITransport, AsyncClient

from uniops_base.actors import SYSTEM_ACTOR, Actor
from uniops_base.app import BaseApp, ModuleDef
from uniops_base.permissions import PermissionDefinitionProvider
from uniops_base.records import RecordType
from tests.conftest import ASYNC_URL, AuditRow, WidgetService

HELD: dict[uuid.UUID, set[str]] = {}


async def grants(_session, actor: Actor, key: str) -> bool:
    return key in HELD.get(actor.user_id, set())


class WidgetPermissions(PermissionDefinitionProvider):
    def define(self, ctx):
        g = ctx.group("pt", "Widgets")
        read = g.add("pt.read", "View widgets")
        read.child("pt.config", "Configure widgets")
        g.add("pt.preview", "Preview", requires_feature="PT_PREVIEW")


async def current_actor(x_user: str = Header(default="")) -> Actor:
    return Actor(uuid.UUID(x_user), "Pat Person") if x_user else Actor(uuid.uuid4(), "Nobody")


def ping_router(get_uow):
    r = APIRouter()

    @r.get("/ping")
    async def ping(uow=Depends(get_uow)):
        return {"actor": uow.actor.name}

    return r


def person(*keys: str) -> dict[str, str]:
    uid = uuid.uuid4()
    HELD[uid] = set(keys)
    return {"X-User": str(uid)}


def build(**kw) -> BaseApp:
    return BaseApp(name="pt", database_url=ASYNC_URL, audit_model=AuditRow, actor=current_actor, grants=grants,
                   modules=[ModuleDef(name="widgets", services=(WidgetService,), routers=(ping_router,),
                                      permissions=WidgetPermissions())], **kw)


@pytest_asyncio.fixture
async def base(clean):
    b = build(feature_on=lambda name: name != "PT_PREVIEW")
    yield b
    await b.engine.dispose()


@pytest_asyncio.fixture
async def http(base):
    async with AsyncClient(transport=ASGITransport(app=base.create(), raise_app_exceptions=False),
                           base_url="http://t") as c:
        yield c


async def test_a_module_s_service_gets_its_routes_under_the_prefix_and_writes_its_audit(http, base):
    rw = person("pt.read", "pt.config")
    r = await http.post("/api/v1/widgets", json={"code": "A", "name": "Alpha"}, headers=rw)
    assert r.status_code == 201, r.text
    r = await http.get("/api/v1/widgets", headers=rw)
    assert r.status_code == 200 and [w["code"] for w in r.json()["items"]] == ["A"]
    assert (await http.get("/widgets", headers=rw)).status_code == 404
    async with base.engine.connect() as c:
        rows = (await c.execute(sa.select(AuditRow.user_name, AuditRow.action))).all()
    assert rows == [("Pat Person", "create")]


async def test_a_hand_written_router_gets_the_application_s_unit_of_work(http):
    r = await http.get("/api/v1/ping", headers=person())
    assert r.status_code == 200 and r.json() == {"actor": "Pat Person"}


async def test_a_child_key_counts_only_with_its_parent(http):
    r = await http.post("/api/v1/widgets", json={"code": "B", "name": "b"}, headers=person("pt.config"))
    assert r.status_code == 403 and r.json()["error"]["details"] == {"permission": "pt.config"}
    r = await http.post("/api/v1/widgets", json={"code": "B", "name": "b"}, headers=person("pt.config", "pt.read"))
    assert r.status_code == 201


async def test_unknown_key_feature_off_and_the_system_actor_are_denied_even_when_granted(base):
    a = Actor(uuid.uuid4(), "Pat")
    HELD[a.user_id] = {"pt.read", "pt.unknown", "pt.preview"}
    assert await base.check_permission(None, a, "pt.read") is True
    assert await base.check_permission(None, a, "pt.unknown") is False
    assert await base.check_permission(None, a, "pt.preview") is False
    on = build()
    try:
        assert await on.check_permission(None, a, "pt.preview") is True
    finally:
        await on.engine.dispose()
    HELD[SYSTEM_ACTOR.user_id] = {"pt.read"}
    assert await base.check_permission(None, SYSTEM_ACTOR, "pt.read") is False


def test_two_modules_with_one_name_are_refused():
    with pytest.raises(ValueError, match="app.module_duplicate"):
        BaseApp(name="pt", database_url=ASYNC_URL, audit_model=AuditRow, actor=current_actor, grants=grants,
                modules=[ModuleDef(name="m"), ModuleDef(name="m")])


async def test_record_types_are_checked_against_the_modules_permissions(base, monkeypatch):
    good = RecordType(key="pt.thing", model=object, label="Thing", read="pt.read", write="pt.config")
    bad = RecordType(key="pt.other", model=object, label="Other", read="pt.read", write="pt.nowhere")
    monkeypatch.setattr("uniops_base.app.finalize_record_types", lambda: None)
    monkeypatch.setattr("uniops_base.app.record_types_of", lambda: [good])
    base.check_record_types()
    monkeypatch.setattr("uniops_base.app.record_types_of", lambda: [good, bad])
    with pytest.raises(RuntimeError, match="pt.other: write permission 'pt.nowhere' is not a known permission"):
        base.check_record_types()


async def test_me_lists_the_keys_that_count_for_the_person(http):
    h = person("pt.read", "pt.config", "pt.preview", "pt.unknown")
    r = await http.get("/api/v1/me", headers=h)
    assert r.status_code == 200 and r.json()["name"] == "Pat Person"
    assert r.json()["permissions"] == ["pt.config", "pt.read"]  # preview: feature off; unknown: not defined
    r = await http.get("/api/v1/me", headers=person("pt.config"))
    assert r.json()["permissions"] == []  # a child without its parent


async def test_the_api_description_is_off_unless_the_application_turns_it_on(http):
    for path in ("/docs", "/redoc", "/openapi.json"):  # deny: the whole API's shape, with no sign-in
        assert (await http.get(path)).status_code == 404, path
    on = build(api_docs=True)
    try:
        async with AsyncClient(transport=ASGITransport(app=on.create(), raise_app_exceptions=False),
                               base_url="http://t") as c:
            for path in ("/docs", "/redoc", "/openapi.json"):  # admit: the server setting says so
                assert (await c.get(path)).status_code == 200, path
            assert "/api/v1/widgets" in (await c.get("/openapi.json")).json()["paths"]
    finally:
        await on.engine.dispose()


def _with_action(key: str) -> type:
    """A widgets service whose one record action needs `key`."""
    from uniops_base.bulk_actions import Action, ActionRegistry
    from uniops_base.resource import Resource
    from tests.conftest import WidgetRepository

    async def poke(uow, record, data) -> None:  # noqa: ARG001
        return None

    class Poked(WidgetService):
        resource = Resource(path="/widgets", actions=ActionRegistry(WidgetRepository, [
            Action("poke", permission=key, run=poke, label="Poke", versioned=False)]))
    return Poked


def test_a_record_action_whose_key_no_module_declares_stops_the_start():
    mods = lambda svc: [ModuleDef(name="widgets", services=(svc,), permissions=WidgetPermissions())]  # noqa: E731
    with pytest.raises(ValueError, match=r"record action 'poke' of Poked \(module widgets\): its key 'pt.poke'"):
        BaseApp(name="pt", database_url=ASYNC_URL, audit_model=AuditRow, actor=current_actor, grants=grants,
                modules=mods(_with_action("pt.poke")))  # deny: a typo would refuse everyone, in silence
    BaseApp(name="pt", database_url=ASYNC_URL, audit_model=AuditRow, actor=current_actor, grants=grants,
            modules=mods(_with_action("pt.config")))  # admit: a declared key


def test_a_starting_role_with_an_undeclared_key_or_declared_twice_stops_the_start():
    from uniops_base.starting_roles import StartingRole

    def app(*mods: ModuleDef) -> BaseApp:
        return BaseApp(name="pt", database_url=ASYNC_URL, audit_model=AuditRow, actor=current_actor, grants=grants,
                       modules=[ModuleDef(name="widgets", permissions=WidgetPermissions()), *mods])
    clerk = StartingRole("clerk", "Clerk", ("pt.read", "pt.config"))
    with pytest.raises(ValueError, match=r"starting role 'clerk' of module shop: not a permission: \['pt.typo'\]"):
        app(ModuleDef(name="shop", starting_roles=(StartingRole("clerk", "Clerk", ("pt.read", "pt.typo")),)))  # deny
    with pytest.raises(ValueError, match=r"starting role 'clerk' is declared twice \(module other\)"):
        app(ModuleDef(name="shop", starting_roles=(clerk,)), ModuleDef(name="other", starting_roles=(clerk,)))
    assert app(ModuleDef(name="shop", starting_roles=(clerk,))).starting_roles == {"clerk": clerk}  # admit
