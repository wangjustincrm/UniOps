"""Keys nobody holds and roles nobody has (identity/upgrade.py; docs/design/permission-keys.md §4): what a release added
and nobody has been given yet, worked out from the definitions and the live grants. For whoever manages roles only."""
from __future__ import annotations

from sqlalchemy import delete, select, update

from uniops_base.actors import SYSTEM_ACTOR
from uniops_base.identity.models import Role, RolePermission, User, UserPermission, UserRole
from uniops_base.identity.seed import ensure_org_unit
from tests.test_identity import FEATURES_OFF, P, app, http, identity_tables, who  # noqa: F401 — the fixtures


async def unheld(http, login: str = "ava"):
    return await http.get(f"{P}/identity/unheld", headers=who(login))


async def released(app) -> None:  # noqa: F811
    """As after a release: the administrator's role does not have the lab key (the seed never changes a role), and
    the lab's role has no member. Login-as is behind a feature that is off here: never listed."""
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        s = uow.session
        admin = await s.scalar(select(Role.id).where(Role.key == "admin"))
        await s.execute(delete(RolePermission).where(RolePermission.role_ref == admin,
                                                     RolePermission.permission_key == "lab.preview"))
        await uow.commit()


async def test_only_who_manages_roles_reads_what_nobody_holds(app, http):
    await released(app)
    r = await unheld(http, "cal")  # deny: a clerk
    assert r.status_code == 403 and r.json()["error"]["details"] == {"permission": "identity.roles.manage"}
    r = await unheld(http)  # admit: the administrator
    assert r.status_code == 200, r.text
    keys = {k["key"]: k for k in r.json()["keys"]}
    assert set(keys) == {"lab.preview"}  # its role has no member, and the admin role lacks it
    assert keys["lab.preview"]["group_label"] == "Lab" and keys["lab.preview"]["label"] == "Preview the lab"
    assert {x["key"] for x in r.json()["roles"]} == {"lab_role", "reader", "blank"}  # held: admin, clerk, …


async def test_a_grant_to_someone_active_makes_a_key_held_and_a_deactivated_person_holds_nothing(app, http):
    await released(app)
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        s = uow.session
        nia = await s.scalar(select(User.id).where(User.login == "nia"))
        s.add(UserPermission(user_ref=nia, permission_key="lab.preview"))  # a direct grant
        s.add(UserRole(user_ref=nia, role_ref=await s.scalar(select(Role.id).where(Role.key == "reader"))))
        await uow.commit()
    body = (await unheld(http)).json()
    assert "lab.preview" not in {k["key"] for k in body["keys"]}            # admit: Nia holds it now
    assert "reader" not in {x["key"] for x in body["roles"]}
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        await uow.session.execute(update(User).where(User.login == "nia").values(active=False))
        await uow.commit()
    body = (await unheld(http)).json()
    assert "lab.preview" in {k["key"] for k in body["keys"]}                 # deny: a deactivated person holds nothing
    assert "reader" in {x["key"] for x in body["roles"]}


async def test_a_role_given_to_a_unit_with_a_member_is_had_and_a_feature_off_key_is_not_listed(app, http):
    await released(app)
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        await ensure_org_unit(uow.session, "LAB", "Lab people", roles=["lab_role"])  # a unit with no member yet
        await uow.commit()
    assert "lab_role" in {x["key"] for x in (await unheld(http)).json()["roles"]}  # deny: nobody is in the unit
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        await ensure_org_unit(uow.session, "BENCH", "Bench", parent="LAB", members=["nia"])  # a unit below
        await uow.commit()
    body = (await unheld(http)).json()
    assert "lab_role" not in {x["key"] for x in body["roles"]}               # admit: through the unit above
    assert "lab.preview" not in {k["key"] for k in body["keys"]}
    async with app.uow_factory(SYSTEM_ACTOR) as uow:  # Nia leaves: the lab key is nobody's again
        await uow.session.execute(update(User).where(User.login == "nia").values(active=False))
        await uow.commit()
    assert "lab.preview" in {k["key"] for k in (await unheld(http)).json()["keys"]}
    FEATURES_OFF.add("LAB_PREVIEW")
    try:  # a key behind a feature that is off can be given to nobody: not listed
        assert "lab.preview" not in {k["key"] for k in (await unheld(http)).json()["keys"]}
    finally:
        FEATURES_OFF.discard("LAB_PREVIEW")

