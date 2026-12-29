"""The role screen's one matrix (docs/design/role-management-ux.md, option C): a role's, a unit's and a person's
access in one read (modules → entities → verbs, More, Security & system, the scopes), a role's whole change in one write
(one reason, its version, all or nothing, refusals per cell), a unit's scopes, and a role's clone. Each rule has a deny
and an admit. The app is test_data_rules' (one opted-in type, Ledger, with a child; the identity keys)."""
from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from uniops_base.actors import SYSTEM_ACTOR
from uniops_base.identity.models import DataRule, Role, RolePermission
from uniops_base.identity.seed import ensure_role, ensure_user
from tests.conftest import AuditRow
from tests import test_data_rules as dr
from tests import test_identity as ti
from uniops_base.clock import utc_now
from uniops_base.identity.data_rules import limits_of
from uniops_base.identity.role_access import rule_content
from tests.test_data_rules import OTTAWA, P, T, code, ids_of, role_id, set_cell, unit_id, who
from tests.test_access_events import events, said  # noqa: F401 — the events fixture

# test_data_rules' application and client, and the identity tables (fixtures, by name)
app, http, identity_tables = dr.app, dr.http, ti.identity_tables

OWN_ROWS = {"field": "owner_id", "op": "eq", "value": {"var": "me.user_id"}}


async def kim(app) -> None:
    """A role administrator who holds led.read but not led.write (R3's deny), and no data-rule key."""
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        await ensure_role(uow.session, app.permissions, "key_admin",
                          ["identity.roles.read", "identity.roles.manage", "identity.org_units.read", "led.read"])
        await ensure_user(uow.session, "kim", "Kim Keys", roles=["key_admin"])
        await uow.commit()


async def access(http, app, login: str, role: str = "reader"):
    return await http.get(f"{P}/identity/roles/{await role_id(app, role)}/access", headers=who(login))


async def change(http, app, login: str, body: dict, role: str = "reader"):
    rid = await role_id(app, role)
    if "base_version" not in body:
        body = {**body, "base_version": (await access(http, app, "ava", role)).json()["version"]}
    return await http.patch(f"{P}/identity/roles/{rid}/access", json={"reason": "test", **body}, headers=who(login))


def module(data: dict, name: str) -> dict:
    return next(m for m in data["modules"] if m["name"] == name)


def ledger(data: dict) -> dict:
    return next(e for e in module(data, "led")["entities"] if e["record_type"] == T)


def key_in(data: dict, key: str) -> dict:
    for m in data["modules"]:
        for k in m["more"]:
            if k["key"] == key:
                return k
        for e in m["entities"]:
            for c in e["cells"].values():
                if c and c["key"] == key:
                    return c
    raise AssertionError(key)


# ── the read ───────────────────────────────────────────────────────────────
async def test_a_roles_matrix_maps_verbs_onto_the_entitys_keys_with_shared_keys_linked(app, http):
    r = await access(http, app, "ava")
    assert r.status_code == 200, r.text
    data = r.json()
    assert (data["owner"], data["owner_key"], data["owner_active"], data["version"]) == ("role", "reader", True, 1)
    e = ledger(data)
    assert e["label"] == "Ledger" and e["children"] == ["Ledger note"]  # a child follows its parent
    cells = e["cells"]
    assert {v: (c["key"], c["given"]) for v, c in cells.items()} == {
        "view": ("led.read", True), "create": ("led.write", False), "edit": ("led.write", False),
        "delete": ("led.write", False), "export": ("led.read", True)}
    assert cells["view"]["shared_with"] == ["export"]
    assert cells["edit"]["shared_with"] == ["create", "delete"]
    assert e["scope"]["mode"] == "all"
    # Edit, Delete and Export: their own cells, "Same as read" until set (P1.2 slice 2)
    assert {a: c["mode"] for a, c in e["scope"]["actions"].items()} == {"write": "same", "delete": "same",
                                                                       "export": "same"}
    assert module(data, "led")["more"] == []  # every led key is a verb's
    names = [m["name"] for m in data["modules"]]
    assert names[-1] == "identity" and module(data, "identity")["system"] is True  # Security & system, at the end
    assert module(data, "identity")["entities"] == []
    assert key_in(data, "identity.users.read")["given"] is False


