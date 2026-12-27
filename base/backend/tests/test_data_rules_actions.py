"""Data access, P1.2 slice 2 (docs/design/p1-2-data-rules.md §3.3, §5.1): Edit, Delete and Export cells, each at most
what View shows; the row checks at flush (before: may you touch this row; after: does the change keep it inside what you
may edit, a state field judged by where it starts); a removal verb uses the Delete cell; a child follows its parent;
who may set those cells (§8 per action). Each rule has a deny and an admit."""
from __future__ import annotations

import pytest
import pytest_asyncio
from sqlalchemy import select, update

from uniops_base.data_filter import RowRefused
from uniops_base.identity.models import UserPermission  # noqa: F401 — the models are registered
from uniops_base.identity.seed import ensure_role, ensure_user
from uniops_base.record_access import RecordAccess
from tests import test_data_rules as dr

http, identity_tables = dr.http, dr.identity_tables
P, T, who, code, person, role_id = dr.P, dr.T, dr.who, dr.code, dr.person, dr.role_id
Ledger, LedgerNote, OTTAWA = dr.Ledger, dr.LedgerNote, dr.OTTAWA
OPEN = {"field": "status", "op": "eq", "value": "open"}


@pytest_asyncio.fixture
async def app(identity_tables, clean):  # noqa: F811 — the rules test app, with Login-as on (its row check)
    a = await dr.started({"IDENTITY_IMPERSONATION": "1"})
    yield a
    dr.use_clock(None)
    await a.engine.dispose()
    dr.df.use_scope_policy(dr.df.Unrestricted())
MINE = {"field": "owner_id", "op": "eq", "value": {"var": "me.user_id"}}


async def cell(http, app, action: str, mode: str, condition=None, *, role="writer", login="ava"):
    return await http.put(f"{P}/identity/roles/{await role_id(app, role)}/data-rules/{T}/{action}",
                          json={"mode": mode, "condition": condition, "reason": "test"}, headers=who(login))


async def ok(r) -> None:
    assert r.status_code == 200, r.text


async def put_name(http, app, login: str, name: str, new: str):
    i = app.ids[name]
    return await http.put(f"{P}/ledgers/{i}", json={"id": i, "name": new}, headers=who(login))


async def refused(app, login: str, change) -> str | None:
    """Runs `change(session, rows by name)` as the person and flushes: the refusal's code, or None when it was let
    through (rolled back either way)."""
    async with app.uow_factory(await person(app, login)) as uow:
        s = uow.session
        rows = {r.name: r for r in (await s.execute(select(Ledger))).scalars()}
        try:
            await change(s, rows)
            await s.flush()
        except RowRefused as e:
            await uow.rollback()
            return e.code
        await uow.rollback()
        return None


# ── Edit ─────────────────────────────────────────────────────────────────────
async def test_edit_is_same_as_view_until_set_and_never_wider(app, http):
    await ok(await cell(http, app, "read", "conditions", OTTAWA))
    # Same as read: edits what it sees; a row it does not see stays the one 404
    assert (await put_name(http, app, "wes", "Ottawa", "Ottawa")).status_code == 200
    assert (await put_name(http, app, "wes", "Toronto rent", "x")).status_code == 404
    # a write block wider than read edits only the read part: "East one" is open but not seen
    await ok(await cell(http, app, "write", "conditions", OPEN))
    assert (await put_name(http, app, "wes", "Ottawa", "Ottawa")).status_code == 200
    assert (await put_name(http, app, "wes", "East one", "x")).status_code == 404


async def test_edit_none_sees_but_may_not_change(app, http):
    await ok(await cell(http, app, "write", "none"))
    assert app.ids["Ottawa"] in await dr.ids_of(http, "wes")             # still seen
    r = await put_name(http, app, "wes", "Ottawa", "y")
    assert r.status_code == 403 and code(r) == "data_rule.write_denied"
    async with app.session_factory() as s:
        dr.df.grant_system(s, "the test reads what was stored")
        assert await s.scalar(select(Ledger.name).where(Ledger.id == app.ids["Ottawa"])) == "Ottawa"  # nothing saved
    await ok(await cell(http, app, "write", "same"))                      # back to Same as read
    assert (await put_name(http, app, "wes", "Ottawa", "Ottawa")).status_code == 200


