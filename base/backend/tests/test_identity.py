"""The base's identity (phase 1, P1.1): users, roles, grants with history, and the one gate that reads them.

Every refusal has its admission beside it (the same request by someone who may), so a test cannot pass because
everything is refused."""
from __future__ import annotations

import pytest
import pytest_asyncio
import sqlalchemy as sa
from fastapi import Header
from httpx import ASGITransport, AsyncClient

from uniops_base import identity
from uniops_base.actors import SYSTEM_ACTOR, Actor
from uniops_base.app import BaseApp, ModuleDef
from uniops_base.errors import BusinessError
from uniops_base.identity.models import IdentityBase, Role, RolePermission, User, UserRole
from uniops_base.identity.seed import ensure_role, ensure_user
from uniops_base.permissions import PermissionDefinitionProvider
from tests.conftest import ASYNC_URL, SYNC_URL, AuditRow

P = "/api/v1"


class Shop(PermissionDefinitionProvider):
    def define(self, ctx):
        g = ctx.group("shop", "Shop")
        g.add("shop.read", "View the shop").child("shop.operate", "Operate the shop")


@pytest.fixture(scope="module")
def identity_tables(migrated_db):
    eng = sa.create_engine(SYNC_URL)
    IdentityBase.metadata.drop_all(eng)
    IdentityBase.metadata.create_all(eng)
    eng.dispose()
    yield
    eng = sa.create_engine(SYNC_URL)
    IdentityBase.metadata.drop_all(eng)
    eng.dispose()


def build() -> BaseApp:
    holder: dict[str, BaseApp] = {}

    async def current_actor(x_login: str = Header(default="")) -> Actor:
        async with holder["app"].session_factory() as s:
            return await identity.principal_by_login(s, x_login)

    app = BaseApp(name="id", database_url=ASYNC_URL, audit_model=AuditRow, actor=current_actor,
                  grants=identity.grants,
                  modules=[identity.MODULE, ModuleDef(name="shop", permissions=Shop())])
    holder["app"] = app
    return app


@pytest_asyncio.fixture
async def app(identity_tables, clean):
    a = build()
    async with a.engine.begin() as c:
        for t in reversed(IdentityBase.metadata.sorted_tables):
            await c.execute(t.delete())
    async with a.uow_factory(SYSTEM_ACTOR) as uow:
        s, d = uow.session, a.permissions
        await ensure_role(s, d, "admin", d.keys(), system=True)  # every key: may give anything (not to themselves)
        await ensure_role(s, d, "clerk", ["shop.read", "shop.operate"])
        await ensure_role(s, d, "orphan_child", ["shop.operate"])  # a child key without its parent
        # a lesser administrator: manages people's roles and roles' keys, but of the shop holds only shop.read
        await ensure_role(s, d, "user_admin", ["identity.users.read", "identity.users.roles", "identity.roles.read",
                                               "identity.roles.manage", "shop.read"])
        await ensure_role(s, d, "reader", ["shop.read"])
        await ensure_role(s, d, "blank", [])
        await ensure_user(s, "ava", "Ava Admin", roles=["admin"])
        await ensure_user(s, "uma", "Uma Useradmin", roles=["user_admin"])
        await ensure_user(s, "cal", "Cal Clerk", roles=["clerk"])
        await ensure_user(s, "oli", "Oli Orphan", roles=["orphan_child"])
        await ensure_user(s, "nia", "Nia Nobody")
        await uow.commit()
    yield a
    await a.engine.dispose()


@pytest_asyncio.fixture
async def http(app):
    async with AsyncClient(transport=ASGITransport(app=app.create(), raise_app_exceptions=False),
                           base_url="http://t") as c:
        yield c


def who(login: str) -> dict[str, str]:
    return {"X-Login": login}


async def me(http, login: str) -> list[str]:
    r = await http.get(f"{P}/me", headers=who(login))
    assert r.status_code == 200, r.text
    return r.json()["permissions"]


async def ids(app, model, column, value) -> int:
    async with app.session_factory() as s:
        return await s.scalar(sa.select(model.id).where(column == value))


# ── the gate ──────────────────────────────────────────────────────────────────
async def test_keys_come_from_live_grants_of_active_roles_and_a_child_needs_its_parent(http):
    assert await me(http, "cal") == ["shop.operate", "shop.read"]
    assert await me(http, "oli") == []  # shop.operate granted, shop.read not: it does not count
    assert await me(http, "nia") == []  # no role: nothing, there is no built-in administrator


