"""Nobody locks a stronger administrator out, and nobody leaves the screens without someone who can manage access
(roles/access gap #1). Every refusal has its admission beside it.

- deactivating / reactivating a person needs every DEFINED identity key they could hold (any zone, active or not);
- retiring a role needs every key it gives (as revoking it, R2); taking a key from a role needs that key, except a
  dead one (not defined, or its feature off);
- no change leaves zero active people holding identity.roles.manage or identity.users.roles (`identity.last_holder`);
- the break-glass command gives a person the system role back, recorded."""
from __future__ import annotations

import uuid

import pytest
import sqlalchemy as sa

from uniops_base import security
from uniops_base.actors import SYSTEM_ACTOR, Actor
from uniops_base.errors import BusinessError
from uniops_base.identity.break_glass import BreakGlassRefused, break_glass, main as break_glass_main
from uniops_base.identity.models import (OrgUnit, OrgUnitMember, OrgUnitRole, Role, RolePermission, User,
                                         UserPermission, UserRole)
from uniops_base.identity.org_units import OrgUnitTree
from uniops_base.identity.seed import ensure_org_unit, ensure_role, ensure_user
from uniops_base.identity.services import GrantService, RoleService, UserService
from uniops_base.identity.schemas import ChangePermissions
from uniops_base.uow import UnitOfWorkFactory
from tests.conftest import AuditRow
from tests.test_identity import FEATURES_OFF, P, app, http, identity_tables, ids, patch_keys, who  # noqa: F401

MANAGE, ROLES = "identity.roles.manage", "identity.users.roles"


async def seed(app, *roles, people=()):
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        for key, keys in roles:
            await ensure_role(uow.session, app.permissions, key, keys)
        for login, rs in people:
            await ensure_user(uow.session, login, login.title(), roles=rs)
        await uow.commit()


async def dead_key(app, role_key: str, key: str) -> None:
    """A key a module dropped since it was granted (or never defined): written past the screens."""
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        rid = await uow.session.scalar(sa.select(Role.id).where(Role.key == role_key))
        uow.session.add(RolePermission(role_ref=rid, permission_key=key))
        await uow.commit()


async def deactivate(http, app, login: str, by: str):
    return await http.post(f"{P}/identity/users/{await ids(app, User, User.login, login)}/deactivate", headers=who(by))


async def active(app, login: str) -> bool:
    async with app.session_factory() as s:
        return await s.scalar(sa.select(User.active).where(User.login == login))


HR = ("hr", ["identity.users.read", "identity.users.manage", "shop.read"])
IMPERSONATOR = ("impersonator", ["identity.users.read", "identity.users.impersonate"])


# ── 1a: deactivate / reactivate ─────────────────────────────────────────────
async def test_an_hr_manager_cannot_deactivate_an_admin_but_can_a_peer(http, app):
    await seed(app, HR, people=[("hal", ["hr"]), ("hep", ["hr"])])
    r = await deactivate(http, app, "ava", "hal")  # deny: ava holds identity keys hal lacks
    assert r.status_code == 403 and r.json()["error"]["code"] == "user.deactivate_escalation"
    assert MANAGE in r.json()["error"]["details"]["keys"] and await active(app, "ava")
    ava = await ids(app, User, User.login, "ava")
    r = await http.put(f"{P}/identity/users/{ava}?version=1", json={"active": False}, headers=who("hal"))
    assert r.status_code == 403 and r.json()["error"]["code"] == "user.deactivate_escalation"  # the update route too
    assert (await deactivate(http, app, "hep", "hal")).status_code == 200  # admit: a peer
    # admit: someone holding keys hal lacks, none of them an identity key (cal: shop.operate; as the demo's auditor)
    assert (await deactivate(http, app, "cal", "hal")).status_code == 200 and not await active(app, "cal")


@pytest.fixture
def impersonation_on(monkeypatch):
    """Login-as on (an env ceiling, read when the app is built): asked for before `app`."""
    monkeypatch.setenv("IDENTITY_IMPERSONATION", "1")


async def test_the_admin_cannot_deactivate_an_impersonator_whose_key_she_lacks(impersonation_on, http, app):
    await seed(app, IMPERSONATOR, people=[("ivy", ["admin", "impersonator"])])
    r = await deactivate(http, app, "ivy", "ava")  # deny: identity.users.impersonate
    assert r.status_code == 403 and r.json()["error"]["details"] == {"keys": ["identity.users.impersonate"]}
    assert (await deactivate(http, app, "ava", "ivy")).status_code == 200  # admit: Ivy holds all of Ava's


async def test_with_login_as_off_the_impersonate_key_counts_for_nobody(http, app):
    await seed(app, IMPERSONATOR, people=[("ivy", ["admin", "impersonator"])])
    assert (await deactivate(http, app, "ivy", "ava")).status_code == 200  # a key whose feature is off is dead


