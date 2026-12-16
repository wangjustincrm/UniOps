"""Data access, P1.2 slice 4 (docs/design/p1-2-data-rules.md §5.4, §8.5, §10, N1): the Manager grant per unit and its
variables, a unit's typed attributes, the explainer, and a person's Edit / Delete / Export rows. Each rule has a deny
and an admit."""
from __future__ import annotations

import pytest
import pytest_asyncio
from sqlalchemy import select

from uniops_base import data_filter as df
from uniops_base.actors import SYSTEM_ACTOR
from uniops_base import data_rules
from uniops_base.data_rules import UnitAttribute, unit_attribute, unit_attributes
from uniops_base.identity.models import OrgUnitMember, User
from uniops_base.identity.seed import ensure_role, ensure_user
from tests import test_data_rules as dr

http, identity_tables = dr.http, dr.identity_tables
P, T, who, code, role_id, unit_id, ids_of = dr.P, dr.T, dr.who, dr.code, dr.role_id, dr.unit_id, dr.ids_of
OUTSIDE = dr.OUTSIDE

# N1: the test application's unit attribute (a text: what an account's region is compared with). Registered for this
# module only: the other modules' tests see the registry without it (its variable would be offered on text fields).
REGION = UnitAttribute("region", "Region", kind="text")


@pytest.fixture(autouse=True, scope="module")
def _region_attribute():
    unit_attribute(REGION)
    yield
    data_rules._UNIT_ATTRIBUTES.pop(REGION.name, None)


MY_TEAM = {"any": [{"field": "owner_id", "op": "eq", "value": {"var": "me.user_id"}},
                   {"field": "owner_id", "op": "in", "value": {"var": "me.managed_people"}},
                   {"field": "org_unit_id", "op": "under", "value": {"var": "me.managed_units"}}]}
MANAGED_PEOPLE = {"field": "owner_id", "op": "in", "value": {"var": "me.managed_people"}}
MY_REGION = {"field": "account.region", "op": "in", "value": {"var": "me.unit_attr.region"}}
UNIT_ADMIN_KEYS = ["identity.users.read", "identity.org_units.read", "identity.org_units.members",
                   "identity.org_units.manage", "led.read"]


@pytest_asyncio.fixture
async def app(identity_tables, clean):  # noqa: F811
    a = await dr.started()
    async with a.uow_factory(SYSTEM_ACTOR) as uow:
        s = uow.session
        # a unit administrator who sees no ledger row (a role made after the opt-in: no rule, deny by default)
        await ensure_role(s, a.permissions, "unit_admin", UNIT_ADMIN_KEYS)
        await ensure_user(s, "uma", "Uma Units", roles=["unit_admin"])
        # an explainer who sees only Ottawa (its rule set below)
        await ensure_role(s, a.permissions, "explainer", ["identity.users.read", "identity.roles.read",
                                                         "identity.data_rules.read", "led.read"])
        await ensure_user(s, "xan", "Xan Explainer", roles=["explainer"])
        await uow.commit()
    yield a
    dr.use_clock(None)
    await a.engine.dispose()
    df.use_scope_policy(df.Unrestricted())


async def ok(r):
    assert r.status_code == 200, r.text
    return r.json()


async def read_cell(http, app, condition, role="reader", login="ava"):
    return await dr.set_cell(http, app, login, "conditions", condition, role=role)


def named(app, *names: str) -> list[int]:
    return sorted(app.ids[n] for n in names)


async def user_id(app, login: str) -> int:
    async with app.session_factory() as s:
        return await s.scalar(select(User.id).where(User.login == login))


async def member_grant(http, app, unit: str, login: str) -> int:
    r = await ok(await http.get(f"{P}/identity/org-units/{await unit_id(app, unit)}/members", headers=who("ava")))
    return next(g["id"] for g in r["live"] if g["user_login"] == login)


