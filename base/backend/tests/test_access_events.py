"""#14: a change of who may do what writes its audit rows and a security event: who, whom, what, why. A refused change
writes neither; a change that changes nothing writes no event."""
from __future__ import annotations

import pytest

from uniops_base import security
from uniops_base.actors import SYSTEM_ACTOR
from uniops_base.identity.models import OrgUnit, Role, User, UserRole
from uniops_base.identity.schemas import GrantRole
from uniops_base.identity.services import GrantService
from uniops_base.uow import Savepoint
from uniops_base.identity.seed import ensure_org_unit
from uniops_base.security import SecurityEvent
from tests.test_identity import P, app, http, identity_tables, ids, who  # noqa: F401 — the fixtures
from tests.test_lockout import outsider

AVA = "Ava Admin"


@pytest.fixture
def events():
    seen: list[SecurityEvent] = []
    before = security.current_sink()

    async def sink(e, level):  # noqa: ARG001
        seen.append(e)

    security.use_sink(sink)
    yield seen
    security.use_sink(before)


def said(events, action: str) -> list[dict]:
    return [{"by": e.user_name, **e.detail} for e in events if e.action == action]


async def test_a_role_granted_and_revoked_says_who_whom_what_and_why(http, app, events):
    nia, clerk = await ids(app, User, User.login, "nia"), await ids(app, Role, Role.key, "clerk")
    r = await http.post(f"{P}/identity/users/{nia}/roles", json={"role_id": clerk}, headers=who("ava"))
    assert r.status_code == 200, r.text
    [granted] = said(events, "user_role_granted")
    assert granted["by"] == AVA and granted["target_name"] == "Nia Nobody" and granted["role_key"] == "clerk"
    assert granted["reason"] == "grant role" and granted["target_user_id"]
    assert granted["role_label"]  # the sentence names the role by its label; the key stays in the details
    gid = r.json()["live"][0]["id"]
    assert (await http.post(f"{P}/identity/users/{nia}/roles/{gid}/revoke", headers=who("ava"))).status_code == 200
    assert [(e["role_key"], e["reason"]) for e in said(events, "user_role_revoked")] == [("clerk", "revoke role")]


async def test_a_refused_grant_writes_no_event(http, app, events):
    nia, admin = await ids(app, User, User.login, "nia"), await ids(app, Role, Role.key, "admin")
    r = await http.post(f"{P}/identity/users/{nia}/roles", json={"role_id": admin}, headers=who("uma"))
    assert r.status_code == 403  # deny: Uma lacks the admin's keys
    assert said(events, "user_role_granted") == []
    me = await ids(app, User, User.login, "ava")
    r = await http.post(f"{P}/identity/users/{me}/roles", json={"role_id": admin}, headers=who("ava"))
    assert r.status_code == 403 and said(events, "user_role_granted") == []  # deny: her own roles


async def test_a_person_s_own_keys_and_a_role_s_keys_say_what_was_added_and_removed(http, app, events):
    nia, clerk = await ids(app, User, User.login, "nia"), await ids(app, Role, Role.key, "clerk")
    r = await http.patch(f"{P}/identity/users/{nia}/permissions", json={"add": ["shop.read"]}, headers=who("ava"))
    assert r.status_code == 200, r.text
    r = await http.patch(f"{P}/identity/users/{nia}/permissions", json={"add": ["shop.read"]}, headers=who("ava"))
    assert r.status_code == 200  # nothing changed: no second event
    assert (await http.post(f"{P}/identity/users/{nia}/permissions/reset", headers=who("ava"))).status_code == 200
    assert [(e["target_name"], e["added"], e["removed"], e["reason"])
            for e in said(events, "user_permissions_changed")] == [
        ("Nia Nobody", ["shop.read"], [], "change user permissions"),
        ("Nia Nobody", [], ["shop.read"], "reset user permissions")]
    r = await http.patch(f"{P}/identity/roles/{clerk}/permissions", json={"remove": ["shop.operate"]},
                         headers=who("ava"))
    assert r.status_code == 200, r.text
    [changed] = said(events, "role_permissions_changed")
    assert (changed["by"], changed["role_key"], changed["added"], changed["removed"]) == (
        AVA, "clerk", [], ["shop.operate"])
    assert "target_name" not in changed  # a role's keys: nobody in particular


async def test_a_unit_s_roles_and_members_say_which_unit(http, app, events):
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        await ensure_org_unit(uow.session, "EAST", "East")
        await uow.commit()
    east, reader = await ids(app, OrgUnit, OrgUnit.code, "EAST"), await ids(app, Role, Role.key, "reader")
    nia = await ids(app, User, User.login, "nia")
    r = await http.post(f"{P}/identity/org-units/{east}/roles", json={"role_id": reader}, headers=who("ava"))
    assert r.status_code == 200, r.text
    rid = r.json()["live"][0]["id"]
    r = await http.post(f"{P}/identity/org-units/{east}/members", json={"user_id": nia}, headers=who("ava"))
    assert r.status_code == 200, r.text
    mid = r.json()["live"][0]["id"]
    assert (await http.post(f"{P}/identity/org-units/{east}/members/{mid}/revoke", headers=who("ava"))).status_code \
        == 200
    assert (await http.post(f"{P}/identity/org-units/{east}/roles/{rid}/revoke", headers=who("ava"))).status_code \
        == 200
    assert [(e["org_unit"], e["role_key"]) for e in said(events, "org_unit_role_added")] == [("EAST", "reader")]
    assert [(e["org_unit"], e["role_key"]) for e in said(events, "org_unit_role_removed")] == [("EAST", "reader")]
    assert [(e["org_unit"], e["target_name"]) for e in said(events, "org_unit_member_added")] == [
        ("EAST", "Nia Nobody")]
    assert [(e["org_unit"], e["target_name"]) for e in said(events, "org_unit_member_removed")] == [
        ("EAST", "Nia Nobody")]