async def test_a_state_field_is_judged_by_where_the_change_starts(app, http):
    await ok(await cell(http, app, "write", "conditions", OPEN))         # "Edit while open"

    async def submit(s, rows):                                            # open → done: allowed (judged as open)
        rows["Ottawa"].status = "done"
    assert await refused(app, "wes", submit) is None

    async def edit_done(s, rows):                                         # a done row: not editable
        rows["tor%_x"].name = "changed"
    assert await refused(app, "wes", edit_done) == "data_rule.write_denied"

    async def create_done(s, rows):                                       # created only in an allowed state
        s.add(Ledger(name="new", status="done", created_by_name="t"))
    assert await refused(app, "wes", create_done) == "data_rule.out_of_scope"

    async def create_open(s, rows):
        s.add(Ledger(name="new", status="open", created_by_name="t"))
    assert await refused(app, "wes", create_open) is None


async def test_a_scope_field_is_judged_by_where_the_change_ends(app, http):
    await ok(await cell(http, app, "write", "conditions", MINE))           # "Edit own rows"
    async with app.uow_factory(await person(app, "ava")) as uow:          # Wes owns "Ottawa"
        wes = (await person(app, "wes")).user_id
        await uow.session.execute(update(Ledger).where(Ledger.name == "Ottawa").values(owner_id=wes))
        await uow.commit()
    ray = (await person(app, "ray")).user_id

    async def give_away(s, rows):                                         # out of what he may edit: refused
        rows["Ottawa"].owner_id = ray
    assert await refused(app, "wes", give_away) == "data_rule.out_of_scope"

    async def rename(s, rows):
        rows["Ottawa"].name = "Ottawa 2"
    assert await refused(app, "wes", rename) is None

    async def others(s, rows):                                            # not his: not editable
        rows["Toronto rent"].name = "x"
    assert await refused(app, "wes", others) == "data_rule.write_denied"


async def test_an_orm_update_by_query_reaches_only_the_editable_rows(app, http):
    await ok(await cell(http, app, "write", "conditions", OPEN))
    async with app.uow_factory(await person(app, "wes")) as uow:
        r = await uow.session.execute(update(Ledger).values(amount=1).execution_options(synchronize_session=False))
        assert r.rowcount == sum(1 for row in dr.ROWS if row[5] == "open")
        await uow.rollback()
    await ok(await cell(http, app, "write", "none"))
    async with app.uow_factory(await person(app, "wes")) as uow:
        r = await uow.session.execute(update(Ledger).values(amount=1).execution_options(synchronize_session=False))
        assert r.rowcount == 0
        await uow.rollback()


# ── Delete ───────────────────────────────────────────────────────────────────
async def test_delete_has_its_own_cell(app, http):
    async def remove(s, rows):
        await s.delete(await s.get(LedgerNote, await _note_of(s, rows["Ottawa"])))
        await s.flush()  # the note first (no relationship tells the flush the order)
        await s.delete(rows["Ottawa"])
    await ok(await cell(http, app, "delete", "none"))
    assert await refused(app, "wes", remove) == "data_rule.delete_denied"
    await ok(await cell(http, app, "delete", "conditions", OPEN))
    assert await refused(app, "wes", remove) is None                      # Ottawa is open

    async def remove_done(s, rows):
        await s.delete(await s.get(LedgerNote, await _note_of(s, rows["tor%_x"])))
        await s.flush()
        await s.delete(rows["tor%_x"])
    assert await refused(app, "wes", remove_done) == "data_rule.delete_denied"


async def _note_of(s, ledger) -> int:
    return await s.scalar(select(LedgerNote.id).where(LedgerNote.ledger_id == ledger.id))


# ── Export ───────────────────────────────────────────────────────────────────
async def test_export_has_its_own_cell_within_view(app, http):
    await ok(await cell(http, app, "export", "conditions", OPEN))
    listed = await dr.ids_of(http, "wes")
    assert len(listed) == len(dr.ROWS)                                    # the list: every row
    csv = (await http.get(f"{P}/ledgers/export.csv", headers=who("wes"))).text
    assert "Ottawa" in csv and "tor%_x" not in csv                        # the file: the open ones only
    await ok(await cell(http, app, "export", "none"))
    csv = (await http.get(f"{P}/ledgers/export.csv", headers=who("wes"))).text
    assert len(csv.strip().splitlines()) == 1                             # the header alone
    await ok(await cell(http, app, "export", "same"))
    csv = (await http.get(f"{P}/ledgers/export.csv", headers=who("wes"))).text
    assert "tor%_x" in csv