async def test_reading_a_matrix_needs_the_read_key_of_what_it_shows(app, http):
    assert (await access(http, app, "nia")).status_code == 403
    assert (await access(http, app, "ray")).status_code == 403
    assert (await access(http, app, "del")).status_code == 200


async def test_locks_say_why_you_cannot_give_a_key_and_taking_one_away_needs_no_lock(app, http):
    await kim(app)
    data = (await access(http, app, "kim")).json()
    assert data["locks"]["keys"] is None
    write = ledger(data)["cells"]["edit"]["lock"]
    assert write["code"] == "not_held" and "Change ledgers" in write["message"]  # R3: deny
    assert ledger(data)["cells"]["view"]["lock"] is None  # held: admit
    off = key_in((await access(http, app, "ava")).json(), "identity.users.impersonate")["lock"]
    assert off["code"] == "feature_off" and "Login-as" in off["message"]
    assert key_in((await access(http, app, "ava")).json(), "identity.users.read")["lock"] is None
    assert data["locks"]["zone"] is None  # kim holds every key of reader (R14)
    data = (await access(http, app, "del")).json()
    assert data["locks"]["keys"]["code"] == "no_manage"


async def test_scope_locks_follow_r1_and_the_data_rules_key(app, http):
    del_reader = ledger((await access(http, app, "del")).json())["scope"]
    assert del_reader["lock"] is None and del_reader["yours"]["all"] is True
    own = ledger((await access(http, app, "del", "delegate")).json())["scope"]
    assert own["lock"]["code"] == "data_rule.self"  # R1: deny
    assert ledger((await access(http, app, "vic")).json())["scope"]["lock"]["code"] == "no_manage"


# ── a role's one change ────────────────────────────────────────────────────
async def test_a_whole_change_is_saved_as_one_with_one_reason_and_moves_the_version(app, http):
    r = await change(http, app, "ava", {"reason": "spring plan", "keys": {"add": ["led.write"], "remove": []},
                                        "scopes": [{"record_type": T, "mode": "conditions", "condition": OTTAWA}],
                                        "zone": "intranet", "is_default": True})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["version"] == 2 and data["zone"] == "intranet" and data["is_default"] is True
    e = ledger(data)
    assert e["cells"]["edit"]["given"] is True
    assert e["scope"]["mode"] == "conditions" and e["scope"]["blocks"][0]["condition"] == OTTAWA
    async with app.session_factory() as s:
        reasons = {r for r, in (await s.execute(select(AuditRow.reason).where(AuditRow.entity.in_(
            ["identity_role_permissions", "identity_data_rules", "identity_roles", "RolePermission", "DataRule",
             "Role"]))))}
    assert "spring plan" in reasons
    assert await ids_of(http, "ray") == [app.ids["Ottawa"]]  # the scope counts at once


async def test_one_refused_part_saves_nothing_and_names_every_refused_cell(app, http):
    await kim(app)
    before = (await access(http, app, "ava")).json()
    r = await change(http, app, "kim", {"keys": {"add": ["led.write", "nope.key"], "remove": ["led.read"]},
                                        "scopes": [{"record_type": T, "mode": "none"}], "zone": "intranet"})
    assert r.status_code == 403 and code(r) == "role_access.refused"
    cells = r.json()["error"]["details"]["cells"]
    assert {(c["part"], c.get("key") or c.get("record_type"), c["code"]) for c in cells} == {
        ("key", "nope.key", "role.permission_unknown"), ("key", "led.write", "role.permission_escalation"),
        ("scope", T, "auth.forbidden")}
    after = (await access(http, app, "ava")).json()
    assert (after["version"], after["zone"]) == (before["version"], before["zone"])  # nothing saved
    assert ledger(after)["cells"]["view"]["given"] is True and ledger(after)["scope"]["mode"] == "all"
    r = await change(http, app, "kim", {"keys": {"add": [], "remove": ["led.read"]}, "zone": "intranet"})
    assert r.status_code == 200, r.text  # admit: taking a key away needs it held, the zone every key (kim holds them)
    assert ledger(r.json())["cells"]["view"]["given"] is False and r.json()["zone"] == "intranet"