async def set_manager(http, app, unit: str, login: str, on: bool = True, by: str = "ava"):
    grant = await member_grant(http, app, unit, login)
    return await http.put(f"{P}/identity/org-units/{await unit_id(app, unit)}/members/{grant}/manager",
                          json={"manager": on}, headers=who(by))


async def add_member(http, app, unit: str, login: str):
    return await ok(await http.post(f"{P}/identity/org-units/{await unit_id(app, unit)}/members",
                                    json={"user_id": await user_id(app, login)}, headers=who("ava")))


async def python_side(app, login: str) -> list[int]:
    actor = await dr.person(app, login)
    async with app.uow_factory(actor) as uow:
        spec = df.spec_for(uow.session, dr.Ledger)
        with df.integrity(uow.session, "test: every row"):
            rows = (await uow.session.execute(select(dr.Ledger))).scalars().all()
        return sorted(r.id for r in rows if spec is None or spec.admits(r))


# ── the Manager grant (§5.4) ─────────────────────────────────────────────────
async def test_managed_units_give_the_rows_filed_there_only_while_managing(app, http):
    await ok(await read_cell(http, app, MY_TEAM))
    assert await ids_of(http, "tom") == named(app, "tor%_x")                       # deny: not a manager (his own)
    members = await ok(await set_manager(http, app, "TOR", "tom"))
    assert next(g for g in members["live"] if g["user_login"] == "tom")["manager"] is True
    assert await ids_of(http, "tom") == named(app, "Toronto rent", "tor%_x")       # admit: Toronto's rows
    assert await python_side(app, "tom") == await ids_of(http, "tom")              # the two sides agree
    await ok(await set_manager(http, app, "TOR", "tom", on=False))
    assert await ids_of(http, "tom") == named(app, "tor%_x")                       # ended: back to his own


async def test_managed_people_are_the_members_below_and_leaving_the_unit_ends_managing(app, http):
    await ok(await read_cell(http, app, MANAGED_PEOPLE))
    await add_member(http, app, "TOR", "wes")
    await ok(await set_manager(http, app, "TOR", "tom"))
    assert await ids_of(http, "tom") == named(app, "tor%_x")                       # Wes owns nothing; Ray is not his
    await add_member(http, app, "TOR", "ray")
    assert await ids_of(http, "tom") == named(app, "Toronto rent", "tor%_x")       # admit: Ray's row, now his team
    grant = await member_grant(http, app, "TOR", "tom")
    await ok(await http.post(f"{P}/identity/org-units/{await unit_id(app, 'TOR')}/members/{grant}/revoke",
                             headers=who("ava")))
    members = await ok(await http.get(f"{P}/identity/org-units/{await unit_id(app, 'TOR')}/members",
                                      headers=who("ava")))
    assert not any(g["manager"] for g in members["history"])                      # the grant ended with it
    r = await http.get(f"{P}/ledgers", headers=who("tom"))
    assert r.status_code == 403                                                    # deny: no unit, no key, no rows


async def test_people_i_manage_is_a_list_only_in(app, http):
    r = await read_cell(http, app, {"field": "owner_id", "op": "eq", "value": {"var": "me.managed_people"}})
    assert r.status_code == 422 and code(r) == "data_rule.invalid"                 # deny: eq
    await ok(await read_cell(http, app, MANAGED_PEOPLE))                            # admit: in


async def test_who_may_make_a_manager(app, http):
    await ok(await read_cell(http, app, MY_TEAM))
    r = await set_manager(http, app, "TOR", "tom", by="uma")
    assert r.status_code == 403 and code(r) == "org_unit_manager.escalation", r.text  # deny: Uma sees no ledger
    assert r.json()["error"]["details"]["cells"] == [{"record_type": T, "action": "read"}]
    await ok(await read_cell(http, app, dr.OTTAWA))                                  # no rule says "managed" now
    await ok(await set_manager(http, app, "TOR", "tom", by="uma"))                  # admit: it gives no rows
    async with app.uow_factory(SYSTEM_ACTOR) as uow:                                 # Ava in East
        ava = await uow.session.scalar(select(User.id).where(User.login == "ava"))
        uow.session.add(OrgUnitMember(org_unit_ref=await unit_id(app, "EAST"), user_ref=ava))
        await uow.commit()
    r = await set_manager(http, app, "EAST", "ava")
    assert r.status_code == 403 and code(r) == "org_unit.self"                       # deny: not yourself
    await ok(await set_manager(http, app, "EAST", "ray"))                            # admit: another member


