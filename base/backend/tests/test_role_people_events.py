"""#6 with #14/#14a: a role given to or taken off several people at once sends one security event per person it
really changed, after the commit; a refused person sends none, also when the refusal came after the writes and its
savepoint was undone (the last holder). Each refusal beside its admission."""
from __future__ import annotations

import sqlalchemy as sa

from uniops_base.actors import SYSTEM_ACTOR
from uniops_base.identity.models import Role, RolePermission, User
from uniops_base.identity.role_people import PeopleChange, RolePeopleService
from uniops_base.identity.services import GrantService
from uniops_base.identity.seed import ensure_role, ensure_user
from tests.test_access_events import events, said  # noqa: F401 — the fixture
from tests.test_identity import P, app, http, identity_tables, ids, who  # noqa: F401 — the fixtures
from tests.test_lockout import outsider

MANAGE, ROLES = "identity.roles.manage", "identity.users.roles"


async def test_a_bulk_add_says_each_person_given_it_and_none_refused(http, app, events):
    people = [await ids(app, User, User.login, x) for x in ("ava", "cal", "nia")]
    clerk = await ids(app, Role, Role.key, "clerk")
    r = await http.post(f"{P}/identity/roles/{clerk}/people/add", json={"user_ids": people}, headers=who("ava"))
    assert r.status_code == 200 and r.json()["counts"] == {"done": 1, "refused": 2}, r.text  # Ava herself, Cal holds it
    granted = said(events, "user_role_granted")
    assert [(e["target_name"], e["role_key"]) for e in granted] == [("Nia Nobody", "clerk")]  # admit: Nia only
    assert granted[0]["by"] == "Ava Admin"


async def test_a_bulk_remove_says_each_one_taken_off_and_not_the_last_holder_whose_savepoint_was_undone(app, events):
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
    events.clear()
    kim, lee = await ids(app, User, User.login, "kim"), await ids(app, User, User.login, "lee")
    role = await ids(app, Role, Role.key, "keys")
    async with outsider(app) as uow:
        out = await RolePeopleService(uow, GrantService(uow, app.permissions)).remove(role, PeopleChange(user_ids=[kim, lee]))
        assert said(events, "user_role_revoked") == []  # nothing before the commit
        await uow.commit()
    assert {x.user_id: x.code for x in out.results} == {kim: None, lee: "identity.last_holder"}
    assert [e["target_name"] for e in said(events, "user_role_revoked")] == ["Kim"]  # Lee: refused, no event