# ── a child follows its parent, for the same action ─────────────────────────
async def test_a_child_is_changed_when_its_parent_may_be(app, http):
    await ok(await cell(http, app, "write", "conditions", OPEN))

    async def note_on_done(s, rows):
        s.add(LedgerNote(ledger_id=rows["tor%_x"].id, text="n"))
    assert await refused(app, "wes", note_on_done) == "data_rule.write_denied"

    async def note_on_open(s, rows):
        s.add(LedgerNote(ledger_id=rows["Ottawa"].id, text="n"))
    assert await refused(app, "wes", note_on_open) is None
    access = RecordAccess(Ledger.__record_registry__)
    async with app.uow_factory(await person(app, "wes")) as uow:
        done_note = await _note_of(uow.session, (await uow.session.execute(
            select(Ledger).where(Ledger.name == "tor%_x"))).scalar_one())
        with pytest.raises(RowRefused) as e:
            await access.may_see(uow, "led.note", done_note, by_pk=True, for_write=True)
        assert e.value.code == "data_rule.write_denied"
        open_note = await _note_of(uow.session, (await uow.session.execute(
            select(Ledger).where(Ledger.name == "Ottawa"))).scalar_one())
        await access.may_see(uow, "led.note", open_note, by_pk=True, for_write=True)  # admitted


# ── who may set these cells (§8, per action) ────────────────────────────────
@pytest.fixture
async def partial(app):
    """Pam: may change data access, holds led.read and led.write, but sees only Ottawa."""
    async with app.uow_factory(dr.SYSTEM_ACTOR) as uow:
        s, d = uow.session, app.permissions
        await ensure_role(s, d, "partial", ["identity.roles.read", "identity.data_rules.read",
                                            "identity.data_rules.manage", "led.read", "led.write"])
        await ensure_user(s, "pam", "Pam Partial", roles=["partial"])
        await uow.commit()
    return "pam"


async def test_a_partial_administrator_narrows_only_from_her_own_rows(app, http, partial):
    pid = await role_id(app, "partial")
    async with app.uow_factory(dr.SYSTEM_ACTOR) as uow:
        uow.session.add(dr.DataRule(role_ref=pid, record_type=T, action="read", mode="conditions", condition=OTTAWA))
        await uow.commit()
    r = await cell(http, app, "write", "conditions", OPEN, login=partial)
    assert r.status_code == 403 and code(r) == "data_rule.escalation"     # wider than her own Edit
    await ok(await cell(http, app, "write", "conditions", {"all": [OTTAWA, OPEN]}, login=partial))
    await ok(await cell(http, app, "delete", "none", login=partial))       # none only narrows
    # back to Same as read would give Writer's whole read (All): more than she may edit
    r = await cell(http, app, "write", "same", login=partial)
    assert r.status_code == 403 and code(r) == "data_rule.escalation"
    assert (await cell(http, app, "write", "same")).status_code == 200      # the full administrator may


# ── the matrix carries the cells ────────────────────────────────────────────
async def test_the_role_screen_reads_and_changes_edit_delete_and_export(app, http):
    rid = await role_id(app, "writer")
    r = await http.get(f"{P}/identity/roles/{rid}/access", headers=who("ava"))
    led = next(e for m in r.json()["modules"] for e in m["entities"] if e["record_type"] == T)
    assert {a: c["mode"] for a, c in led["scope"]["actions"].items()} == {"write": "same", "delete": "same",
                                                                         "export": "same"}
    version = r.json()["version"]
    r = await http.patch(f"{P}/identity/roles/{rid}/access", headers=who("ava"), json={
        "base_version": version, "reason": "edit only open ones",
        "scopes": [{"record_type": T, "action": "write", "mode": "conditions", "condition": OPEN},
                   {"record_type": T, "action": "delete", "mode": "none"}]})
    assert r.status_code == 200, r.text
    led = next(e for m in r.json()["modules"] for e in m["entities"] if e["record_type"] == T)
    acts = led["scope"]["actions"]
    assert (acts["write"]["mode"], acts["delete"]["mode"], acts["export"]["mode"]) == ("conditions", "none", "same")
    assert acts["write"]["blocks"][0]["condition"] == OPEN


