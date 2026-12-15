"""Organization units (P1.1b slice 3): the tree, its members and roles, and what they give through the one gate.

A member holds the roles of their unit and of every unit above it (Q2). Every refusal has its admission beside it."""
from __future__ import annotations

import pytest_asyncio
import sqlalchemy as sa
from httpx import ASGITransport, AsyncClient

from uniops_base.actors import SYSTEM_ACTOR
from uniops_base.identity import held_keys, key_sources
from uniops_base.identity.models import IdentityBase, OrgUnit, OrgUnitMember, OrgUnitRole, Role, User
from uniops_base.identity.seed import ensure_role, ensure_user
from uniops_base.tree import add as add_node
from tests.test_identity import P, admin_keys, build, identity_tables, me, who  # noqa: F401 — identity_tables: the fixture

OU = f"{P}/identity/org-units"


@pytest_asyncio.fixture
async def app(identity_tables, clean):  # noqa: F811
    a = build()
    async with a.engine.begin() as c:
        for t in reversed(IdentityBase.metadata.sorted_tables):
            await c.execute(t.delete())
    async with a.uow_factory(SYSTEM_ACTOR) as uow:
        s, d = uow.session, a.permissions
        await ensure_role(s, d, "admin", admin_keys(d), system=True)  # every key but Login-as (Q9)
        await ensure_role(s, d, "clerk", ["shop.read", "shop.operate"])
        await ensure_role(s, d, "reader", ["shop.read"])
        # a lesser administrator of units: of the shop holds only shop.read
        await ensure_role(s, d, "unit_admin", ["identity.org_units.read", "identity.org_units.manage",
                                               "identity.org_units.members", "identity.users.read", "shop.read"])
        await ensure_user(s, "ava", "Ava Admin", roles=["admin"])
        await ensure_user(s, "uma", "Uma Unitadmin", roles=["unit_admin"])
        await ensure_user(s, "nia", "Nia Nobody")
        north = await add_node(s, OrgUnit(kind="unit", code="NORTH", name="North"))
        await add_node(s, OrgUnit(kind="unit", code="TOR", name="Toronto"), north.id)
        await add_node(s, OrgUnit(kind="unit", code="EAST", name="East"))
        await add_node(s, OrgUnit(kind="unit", code="WEST", name="West"))
        await uow.commit()
    yield a
    await a.engine.dispose()


@pytest_asyncio.fixture
async def http(app):
    async with AsyncClient(transport=ASGITransport(app=app.create(), raise_app_exceptions=False),
                           base_url="http://t") as c:
        yield c


async def _id(app, model, column, value) -> int:
    async with app.session_factory() as s:
        return await s.scalar(sa.select(model.id).where(column == value))


async def unit(app, code: str) -> int:
    return await _id(app, OrgUnit, OrgUnit.code, code)


async def role(app, key: str) -> int:
    return await _id(app, Role, Role.key, key)


async def user(app, login: str) -> int:
    return await _id(app, User, User.login, login)


async def give_role(http, app, code: str, key: str, login: str = "ava"):
    return await http.post(f"{P}/identity/org-units/{await unit(app, code)}/roles",
                           json={"role_id": await role(app, key)}, headers=who(login))


async def add_member(http, app, code: str, member: str, login: str = "ava"):
    return await http.post(f"{P}/identity/org-units/{await unit(app, code)}/members",
                           json={"user_id": await user(app, member)}, headers=who(login))


def code_of(r) -> str:
    return r.json()["error"]["code"]