async def test_the_version_reason_and_an_empty_change_are_checked_first(app, http):
    r = await change(http, app, "ava", {"base_version": 99, "zone": "intranet"})
    assert r.status_code == 409 and code(r) == "entity.stale"
    r = await change(http, app, "ava", {"reason": " ", "zone": "intranet"})
    assert r.status_code == 422 and code(r) == "reason.required"
    r = await change(http, app, "ava", {"keys": {"add": [], "remove": []}})
    assert r.status_code == 422 and code(r) == "role_access.nothing"
    r = await change(http, app, "ava", {"zone": None})  # sent, but the same: nothing
    assert r.status_code == 422 and code(r) == "role_access.nothing"
    r = await change(http, app, "ava", {"zone": "intranet"})
    assert r.status_code == 200 and r.json()["version"] == 2


async def test_scopes_need_the_data_rules_key_keys_need_roles_manage(app, http):
    r = await change(http, app, "del", {"scopes": [{"record_type": T, "mode": "conditions", "condition": OTTAWA}]})
    assert r.status_code == 200, r.text  # admit: a delegate changes rows, not keys
    r = await change(http, app, "del", {"keys": {"add": [], "remove": ["led.read"]}})
    assert r.status_code == 403 and r.json()["error"]["details"]["cells"][0]["part"] == "keys"
    r = await change(http, app, "del", {"is_default": True})
    assert r.status_code == 403 and r.json()["error"]["details"]["cells"][0]["part"] == "default"


async def test_a_scope_no_wider_than_your_own_and_never_on_a_role_you_hold(app, http):
    assert (await set_cell(http, app, "ava", "conditions", OTTAWA, role="delegate")).status_code == 200
    r = await change(http, app, "del", {"scopes": [{"record_type": T, "mode": "all"}]})
    assert r.status_code == 403 and r.json()["error"]["details"]["cells"][0]["code"] == "data_rule.escalation"
    narrower = {"all": [OTTAWA, {"field": "status", "op": "eq", "value": "open"}]}
    r = await change(http, app, "del", {"scopes": [{"record_type": T, "mode": "conditions", "condition": narrower}]})
    assert r.status_code == 403  # retiring reader's All needs the same as giving it
    assert (await set_cell(http, app, "ava", "conditions", OTTAWA)).status_code == 200
    r = await change(http, app, "del", {"scopes": [{"record_type": T, "mode": "conditions", "condition": narrower}]})
    assert r.status_code == 200, r.text
    r = await change(http, app, "del", {"scopes": [{"record_type": T, "mode": "none"}]}, role="delegate")
    assert r.status_code == 403 and r.json()["error"]["details"]["cells"][0]["code"] == "data_rule.self"


async def test_default_needs_every_key_of_the_role(app, http):
    await kim(app)
    r = await change(http, app, "kim", {"is_default": True}, role="delegate")
    assert r.status_code == 403 and r.json()["error"]["details"]["cells"][0]["code"] == "role.default_escalation"
    r = await change(http, app, "kim", {"is_default": True})
    assert r.status_code == 200 and r.json()["is_default"] is True


