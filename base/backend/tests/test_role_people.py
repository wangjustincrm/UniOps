"""A role's people at once and everyone's access as a CSV (security review #6, identity/role_people.py). Bulk add and
remove are the single grant's own path per person (grant_role / revoke_role), each in a savepoint: one refused person
keeps the code a single grant gives and the others go on. Each refusal beside its admission."""
from __future__ import annotations

import csv
import io

import sqlalchemy as sa

from uniops_base.actors import SYSTEM_ACTOR
from uniops_base.identity.models import Role, RolePermission, User, UserPermission, UserRole
from uniops_base.identity.role_people import MAX_PEOPLE, PeopleChange, RolePeopleService
from uniops_base.identity.services import GrantService
from uniops_base.identity.seed import ensure_org_unit, ensure_role, ensure_user
from tests.test_identity import P, app, http, identity_tables, ids, who  # noqa: F401
from tests.test_lockout import outsider

MANAGE, ROLES = "identity.roles.manage", "identity.users.roles"


async def holders(app, role_key: str) -> set[str]:
    async with app.session_factory() as s:
        return set((await s.execute(sa.select(User.login).join(UserRole, UserRole.user_ref == User.id)
                                    .join(Role, Role.id == UserRole.role_ref)
                                    .where(Role.key == role_key, UserRole.revoked_at.is_(None)))).scalars())


async def change(http, app, how: str, role_key: str, logins: list[str], by: str):
    role = await ids(app, Role, Role.key, role_key)
    people = [await ids(app, User, User.login, x) for x in logins]
    return await http.post(f"{P}/identity/roles/{role}/people/{how}", json={"user_ids": people}, headers=who(by))


def outcome(r, app_ids: dict[int, str]) -> dict[str, tuple[str, str | None]]:
    return {app_ids[x["user_id"]]: (x["status"], x["code"]) for x in r.json()["results"]}


async def logins(app) -> dict[int, str]:
    async with app.session_factory() as s:
        return dict((await s.execute(sa.select(User.id, User.login))).all())


async def test_bulk_add_needs_the_roles_key_for_the_whole_request(http, app):
    r = await change(http, app, "add", "reader", ["nia", "oli"], by="cal")
    assert r.status_code == 403 and r.json()["error"]["details"]["permission"] == ROLES, r.text     # deny
    assert await holders(app, "reader") == set()
    r = await change(http, app, "add", "reader", ["nia", "oli"], by="ava")
    assert r.status_code == 200 and r.json()["counts"] == {"done": 2, "refused": 0}, r.text           # admit
    assert await holders(app, "reader") == {"nia", "oli"}


async def test_each_person_goes_through_a_single_grants_checks_and_the_rest_go_on(http, app):
    """Uma holds shop.read but not shop.operate: the clerk role is an escalation for her, the reader role is not. Ava
    may not give a role to herself, and Cal holds the clerk role already."""
    names = await logins(app)
    r = await change(http, app, "add", "clerk", ["nia", "oli"], by="uma")
    assert {v for v in outcome(r, names).values()} == {("refused", "user_role.escalation")}, r.text   # deny: each
    r = await change(http, app, "add", "reader", ["nia", "oli"], by="uma")
    assert outcome(r, names) == {"nia": ("done", None), "oli": ("done", None)}                        # admit
    r = await change(http, app, "add", "clerk", ["ava", "cal", "nia"], by="ava")
    assert outcome(r, names) == {"ava": ("refused", "user_role.self"), "cal": ("refused", "user_role.held"),
                                 "nia": ("done", None)}, r.text                                         # mixed
    assert r.json()["results"][0]["message"]                                                           # in words
    assert await holders(app, "clerk") == {"cal", "nia"}


async def test_bulk_remove_keeps_the_last_holder_of_role_management_and_says_who_holds_it_otherwise(http, app):
    names = await logins(app)
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        await ensure_role(uow.session, app.permissions, "keepers", [MANAGE, ROLES])
        await ensure_user(uow.session, "kim", "Kim Keeper", roles=["keepers"])
        await ensure_user(uow.session, "lee", "Lee Keeper", roles=["keepers"])
        await uow.commit()
    # Ava's admin role holds both keys too: taking the keepers role off both still leaves Ava
    r = await change(http, app, "remove", "keepers", ["kim", "lee", "nia"], by="ava")
    assert outcome(r, names | await logins(app)) == {"kim": ("done", None), "lee": ("done", None),
                                                     "nia": ("refused", "user_role.not_held")}, r.text