# ── a unit's attributes (N1) ────────────────────────────────────────────────
async def set_attr(http, app, unit: str, value, by: str = "ava"):
    return await http.put(f"{P}/identity/org-units/{await unit_id(app, unit)}/attributes/region",
                          json={"value": value}, headers=who(by))


async def test_my_units_attribute_is_the_units_own_or_the_nearest_above(app, http):
    assert REGION in unit_attributes().values()
    types = await ok(await http.get(f"{P}/identity/unit-attributes", headers=who("ava")))
    assert {"name": "region", "kind": "text", "variable": "me.unit_attr.region"}.items() <= types[0].items()
    await ok(await read_cell(http, app, MY_REGION))
    assert await ids_of(http, "tom") == []                                           # deny: no region anywhere
    await ok(await set_attr(http, app, "NORTH", "Ontario"))
    assert await ids_of(http, "tom") == named(app, "Toronto rent", "Ottawa")        # admit: Toronto takes North's
    assert await python_side(app, "tom") == await ids_of(http, "tom")
    tor = await ok(await http.get(f"{P}/identity/org-units/{await unit_id(app, 'TOR')}/attributes",
                                  headers=who("ava")))
    assert tor["values"][0]["value"] == "Ontario" and tor["values"][0]["own"] is False
    assert tor["values"][0]["from"]["name"] == "North"
    await ok(await set_attr(http, app, "TOR", "Quebec"))                             # its own wins
    assert await ids_of(http, "tom") == named(app, "East one")
    await ok(await set_attr(http, app, "TOR", None))                                 # cleared: North's again
    assert await ids_of(http, "tom") == named(app, "Toronto rent", "Ottawa")


async def test_who_may_set_a_units_attribute_and_what(app, http):
    await ok(await read_cell(http, app, MY_REGION))
    r = await set_attr(http, app, "NORTH", "Ontario", by="uma")
    assert r.status_code == 403 and code(r) == "org_unit_attribute.escalation"      # deny: Uma sees no ledger
    r = await set_attr(http, app, "NORTH", "  ")
    assert r.status_code == 422 and code(r) == "org_unit_attribute.invalid"         # deny: an empty text
    r = await http.put(f"{P}/identity/org-units/{await unit_id(app, 'NORTH')}/attributes/colour",
                       json={"value": "red"}, headers=who("ava"))
    assert r.status_code == 404 and code(r) == "org_unit_attribute.unknown"
    await ok(await read_cell(http, app, dr.OTTAWA))
    await ok(await set_attr(http, app, "NORTH", "Ontario", by="uma"))                # admit: no rule names it now
    r = await set_attr(http, app, "EAST", "Quebec", by="ray")
    assert r.status_code == 403                                                      # no key


# ── the explainer (§10) ─────────────────────────────────────────────────────
async def explain(http, app, login: str, row: str, action: str = "read", by: str = "ava", at: str = dr.INSIDE):
    return await http.post(f"{P}/identity/data-rules/explain", headers=who(by, at), json={
        "user_id": await user_id(app, login), "record_type": T, "record_id": app.ids[row], "action": action})