async def test_a_person_deactivated_and_reactivated(http, app, events):
    cal = await ids(app, User, User.login, "cal")

    async def put(body: dict):
        v = (await http.get(f"{P}/identity/users/{cal}", headers=who("ava"))).json()["version"]
        return await http.put(f"{P}/identity/users/{cal}?version={v}", json=body, headers=who("ava"))
    assert (await put({"active": False})).status_code == 200
    assert (await put({"active": True})).status_code == 200
    assert (await put({"display_name": "Cal C"})).status_code == 200  # not about access: no event
    assert (await http.post(f"{P}/identity/users/{cal}/deactivate", headers=who("ava"))).status_code == 200
    assert [(e.action, e.detail["target_name"]) for e in events
            if e.action in ("user_deactivated", "user_reactivated")] == [
        ("user_deactivated", "Cal Clerk"), ("user_reactivated", "Cal Clerk"), ("user_deactivated", "Cal C")]
    me = await ids(app, User, User.login, "ava")
    r = await http.post(f"{P}/identity/users/{me}/deactivate", headers=who("ava"))
    assert r.status_code != 200 and len([e for e in events if e.action == "user_deactivated"]) == 2  # deny: herself


async def test_14a_a_grant_its_request_then_undoes_says_nothing(http, app, events, monkeypatch):
    """The event is sent after the commit: a request that grants and then fails keeps no grant and says no grant."""
    import sqlalchemy as sa
    nia, clerk = await ids(app, User, User.login, "nia"), await ids(app, Role, Role.key, "clerk")

    async def later_step_fails(self, user_id):  # noqa: ARG001 — after the grant and its told()
        raise RuntimeError("a later step of the request failed")
    monkeypatch.setattr(GrantService, "_user_roles", later_step_fails)
    r = await http.post(f"{P}/identity/users/{nia}/roles", json={"role_id": clerk}, headers=who("ava"))
    assert r.status_code == 500
    async with app.session_factory() as s:
        assert await s.scalar(sa.select(sa.func.count()).select_from(UserRole).where(UserRole.user_ref == nia)) == 0
    assert said(events, "user_role_granted") == []  # deny: undone, so not said
    monkeypatch.undo()
    r = await http.post(f"{P}/identity/users/{nia}/roles", json={"role_id": clerk}, headers=who("ava"))
    assert r.status_code == 200, r.text
    assert len(said(events, "user_role_granted")) == 1  # admit: committed, then said


async def test_14a_a_grant_in_an_undone_savepoint_says_nothing_and_the_kept_one_is_said(app, events):
    nia, cal = await ids(app, User, User.login, "nia"), await ids(app, User, User.login, "cal")
    blank = await ids(app, Role, Role.key, "blank")
    async with outsider(app) as uow:
        g = GrantService(uow, app.permissions)
        with pytest.raises(RuntimeError):
            async with Savepoint.of(uow):
                await g.grant_role(nia, GrantRole(role_id=blank))
                raise RuntimeError("this part is undone")
        await g.grant_role(cal, GrantRole(role_id=blank))
        assert said(events, "user_role_granted") == []  # nothing before the commit
        await uow.commit()
    assert [e["target_name"] for e in said(events, "user_role_granted")] == ["Cal Clerk"]


async def test_a_role_s_default_switch_says_on_and_off_and_a_rename_says_nothing(http, app, events):
    clerk = await ids(app, Role, Role.key, "clerk")

    async def put(body: dict):
        v = (await http.get(f"{P}/identity/roles/{clerk}", headers=who("ava"))).json()["version"]
        return await http.put(f"{P}/identity/roles/{clerk}?version={v}", json=body, headers=who("ava"))
    assert (await put({"is_default": True})).status_code == 200
    assert (await put({"label": "Clerk desk"})).status_code == 200  # not the switch: no event
    assert (await put({"is_default": True})).status_code == 200  # already on: no event
    assert (await put({"is_default": False})).status_code == 200
    assert [(e["by"], e["role_key"], e["is_default"]) for e in said(events, "role_default_changed")] == [
        (AVA, "clerk", True), (AVA, "clerk", False)]
    r = await http.get(f"{P}/identity/roles/{clerk}", headers=who("uma"))
    v = r.json()["version"]
    r = await http.put(f"{P}/identity/roles/{clerk}?version={v}", json={"is_default": True}, headers=who("uma"))
    assert r.status_code == 403 and len(said(events, "role_default_changed")) == 2  # deny: Uma lacks shop.operate
