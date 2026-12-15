"""Data access, P1.2 slice 3 (docs/design/p1-2-data-rules.md §4, §5.2, §5.3, §3.4, §8): a field of a related record
(one hop), a block's window and zones, the export cap, several blocks in a cell, the limits in the no-escalation test,
and the rows a unit move gives. Each rule has a deny and an admit."""
from __future__ import annotations

from datetime import timedelta

import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from uniops_base import data_filter as df
from uniops_base import data_rules
from uniops_base.clock import clock
from uniops_base.data_rules import DataRules, RuleField, Through
from uniops_base.identity.models import DataRule, OrgUnit, Role, User, UserRole
from uniops_base.identity.seed import ensure_org_unit, ensure_role, ensure_user
from uniops_base.registry import Registry
from uniops_base.records import Record
from tests import test_data_rules as dr

http, identity_tables = dr.http, dr.identity_tables
P, T, who, code, role_id, unit_id, ids_of = dr.P, dr.T, dr.who, dr.code, dr.role_id, dr.unit_id, dr.ids_of
Ledger, OTTAWA, INSIDE, OUTSIDE = dr.Ledger, dr.OTTAWA, dr.INSIDE, dr.OUTSIDE
ONTARIO = {"field": "account.region", "op": "eq", "value": "Ontario"}


@pytest_asyncio.fixture
async def app(identity_tables, clean):  # noqa: F811
    a = await dr.started()
    yield a
    dr.use_clock(None)
    await a.engine.dispose()
    df.use_scope_policy(df.Unrestricted())


async def put_cell(http, app, action: str, mode: str, *, blocks=None, condition=None, role="reader", unit=None,
                   login="ava"):
    path = f"org-units/{await unit_id(app, unit)}" if unit else f"roles/{await role_id(app, role)}"
    body = {"mode": mode, "reason": "test", **({"blocks": blocks} if blocks is not None else {}),
            **({"condition": condition} if condition is not None else {})}
    return await http.put(f"{P}/identity/{path}/data-rules/{T}/{action}", json=body, headers=who(login))


async def ok(r):
    assert r.status_code == 200, r.text
    return r.json()


def named(app, *names: str) -> list[int]:
    return sorted(app.ids[n] for n in names)


async def python_side(app, login: str) -> list[int]:
    """The rows the person's Read admits on the Python side (every row loaded unfiltered, judged one by one)."""
    actor = await dr.person(app, login)
    async with app.uow_factory(actor) as uow:
        spec = df.spec_for(uow.session, Ledger)
        with df.integrity(uow.session, "test: every row"):
            rows = (await uow.session.execute(select(Ledger))).scalars().all()
        return sorted(r.id for r in rows if spec is None or spec.admits(r))


# ── one hop (§4) ─────────────────────────────────────────────────────────────
async def test_a_related_field_gives_the_rows_whose_related_record_matches(app, http):
    await ok(await put_cell(http, app, "read", "conditions", condition=ONTARIO))
    assert await ids_of(http, "ray") == named(app, "Toronto rent", "Ottawa")        # admit: Ontario's accounts
    assert app.ids["East one"] not in await ids_of(http, "ray")                     # deny: a Quebec account
    assert await python_side(app, "ray") == await ids_of(http, "ray")               # the two sides agree
    not_ontario = {"not": ONTARIO}
    await ok(await put_cell(http, app, "read", "conditions", condition=not_ontario))
    every = sorted(app.ids.values())
    assert await ids_of(http, "ray") == sorted(set(every) - set(named(app, "Toronto rent", "Ottawa")))
    assert await python_side(app, "ray") == await ids_of(http, "ray")               # NOT: no account counts too


async def test_a_related_field_never_takes_the_source_unit_and_the_types_say_the_relation(app, http):
    bad = {"field": "account.region", "op": "eq", "value": {"var": "source.org_unit"}}
    r = await put_cell(http, app, "read", "conditions", condition=bad)
    assert r.status_code == 422 and code(r) == "data_rule.invalid"                  # deny
    types = (await http.get(f"{P}/identity/data-rules/types", headers=who("ava"))).json()
    field = next(f for t in types if t["key"] == T for f in t["fields"] if f["name"] == "account.region")
    assert field["through"] == "led.account" and field["variables"] == []           # admit: shown, no variable


def test_the_start_refuses_a_relation_to_no_record_type_and_admits_a_real_one():
    class B(DeclarativeBase):
        pass

    class Rx(Record):
        __record_registry__ = Registry("relation check")

    class Bad(Rx, DataRules, B, record_type="rx.bad", label="Bad", read="led.read",
              rule_fields={"nothing.region": RuleField("Nothing", kind="text", through=Through("rx.none", "ref_id"))}):
        __tablename__ = "rx_bad"
        id: Mapped[int] = mapped_column(primary_key=True)
        ref_id: Mapped[int | None] = mapped_column(nullable=True, index=True)

    try:
        problems = data_rules.check_relations()
        assert any("rx.bad" in p and "'rx.none' is not a record type" in p for p in problems)   # deny
        assert not any(p.startswith(T) for p in problems)                                       # admit: Ledger's
    finally:
        data_rules._RULE_MODELS.remove(Bad)