# ── a unit and a person ────────────────────────────────────────────────────
async def test_a_units_matrix_shows_its_roles_keys_read_only_and_saves_its_scopes(app, http):
    north = await unit_id(app, "NORTH")
    r = await http.get(f"{P}/identity/org-units/{north}/access", headers=who("ava"))
    assert r.status_code == 200, r.text
    data = r.json()
    view = ledger(data)["cells"]["view"]
    assert view["given"] is True and view["sources"][0]["role_label"] and view["lock"]["code"] == "by_roles"
    assert ledger(data)["scope"]["mode"] == "none"  # a unit adds nothing until it has a rule
    body = {"reason": "north desk", "base_version": data["version"],
            "scopes": [{"record_type": T, "mode": "conditions", "condition": OTTAWA}]}
    await kim(app)
    r = await http.patch(f"{P}/identity/org-units/{north}/access", json=body, headers=who("vic"))
    assert r.status_code == 403 and code(r) == "auth.forbidden"  # no org_units.read
    r = await http.patch(f"{P}/identity/org-units/{north}/access", json=body, headers=who("kim"))
    assert r.status_code == 403 and r.json()["error"]["details"]["cells"][0]["code"] == "auth.forbidden"  # no rules key
    r = await http.patch(f"{P}/identity/org-units/{north}/access", json=body, headers=who("ava"))
    assert r.status_code == 200 and ledger(r.json())["scope"]["mode"] == "conditions"
    r = await http.patch(f"{P}/identity/org-units/{north}/access", json=body, headers=who("ava"))
    assert r.status_code == 409 and code(r) == "entity.stale"
    assert (await http.get(f"{P}/identity/org-units/{north}/access", headers=who("nia"))).status_code == 403


async def test_a_persons_matrix_is_their_effective_access_with_its_sources(app, http):
    async with app.session_factory() as s:
        from uniops_base.identity.models import User
        ids = dict((await s.execute(select(User.login, User.id))).all())
    r = await http.get(f"{P}/identity/users/{ids['tom']}/access", headers=who("ava"))
    assert r.status_code == 200, r.text
    e = ledger(r.json())
    assert e["cells"]["view"]["given"] is True and e["cells"]["edit"]["given"] is False
    src = e["cells"]["view"]["sources"]
    assert [(s["kind"], s["org_unit_name"]) for s in src] == [("org_unit", "North")]
    assert e["scope"]["mode"] == "all" and e["scope"]["direct_only"] is False
    dan = ledger((await http.get(f"{P}/identity/users/{ids['dan']}/access", headers=who("ava"))).json())
    assert dan["scope"]["direct_only"] is True and dan["scope"]["mode"] == "none"  # a direct key gives no rows
    nia = ledger((await http.get(f"{P}/identity/users/{ids['nia']}/access", headers=who("ava"))).json())
    assert nia["cells"]["view"]["given"] is False
    assert (await http.get(f"{P}/identity/users/{ids['tom']}/access", headers=who("del"))).status_code == 403


# ── clone ──────────────────────────────────────────────────────────────────
async def test_clone_copies_keys_zone_and_rules_never_default_and_is_checked_as_one(app, http):
    await kim(app)
    assert (await change(http, app, "ava", {"zone": "intranet", "is_default": True,
                                            "scopes": [{"record_type": T, "mode": "conditions",
                                                        "condition": OWN_ROWS}]})).status_code == 200
    rid = await role_id(app, "reader")
    body = {"key": "reader_two", "label": "Reader two", "reason": "a second desk"}
    r = await http.post(f"{P}/identity/roles/{rid}/clone", json=body, headers=who("del"))
    assert r.status_code == 403  # no roles.manage
    r = await http.post(f"{P}/identity/roles/{rid}/clone", json=body, headers=who("kim"))
    assert r.status_code == 403 and r.json()["error"]["details"]["cells"][0]["code"] == "auth.forbidden"  # the rule
    r = await http.post(f"{P}/identity/roles/{rid}/clone", json=body, headers=who("ava"))
    assert r.status_code == 200, r.text
    new = r.json()["id"]
    async with app.session_factory() as s:
        role = await s.get(Role, new)
        assert (role.zone, role.is_default, role.label) == ("intranet", False, "Reader two")
        keys = set((await s.execute(select(RolePermission.permission_key).where(
            RolePermission.role_ref == new, RolePermission.revoked_at.is_(None)))).scalars())
        rules = (await s.execute(select(DataRule.condition).where(DataRule.role_ref == new))).scalars().all()
    assert keys == {"led.read"} and rules == [OWN_ROWS]
    r = await http.post(f"{P}/identity/roles/{rid}/clone", json=body, headers=who("ava"))
    assert code(r) == "role.key_taken"
    admin = await role_id(app, "admin")
    r = await http.post(f"{P}/identity/roles/{admin}/clone", json={**body, "key": "admin_two"}, headers=who("kim"))
    assert r.status_code == 403 and {c["code"] for c in r.json()["error"]["details"]["cells"]} >= {
        "role.permission_escalation"}
    async with app.session_factory() as s:
        assert await s.scalar(select(Role.id).where(Role.key == "admin_two")) is None  # nothing made