async def test_the_identity_screens_are_behind_their_own_keys_with_no_bypass(http):
    for path in ("/identity/permissions", "/identity/users", "/identity/roles"):
        assert (await http.get(P + path, headers=who("cal"))).status_code == 403, path
        assert (await http.get(P + path, headers=who("nia"))).status_code == 403, path
        assert (await http.get(P + path, headers=who("ava"))).status_code == 200, path


async def test_the_permission_tree_is_the_modules_definitions(http):
    r = await http.get(f"{P}/identity/permissions", headers=who("ava"))
    groups = {g["name"]: g for g in r.json()}
    assert set(groups) == {"identity", "shop"}
    shop = groups["shop"]["permissions"]
    assert [n["key"] for n in shop] == ["shop.read"] and [c["key"] for c in shop[0]["children"]] == ["shop.operate"]


async def test_an_unknown_or_deactivated_person_is_refused_on_the_next_request(http, app):
    r = await http.get(f"{P}/me", headers=who("ghost"))
    assert r.status_code == 401 and r.json()["error"]["code"] == "auth.unknown_user"
    assert (await http.get(f"{P}/me", headers=who("cal"))).status_code == 200
    cal = await ids(app, User, User.login, "cal")
    r = await http.post(f"{P}/identity/users/{cal}/deactivate", headers=who("ava"))
    assert r.status_code == 200 and r.json()["active"] is False
    v = r.json()["version"]
    r = await http.get(f"{P}/me", headers=who("cal"))
    assert r.status_code == 401 and r.json()["error"]["code"] == "auth.user_inactive"
    # and the grants read refuses them too, whatever resolves them
    async with app.session_factory() as s:
        uid = await s.scalar(sa.select(User.user_id).where(User.login == "cal"))
        assert await identity.held_keys(s, uid) == frozenset()
    r = await http.put(f"{P}/identity/users/{cal}?version={v}", json={"active": True}, headers=who("ava"))
    assert r.status_code == 200, r.text
    assert await me(http, "cal") == ["shop.operate", "shop.read"]


async def test_nobody_deactivates_themselves(http, app):
    ava = await ids(app, User, User.login, "ava")
    r = await http.post(f"{P}/identity/users/{ava}/deactivate", headers=who("ava"))
    assert r.status_code == 409 and r.json()["error"]["code"] == "user.deactivate_self"
    r = await http.put(f"{P}/identity/users/{ava}?version=1", json={"active": False}, headers=who("ava"))
    assert r.status_code == 409 and r.json()["error"]["code"] == "user.deactivate_self"
    nia = await ids(app, User, User.login, "nia")
    assert (await http.post(f"{P}/identity/users/{nia}/deactivate", headers=who("ava"))).status_code == 200


# ── roles ─────────────────────────────────────────────────────────────────────
async def test_a_retired_role_grants_nothing_and_stays_retired(http, app):
    clerk = await ids(app, Role, Role.key, "clerk")
    assert (await http.post(f"{P}/identity/roles/{clerk}/deactivate", headers=who("cal"))).status_code == 403
    r = await http.post(f"{P}/identity/roles/{clerk}/deactivate", headers=who("ava"))
    assert r.status_code == 200 and r.json()["active"] is False
    assert await me(http, "cal") == []
    v = r.json()["version"]
    r = await http.put(f"{P}/identity/roles/{clerk}?version={v}", json={"label": "Clerk 2"}, headers=who("ava"))
    assert r.status_code == 409 and r.json()["error"]["code"] == "role.retired"
    r = await http.put(f"{P}/identity/roles/{clerk}?version={v}", json={"active": True}, headers=who("ava"))
    assert r.status_code == 422  # no way back: not a field
    r = await http.put(f"{P}/identity/roles/{clerk}/permissions", json={"keys": ["shop.read"]}, headers=who("ava"))
    assert r.status_code == 409 and r.json()["error"]["code"] == "role.retired"
    # its grants stay as history
    r = await http.get(f"{P}/identity/roles/{clerk}/permissions", headers=who("ava"))
    assert r.json()["keys"] == ["shop.operate", "shop.read"] and r.json()["role_active"] is False