async def test_the_explainer_says_why_with_the_persons_values(app, http):
    await ok(await read_cell(http, app, {"field": "org_unit_id", "op": "under", "value": {"var": "me.org_units"}}))
    e = await ok(await explain(http, app, "ray", "Ottawa"))
    assert e["sees"] is False                                                        # deny, and why
    assert "Organization unit is under My organization units (East)" in e["summary"]
    assert "this ledger's organization unit is North" in e["summary"]
    assert e["sources"][0]["name"] == "Reader" and e["sources"][0]["admits"] is False
    e = await ok(await explain(http, app, "ray", "East one"))
    assert e["sees"] is True and e["summary"] == "Ray Reader may see this ledger, through Reader."  # admit
    e = await ok(await explain(http, app, "dan", "East one"))
    assert e["sees"] is False and e["sources"][0]["why"] == "a permission given directly gives no rows"
    e = await ok(await explain(http, app, "nia", "East one"))
    assert "does not count for them here" in e["summary"]


async def test_the_explainer_resolves_the_unit_that_gives_the_role_on_a_refusal(app, http):
    """UX round 3 M5: Tom holds Reader through North (he is in Toronto, under North); a refusal names North as "the
    unit that gives the role", as the admission does, never "(none)"."""
    await ok(await read_cell(http, app, {"field": "org_unit_id", "op": "under", "value": {"var": "source.org_unit"}}))
    e = await ok(await explain(http, app, "tom", "East one"))
    assert e["sees"] is False and "(none)" not in e["summary"], e["summary"]                  # deny, and why
    assert "The unit that gives the role (North)" in e["summary"], e["summary"]
    e = await ok(await explain(http, app, "tom", "Ottawa"))
    assert e["sees"] is True                                                                  # admit


async def test_a_none_block_is_said_once(app, http):
    """UX round 3 L3: "Writer gives no rows to delete", not "Writer: None: gives no rows"."""
    view = f"{P}/identity/roles/{await role_id(app, 'writer')}/data-rules/{T}/read"
    await ok(await http.put(view, headers=who("ava"), json={"mode": "all", "reason": "t"}))
    cell = f"{P}/identity/roles/{await role_id(app, 'writer')}/data-rules/{T}/delete"
    await ok(await http.put(cell, headers=who("ava"), json={"mode": "none", "reason": "t"}))
    e = await ok(await explain(http, app, "wes", "Ottawa", "delete"))
    assert e["sees"] is False and e["summary"].endswith("Writer gives no rows to delete"), e["summary"]  # deny
    assert "None:" not in e["summary"]
    await ok(await http.put(cell, headers=who("ava"), json={"mode": "same", "reason": "t"}))
    assert (await ok(await explain(http, app, "wes", "Ottawa", "delete")))["sees"] is True               # admit


async def test_the_explainer_names_a_not_a_window_a_zone_and_an_action(app, http):
    await ok(await read_cell(http, app, {"not": dr.OTTAWA}))
    e = await ok(await explain(http, app, "ray", "Ottawa"))
    assert "it matches “Name is \"Ottawa\"”, which this rule excludes" in e["summary"]
    r = await http.put(f"{P}/identity/roles/{await role_id(app, 'reader')}/data-rules/{T}/read", headers=who("ava"),
                       json={"mode": "all", "reason": "t", "blocks": [{"zones": ["intranet"]}]})
    await ok(r)
    e = await ok(await explain(http, app, "ray", "Ottawa", at=OUTSIDE))
    assert e["sees"] is False and "counts only from intranet, not from here" in e["summary"]
    e = await ok(await explain(http, app, "ray", "Ottawa"))
    assert e["sees"] is True
    await ok(await http.put(f"{P}/identity/roles/{await role_id(app, 'writer')}/data-rules/{T}/write",
                            headers=who("ava"), json={"mode": "conditions", "reason": "t",
                                                      "condition": {"field": "status", "op": "eq", "value": "open"}}))
    e = await ok(await explain(http, app, "wes", "tor%_x", "write"))
    assert e["sees"] is False and "“Status is Open”: this ledger's status is Done" in e["summary"]
    e = await ok(await explain(http, app, "wes", "Ottawa", "write"))
    assert e["sees"] is True


