"""A key included in a broader one (Sales 2b35d7b9e, `PermissionDefinition.included_in`) through the whole app: the
gate and /me, giving a key (no escalation), the permission tree and the role matrix carry it so the screens can say
it in words. Each rule has its deny beside its admit."""
from __future__ import annotations

import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from uniops_base.actors import SYSTEM_ACTOR
from uniops_base.app import ModuleDef
from uniops_base.identity.models import IdentityBase, Role
from uniops_base.identity.seed import ensure_role, ensure_user
from uniops_base.permissions import PermissionDefinitionProvider
from tests.test_identity import admin_keys, identity_tables  # noqa: F401 — identity_tables: the fixture
from tests.test_network_zones import IDENTITY, P, build, who

import sqlalchemy as sa

OPERATE, CREATE = "shop.order.operate", "shop.order.create"


class Orders(PermissionDefinitionProvider):
    def define(self, ctx):
        read = ctx.group("shop", "Shop").add("shop.read", "View the shop", sort=1)
        read.child(OPERATE, "Operate orders", sort=2)
        read.child(CREATE, "Create orders", sort=3, included_in=(OPERATE,))


@pytest_asyncio.fixture
async def app(identity_tables, clean):  # noqa: F811
    a = build(modules=[IDENTITY, ModuleDef(name="shop", permissions=Orders())])
    async with a.engine.begin() as c:
        for t in reversed(IdentityBase.metadata.sorted_tables):
            await c.execute(t.delete())
    async with a.uow_factory(SYSTEM_ACTOR) as uow:
        s, d = uow.session, a.permissions
        await ensure_role(s, d, "admin", admin_keys(d), system=True)
        await ensure_role(s, d, "operator", ["shop.read", OPERATE])
        await ensure_role(s, d, "creator", ["shop.read", CREATE])
        await ensure_role(s, d, "reader", ["shop.read"])
        roles_admin = ["identity.roles.read", "identity.roles.manage", "shop.read"]
        await ensure_role(s, d, "op_admin", [*roles_admin, OPERATE])
        await ensure_role(s, d, "cr_admin", [*roles_admin, CREATE])
        await ensure_user(s, "ava", "Ava Admin", roles=["admin"])
        await ensure_user(s, "olga", "Olga Operator", roles=["operator"])
        await ensure_user(s, "cleo", "Cleo Creator", roles=["creator"])
        await ensure_user(s, "oma", "Oma Opadmin", roles=["op_admin"])
        await ensure_user(s, "cara", "Cara Cradmin", roles=["cr_admin"])
        await uow.commit()
    yield a
    await a.engine.dispose()


@pytest_asyncio.fixture
async def http(app):
    async with AsyncClient(transport=ASGITransport(app=app.create(), raise_app_exceptions=False),
                           base_url="http://t") as c:
        yield c


async def keys_of(http, login: str) -> list[str]:
    r = await http.get(f"{P}/me", headers=who(login))
    assert r.status_code == 200, r.text
    return r.json()["permissions"]


async def role_id(app, key: str) -> int:
    async with app.session_factory() as s:
        return (await s.execute(sa.select(Role.id).where(Role.key == key))).scalar_one()


async def test_whom_holds_the_broader_key_holds_the_narrow_one_and_not_the_other_way(http):
    assert CREATE in await keys_of(http, "olga")  # admit: held through Operate, never granted
    assert OPERATE not in await keys_of(http, "cleo")  # deny: the narrow key gives nothing back
    assert CREATE in await keys_of(http, "cleo")  # its own grant


async def test_giving_the_narrow_key_needs_it_held_and_the_broader_one_counts(http, app):
    reader = await role_id(app, "reader")
    r = await http.patch(f"{P}/identity/roles/{reader}/permissions", json={"add": [OPERATE], "remove": []},
                         headers=who("cara"))
    assert r.status_code == 403, r.text  # deny: holding Create is not holding Operate
    r = await http.patch(f"{P}/identity/roles/{reader}/permissions", json={"add": [CREATE], "remove": []},
                         headers=who("oma"))
    assert r.status_code == 200, r.text  # admit: Create is held through Operate
    assert CREATE in r.json()["keys"]


async def test_the_tree_and_the_matrix_name_the_broader_key(http, app):
    r = await http.get(f"{P}/identity/permissions", headers=who("ava"))
    assert r.status_code == 200, r.text
    shop = next(g for g in r.json() if g["name"] == "shop")["permissions"][0]
    kids = {n["key"]: n for n in shop["children"]}
    assert kids[CREATE]["included_in"] == [{"key": OPERATE, "label": "Operate orders"}]  # admit
    assert kids[OPERATE]["included_in"] == [] and shop["included_in"] == []  # deny: nothing else says it
    r = await http.get(f"{P}/identity/roles/{await role_id(app, 'operator')}/access", headers=who("ava"))
    assert r.status_code == 200, r.text
    more = {k["key"]: k for m in r.json()["modules"] if m["name"] == "shop" for k in m["more"]}
    assert more[CREATE]["included_in"] == [{"key": OPERATE, "label": "Operate orders"}]
    assert more[CREATE]["given"] is False and more[OPERATE]["given"] is True  # given stays the grant itself
    assert more[OPERATE]["included_in"] == []