# ── the gate: a unit's roles, and the units above ─────────────────────────────
async def test_a_member_holds_the_roles_of_their_unit_and_of_the_units_above(http, app):
    assert await me(http, "nia") == []
    assert (await add_member(http, app, "TOR", "nia")).status_code == 200
    assert await me(http, "nia") == []  # a unit with no role gives nothing
    assert (await give_role(http, app, "NORTH", "clerk")).status_code == 200  # on the unit ABOVE Toronto
    assert await me(http, "nia") == ["shop.operate", "shop.read"]  # admit: inherited (Q2)
    r = await http.get(f"{P}/identity/users/{await user(app, 'nia')}/permissions", headers=who("ava"))
    sources = {k["key"]: k["sources"] for k in r.json()["keys"]}
    assert sources["shop.read"] == [{"kind": "org_unit", "role_id": await role(app, "clerk"), "role_label": "Clerk",
                                     "role_zone": None, "org_unit_id": await unit(app, "NORTH"),
                                     "org_unit_name": "North"}]
    # a unit BELOW gives nothing upward: East's role does not reach Toronto's member
    assert (await give_role(http, app, "EAST", "reader")).status_code == 200
    r = await http.get(f"{P}/identity/org-units/{await unit(app, 'TOR')}/roles", headers=who("ava"))
    assert [(i["org_unit_name"], i["role_label"]) for i in r.json()["inherited"]] == [("North", "Clerk")]


async def test_an_archived_unit_a_revoked_membership_or_a_retired_role_gives_nothing(http, app):
    await give_role(http, app, "EAST", "clerk")
    r = await add_member(http, app, "EAST", "nia")
    assert await me(http, "nia") == ["shop.operate", "shop.read"]
    east = await unit(app, "EAST")
    assert (await http.post(f"{OU}/{east}/deactivate", headers=who("ava"))).status_code == 200
    assert await me(http, "nia") == []  # archived
    assert (await http.post(f"{OU}/{east}/activate", headers=who("ava"))).status_code == 200
    assert await me(http, "nia") == ["shop.operate", "shop.read"]  # admit: active again
    grant = r.json()["live"][0]["id"]
    assert (await http.post(f"{P}/identity/org-units/{east}/members/{grant}/revoke",
                            headers=who("ava"))).status_code == 200
    assert await me(http, "nia") == []  # revoked membership
    await add_member(http, app, "EAST", "nia")
    assert (await http.post(f"{P}/identity/roles/{await role(app, 'clerk')}/deactivate",
                            headers=who("ava"))).status_code == 200
    assert await me(http, "nia") == []  # retired role


async def test_a_units_role_counts_only_from_the_roles_zone(http, app):
    await give_role(http, app, "EAST", "reader")
    await add_member(http, app, "EAST", "nia")
    async with app.session_factory() as s:
        await s.execute(sa.update(Role).where(Role.key == "reader").values(zone="intranet"))
        await s.commit()
    assert await me(http, "nia") == []  # no zone configured: no request is in the intranet
    async with app.session_factory() as s:
        uid = await s.scalar(sa.select(User.user_id).where(User.login == "nia"))
        assert await held_keys(s, uid) == frozenset()
        assert await held_keys(s, uid, frozenset({"intranet"})) == {"shop.read"}  # admit: from the zone


async def test_the_screens_keys_are_the_gates_keys(http, app):
    await give_role(http, app, "NORTH", "clerk")
    await add_member(http, app, "TOR", "nia")
    await add_member(http, app, "EAST", "uma")
    async with app.session_factory() as s:
        for login in ("ava", "uma", "nia"):
            uid = await s.scalar(sa.select(User.user_id).where(User.login == login))
            assert {r.key for r in await key_sources(s, uid)} == await held_keys(s, uid)


# ── R7: a unit's roles ────────────────────────────────────────────────────────
async def test_giving_a_unit_a_role_needs_every_key_of_the_role(http, app):
    r = await give_role(http, app, "NORTH", "clerk", "uma")  # she lacks shop.operate
    assert r.status_code == 403 and code_of(r) == "org_unit_role.escalation"
    assert r.json()["error"]["details"]["keys"] == ["shop.operate"]
    assert (await give_role(http, app, "NORTH", "reader", "uma")).status_code == 200  # admit: she holds shop.read
    r = await give_role(http, app, "NORTH", "clerk", "ava")
    assert r.status_code == 200  # admit: Ava holds every key
    clerk_grant = next(g["id"] for g in r.json()["live"] if g["role_key"] == "clerk")
    north = await unit(app, "NORTH")
    r = await http.post(f"{P}/identity/org-units/{north}/roles/{clerk_grant}/revoke", headers=who("uma"))
    assert r.status_code == 403 and code_of(r) == "org_unit_role.escalation"  # removing too
    assert (await http.post(f"{P}/identity/org-units/{north}/roles/{clerk_grant}/revoke",
                            headers=who("ava"))).status_code == 200
    r = await give_role(http, app, "NORTH", "reader")
    assert r.status_code == 409 and code_of(r) == "org_unit_role.held"