def test_a_related_field_needs_an_indexed_foreign_key_column():
    class B(DeclarativeBase):
        pass

    class Ry(Record):
        __record_registry__ = Registry("relation index")

    try:
        class NoIndex(Ry, DataRules, B, record_type="ry.x", label="X", read="led.read",
                      rule_fields={"a.region": RuleField("A", kind="text", through=Through("led.account", "a_id"))}):
            __tablename__ = "ry_x"
            id: Mapped[int] = mapped_column(primary_key=True)
            a_id: Mapped[int | None] = mapped_column(nullable=True)
    except TypeError as e:
        assert "has no index" in str(e)
    else:
        raise AssertionError("a relation over an unindexed column was accepted")


# ── several blocks, a window (§5.2) ──────────────────────────────────────────
async def test_a_window_counts_only_inside_it_and_an_expired_block_stays_greyed(app, http):
    today = clock().today()
    blocks = [{"condition": OTTAWA},
              {"condition": {"field": "name", "op": "eq", "value": "East one"},
               "valid_until": str(today + timedelta(days=1)),
               "label": "East, two days"}]
    cells = await ok(await put_cell(http, app, "read", "conditions", blocks=blocks))
    read = next(c for c in cells["cells"] if c["record_type"] == T and c["action"] == "read")
    temp = next(b for b in read["blocks"] if b["label"] == "East, two days")
    assert temp["valid_until_day"] == str(today + timedelta(days=1)) and temp["days_left"] == 1
    assert temp["status"] == "active"
    assert await ids_of(http, "ray") == named(app, "Ottawa", "East one")             # admit: inside
    clock().advance(timedelta(days=2))
    assert await ids_of(http, "ray") == named(app, "Ottawa")                         # deny: after it
    cells = (await http.get(f"{P}/identity/roles/{await role_id(app, 'reader')}/data-rules", headers=who("ava"))).json()
    read = next(c for c in cells["cells"] if c["record_type"] == T and c["action"] == "read")
    assert {b["label"]: b["status"] for b in read["blocks"]} == {None: "active", "East, two days": "expired"}  # N6


async def test_a_window_that_has_not_started_counts_from_its_first_day(app, http):
    start = clock().today() + timedelta(days=3)
    await ok(await put_cell(http, app, "read", "all", blocks=[{"valid_from": str(start)}]))
    assert await ids_of(http, "ray") == []                                           # deny: before it
    clock().advance(timedelta(days=3))
    assert await ids_of(http, "ray") == sorted(app.ids.values())                     # admit: from its first day


async def test_a_window_is_checked_when_stored(app, http):
    today = clock().today()
    for bad in ({"valid_until": str(today - timedelta(days=1))},
                {"valid_from": str(today + timedelta(days=5)), "valid_until": str(today + timedelta(days=2))}):
        r = await put_cell(http, app, "read", "all", blocks=[bad])
        assert r.status_code == 422 and code(r) == "data_rule.invalid", bad          # deny
    await ok(await put_cell(http, app, "read", "all", blocks=[{"valid_until": str(today)}]))  # admit: ends today


# ── zones (§5.3) ─────────────────────────────────────────────────────────────
async def test_a_block_with_zones_counts_only_from_them(app, http):
    await ok(await put_cell(http, app, "read", "all", blocks=[{"zones": ["intranet"]}]))
    assert await ids_of(http, "ray", OUTSIDE) == []                                  # deny: from outside
    assert await ids_of(http, "ray", INSIDE) == sorted(app.ids.values())             # admit: from the intranet
    r = await put_cell(http, app, "read", "all", blocks=[{"zones": ["moon"]}])
    assert r.status_code == 422 and code(r) == "data_rule.invalid"                   # an unknown zone


# ── the export cap (§3.4) ────────────────────────────────────────────────────
async def export(http, login: str, **params):
    return await http.get(f"{P}/ledgers/export.csv", params=params, headers=who(login))


async def test_an_export_over_the_cap_is_refused_and_a_source_with_no_cap_lifts_it(app, http):
    await ok(await put_cell(http, app, "export", "conditions", blocks=[{"condition": {"not": OTTAWA}, "max_rows": 2}]))
    r = await export(http, "ray")
    assert r.status_code == 403 and code(r) == "data_rule.export_cap"                # deny: 5 rows, cap 2
    assert r.json()["error"]["details"] == {"rows": len(app.ids) - 1, "cap": 2}
    r = await export(http, "ray", search="Toronto")
    assert r.status_code == 200 and len(r.content.decode("utf-8-sig").splitlines()) == 1 + 1  # admit: under it
    async with app.uow_factory(dr.SYSTEM_ACTOR) as uow:  # Ray also holds the writer: Export Same as View, no cap
        s = uow.session
        ray = await s.scalar(select(User.id).where(User.login == "ray"))
        s.add(UserRole(user_ref=ray, role_ref=await s.scalar(select(Role.id).where(Role.key == "writer"))))
        await uow.commit()
    r = await export(http, "ray")
    assert r.status_code == 200 and len(r.content.decode("utf-8-sig").splitlines()) == 1 + len(app.ids)