async def test_a_system_role_is_never_retired(http, app):
    admin = await ids(app, Role, Role.key, "admin")
    r = await http.post(f"{P}/identity/roles/{admin}/deactivate", headers=who("ava"))
    assert r.status_code == 409 and r.json()["error"]["code"] == "role.system"


async def test_create_and_rename_a_role_its_key_never_changes(http):
    r = await http.post(f"{P}/identity/roles", json={"key": "Buyer", "label": "Buyer"}, headers=who("ava"))
    assert r.status_code == 201 and r.json()["key"] == "buyer"
    rid, v = r.json()["id"], r.json()["version"]
    r = await http.put(f"{P}/identity/roles/{rid}?version={v}", json={"label": "Senior buyer"}, headers=who("ava"))
    assert r.status_code == 200 and r.json()["label"] == "Senior buyer"
    r = await http.put(f"{P}/identity/roles/{rid}?version={v + 1}", json={"key": "boss"}, headers=who("ava"))
    assert r.status_code == 422
    r = await http.post(f"{P}/identity/roles", json={"key": "buyer", "label": "Again"}, headers=who("ava"))
    assert r.status_code == 409 and r.json()["error"]["code"] == "role.key_taken"


# ── a role's permissions: retire-only with history ───────────────────────────
async def test_setting_a_role_s_keys_adds_and_revokes_rows_and_keeps_the_rest(http, app):
    clerk = await ids(app, Role, Role.key, "clerk")
    before = (await http.get(f"{P}/identity/roles/{clerk}/permissions", headers=who("ava"))).json()
    kept = next(g for g in before["history"] if g["key"] == "shop.read")
    r = await http.put(f"{P}/identity/roles/{clerk}/permissions", json={"keys": ["shop.read"]}, headers=who("cal"))
    assert r.status_code == 403  # holds no identity key
    r = await http.put(f"{P}/identity/roles/{clerk}/permissions", json={"keys": ["shop.read"]}, headers=who("ava"))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["keys"] == ["shop.read"]
    rows = {(g["key"], g["revoked_at"] is None): g for g in body["history"]}
    assert rows[("shop.read", True)]["id"] == kept["id"]  # untouched: still who gave it and when
    revoked = rows[("shop.operate", False)]
    assert revoked["revoked_by_name"] == "Ava Admin" and revoked["granted_by_name"] == "SYSTEM"
    assert await me(http, "cal") == ["shop.read"]  # counts on the next request
    r = await http.put(f"{P}/identity/roles/{clerk}/permissions", json={"keys": ["shop.read", "shop.operate"]},
                       headers=who("ava"))
    ops = [g for g in r.json()["history"] if g["key"] == "shop.operate"]
    assert len(ops) == 2 and sum(g["revoked_at"] is None for g in ops) == 1  # granted again: a new row
    assert await me(http, "cal") == ["shop.operate", "shop.read"]


async def test_an_unknown_key_is_refused_and_a_key_no_module_defines_grants_nothing(http, app):
    clerk = await ids(app, Role, Role.key, "clerk")
    r = await http.put(f"{P}/identity/roles/{clerk}/permissions", json={"keys": ["shop.read", "shop.fly"]},
                       headers=who("ava"))
    assert r.status_code == 422 and r.json()["error"]["details"] == {"keys": ["shop.fly"]}
    async with app.uow_factory(SYSTEM_ACTOR) as uow:  # a key a module dropped since it was granted
        uow.session.add(RolePermission(role_ref=clerk, permission_key="shop.gone"))
        await uow.commit()
    r = await http.get(f"{P}/identity/roles/{clerk}/permissions", headers=who("ava"))
    gone = next(g for g in r.json()["history"] if g["key"] == "shop.gone")
    assert gone["label"] is None and "shop.gone" in r.json()["keys"]
    assert await me(http, "cal") == ["shop.operate", "shop.read"]