async def test_a_dead_identity_key_does_not_stop_a_deactivation(http, app):
    await seed(app, HR, ("old_admin", ["shop.read"]), people=[("hal", ["hr"]), ("olga", ["old_admin"])])
    await dead_key(app, "old_admin", "identity.gone")  # no module defines it: it counts for nobody
    assert (await deactivate(http, app, "olga", "hal")).status_code == 200


async def test_nobody_reactivates_a_stronger_person(impersonation_on, http, app):
    await seed(app, HR, IMPERSONATOR, people=[("hal", ["hr"]), ("ivy", ["admin", "impersonator"])])
    assert (await deactivate(http, app, "ava", "ivy")).status_code == 200
    assert (await deactivate(http, app, "cal", "ivy")).status_code == 200
    ava, cal = await ids(app, User, User.login, "ava"), await ids(app, User, User.login, "cal")
    r = await http.put(f"{P}/identity/users/{ava}?version=2", json={"active": True}, headers=who("hal"))  # deny
    assert r.status_code == 403 and r.json()["error"]["code"] == "user.reactivate_escalation"
    assert not await active(app, "ava")  # a deactivated person's keys count: what they would hold again
    r = await http.put(f"{P}/identity/users/{cal}?version=2", json={"active": True}, headers=who("hal"))  # admit
    assert r.status_code == 200 and await active(app, "cal")


# ── 1b: retiring a role ─────────────────────────────────────────────────────
async def test_a_role_is_retired_only_by_someone_holding_every_key_it_gives(http, app):
    clerk, reader = await ids(app, Role, Role.key, "clerk"), await ids(app, Role, Role.key, "reader")
    r = await http.post(f"{P}/identity/roles/{clerk}/deactivate", headers=who("uma"))  # deny: shop.operate
    assert r.status_code == 403 and r.json()["error"]["code"] == "role.retire_escalation"
    assert r.json()["error"]["details"] == {"keys": ["shop.operate"]}
    await dead_key(app, "reader", "shop.gone")  # a dead key gives nothing: it does not count
    r = await http.post(f"{P}/identity/roles/{reader}/deactivate", headers=who("uma"))  # admit
    assert r.status_code == 200 and r.json()["active"] is False


# ── 1c: taking a key from a role ────────────────────────────────────────────
async def test_a_key_is_taken_from_a_role_only_by_someone_holding_it(http, app):
    clerk = await ids(app, Role, Role.key, "clerk")
    r = await patch_keys(http, clerk, "uma", remove=["shop.operate"])  # deny: uma lacks it
    assert r.status_code == 403 and r.json()["error"]["code"] == "role.permission_escalation"
    assert r.json()["error"]["details"] == {"keys": ["shop.operate"]}
    r = await patch_keys(http, clerk, "uma", remove=["shop.read"])  # admit: uma holds it
    assert r.status_code == 200 and r.json()["keys"] == ["shop.operate"]


async def test_a_dead_key_is_taken_away_freely(http, app):
    clerk, lab = await ids(app, Role, Role.key, "clerk"), await ids(app, Role, Role.key, "lab_role")
    await dead_key(app, "clerk", "shop.gone")
    r = await patch_keys(http, clerk, "uma", remove=["shop.gone"])  # not defined: nobody holds it, nothing to check
    assert r.status_code == 200 and r.json()["keys"] == ["shop.operate", "shop.read"]
    r = await patch_keys(http, lab, "uma", remove=["lab.preview"])  # deny while its feature is on: uma lacks it
    assert r.status_code == 403
    FEATURES_OFF.add("LAB_PREVIEW")
    try:
        r = await patch_keys(http, lab, "uma", remove=["lab.preview"])  # admit: off, it gives nothing
        assert r.status_code == 200 and r.json()["keys"] == []
    finally:
        FEATURES_OFF.discard("LAB_PREVIEW")


# ── 2: the last holder ──────────────────────────────────────────────────────
async def test_the_last_holder_of_role_management_is_not_left_out_through_the_screens(http, app):
    admin, user_admin = await ids(app, Role, Role.key, "admin"), await ids(app, Role, Role.key, "user_admin")
    # admit: Uma (user admin) still holds both keys, so the admin role may lose them
    r = await patch_keys(http, admin, "ava", remove=[MANAGE, ROLES])
    assert r.status_code == 200, r.text
    # deny: now Uma is the last one; retiring her own source of them would leave nobody
    r = await http.post(f"{P}/identity/roles/{user_admin}/deactivate", headers=who("uma"))
    assert r.status_code == 409 and r.json()["error"]["code"] == "identity.last_holder"
    assert r.json()["error"]["details"] == {"keys": sorted([MANAGE, ROLES])}
    assert "nobody who can manage roles" in r.json()["error"]["message"]
    r = await patch_keys(http, user_admin, "uma", remove=[MANAGE])  # deny: the same through a removal
    assert r.status_code == 409 and r.json()["error"]["details"] == {"keys": [MANAGE]}
    async with app.session_factory() as s:  # nothing was kept of either
        assert await s.scalar(sa.select(Role.active).where(Role.id == user_admin))
    await seed(app, ("deputy", [MANAGE, ROLES]), people=[("dee", ["deputy"])])
    r = await http.post(f"{P}/identity/roles/{user_admin}/deactivate", headers=who("uma"))  # admit: Dee holds them
    assert r.status_code == 200