def limited(**more):
    now = utc_now()
    return {"record_type": T, "action": "export", "mode": "conditions", "condition": OTTAWA, "label": "Cover",
            "zones": ["intranet"], "valid_from": now - timedelta(days=1), "valid_until": now + timedelta(days=5),
            "max_rows": 50, **more}


async def rules_of(app, rid: int) -> list[dict]:
    async with app.session_factory() as s:
        return [rule_content(b) for b in (await s.execute(select(DataRule).where(
            DataRule.role_ref == rid, DataRule.revoked_at.is_(None)).order_by(DataRule.id))).scalars()]


async def add_rules(app, role: str, *rules: dict) -> int:
    rid = await role_id(app, role)
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        uow.session.add_all(DataRule(role_ref=rid, **r) for r in rules)
        await uow.commit()
    return rid


def test_a_new_column_of_a_rule_is_copied_and_judged_or_said_not_to_be():
    # the table's own columns, sorted out by hand once: a column added later fails here until it is in one of them
    owner = {"role_ref", "org_unit_ref"}
    book = {"id", "created_at", "created_by", "created_by_name", "updated_at", "updated_by", "updated_by_name",
            "revoked_at", "revoked_by", "revoked_by_name"}
    says = {"record_type", "action", "mode", "condition", "label"}
    limits = {"zones", "valid_from", "valid_until", "max_rows"}
    assert {c.name for c in DataRule.__table__.columns} == owner | book | says | limits
    assert set(rule_content(DataRule())) == says | limits
    assert set(limits_of(DataRule())) | {"valid_from"} == limits  # a later start only narrows: nothing to judge


async def test_a_clone_keeps_every_limit_of_a_rule_also_of_one_expired_or_not_begun(app, http):
    now = utc_now()
    rules = [limited(), limited(action="write", valid_from=None, valid_until=now - timedelta(days=2), max_rows=None),
             limited(action="delete", valid_from=now + timedelta(days=3), max_rows=None, zones=None)]
    assert all(rules[0][k] is not None for k in rule_content(DataRule()))  # every column of a rule is set in one
    rid = await add_rules(app, "reader", *rules)
    r = await http.post(f"{P}/identity/roles/{rid}/clone", headers=who("ava"),
                        json={"key": "reader_two", "label": "Reader two", "reason": "a second desk"})
    assert r.status_code == 200, r.text
    assert await rules_of(app, r.json()["id"]) == await rules_of(app, rid)
    new = ledger((await http.get(f"{P}/identity/roles/{r.json()['id']}/access", headers=who("ava"))).json())["scope"]
    assert new["actions"]["write"]["mode"] == "conditions"  # never Same as View: the expired rule still narrows Edit
    assert new["actions"]["write"]["blocks"][0]["status"] == "expired"
    assert new["actions"]["delete"]["blocks"][0]["status"] == "pending"