# ── a person's roles: retire-only with history ───────────────────────────────
async def test_grant_and_revoke_a_person_s_role_with_its_history(http, app):
    nia = await ids(app, User, User.login, "nia")
    clerk = await ids(app, Role, Role.key, "clerk")
    r = await http.post(f"{P}/identity/users/{nia}/roles", json={"role_id": clerk}, headers=who("cal"))
    assert r.status_code == 403
    r = await http.post(f"{P}/identity/users/{nia}/roles", json={"role_id": clerk}, headers=who("ava"))
    assert r.status_code == 200 and [g["role_key"] for g in r.json()["live"]] == ["clerk"]
    assert r.json()["live"][0]["granted_by_name"] == "Ava Admin"
    assert await me(http, "nia") == ["shop.operate", "shop.read"]
    r = await http.post(f"{P}/identity/users/{nia}/roles", json={"role_id": clerk}, headers=who("ava"))
    assert r.status_code == 409 and r.json()["error"]["code"] == "user_role.held"
    gid = (await http.get(f"{P}/identity/users/{nia}/roles", headers=who("ava"))).json()["live"][0]["id"]
    r = await http.post(f"{P}/identity/users/{nia}/roles/{gid}/revoke", headers=who("ava"))
    assert r.status_code == 200 and r.json()["live"] == []
    h = r.json()["history"]
    assert len(h) == 1 and h[0]["revoked_by_name"] == "Ava Admin" and h[0]["revoked_at"] is not None
    assert await me(http, "nia") == []
    r = await http.post(f"{P}/identity/users/{nia}/roles/{gid}/revoke", headers=who("ava"))
    assert r.status_code == 409 and r.json()["error"]["code"] == "user_role.revoked"
    async with app.session_factory() as s:  # never deleted
        assert await s.scalar(sa.select(sa.func.count()).select_from(UserRole).where(UserRole.user_ref == nia)) == 1


async def test_a_retired_role_is_not_granted(http, app):
    nia = await ids(app, User, User.login, "nia")
    clerk = await ids(app, Role, Role.key, "clerk")
    await http.post(f"{P}/identity/roles/{clerk}/deactivate", headers=who("ava"))
    r = await http.post(f"{P}/identity/users/{nia}/roles", json={"role_id": clerk}, headers=who("ava"))
    assert r.status_code == 409 and r.json()["error"]["code"] == "role.retired"
    admin = await ids(app, Role, Role.key, "admin")
    assert (await http.post(f"{P}/identity/users/{nia}/roles", json={"role_id": admin},
                            headers=who("ava"))).status_code == 200


async def test_a_grant_of_another_person_is_not_revoked_through_this_one(http, app):
    nia = await ids(app, User, User.login, "nia")
    cal = await ids(app, User, User.login, "cal")
    gid = (await http.get(f"{P}/identity/users/{cal}/roles", headers=who("ava"))).json()["live"][0]["id"]
    r = await http.post(f"{P}/identity/users/{nia}/roles/{gid}/revoke", headers=who("ava"))
    assert r.status_code == 404
    r = await http.post(f"{P}/identity/users/{cal}/roles/{gid}/revoke", headers=who("ava"))
    assert r.status_code == 200


async def test_reading_a_person_s_roles_needs_the_user_list_key(http, app):
    cal = await ids(app, User, User.login, "cal")
    assert (await http.get(f"{P}/identity/users/{cal}/roles", headers=who("cal"))).status_code == 403
    assert (await http.get(f"{P}/identity/users/{cal}/roles", headers=who("ava"))).status_code == 200


# ── nobody gives away what they do not hold ──────────────────────────────────
async def grant(http, user_id: int, role_id: int, login: str):
    return await http.post(f"{P}/identity/users/{user_id}/roles", json={"role_id": role_id}, headers=who(login))


async def live_grant(http, user_id: int, role_key: str) -> int:
    live = (await http.get(f"{P}/identity/users/{user_id}/roles", headers=who("ava"))).json()["live"]
    return next(g["id"] for g in live if g["role_key"] == role_key)


async def set_keys(http, role_id: int, keys: list[str], login: str):
    return await http.put(f"{P}/identity/roles/{role_id}/permissions", json={"keys": keys}, headers=who(login))


async def test_the_seeded_admin_holds_every_key(http, app):
    assert await me(http, "ava") == sorted(app.permissions.keys())


async def test_nobody_grants_themselves_a_role(http, app):
    ava, nia = [await ids(app, User, User.login, x) for x in ("ava", "nia")]
    clerk = await ids(app, Role, Role.key, "clerk")
    r = await grant(http, ava, clerk, "ava")  # deny: even the admin, to themselves
    assert r.status_code == 403 and r.json()["error"]["code"] == "user_role.self"
    r = await grant(http, nia, clerk, "ava")  # admit: the same role to someone else
    assert r.status_code == 200 and [g["role_key"] for g in r.json()["live"]] == ["clerk"]