# Every path, by someone the gate lets do anything but who holds nothing in the tables: the holding rules pass, so
# only the last-holder guard can refuse. The only holders: Kim, through a role, a direct grant and a unit as needed.
async def _yes(_session, _actor, _key) -> bool:
    return True


OUTSIDER = Actor(uuid.uuid4(), "Outsider")


def outsider(app):
    return UnitOfWorkFactory(app.session_factory, audit=app.uow_factory.audit, permissions=_yes)(OUTSIDER)


async def only_kim(app, *, second: bool) -> dict[str, int]:
    """Kim holds both keys through the role `keys` and the unit HQ (and Ken through his own role when `second`);
    every other source of them is revoked."""
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        s = uow.session
        for key in ("admin", "user_admin"):
            rid = await s.scalar(sa.select(Role.id).where(Role.key == key))
            await s.execute(sa.update(RolePermission).where(RolePermission.role_ref == rid,
                            RolePermission.permission_key.in_([MANAGE, ROLES])).values(revoked_at=sa.func.now()))
        await ensure_role(s, app.permissions, "keys", [MANAGE, ROLES])
        await ensure_user(s, "kim", "Kim", roles=["keys"])
        if second:  # through a role of his own: retiring Kim's, or taking a key from it, leaves him
            await ensure_role(s, app.permissions, "spare_keys", [MANAGE, ROLES])
            await ensure_user(s, "ken", "Ken", roles=["spare_keys"])
        unit = await ensure_org_unit(s, "HQ", "Headquarters", roles=["keys"], members=["kim"])
        await uow.commit()
    async with app.session_factory() as s:
        kim = await s.scalar(sa.select(User.id).where(User.login == "kim"))
        return {"kim": kim, "keys": await s.scalar(sa.select(Role.id).where(Role.key == "keys")), "unit": unit.id,
                "grant": await s.scalar(sa.select(UserRole.id).where(UserRole.user_ref == kim)),
                "member": await s.scalar(sa.select(OrgUnitMember.id).where(OrgUnitMember.user_ref == kim)),
                "unit_role": await s.scalar(sa.select(OrgUnitRole.id).where(OrgUnitRole.org_unit_ref == unit.id))}


async def path_deactivate(app, x):
    async with outsider(app) as uow:
        await UserService(uow).deactivate(x["kim"])
        await uow.commit()


async def path_retire(app, x):
    async with outsider(app) as uow:
        await RoleService(uow).deactivate(x["keys"])
        await uow.commit()


async def path_remove_key(app, x):
    async with outsider(app) as uow:
        await GrantService(uow, app.permissions).change_role_permissions(x["keys"], ChangePermissions(remove=[MANAGE]))
        await uow.commit()


async def path_revoke_role(app, x):
    """Kim's role and her unit's: both sources must go before nobody is left (the unit's first)."""
    async with outsider(app) as uow:
        g = GrantService(uow, app.permissions)
        await g.remove_org_unit_role(x["unit"], x["unit_role"])
        await g.revoke_role(x["kim"], x["grant"])
        await uow.commit()


async def path_unit(app, x):
    """Kim's own role first (allowed: her unit still gives the keys), then her membership."""
    async with outsider(app) as uow:
        g = GrantService(uow, app.permissions)
        await g.revoke_role(x["kim"], x["grant"])
        await g.remove_org_unit_member(x["unit"], x["member"])
        await uow.commit()


async def path_archive_unit(app, x):
    async with outsider(app) as uow:
        g = GrantService(uow, app.permissions)
        await g.revoke_role(x["kim"], x["grant"])
        await OrgUnitTree(uow).deactivate(x["unit"])
        await uow.commit()


async def path_direct(app, x):
    """Kim holds the keys only directly (her role and unit gone, by the system), then the direct grant is taken."""
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        s = uow.session
        s.add_all([UserPermission(user_ref=x["kim"], permission_key=MANAGE),
                   UserPermission(user_ref=x["kim"], permission_key=ROLES)])
        await s.execute(sa.update(UserRole).where(UserRole.id == x["grant"]).values(revoked_at=sa.func.now()))
        await s.execute(sa.update(OrgUnitMember).where(OrgUnitMember.id == x["member"]).values(revoked_at=sa.func.now()))
        await uow.commit()
    async with outsider(app) as uow:
        await GrantService(uow, app.permissions).reset_user_permissions(x["kim"])
        await uow.commit()