async def test_a_cap_is_only_for_export(app, http):
    r = await put_cell(http, app, "write", "conditions", role="writer", blocks=[{"condition": OTTAWA, "max_rows": 5}])
    assert r.status_code == 422 and code(r) == "data_rule.invalid"                   # deny
    await ok(await put_cell(http, app, "export", "conditions", role="writer",
                            blocks=[{"condition": OTTAWA, "max_rows": 5}]))          # admit


# ── the limits in the no-escalation test (§8) ────────────────────────────────
async def test_a_delegate_s_window_zones_and_cap_bound_what_they_hand_on(app, http):
    until = clock().today() + timedelta(days=10)
    await ok(await put_cell(http, app, "read", "none"))  # the reader's All from the opt-in: retiring it needs All
    await ok(await put_cell(http, app, "read", "all", role="delegate",
                            blocks=[{"valid_until": str(until), "zones": ["intranet"]}]))
    longer = {"valid_until": str(until + timedelta(days=1)), "zones": ["intranet"]}
    r = await put_cell(http, app, "read", "all", login="del", blocks=[longer])
    assert r.status_code == 403 and code(r) == "data_rule.escalation"                # deny: outlasts theirs
    r = await put_cell(http, app, "read", "all", login="del", blocks=[{"valid_until": str(until)}])
    assert r.status_code == 403 and code(r) == "data_rule.escalation"                # deny: wider zones
    await ok(await put_cell(http, app, "read", "all", login="del",
                            blocks=[{"valid_until": str(until), "zones": ["intranet"]}]))  # admit
    # an export cap no bigger than their own (their Read All; their Export: Ottawa, at most 5 rows)
    await ok(await put_cell(http, app, "read", "all", role="delegate"))
    await ok(await put_cell(http, app, "export", "conditions", role="delegate",
                            blocks=[{"condition": OTTAWA, "max_rows": 5}]))
    for cap in (10, None):
        r = await put_cell(http, app, "export", "conditions", login="del",
                           blocks=[{"condition": OTTAWA, "max_rows": cap}])
        assert r.status_code == 403 and code(r) == "data_rule.escalation", cap      # deny
    await ok(await put_cell(http, app, "export", "conditions", login="del",
                            blocks=[{"condition": OTTAWA, "max_rows": 5}]))          # admit


async def test_an_expired_block_of_yours_hands_nothing_on(app, http):
    until = clock().today() + timedelta(days=1)
    await ok(await put_cell(http, app, "read", "none"))
    await ok(await put_cell(http, app, "read", "all", role="delegate", blocks=[{"valid_until": str(until)}]))
    await ok(await put_cell(http, app, "read", "all", login="del", blocks=[{"valid_until": str(until)}]))  # admit
    clock().advance(timedelta(days=3))
    r = await put_cell(http, app, "read", "conditions", login="del", condition=OTTAWA)
    assert r.status_code == 403 and code(r) == "data_rule.escalation"                # deny: theirs expired


# ── moving a unit (§8.4, deviation 4 of slice 2) ─────────────────────────────
async def test_moving_a_unit_under_one_that_gives_more_rows_is_refused_for_a_partial_mover(app, http):
    async with app.uow_factory(dr.SYSTEM_ACTOR) as uow:
        s, d = uow.session, app.permissions
        mover = await ensure_role(s, d, "mover", ["identity.org_units.read", "identity.org_units.manage", "led.read"])
        await ensure_user(s, "moe", "Moe Mover", roles=["mover"])
        await ensure_org_unit(s, "SPARE", "Spare", members=["nia"])
        await s.flush()
        for b in (await s.execute(select(DataRule).where(DataRule.role_ref == mover.id))).scalars():
            b.revoked_at, b.revoked_by_name = clock().now(), "test"
        s.add(DataRule(role_ref=mover.id, record_type=T, action="read", mode="conditions", condition=OTTAWA))
        await uow.commit()
    spare, north = await unit_id(app, "SPARE"), await unit_id(app, "NORTH")
    r = await http.post(f"{P}/identity/org-units/{spare}/move", json={"parent_id": north}, headers=who("moe"))
    assert r.status_code == 403 and code(r) == "org_unit.move_data_escalation", r.text  # deny: North gives All
    async with app.session_factory() as s:
        assert (await s.get(OrgUnit, spare)).parent_id is None
    r = await http.post(f"{P}/identity/org-units/{spare}/move", json={"parent_id": north}, headers=who("ava"))
    assert r.status_code == 200, r.text                                               # admit: the administrator