async def test_nobody_revokes_their_own_role(http, app):
    ava, cal = await ids(app, User, User.login, "ava"), await ids(app, User, User.login, "cal")
    r = await http.post(f"{P}/identity/users/{ava}/roles/{await live_grant(http, ava, 'admin')}/revoke",
                        headers=who("ava"))  # deny
    assert r.status_code == 403 and r.json()["error"]["code"] == "user_role.self"
    assert await me(http, "ava") == sorted(app.permissions.keys())
    r = await http.post(f"{P}/identity/users/{cal}/roles/{await live_grant(http, cal, 'clerk')}/revoke",
                        headers=who("ava"))  # admit: someone else's
    assert r.status_code == 200 and r.json()["live"] == []


async def test_a_role_is_granted_only_by_someone_holding_all_its_keys(http, app):
    nia = await ids(app, User, User.login, "nia")
    clerk, reader = await ids(app, Role, Role.key, "clerk"), await ids(app, Role, Role.key, "reader")
    r = await grant(http, nia, clerk, "uma")  # deny: uma lacks shop.operate
    assert r.status_code == 403 and r.json()["error"]["code"] == "user_role.escalation"
    assert r.json()["error"]["details"] == {"keys": ["shop.operate"]}
    assert await me(http, "nia") == []
    r = await grant(http, nia, reader, "uma")  # admit: uma holds shop.read
    assert r.status_code == 200 and [g["role_key"] for g in r.json()["live"]] == ["reader"]
    assert await me(http, "nia") == ["shop.read"]


async def test_the_admin_grants_admin_to_someone_else(http, app):
    nia, admin = await ids(app, User, User.login, "nia"), await ids(app, Role, Role.key, "admin")
    assert (await grant(http, nia, admin, "uma")).json()["error"]["code"] == "user_role.escalation"  # deny
    r = await grant(http, nia, admin, "ava")  # admit
    assert r.status_code == 200 and [g["role_key"] for g in r.json()["live"]] == ["admin"]
    assert await me(http, "nia") == sorted(app.permissions.keys())


async def test_a_role_is_revoked_only_by_someone_holding_all_its_keys(http, app):
    cal, nia = await ids(app, User, User.login, "cal"), await ids(app, User, User.login, "nia")
    reader = await ids(app, Role, Role.key, "reader")
    r = await http.post(f"{P}/identity/users/{cal}/roles/{await live_grant(http, cal, 'clerk')}/revoke",
                        headers=who("uma"))  # deny: clerk has shop.operate, uma does not
    assert r.status_code == 403 and r.json()["error"]["code"] == "user_role.escalation"
    assert r.json()["error"]["details"] == {"keys": ["shop.operate"]}
    assert await me(http, "cal") == ["shop.operate", "shop.read"]
    assert (await grant(http, nia, reader, "ava")).status_code == 200
    r = await http.post(f"{P}/identity/users/{nia}/roles/{await live_grant(http, nia, 'reader')}/revoke",
                        headers=who("uma"))  # admit: uma holds every key of reader
    assert r.status_code == 200 and r.json()["live"] == []


async def test_a_key_added_to_a_role_must_be_held_taking_one_away_never_needs_it(http, app):
    clerk, reader, blank = [await ids(app, Role, Role.key, k) for k in ("clerk", "reader", "blank")]
    r = await set_keys(http, reader, ["shop.read", "shop.operate"], "uma")  # deny: adds shop.operate
    assert r.status_code == 403 and r.json()["error"]["code"] == "role.permission_escalation"
    assert r.json()["error"]["details"] == {"keys": ["shop.operate"]}
    r = await set_keys(http, blank, ["shop.read"], "uma")  # admit: adds a held key
    assert r.status_code == 200 and r.json()["keys"] == ["shop.read"]
    r = await set_keys(http, clerk, ["shop.read"], "uma")  # admit: takes away shop.operate, which uma lacks
    assert r.status_code == 200 and r.json()["keys"] == ["shop.read"]
    assert await me(http, "cal") == ["shop.read"]