PATHS = [path_deactivate, path_retire, path_remove_key, path_revoke_role, path_unit, path_archive_unit, path_direct]


@pytest.mark.parametrize("path", PATHS, ids=[p.__name__ for p in PATHS])
async def test_the_last_holder_is_refused_on_every_path(app, path):
    x = await only_kim(app, second=False)
    with pytest.raises(BusinessError) as e:  # deny: nobody would be left
        await path(app, x)
    assert e.value.code == "identity.last_holder" and e.value.status_code == 409
    assert await active(app, "kim")
    async with app.session_factory() as s:  # and nothing of it was kept
        assert await s.scalar(sa.select(Role.active).where(Role.id == x["keys"]))


@pytest.mark.parametrize("path", PATHS, ids=[p.__name__ for p in PATHS])
async def test_with_a_second_holder_every_path_is_allowed(app, path):
    x = await only_kim(app, second=True)
    await path(app, x)  # admit: Ken still holds both


# ── 3: break-glass ──────────────────────────────────────────────────────────
@pytest.fixture
def events():
    seen: list = []

    async def sink(event, level):
        seen.append(event)

    before = security.current_sink()
    security.use_sink(sink)
    yield seen
    security.use_sink(before)


async def test_break_glass_gives_the_admin_back_recorded(app, events):
    x = await only_kim(app, second=False)
    async with app.uow_factory(SYSTEM_ACTOR) as uow:  # as if it happened anyway: Ava gone, the keys gone
        await uow.session.execute(sa.update(User).where(User.login == "ava").values(active=False))
        await uow.session.execute(sa.update(UserRole).where(UserRole.user_ref == await ids(app, User, User.login, "ava"))
                                  .values(revoked_at=sa.func.now()))
        await uow.commit()
    dry = await break_glass(app, "ava", "  lockout ticket 7 ", apply=False)  # the dry run: the list, nothing kept
    assert dry["changed"] == ["reactivated", "role given: admin", f"key given back to admin: {MANAGE}",
                              f"key given back to admin: {ROLES}"]
    assert not await active(app, "ava") and events == []
    out = await break_glass(app, "ava", "  lockout ticket 7 ", apply=True)
    assert out == dry and await active(app, "ava")
    async with app.session_factory() as s:
        admin = await s.scalar(sa.select(Role.id).where(Role.key == "admin"))
        ava = await s.scalar(sa.select(User.id).where(User.login == "ava"))
        assert await s.scalar(sa.select(UserRole.created_by_name).where(
            UserRole.user_ref == ava, UserRole.role_ref == admin, UserRole.revoked_at.is_(None))) == "break-glass"
        keys = set((await s.execute(sa.select(RolePermission.permission_key).where(
            RolePermission.role_ref == admin, RolePermission.revoked_at.is_(None)))).scalars())
        assert {MANAGE, ROLES} <= keys
        reasons = set((await s.execute(sa.select(AuditRow.reason).where(AuditRow.user_name == "break-glass")))
                      .scalars())
        assert reasons == {"break-glass: lockout ticket 7"}  # the audit rows, with the reason
    [e] = events
    assert e.action == "break_glass_admin" and e.detail["reason"] == "lockout ticket 7"
    assert e.detail["changed"] == out["changed"] and e.detail["login"] == "ava"
    from uniops_base.security_log import describe  # the line the Audit log page shows
    assert describe(e) == ("break-glass: ava given the admin role back (reactivated; role given: admin; key given back "
                           f"to admin: {MANAGE}; key given back to admin: {ROLES}): lockout ticket 7")
    again = await break_glass(app, "ava", "again", apply=True)  # nothing to do: nothing written, no event
    assert again["changed"] == [] and len(events) == 1


async def test_break_glass_refuses_without_a_reason_a_person_or_a_system_role(app, events):
    with pytest.raises(BreakGlassRefused):
        await break_glass(app, "ava", " ", apply=True)
    with pytest.raises(BreakGlassRefused):
        await break_glass(app, "nobody", "x", apply=True)
    with pytest.raises(BreakGlassRefused):
        await break_glass(app, "ava", "x", role_key="clerk", apply=True)  # not a system role
    assert events == [] and (await break_glass(app, "ava", "x"))["changed"] == []  # admit: Ava is fine already


def test_break_glass_is_a_command_line_only(capsys):
    assert break_glass_main(["--login", "ava", "--reason", "x"]) == 1  # no application named
    assert '"error": "BreakGlassRefused"' in capsys.readouterr().out