# ── R8: a unit's members ──────────────────────────────────────────────────────
async def test_adding_or_removing_a_member_needs_every_key_the_membership_gives(http, app):
    await give_role(http, app, "NORTH", "clerk")
    await give_role(http, app, "EAST", "reader")
    r = await add_member(http, app, "TOR", "nia", "uma")  # Toronto inherits North's Clerk
    assert r.status_code == 403 and code_of(r) == "org_unit_member.escalation"
    assert r.json()["error"]["details"]["keys"] == ["shop.operate"]
    r = await add_member(http, app, "EAST", "nia", "uma")
    assert r.status_code == 200  # admit: East gives only Reader, which she holds
    grant = r.json()["live"][0]["id"]
    assert (await http.post(f"{P}/identity/org-units/{await unit(app, 'EAST')}/members/{grant}/revoke",
                            headers=who("uma"))).status_code == 200
    r = await add_member(http, app, "TOR", "nia", "ava")
    assert r.status_code == 200
    grant = r.json()["live"][0]["id"]
    r = await http.post(f"{P}/identity/org-units/{await unit(app, 'TOR')}/members/{grant}/revoke", headers=who("uma"))
    assert r.status_code == 403 and code_of(r) == "org_unit_member.escalation"  # removing too


async def test_nobody_changes_their_own_units(http, app):
    r = await add_member(http, app, "WEST", "uma", "uma")
    assert r.status_code == 403 and code_of(r) == "org_unit.self"
    r = await add_member(http, app, "WEST", "uma", "ava")
    assert r.status_code == 200  # admit: another administrator
    grant = r.json()["live"][0]["id"]
    uma = await user(app, "uma")
    r = await http.post(f"{P}/identity/users/{uma}/org-units/{grant}/revoke", headers=who("uma"))
    assert r.status_code == 403 and code_of(r) == "org_unit.self"
    # a unit whose subtree holds her: she does not move or archive it
    west, north = await unit(app, "WEST"), await unit(app, "NORTH")
    r = await http.post(f"{OU}/{west}/move", json={"parent_id": north}, headers=who("uma"))
    assert r.status_code == 403 and code_of(r) == "org_unit.self"
    r = await http.post(f"{OU}/{west}/deactivate", headers=who("uma"))
    assert r.status_code == 403 and code_of(r) == "org_unit.self"
    assert (await http.post(f"{OU}/{west}/move", json={"parent_id": north}, headers=who("ava"))).status_code == 200


async def test_a_member_is_seen_and_changed_from_the_person_too(http, app):
    nia, tor = await user(app, "nia"), await unit(app, "TOR")
    r = await http.post(f"{P}/identity/users/{nia}/org-units", json={"org_unit_id": tor}, headers=who("ava"))
    assert r.status_code == 200, r.text
    live = r.json()["live"]
    assert [(g["org_unit_code"], g["org_unit_path"]) for g in live] == [("TOR", "North › Toronto")]
    assert (await http.get(f"{P}/identity/users/{nia}/org-units", headers=who("nia"))).status_code == 403
    r = await http.post(f"{P}/identity/users/{nia}/org-units/{live[0]['id']}/revoke", headers=who("ava"))
    assert r.status_code == 200 and r.json()["live"] == [] and len(r.json()["history"]) == 1


