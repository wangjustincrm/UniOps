"""Apply the starting set (identity/starting_set.py; docs/design/permission-keys.md §4): the one exception to R3 — only
the keys THIS role's declared starting set has and the role lacks pass without being held; anything else in the same
request is refused whole. Audited, with a security event (it can raise the actor's own role). Granting a role keeps
R3 as it is. The declarations are test_identity's STARTING: admin (with lab.preview), lab_role, reader (with
shop.operate); the clerk declares none."""
from __future__ import annotations

import logging

import sqlalchemy as sa

from uniops_base.identity.models import Role, RolePermission, User
from tests.conftest import AuditRow
from tests.test_identity import FEATURES_OFF, P, app, http, identity_tables, ids, me, who  # noqa: F401 — the fixtures
from tests.test_provider import SECURITY, events
from tests.test_unheld import released, unheld

WHY = "after the spring release"


async def read(http, role: int, login: str = "ava"):
    return await http.get(f"{P}/identity/roles/{role}/starting-set", headers=who(login))


async def apply(http, role: int, login: str = "ava", **body):
    return await http.post(f"{P}/identity/roles/{role}/starting-set", json={"reason": WHY, **body}, headers=who(login))


async def live(app, role: int) -> list[str]:
    async with app.session_factory() as s:
        return sorted((await s.execute(sa.select(RolePermission.permission_key).where(
            RolePermission.role_ref == role, RolePermission.revoked_at.is_(None)))).scalars().all())


async def test_the_administrator_applies_their_own_role_s_starting_set_audited_with_a_security_event(app, http, caplog):
    caplog.set_level(logging.INFO, logger=SECURITY)
    await released(app)  # as on :5198 after the release: the admin role lacks a key nobody holds
    admin = await ids(app, Role, Role.key, "admin")
    assert "lab.preview" not in await me(http, "ava")
    offered = {k["key"]: k["offer"] for k in (await unheld(http)).json()["keys"]}
    assert offered["lab.preview"] == [{"id": admin, "key": "admin", "label": "admin".capitalize()}]  # "Give to a role…"
    r = await read(http, admin)
    assert r.status_code == 200 and r.json()["declared"] is True
    assert r.json()["missing"] == [{"key": "lab.preview", "label": "Preview the lab"}]

    r = await apply(http, admin, keys=["lab.preview", "identity.users.impersonate"])  # deny: one key outside the set
    assert r.status_code == 403, r.text
    assert r.json()["error"]["code"] == "role.permission_escalation"
    assert r.json()["error"]["details"] == {"keys": ["identity.users.impersonate"]}
    assert "you cannot give a permission you do not hold" in r.json()["error"]["message"]
    assert "lab.preview" not in await live(app, admin)  # refused whole: nothing written
    assert events(caplog, "starting_set_applied") == []

    r = await apply(http, admin)  # admit: the whole missing set, though Ava does not hold it
    assert r.status_code == 200, r.text
    assert r.json()["missing"] == []
    assert "lab.preview" in await live(app, admin) and "lab.preview" in await me(http, "ava")
    assert "identity.users.impersonate" not in await live(app, admin)
    [e] = events(caplog, "starting_set_applied")
    assert "'role': 'admin'" in e and "'keys': ['lab.preview']" in e and "Ava Admin" in e
    async with app.session_factory() as s:
        reasons = set((await s.execute(sa.select(AuditRow.reason).where(AuditRow.reason.like("starting set:%"))))
                      .scalars().all())
    assert reasons == {f"starting set: admin: {WHY}"}  # the role's History
    assert "lab.preview" not in {k["key"] for k in (await unheld(http)).json()["keys"]}  # held now
    r = await apply(http, admin)  # nothing left to apply
    assert r.status_code == 422 and r.json()["error"]["code"] == "role.starting_set_nothing"


async def test_only_who_manages_roles_applies_with_a_reason_and_only_a_declared_role(app, http):
    reader, clerk = await ids(app, Role, Role.key, "reader"), await ids(app, Role, Role.key, "clerk")
    assert (await read(http, reader, "nia")).status_code == 403  # deny: reading needs identity.roles.read
    r = await apply(http, reader, "cal")  # deny: a clerk
    assert r.status_code == 403 and r.json()["error"]["details"] == {"permission": "identity.roles.manage"}
    r = await http.post(f"{P}/identity/roles/{reader}/starting-set", json={"reason": ""}, headers=who("ava"))
    assert r.status_code == 422 and r.json()["error"]["code"] == "reason.required"
    assert (await read(http, clerk)).json() == {"role_id": clerk, "role_key": "clerk", "version": 1,
                                                "declared": False, "missing": []}
    r = await apply(http, clerk)  # the clerk declares no starting set
    assert r.status_code == 422 and r.json()["error"]["code"] == "role.no_starting_set"
    assert await live(app, reader) == ["shop.read"]
    r = await apply(http, reader, base_version=99)  # stale screen
    assert r.status_code == 409, r.text
    assert await live(app, reader) == ["shop.read"]


async def test_a_lesser_administrator_gets_the_starting_key_onto_the_role_but_never_the_role_onto_anyone(app, http):
    """Uma manages roles and holds shop.read, not shop.operate. The reader's starting set gives the role shop.operate
    (the exception); a key outside it that she holds is still refused here (the Access tab gives it); and giving the
    reader role to Nia keeps R3: she does not hold every key of it now."""
    reader = await ids(app, Role, Role.key, "reader")
    r = await apply(http, reader, "uma", keys=["shop.operate", "identity.users.read"])  # deny: held but not declared
    assert r.status_code == 422 and r.json()["error"]["code"] == "role.not_in_starting_set"
    assert r.json()["error"]["details"] == {"keys": ["identity.users.read"]}
    assert await live(app, reader) == ["shop.read"]
    r = await apply(http, reader, "uma", keys=["shop.operate"])  # admit
    assert r.status_code == 200, r.text
    assert await live(app, reader) == ["shop.operate", "shop.read"]
    nia = await ids(app, User, User.login, "nia")
    r = await http.post(f"{P}/identity/users/{nia}/roles", json={"role_id": reader}, headers=who("uma"))
    assert r.status_code == 403 and r.json()["error"]["code"] == "user_role.escalation"  # R3 for a role: unchanged


async def test_a_key_behind_a_feature_that_is_off_is_not_offered_and_cannot_be_applied(app, http):
    await released(app)
    admin = await ids(app, Role, Role.key, "admin")
    FEATURES_OFF.add("LAB_PREVIEW")
    try:
        assert (await read(http, admin)).json()["missing"] == []
        r = await apply(http, admin, keys=["lab.preview"])
        assert r.status_code == 403 and r.json()["error"]["code"] == "role.permission_escalation"
    finally:
        FEATURES_OFF.discard("LAB_PREVIEW")
    assert "lab.preview" not in await live(app, admin)
    assert (await apply(http, admin, keys=["lab.preview"])).status_code == 200  # admit: on again