# ── granting rows (§3.7, §8.4): a role, a unit's role, a membership, Login-as ─
@pytest.fixture
async def granter(app):
    """Gil: may grant roles, give units roles, add members and log in as others — and sees only Ottawa. The role
    "ottawa" carries exactly his own block; "reader" carries All."""
    async with app.uow_factory(dr.SYSTEM_ACTOR) as uow:
        s, d = uow.session, app.permissions
        await ensure_role(s, d, "granter", ["identity.users.read", "identity.users.roles", "identity.users.impersonate",
                                            "identity.org_units.read", "identity.org_units.manage",
                                            "identity.org_units.members", "led.read"])
        await ensure_role(s, d, "ottawa", ["led.read"])
        await ensure_user(s, "gil", "Gil Granter", roles=["granter"])
        await s.flush()
        for key in ("granter", "ottawa"):
            rid = await s.scalar(select(dr.Role.id).where(dr.Role.key == key))
            s.add(dr.DataRule(role_ref=rid, record_type=T, action="read", mode="conditions", condition=OTTAWA))
        await uow.commit()
    return "gil"


async def user_id(app, login: str) -> int:
    async with app.session_factory() as s:
        return await s.scalar(select(dr.User.id).where(dr.User.login == login))


async def test_granting_a_role_gives_no_rows_past_your_own(app, http, granter):
    nia = await user_id(app, "nia")
    r = await http.post(f"{P}/identity/users/{nia}/roles", json={"role_id": await role_id(app, "reader")},
                        headers=who(granter))
    assert r.status_code == 403 and code(r) == "user_role.data_escalation"
    assert r.json()["error"]["details"]["cells"] == [{"record_type": T, "action": "read"}]
    r = await http.post(f"{P}/identity/users/{nia}/roles", json={"role_id": await role_id(app, "ottawa")},
                        headers=who(granter))
    assert r.status_code == 200, r.text                                   # his own block, verbatim


async def test_a_units_role_and_a_membership_give_no_rows_past_your_own(app, http, granter):
    east, north = await dr.unit_id(app, "EAST"), await dr.unit_id(app, "NORTH")
    r = await http.post(f"{P}/identity/org-units/{east}/roles", json={"role_id": await role_id(app, "reader")},
                        headers=who(granter))
    assert r.status_code == 403 and code(r) == "org_unit_role.data_escalation"
    r = await http.post(f"{P}/identity/org-units/{east}/roles", json={"role_id": await role_id(app, "ottawa")},
                        headers=who(granter))
    assert r.status_code == 200, r.text
    nia = await user_id(app, "nia")
    r = await http.post(f"{P}/identity/org-units/{north}/members", json={"user_id": nia}, headers=who(granter))
    assert r.status_code == 403 and code(r) == "org_unit_member.data_escalation"  # North gives "reader": All
    r = await http.post(f"{P}/identity/org-units/{east}/members", json={"user_id": nia}, headers=who(granter))
    assert r.status_code == 200, r.text                                   # East gives "ottawa" only


async def test_11_a_running_login_as_ends_when_the_target_comes_to_see_more_rows(app, http, granter):
    r = await http.post(f"{P}/identity/users/{await user_id(app, 'nia')}/impersonate", json={"reason": "support"},
                        headers=who(granter))
    as_nia = {**who(granter), "X-Impersonation": r.json()["session_id"]}
    assert (await http.get(f"{P}/me", headers=as_nia)).json()["name"] == "Nia Nobody"
    nia = await user_id(app, "nia")
    r = await http.patch(f"{P}/identity/users/{nia}/permissions", json={"add": ["identity.users.read"]},
                         headers=who("ava"))
    assert r.status_code == 200, r.text
    assert (await http.get(f"{P}/me", headers=as_nia)).status_code == 200  # admit: a change, re-checked, no rows
    r = await http.post(f"{P}/identity/users/{nia}/roles", json={"role_id": await role_id(app, "reader")},
                        headers=who("ava"))
    assert r.status_code == 200, r.text
    r = await http.get(f"{P}/me", headers=as_nia)
    assert r.status_code == 403 and code(r) == "impersonation.ended"  # deny: every ledger row now, Gil Ottawa's
    assert r.json()["error"]["details"]["cause"] == "rows_changed"


async def test_login_as_someone_who_sees_more_rows_is_refused(app, http, granter):
    r = await http.post(f"{P}/identity/users/{await user_id(app, 'ray')}/impersonate", json={"reason": "support"},
                        headers=who(granter))
    assert r.status_code == 403 and code(r) == "impersonation.data_escalation"
    assert r.json()["error"]["details"]["record_types"] == [T]
    r = await http.post(f"{P}/identity/users/{await user_id(app, 'nia')}/impersonate", json={"reason": "support"},
                        headers=who(granter))
    assert r.status_code == 200, r.text                                   # Nia sees no ledger at all