async def test_the_last_holder_is_refused_person_by_person_and_the_one_before_is_kept(app):
    """Only Kim and Lee hold the role-management keys (the role "keys", nobody else); someone the gate lets do anything
    but who holds nothing in the tables (test_lockout.outsider) takes the role off both: Kim goes, Lee would leave
    nobody (identity.last_holder) and stays. With Lee alone given it again, taking it off Kim only goes too."""
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        s = uow.session
        for key in ("admin", "user_admin"):
            rid = await s.scalar(sa.select(Role.id).where(Role.key == key))
            await s.execute(sa.update(RolePermission).where(RolePermission.role_ref == rid,
                            RolePermission.permission_key.in_([MANAGE, ROLES])).values(revoked_at=sa.func.now()))
        await ensure_role(s, app.permissions, "keys", [MANAGE, ROLES])
        await ensure_user(s, "kim", "Kim", roles=["keys"])
        await ensure_user(s, "lee", "Lee", roles=["keys"])
        await uow.commit()
    names = await logins(app)
    by = {v: k for k, v in names.items()}
    role = await ids(app, Role, Role.key, "keys")
    async with outsider(app) as uow:
        out = await RolePeopleService(uow, GrantService(uow, app.permissions)).remove(
            role, PeopleChange(user_ids=[by["kim"], by["lee"]]))
        await uow.commit()
    assert {names[x.user_id]: (x.status, x.code) for x in out.results} == {
        "kim": ("done", None), "lee": ("refused", "identity.last_holder")}
    assert await holders(app, "keys") == {"lee"}


async def test_at_most_a_hundred_people_at_a_time(http, app):
    role = await ids(app, Role, Role.key, "reader")
    r = await http.post(f"{P}/identity/roles/{role}/people/add", json={"user_ids": list(range(1, MAX_PEOPLE + 2))},
                        headers=who("ava"))
    assert r.status_code == 422, r.text
    r = await http.post(f"{P}/identity/roles/999999/people/add", json={"user_ids": [1]}, headers=who("ava"))
    assert r.status_code == 404 and r.json()["error"]["code"] == "entity.not_found"


async def test_the_access_csv_lists_every_source_and_needs_both_read_keys(http, app):
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        s = uow.session
        await ensure_user(s, "eve", "=HYPERLINK(\"x\")")
        await ensure_org_unit(s, "LAB", "Lab unit", roles=["lab_role"], members=["eve"])
        eve = await s.scalar(sa.select(User.id).where(User.login == "eve"))
        s.add(UserPermission(user_ref=eve, permission_key="shop.read"))
        await ensure_role(s, app.permissions, "users_only", ["identity.users.read"])
        await ensure_user(s, "una", "Una Users", roles=["users_only"])
        await uow.commit()
    r = await http.get(f"{P}/identity/access.csv", headers=who("una"))
    assert r.status_code == 403 and r.json()["error"]["details"]["permission"] == "identity.roles.read"    # deny
    r = await http.get(f"{P}/identity/access.csv", headers=who("uma"))
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv"), r.text              # admit
    rows = list(csv.reader(io.StringIO(r.content.decode("utf-8-sig"))))
    assert rows[0] == ["Person", "Login", "Key", "How", "Role", "Unit", "Counts from"]
    eves = {tuple(x[2:7]) for x in rows if x[1] == "eve"}
    assert eves == {("shop.read", "Direct", "", "", "anywhere"), ("lab.preview", "Unit", "Lab role", "Lab unit", "anywhere")}, eves
    assert all(x[0] == "'=HYPERLINK(\"x\")" for x in rows if x[1] == "eve")                    # no formula runs
    assert ("shop.operate", "Role", "Clerk") in {(x[2], x[3], x[4]) for x in rows if x[1] == "cal"}
    assert not any(x[1] == "nia" for x in rows[1:])                                                       # holds nothing