async def test_a_key_kept_is_not_checked_again(http, app):
    clerk = await ids(app, Role, Role.key, "clerk")
    r = await set_keys(http, clerk, ["shop.operate", "shop.read", "identity.users.manage"], "uma")  # deny: adds one
    assert r.status_code == 403 and r.json()["error"]["details"] == {"keys": ["identity.users.manage"]}
    r = await set_keys(http, clerk, ["shop.operate"], "uma")  # admit: keeps shop.operate (unheld), drops shop.read
    assert r.status_code == 200 and r.json()["keys"] == ["shop.operate"]


async def test_nobody_adds_a_key_to_their_own_role_they_do_not_hold(http, app):
    user_admin = await ids(app, Role, Role.key, "user_admin")
    held = ["identity.roles.manage", "identity.roles.read", "identity.users.read", "identity.users.roles", "shop.read"]
    r = await set_keys(http, user_admin, [*held, "identity.users.manage"], "uma")  # deny
    assert r.status_code == 403 and r.json()["error"]["code"] == "role.permission_escalation"
    assert "identity.users.manage" not in await me(http, "uma")
    r = await set_keys(http, user_admin, [*held, "identity.users.manage"], "ava")  # admit: the admin holds it
    assert r.status_code == 200 and "identity.users.manage" in await me(http, "uma")


# ── the audit trail and the seed ─────────────────────────────────────────────
async def test_grants_and_revokes_are_in_the_audit_trail(http, app):
    nia = await ids(app, User, User.login, "nia")
    clerk = await ids(app, Role, Role.key, "clerk")
    await http.post(f"{P}/identity/users/{nia}/roles", json={"role_id": clerk}, headers=who("ava"))
    async with app.engine.connect() as c:
        rows = (await c.execute(sa.select(AuditRow.entity, AuditRow.action, AuditRow.user_name)
                                .where(AuditRow.entity == "identity_user_roles", AuditRow.user_name == "Ava Admin"))).all()
    assert rows == [("identity_user_roles", "create", "Ava Admin")]


async def test_the_seed_creates_what_is_missing_and_leaves_what_exists_alone(app):
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        s = uow.session
        clerk = await s.scalar(sa.select(Role).where(Role.key == "clerk"))
        op = await s.scalar(sa.select(RolePermission).where(RolePermission.role_ref == clerk.id,
                                                            RolePermission.permission_key == "shop.operate"))
        op.revoked_at = sa.func.now()
        op.revoked_by_name = "Someone"
        cal = await s.scalar(sa.select(User).where(User.login == "cal"))
        ur = await s.scalar(sa.select(UserRole).where(UserRole.user_ref == cal.id))
        ur.revoked_at = sa.func.now()
        await uow.commit()
    async with app.uow_factory(SYSTEM_ACTOR) as uow:  # the same seed again, and one with more
        await ensure_role(uow.session, app.permissions, "clerk", ["shop.read", "shop.operate"])
        await ensure_user(uow.session, "cal", "Cal Clerk", roles=["clerk", "admin"])
        await ensure_role(uow.session, app.permissions, "viewer", ["shop.read"])
        await ensure_user(uow.session, "vic", "Vic Viewer", roles=["viewer"])
        await uow.commit()
    async with app.session_factory() as s:
        live = lambda m, c, v: sa.select(sa.func.count()).select_from(m).where(c == v, m.revoked_at.is_(None))  # noqa: E731
        assert await s.scalar(live(RolePermission, RolePermission.role_ref, clerk.id)) == 1  # not granted again
        assert await s.scalar(live(UserRole, UserRole.user_ref, cal.id)) == 0                # not granted again
        vic = await s.scalar(sa.select(User.id).where(User.login == "vic"))
        assert await s.scalar(live(UserRole, UserRole.user_ref, vic)) == 1                   # new: with its roles
        viewer = await s.scalar(sa.select(Role.id).where(Role.key == "viewer"))
        assert await s.scalar(live(RolePermission, RolePermission.role_ref, viewer)) == 1
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        with pytest.raises(ValueError, match="not a permission"):
            await ensure_role(uow.session, app.permissions, "x", ["shop.fly"])
        with pytest.raises(ValueError, match="no role 'nope'"):
            await ensure_user(uow.session, "zed", "Zed", roles=["nope"])


async def test_a_business_error_is_a_401_for_the_sign_in():
    with pytest.raises(BusinessError) as e:
        from uniops_base.identity.access import _actor
        _actor(None)
    assert e.value.status_code == 401