async def test_the_explainer_answers_for_the_network_chosen(app, http):
    """UX round 4 M6: "Connects from" — the answer if the person connects from another network than yours; the row
    is still the one you see from yours; an unknown zone is refused."""
    r = await http.put(f"{P}/identity/roles/{await role_id(app, 'reader')}/data-rules/{T}/read", headers=who("ava"),
                       json={"mode": "all", "reason": "t", "blocks": [{"zones": ["intranet"]}]})
    await ok(r)
    body = {"user_id": await user_id(app, "ray"), "record_type": T, "record_id": app.ids["Ottawa"]}
    url = f"{P}/identity/data-rules/explain"
    e = await ok(await http.post(url, headers=who("ava"), json={**body, "zones": []}))
    assert e["sees"] is False and e["network"] == [] and e["network_here"] == ["intranet"]        # deny: outside
    assert "counts only from intranet, not from here" in e["summary"] and e["zones_known"] == ["intranet"]
    e = await ok(await http.post(url, headers=who("ava", OUTSIDE), json={**body, "zones": ["intranet"]}))
    assert e["sees"] is True and e["network"] == ["intranet"] and e["network_here"] == []          # admit: chosen
    e = await ok(await http.post(url, headers=who("ava"), json=body))
    assert e["sees"] is True and e["network"] == e["network_here"] == ["intranet"]               # default: yours
    r = await http.post(url, headers=who("ava"), json={**body, "zones": ["moon"]})
    assert r.status_code == 422 and r.json()["error"]["code"] == "data_rule.zone_unknown"


async def test_the_explainer_only_for_people_your_keys_cover_and_only_rows_you_see(app, http):
    await ok(await read_cell(http, app, dr.OTTAWA, role="explainer"))
    r = await explain(http, app, "ava", "Ottawa", by="xan")
    assert r.status_code == 403 and code(r) == "data_rule.explain_escalation", r.text  # deny: Ava holds more
    r = await explain(http, app, "ray", "East one", by="xan")
    assert r.status_code == 404                                                      # deny: Xan does not see it
    missing = await http.post(f"{P}/identity/data-rules/explain", headers=who("xan"), json={
        "user_id": await user_id(app, "ray"), "record_type": T, "record_id": 99999})
    assert missing.status_code == 404 and missing.json()["error"]["code"] == r.json()["error"]["code"]  # the one 404
    assert (await explain(http, app, "ray", "Ottawa", by="xan")).status_code == 200  # admit
    r = await explain(http, app, "ray", "Ottawa", by="ray")
    assert r.status_code == 403                                                      # no identity.data_rules.read


# ── a person's Edit / Delete / Export rows (slice 2's deviation 6) ──────────
async def test_a_persons_access_shows_the_rows_of_each_action_per_source(app, http):
    await ok(await http.put(f"{P}/identity/roles/{await role_id(app, 'writer')}/data-rules/{T}/write",
                            headers=who("ava"), json={"mode": "conditions", "reason": "t",
                                                      "condition": {"field": "status", "op": "eq", "value": "open"}}))
    read = await ok(await http.get(f"{P}/identity/users/{await user_id(app, 'wes')}/access", headers=who("ava")))
    led = next(e for m in read["modules"] for e in m["entities"] if e["record_type"] == T)
    write = led["scope"]["actions"]["write"]
    assert write["mode"] == "conditions" and write["sources"][0]["role_label"] == "Writer"   # admit: its rows
    assert write["sources"][0]["blocks"][0]["condition"] == {"field": "status", "op": "eq", "value": "open"}
    assert led["scope"]["actions"]["delete"]["mode"] == "same"                       # no block: Same as View
    ray = await ok(await http.get(f"{P}/identity/users/{await user_id(app, 'ray')}/access", headers=who("ava")))
    led = next(e for m in ray["modules"] for e in m["entities"] if e["record_type"] == T)
    assert led["scope"]["actions"]["write"]["sources"] == []                         # deny: Ray has no write key