# ── R9: moving a unit ─────────────────────────────────────────────────────────
async def test_moving_a_unit_needs_the_keys_of_the_roles_the_move_changes(http, app):
    await give_role(http, app, "EAST", "clerk")
    tor, east, west = await unit(app, "TOR"), await unit(app, "EAST"), await unit(app, "WEST")
    r = await http.post(f"{OU}/{tor}/move", json={"parent_id": east}, headers=who("uma"))
    assert r.status_code == 403 and code_of(r) == "org_unit.move_escalation"
    assert r.json()["error"]["details"]["keys"] == ["shop.operate"]
    r = await http.post(f"{OU}/{tor}/move", json={"parent_id": west}, headers=who("uma"))
    assert r.status_code == 200  # admit: North and West give no role, nothing changes for its members
    assert (await http.post(f"{OU}/{tor}/move", json={"parent_id": east}, headers=who("ava"))).status_code == 200
    r = await http.post(f"{OU}/{tor}/move", json={"parent_id": west}, headers=who("uma"))
    assert r.status_code == 403 and code_of(r) == "org_unit.move_escalation"  # taking Clerk away too


async def test_archiving_a_unit_with_members_needs_what_they_hold_through_it(http, app):
    await give_role(http, app, "NORTH", "clerk")
    await add_member(http, app, "TOR", "nia")
    tor = await unit(app, "TOR")
    r = await http.post(f"{OU}/{tor}/deactivate", headers=who("uma"))
    assert r.status_code == 403 and code_of(r) == "org_unit.archive_escalation"
    assert (await http.post(f"{OU}/{await unit(app, 'WEST')}/deactivate", headers=who("uma"))).status_code == 200
    assert (await http.post(f"{OU}/{tor}/deactivate", headers=who("ava"))).status_code == 200


# ── the tree ──────────────────────────────────────────────────────────────────
async def test_the_tree_is_behind_its_keys_and_a_code_is_required_unique_and_fixed(http, app):
    assert (await http.get(f"{OU}/children", headers=who("nia"))).status_code == 403
    roots = (await http.get(f"{OU}/children", headers=who("uma"))).json()
    assert [(n["name"], n["code"], n["child_count"]) for n in roots] == [("East", "EAST", 0), ("North", "NORTH", 1),
                                                                         ("West", "WEST", 0)]
    r = await http.post(OU, json={"kind": "unit", "name": "South"}, headers=who("uma"))
    assert r.status_code == 422 and code_of(r) == "tree.code_required"
    r = await http.post(OU, json={"kind": "unit", "name": "South", "code": "east"}, headers=who("uma"))
    assert r.status_code == 409 and code_of(r) == "tree.duplicate"  # codes are unique (upper-cased)
    r = await http.post(OU, json={"kind": "unit", "name": "South", "code": "south"}, headers=who("uma"))
    assert r.status_code == 201 and r.json()["code"] == "SOUTH"
    south = r.json()
    r = await http.put(f"{OU}/{south['id']}?version={south['version']}", json={"code": "SUD"}, headers=who("uma"))
    assert r.status_code == 422 and code_of(r) == "tree.code_fixed"
    r = await http.post(OU, json={"kind": "unit", "name": "X", "code": "X"}, headers=who("nia"))
    assert r.status_code == 403
    async with app.session_factory() as s:  # the members' rows point at units, never removed
        assert await s.scalar(sa.select(sa.func.count()).select_from(OrgUnitMember)) == 0
        assert await s.scalar(sa.select(sa.func.count()).select_from(OrgUnitRole)) == 0


async def test_units_are_never_made_automatically_so_nothing_is_to_review(http, app):
    rules = (await http.get(f"{OU}/rules", headers=who("uma"))).json()
    assert rules["reviewable"] is False  # the page offers no "To review"
    assert (await http.get(f"{OU}/search?q=&auto_created=true", headers=who("uma"))).json() == []
    found = (await http.get(f"{OU}/search?q=&auto_created=false", headers=who("uma"))).json()
    assert {n["name"] for n in found} == {"North", "Toronto", "East", "West"}  # the plain search still finds them