async def test_a_clone_is_judged_by_the_limits_of_each_rule(app, http):
    async with app.uow_factory(SYSTEM_ACTOR) as uow:  # Kay: reader's key and the rules, her own rows from a limited rule
        await ensure_role(uow.session, app.permissions, "cloner", [
            "identity.roles.read", "identity.roles.manage", "identity.data_rules.read", "identity.data_rules.manage",
            "led.read"])
        await ensure_role(uow.session, app.permissions, "lasting", ["led.read"])
        await ensure_role(uow.session, app.permissions, "covering", ["led.read"])
        await ensure_user(uow.session, "kay", "Kay Keys", roles=["cloner"])
        await uow.commit()
    now = utc_now()
    mine = {"record_type": T, "action": "read", "mode": "conditions", "condition": OTTAWA,
            "valid_until": now + timedelta(days=5)}
    await add_rules(app, "cloner", mine)
    lasting = await add_rules(app, "lasting", {**mine, "valid_until": None})
    covering = await add_rules(app, "covering", {**mine, "valid_until": now + timedelta(days=2)})
    body = {"key": "two", "label": "Two", "reason": "a second desk"}
    r = await http.post(f"{P}/identity/roles/{lasting}/clone", json=body, headers=who("kay"))
    assert r.status_code == 403  # deny: a lasting rule is more than Kay's own temporary one
    assert r.json()["error"]["details"]["cells"][0]["code"] == "data_rule.escalation"
    r = await http.post(f"{P}/identity/roles/{covering}/clone", json=body, headers=who("kay"))
    assert r.status_code == 200, r.text  # admit: it ends before hers


# ── who holds it, and the preview for one of them ──────────────────────────
async def pat(app) -> None:
    """Reads people and rules, holds only led.read beside: weaker than Ava, as strong as Ray."""
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        await ensure_role(uow.session, app.permissions, "people_viewer", ["identity.users.read", "identity.roles.read",
                                                                          "identity.data_rules.read", "led.read"])
        await ensure_user(uow.session, "pat", "Pat People", roles=["people_viewer"])
        await uow.commit()


async def test_holders_are_direct_and_through_units_with_the_unit_they_are_in(app, http):
    rid = await role_id(app, "reader")
    r = await http.get(f"{P}/identity/roles/{rid}/holders", headers=who("ava"))
    assert r.status_code == 200, r.text
    rows = {h["login"]: h for h in r.json()}
    assert rows["ray"]["direct"] is True and rows["ray"]["via"] == []
    assert rows["tom"]["direct"] is False
    assert rows["tom"]["via"] == [{"org_unit_id": await unit_id(app, "NORTH"), "org_unit_name": "North",
                                   "member_of": "Toronto"}]
    assert "nia" not in rows
    north = await http.get(f"{P}/identity/org-units/{await unit_id(app, 'NORTH')}/holders", headers=who("ava"))
    assert [h["login"] for h in north.json()] == ["tom"]
    assert (await http.get(f"{P}/identity/roles/{rid}/holders", headers=who("del"))).status_code == 403  # no users.read


async def test_the_preview_for_a_holder_uses_their_me_and_never_shows_someone_stronger(app, http):
    await pat(app)
    async with app.session_factory() as s:
        from uniops_base.identity.models import User
        ids = dict((await s.execute(select(User.login, User.id))).all())
    rid = await role_id(app, "reader")
    body = {"owner": "role", "owner_id": rid, "record_type": T, "mode": "conditions", "condition": OWN_ROWS}
    r = await http.post(f"{P}/identity/data-rules/preview", json={**body, "for_user": ids["tom"]}, headers=who("ava"))
    assert r.status_code == 200, r.text
    # Tom owns one ledger
    assert r.json() == {"rows": 1, "of": 6, "for": "Tom Toronto", "action": "read", "within": None}
    assert (await http.post(f"{P}/identity/data-rules/preview", json=body, headers=who("ava"))).json()["rows"] == 0
    r = await http.post(f"{P}/identity/data-rules/preview", json={**body, "for_user": ids["ava"]}, headers=who("pat"))
    assert r.status_code == 403 and code(r) == "data_rule.preview_escalation"
    r = await http.post(f"{P}/identity/data-rules/preview", json={**body, "for_user": ids["ray"]}, headers=who("pat"))
    assert r.status_code == 200 and r.json()["for"] == "Ray Reader"
    r = await http.post(f"{P}/identity/data-rules/preview", json={**body, "for_user": ids["ray"]}, headers=who("vic"))
    assert r.status_code == 403 and code(r) == "auth.forbidden"  # no users.read


async def test_a_key_cell_says_the_zones_it_counts_from(app, http):
    data = (await access(http, app, "ava")).json()
    assert ledger(data)["cells"]["view"]["zones"] is None


async def test_14b_the_role_screen_says_its_keys_scopes_and_zone_after_the_change(app, http, events):
    await kim(app)
    r = await change(http, app, "kim", {"scopes": [{"record_type": T, "mode": "conditions", "condition": OTTAWA}],
                                        "keys": {"add": ["led.read"], "remove": []}})
    assert r.status_code == 403  # deny: refused (no data-rules key), nothing saved, nothing said
    assert [e.action for e in events if e.action.startswith(("role_", "data_", "field_"))] == []
    r = await change(http, app, "ava", {"reason": "spring plan", "keys": {"add": ["led.write"], "remove": []},
                                        "scopes": [{"record_type": T, "mode": "conditions", "condition": OTTAWA}],
                                        "zone": "intranet"})
    assert r.status_code == 200, r.text
    [keys] = said(events, "role_permissions_changed")  # the gap #14 left: the screen's keys part
    assert (keys["by"], keys["role_key"], keys["added"], keys["removed"], keys["reason"]) == (
        "Ava Admin", "reader", ["led.write"], [], "spring plan")
    [cell] = said(events, "data_access_changed")
    assert (cell["role_key"], cell["record_type"], cell["rule_action"], cell["mode"], cell["reason"]) == (
        "reader", T, "read", "conditions", "spring plan")
    [zone] = said(events, "role_zone_changed")
    assert (zone["role_key"], zone["zone_from"], zone["zone_to"]) == ("reader", None, "intranet")


async def test_14b_a_unit_s_scope_a_cell_the_zone_route_and_retiring_say_so(app, http, events):
    north = await unit_id(app, "NORTH")
    v = (await http.get(f"{P}/identity/org-units/{north}/access", headers=who("ava"))).json()["version"]
    r = await http.patch(f"{P}/identity/org-units/{north}/access", headers=who("ava"), json={
        "reason": "north desk", "base_version": v, "scopes": [{"record_type": T, "mode": "conditions",
                                                               "condition": OTTAWA}]})
    assert r.status_code == 200, r.text
    assert [(e["org_unit"], e["mode"], e["reason"]) for e in said(events, "data_access_changed")] == [
        ("NORTH", "conditions", "north desk")]
    assert (await set_cell(http, app, "ava", "all", reason="all rows")).status_code == 200
    assert [(e.get("role_key"), e["mode"], e["reason"]) for e in said(events, "data_access_changed")][1:] == [
        ("reader", "all", "all rows")]
    rid = await role_id(app, "reader")
    assert (await http.patch(f"{P}/identity/roles/{rid}/zone", json={"zone": "intranet"},
                             headers=who("ava"))).status_code == 200
    assert (await http.patch(f"{P}/identity/roles/{rid}/zone", json={"zone": "intranet"},
                             headers=who("ava"))).status_code == 200  # the same zone: nothing changed, no event
    assert [(e["zone_from"], e["zone_to"]) for e in said(events, "role_zone_changed")] == [(None, "intranet")]
    assert (await http.post(f"{P}/identity/roles/{rid}/deactivate", headers=who("ava"))).status_code == 200
    assert (await http.post(f"{P}/identity/roles/{rid}/deactivate", headers=who("ava"))).status_code != 200
    assert [e["role_key"] for e in said(events, "role_retired")] == ["reader"]  # once: the second was refused


async def test_the_role_screen_s_default_switch_is_said(app, http, events):
    r = await change(http, app, "ava", {"reason": "everyone reads", "is_default": True})
    assert r.status_code == 200, r.text
    [e] = said(events, "role_default_changed")
    assert (e["role_key"], e["is_default"], e["reason"]) == ("reader", True, "everyone reads")
