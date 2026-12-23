"""The workflow on the demo's contacts (components.md §5, slice 7): Lead → Active → Archived and Reopen; the status moves
by its steps only; whom the contacts editor may archive (Data access); the seed's Leads and Archived; the migration.

Eve (contacts editor, East) sees East's 24 contacts, owned by ray / tom / ava / nobody."""
from __future__ import annotations

import asyncio
import os

import pytest
import sqlalchemy as sa

from uniops_base.actors import SYSTEM_ACTOR
from uniops_base.identity import DataRule, Role
from uniops_base.migrations import runner
from uniops_base.workflow import State, TransitionConflict, Workflow

from demo_app.contacts.models import Contact
from demo_app.contacts.workflow import CONTACT_FLOW
from demo_app.db import DemoSecurityLog
from demo_app.migrations import DEMO
from demo_app.seed import ARCHIVE_ACTION, ARCHIVED, LEADS, seed

URL = os.environ.get("DEMO_DATABASE_URL", "")
INTRANET = "10.10.1.5"  # placeholder (scripts/test.sh: NETWORK_ZONES=intranet=10.10.0.0/16)


def as_(login: str) -> dict[str, str]:
    return {"X-Demo-User": login, "X-Demo-Client-IP": INTRANET}


async def get(http, cid: int, login: str = "ava") -> dict:
    r = await http.get(f"/contacts/{cid}", headers=as_(login))
    assert r.status_code == 200, r.text
    return r.json()


async def rows(http, login: str = "ava", **params) -> list[dict]:
    r = await http.get("/contacts", params={"page_size": 200, **params}, headers=as_(login))
    assert r.status_code == 200, r.text
    return r.json()["items"]


async def step(http, c: dict, name: str, login: str = "ava", **body):
    return await http.post(f"/contacts/actions/{name}", headers=as_(login),
                           json={"ids": {str(c["id"]): c["version"]}, "input": {}, **body})


def done(r) -> bool:
    return r.status_code == 200 and [x["status"] for x in r.json()["results"]] == ["done"]


async def new(http, email: str = "lea@example.com") -> dict:
    r = await http.post("/contacts", json={"name": "Lea Lead", "email": email}, headers=as_("ava"))
    assert r.status_code == 201, r.text
    return r.json()


async def test_a_new_contact_is_a_lead_and_goes_through_its_steps_with_a_history(http):
    c = await new(http)
    assert c["status"] == "lead" and c["active"] is True
    assert done(await step(http, c, "activate"))
    c = await get(http, c["id"])
    assert c["status"] == "active"
    r = await step(http, c, "archive")                                   # deny: no reason
    assert r.status_code == 422, r.text
    r = await step(http, c, "archive", reason="   ")                     # deny: an empty one
    assert r.status_code == 422, r.text
    assert (await get(http, c["id"]))["status"] == "active"
    assert done(await step(http, c, "archive", reason="moved abroad"))   # admit: with a reason
    c = await get(http, c["id"])
    assert c["status"] == "archived" and c["active"] is True             # the other fact is as it was
    assert done(await step(http, c, "reopen"))
    c = await get(http, c["id"])
    assert c["status"] == "active"
    audit = (await http.get(f"/contacts/{c['id']}/audit", headers=as_("ava"))).json()
    assert [(e["after"]["status"], e["reason"]) for e in audit] == [
        ("active", "Reopen"), ("archived", "Archive: moved abroad"), ("active", "Activate"), ("lead", "create")]


async def test_the_status_changes_by_a_step_only_never_by_a_form_a_bulk_edit_or_an_import(http):
    c = await new(http)
    base = f"/contacts/{c['id']}?version={c['version']}"
    r = await http.put(base, json={"status": "active"}, headers=as_("ava"))
    assert r.status_code == 422, r.text                                                      # deny: the form's request
    r = await http.patch(base, json={"status": "active"}, headers=as_("ava"))
    assert r.status_code in (405, 422), r.text                                               # deny: a direct PATCH
    r = await http.post("/contacts", json={"name": "N", "email": "n@example.com", "status": "active"},
                        headers=as_("ava"))
    assert r.status_code == 422, r.text                                                      # deny: New
    r = await http.post("/contacts/actions/set_city", headers=as_("ava"), json={
        "ids": {str(c["id"]): c["version"]}, "input": {"city": "Moncton", "status": "active"}})
    assert r.status_code == 422, r.text                                                      # deny: the bulk edit
    now = await get(http, c["id"])
    assert (now["status"], now["city"], now["version"]) == ("lead", None, c["version"])
    # an import: the column is the export's, read-only; it is left out, for a contact there is and for a new one
    body = b"Name,Email,City,Status\nLea Lead,lea@example.com,Halifax,active\nNew One,new.one@example.com,Halifax,archived\n"
    r = await http.post("/contacts/import.csv?dry_run=false", files={"file": ("c.csv", body, "text/csv")}, headers=as_("ava"))
    assert r.json()["ok"] is True, r.text
    assert all("status" not in (p.get("after") or {}) for p in r.json()["rows"]), r.text
    now = await get(http, c["id"])
    assert (now["status"], now["city"]) == ("lead", "Halifax")                               # deny, beside its admit
    assert [x["status"] for x in await rows(http, search="new.one@example.com")] == ["lead"]
    # admit: the other fields change by each of those ways, the status by its step
    r = await http.put(f"/contacts/{c['id']}?version={now['version']}", json={"city": "Regina"}, headers=as_("ava"))
    assert r.status_code == 200 and r.json()["status"] == "lead", r.text
    r = await http.post("/contacts/actions/set_city", headers=as_("ava"), json={
        "ids": {str(c["id"]): r.json()["version"]}, "input": {"city": "Moncton"}})
    assert done(r), r.text
    assert done(await step(http, await get(http, c["id"]), "activate"))
    assert (await get(http, c["id"]))["status"] == "active"


async def test_a_step_of_the_system_goes_through_the_workflow_too(http, demo):
    c = await new(http)
    async with demo.uow_factory(SYSTEM_ACTOR, reason="test") as uow:
        contact = await uow.session.get(Contact, c["id"], with_for_update=True)
        with pytest.raises(TransitionConflict, match="It is now Lead: Reopen does not apply."):  # deny
            await CONTACT_FLOW.move(uow, contact, "reopen")
        await CONTACT_FLOW.move(uow, contact, "archive", reason="test")                          # admit
        await uow.commit()
    assert (await get(http, c["id"]))["status"] == "archived"


async def test_a_disabled_contact_takes_no_step_until_it_is_enabled(http):
    c = await new(http)
    assert (await http.post(f"/contacts/{c['id']}/deactivate", headers=as_("ava"))).status_code == 200
    c = await get(http, c["id"])
    assert c["active"] is False and c["status"] == "lead"                # disabling moves nothing
    said = (await http.get(f"/contacts/{c['id']}/allowed", headers=as_("ava"))).json()["transitions"]
    assert {t["id"]: t["why_not"] for t in said} == dict.fromkeys(("activate", "archive"), "It is disabled: enable it first.")
    r = await step(http, c, "activate")
    assert r.status_code == 200 and r.json()["results"][0]["reason"] == "It is disabled: enable it first."   # deny
    assert (await get(http, c["id"]))["status"] == "lead"
    r = await http.put(f"/contacts/{c['id']}?version={c['version']}", json={"active": True}, headers=as_("ava"))
    assert r.status_code == 200, r.text
    assert done(await step(http, r.json(), "activate"))                                                      # admit


async def test_who_may_take_a_step_is_the_roles_with_its_key(http):
    active = next(c for c in await rows(http, "sam") if c["active"] and c["status"] == "active")
    for login in ("ray", "sam"):  # deny: a reader; the Ontario desk changes contacts, not their status
        r = await step(http, active, "archive", login, reason="a test")
        assert r.status_code == 403 and r.json()["error"]["details"] == {"permission": "contacts.archive"}, r.text
    assert (await http.get(f"/contacts/{active['id']}/allowed", headers=as_("sam"))).json()["transitions"] == [
        {"id": "archive", "label": "Archive", "to": "archived", "reason": "required", "allowed": False,
         "why_not": "Your role does not let you archive a contact."}]
    assert done(await step(http, active, "archive", "ava", reason="a test"))                 # admit


async def test_eve_archives_her_own_or_nobody_s_contacts_and_is_refused_outside(http, demo):
    seen = [c for c in await rows(http, "eve") if c["active"] and c["status"] == "active"]
    hers = next(c for c in seen if c["owner_name"] is None)
    rays = next(c for c in seen if c["owner_name"] == "Ray Reader")
    words = "You may not archive this contact: it is outside the contacts you may archive."
    said = (await http.get(f"/contacts/{rays['id']}/allowed", headers=as_("eve"))).json()
    assert said["write"]["allowed"] is True and said["transitions"][0]["why_not"] == words, said
    r = await step(http, rays, "archive", "eve", reason="a test")
    assert r.status_code == 403 and r.json()["error"]["message"] == words, r.text             # deny: a hand-built one
    assert (await get(http, rays["id"]))["status"] == "active"
    async with demo.engine.connect() as c:
        log = (await c.execute(sa.select(DemoSecurityLog.user_name, DemoSecurityLog.detail)
                               .where(DemoSecurityLog.action == "transition_refused"))).all()
    assert [(who, d["transition"], d["id"]) for who, d in log] == [("Eve Editor", "archive", rays["id"])]
    assert done(await step(http, hers, "archive", "eve", reason="a test"))                    # admit
    # Reopen has no criteria of its own: Eve's Edit cell
    assert done(await step(http, await get(http, hers["id"]), "reopen", "eve"))


async def test_two_people_at_once_the_second_hears_it_moved(http):
    c = await new(http)
    first, second = await asyncio.gather(step(http, c, "activate"), step(http, c, "activate", "ivy"))
    ok, late = (first, second) if done(first) else (second, first)
    assert done(ok), ok.text                                                                  # admit: one of them
    assert late.status_code == 409, late.text                                                 # deny: the other
    assert late.json()["error"]["message"] == "Someone else changed this record: it is now Active."


async def many(http, cs: list[dict], name: str, login: str = "eve", **body) -> dict[int, dict]:
    r = await http.post(f"/contacts/actions/{name}", headers=as_(login),
                        json={"ids": {str(c["id"]): c["version"] for c in cs}, "input": {}, **body})
    assert r.status_code == 200, r.text
    return {x["id"]: x for x in r.json()["results"]}


async def refusals(demo) -> int:
    async with demo.engine.connect() as c:
        return (await c.execute(sa.select(sa.func.count()).select_from(DemoSecurityLog)
                                .where(DemoSecurityLog.action == "transition_refused"))).scalar_one()


async def test_a_step_on_a_mixed_selection_moves_those_it_fits_and_says_why_of_each_other(http, demo):
    """The list's Archive as Eve: hers go; one outside her criteria, one already archived and one someone moves between
    the preview and the run do not, each with its own words."""
    seen = [c for c in await rows(http, "eve") if c["active"]]
    hers, raced = [c for c in seen if c["status"] == "active" and c["owner_name"] is None][:2]
    rays = next(c for c in seen if c["status"] == "active" and c["owner_name"] == "Ray Reader")
    assert done(await step(http, await new(http, "old@example.com"), "archive", reason="a test"))
    old = next(c for c in await rows(http) if c["email"] == "old@example.com")
    dry = await many(http, [hers, raced, old], "archive", "ava", dry_run=True)
    assert (dry[old["id"]]["status"], dry[old["id"]]["reason"]) == ("skipped", "Not while it is Archived.")  # nobody moved it
    dry = await many(http, [hers, raced, rays], "archive", dry_run=True)
    assert {i: x["status"] for i, x in dry.items()} == {hers["id"]: "done", raced["id"]: "done", rays["id"]: "skipped"}
    assert dry[rays["id"]]["reason"] == "You may not archive this contact: it is outside the contacts you may archive."
    assert done(await step(http, raced, "archive", "ava", reason="first"))                       # the race
    run = await many(http, [hers, raced], "archive", reason="a test")                            # what the page sends
    assert run[hers["id"]]["status"] == "done"
    assert (run[raced["id"]]["status"], run[raced["id"]]["reason"]) == (
        "failed", "Someone else changed this record: it is now Archived.")
    assert await refusals(demo) == 0                                                             # nobody tried anything
    built = await many(http, [rays, await get(http, hers["id"])], "archive", reason="a test")    # deny: a hand-built one
    assert built[rays["id"]]["status"] == "failed" and await refusals(demo) == 1
    assert (await get(http, rays["id"]))["status"] == "active"


async def test_a_step_on_all_matching_leaves_out_what_it_does_not_fit_without_a_refusal(http, demo):
    total = (await http.get("/contacts", params={"page_size": 1}, headers=as_("eve"))).json()["total"]
    r = await http.post("/contacts/actions/archive", headers=as_("eve"),
                        json={"query": "", "expected": total, "input": {}, "reason": "a test"})
    assert r.status_code == 200, r.text
    counts = r.json()["counts"]
    assert counts["done"] > 0 and counts["skipped"] > 0 and counts["failed"] == 0 and sum(counts.values()) == total
    assert await refusals(demo) == 0
    now = await rows(http, "eve")
    assert all(c["status"] != "archived" for c in now if c["owner_name"] == "Ray Reader" and c["active"])


async def test_the_list_shows_filters_and_groups_by_the_status_in_words(http):
    m = (await http.get("/contacts/meta", headers=as_("ray"))).json()
    f = next(f for f in m["fields"] if f["name"] == "status")
    assert (f["label"], f["type"], f["filterable"], f["groupable"], f["sortable"]) == ("Status", "enum", True, True, True)
    assert f["enum_values"] == ["lead", "active", "archived"]
    assert f["enum_labels"] == {"lead": "Lead", "active": "Active", "archived": "Archived"}
    flow = m["capabilities"]["workflow"]
    assert [(t["id"], t["condition"]) for t in flow["transitions"]] == [("activate", False), ("archive", True), ("reopen", False)]
    leads = await rows(http, filter="status:eq:lead")
    assert len(leads) == LEADS and {c["status"] for c in leads} == {"lead"}
    assert next(x for x in m["fields"] if x["name"] == "active")["label"] == "Enabled"


# ── the seed and the migration ───────────────────────────────────────────────────────────────────────────────────────
async def counts(demo) -> dict[str, int]:
    async with demo.engine.connect() as c:
        return dict((await c.execute(sa.text("SELECT status, count(*) FROM contacts GROUP BY status"))).all())


async def test_the_seed_shows_every_state_once_and_never_puts_one_back(http, demo):
    assert await counts(demo) == {"lead": LEADS, "active": 120 - LEADS - ARCHIVED, "archived": ARCHIVED}
    one = next(c for c in await rows(http, filter="status:eq:archived"))
    audit = (await http.get(f"/contacts/{one['id']}/audit", headers=as_("ava"))).json()
    assert audit[0]["reason"].startswith("Archive: ") and audit[0]["user_name"] == "SYSTEM"
    assert done(await step(http, one, "reopen"))
    async with demo.uow_factory(SYSTEM_ACTOR, reason="test") as uow:  # the criteria retired on the screen
        await uow.session.execute(sa.update(DataRule).where(DataRule.action == ARCHIVE_ACTION)
                                  .values(revoked_at=sa.func.now(), revoked_by_name="Ava Admin"))
        await uow.commit()
    before = await counts(demo)
    assert await seed(URL) == 0
    assert await counts(demo) == before
    async with demo.session_factory() as s:
        assert await s.scalar(sa.select(sa.func.count()).select_from(DataRule).where(
            DataRule.action == ARCHIVE_ACTION, DataRule.revoked_at.is_(None))) == 0


def psycopg(url: str) -> sa.Engine:
    return sa.create_engine(runner.sync_url(url))


async def test_a_demo_at_demo01_with_rows_goes_up_keeps_every_row_and_shows_the_states(http, demo):
    """What `dev.sh up` does on a demo made before this slice: the revision, then the seed. Contacts changed or made on
    a screen stay exactly as they were, and Active."""
    edited = (await rows(http))[0]
    last = max(c["id"] for c in await rows(http))
    made = await new(http)
    db = psycopg(URL)
    try:
        with db.begin() as c:  # back to demo01 as it was before the slice: no status, no key, no criteria, no history,
            # and no task (demo03_tasks, later still), no connection (demo04_connections, later again)
            c.execute(sa.text("DELETE FROM demo_tasks"))
            c.execute(sa.text("DELETE FROM demo_connections; DELETE FROM demo_job_runs; DELETE FROM demo_settings"))
            c.execute(sa.text("DELETE FROM identity_data_rules WHERE action LIKE 'move:%'"))
            c.execute(sa.text("DELETE FROM identity_role_permissions WHERE permission_key IN ('contacts.status', 'contacts.archive')"))
            c.execute(sa.text("UPDATE contacts SET status = 'active', updated_at = NULL, version = 1"))
            c.execute(sa.text("UPDATE contacts SET updated_at = now(), updated_by_name = 'Ava Admin', version = 2 "
                              "WHERE id IN (:a, :b)"), {"a": last, "b": edited["id"]})
        runner.downgrade(URL, DEMO, "demo01_tables")  # admit: every contact is Active
        with db.connect() as c:
            assert "status" not in {x["name"] for x in sa.inspect(c).get_columns("contacts")}
            before = [tuple(r) for r in c.execute(sa.text("SELECT id, name, email, city, active, owner_id FROM contacts ORDER BY id"))]
        assert len(before) == 121
        assert await seed(URL) == 0
        with db.connect() as c:
            after = [tuple(r) for r in c.execute(sa.text("SELECT id, name, email, city, active, owner_id FROM contacts ORDER BY id"))]
            assert after == before
            kept = dict(c.execute(sa.text("SELECT id, status FROM contacts WHERE id IN (:a, :b, :c)"),
                                  {"a": last, "b": edited["id"], "c": made["id"]}).tuples().all())
            assert kept == dict.fromkeys((last, edited["id"], made["id"]), "active")
            assert c.execute(sa.text("SELECT version_num FROM alembic_version_demo")).scalar() == runner.head(DEMO)
            col = next(x for x in sa.inspect(c).get_columns("contacts") if x["name"] == "status")
            assert col["nullable"] is False and col["default"] is None
        assert await counts(demo) == {"lead": LEADS, "active": 121 - LEADS - ARCHIVED, "archived": ARCHIVED}
        with db.begin() as c:  # what the seed made again: demo04 and demo03 would refuse first
            c.execute(sa.text("DELETE FROM demo_tasks"))
            c.execute(sa.text("DELETE FROM demo_connections; DELETE FROM demo_job_runs; DELETE FROM demo_settings"))
        with pytest.raises(Exception, match=f"nothing was changed: {LEADS + ARCHIVED} contacts are not Active"):
            runner.downgrade(URL, DEMO, "demo01_tables")                                       # deny
        assert (await counts(demo))["lead"] == LEADS
        with db.connect() as c:  # demo03_tasks' step undone with it: still at the head
            assert c.execute(sa.text("SELECT version_num FROM alembic_version_demo")).scalar() == runner.head(DEMO)
            assert c.execute(sa.text("SELECT to_regclass('demo_tasks')")).scalar() is not None
    finally:
        db.dispose()
    # The keys the slice added are not given back by the seed (nothing changes by itself, permission-keys.md §4):
    r = await step(http, await get(http, made["id"]), "archive", reason="a test")
    assert r.status_code == 403, r.text                                                        # deny: not yet
    admin = (await http.get("/identity/roles", params={"page_size": 200}, headers=as_("ava"))).json()["items"]
    admin_id = next(x["id"] for x in admin if x["key"] == "admin")
    r = await http.post(f"/identity/roles/{admin_id}/starting-set", json={"reason": "after the upgrade"},
                        headers=as_("ava"))  # the Roles screen's "Apply the starting set"
    assert r.status_code == 200 and r.json()["missing"] == [], r.text
    assert done(await step(http, await get(http, made["id"]), "archive", reason="a test"))     # and Ava has the key


async def test_the_revisions_make_the_tables_the_models_say(demo):
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext
    db = psycopg(URL)
    try:
        with db.connect() as c:
            ctx = MigrationContext.configure(c, opts={"include_object": lambda o, name, kind, *_: kind != "table"
                                                      or name in DEMO.metadata.tables, "compare_type": True})
            assert compare_metadata(ctx, DEMO.metadata) == []
    finally:
        db.dispose()


async def test_the_editor_s_roles_hold_the_new_keys_and_a_key_taken_away_stays_away(http, demo):
    async with demo.session_factory() as s:
        ids = dict((await s.execute(sa.select(Role.key, Role.id))).all())
    keys = {"contacts.status", "contacts.archive"}
    held = {}
    for key, rid in ids.items():
        held[key] = keys & set((await http.get(f"/identity/roles/{rid}/permissions", headers=as_("ava"))).json()["keys"])
    assert {k for k, v in held.items() if v == keys} == {"admin", "contacts_editor", "field_delegate"}
    assert all(not v for k, v in held.items() if k not in ("admin", "contacts_editor", "field_delegate"))
    r = await http.patch(f"/identity/roles/{ids['contacts_editor']}/permissions", json={"remove": ["contacts.archive"]},
                         headers=as_("ava"))
    assert r.status_code == 200, r.text
    await seed(URL)
    now = (await http.get(f"/identity/roles/{ids['contacts_editor']}/permissions", headers=as_("ava"))).json()["keys"]
    assert "contacts.archive" not in now and "contacts.status" in now


async def test_the_workflow_pages_counts_are_of_the_contacts_the_person_sees_and_match_the_filtered_list(http):
    """The Workflow page's numbers: one list read grouped by status, under the person's own rows (Data access)."""
    async def counts(login: str) -> dict[str, int]:
        r = await http.get("/contacts", params={"page_size": 1, "group": "status"}, headers=as_(login))
        assert r.status_code == 200, r.text
        return {g["key"][0]: g["count"] for g in r.json()["groups"]}
    ava, eve = await counts("ava"), await counts("eve")
    assert sum(eve.values()) == 24 < sum(ava.values())                              # deny: East only; admit: everyone's
    for state, n in eve.items():                                                    # a click opens exactly those
        r = await http.get("/contacts", params={"page_size": 1, "filter": f"status:eq:{state}"}, headers=as_("eve"))
        assert r.json()["total"] == n


async def view_rule(demo, condition: dict | None, role: str = "contacts_editor") -> None:
    """The role's View rows of contacts, as its Access tab would leave them (one block)."""
    async with demo.uow_factory(SYSTEM_ACTOR, reason="test") as uow:
        rid = await uow.session.scalar(sa.select(Role.id).where(Role.key == role))
        await uow.session.execute(sa.update(DataRule).where(
            DataRule.role_ref == rid, DataRule.action == "read", DataRule.record_type == "contacts.contact",
            DataRule.revoked_at.is_(None)).values(revoked_at=sa.func.now(), revoked_by_name="test"))
        uow.session.add(DataRule(role_ref=rid, record_type="contacts.contact", action="read",
                                 mode="conditions" if condition else "all", condition=condition, created_by_name="test"))
        await uow.commit()


NOT_ARCHIVED = {"field": "status", "op": "in", "value": ["lead", "active"]}


async def test_the_status_is_a_rule_field_with_its_words(http):
    types = (await http.get("/identity/data-rules/types", headers=as_("ivy"))).json()
    f = next(f for t in types if t["key"] == "contacts.contact" for f in t["fields"] if f["name"] == "status")
    assert (f["label"], f["kind"], f["role"]) == ("Status", "enum", "state")
    assert [(c["value"], c["label"]) for c in f["choices"]] == [("lead", "Lead"), ("active", "Active"), ("archived", "Archived")]


def test_a_rule_field_that_says_the_states_otherwise_is_refused_when_declared():
    states = [State("lead", "Prospect"), *CONTACT_FLOW.states[1:]]
    with pytest.raises(ValueError, match="the rule field 'status' must be an enum of the states"):
        Workflow(Contact, name="bad", states=states, transitions=CONTACT_FLOW.transitions)


async def test_view_rows_by_status_and_the_step_that_leaves_them_says_so_before(http, demo):
    before = await rows(http, "eve")
    assert any(c["status"] == "archived" for c in before)
    await view_rule(demo, {"all": [NOT_ARCHIVED, {"field": "org_unit_id", "op": "under", "value": {"var": "me.org_units"}}]})
    seen = await rows(http, "eve")
    assert {c["status"] for c in seen} == {"lead", "active"}                                     # deny, beside its admit
    hers = next(c for c in seen if c["active"] and c["status"] == "active" and c["owner_name"] is None)
    lead = next((c for c in seen if c["active"] and c["status"] == "lead"), None)
    dry = await many(http, [hers], "archive", dry_run=True)
    assert dry[hers["id"]]["status"] == "done" and dry[hers["id"]]["leaves_sight"] is True
    ava = await many(http, [hers], "archive", "ava", dry_run=True)
    assert ava[hers["id"]]["leaves_sight"] is False                                              # who sees everything
    if lead is not None:
        assert (await many(http, [lead], "activate", dry_run=True))[lead["id"]]["leaves_sight"] is False  # still in sight
    r = await step(http, hers, "archive", "eve", reason="a test")
    assert done(r) and r.json()["results"][0]["leaves_sight"] is True, r.text                    # a warning, not a refusal
    assert (await http.get(f"/contacts/{hers['id']}", headers=as_("eve"))).status_code == 404
    assert (await get(http, hers["id"]))["status"] == "archived"


async def test_edit_rows_by_status_are_judged_by_where_the_contact_stood(http, demo):
    """role="state": Edit while it is Active lets the step out of Active run, and nothing after it."""
    async with demo.uow_factory(SYSTEM_ACTOR, reason="test") as uow:
        rid = await uow.session.scalar(sa.select(Role.id).where(Role.key == "contacts_editor"))
        await uow.session.execute(sa.update(DataRule).where(
            DataRule.role_ref == rid, DataRule.action.in_(["write", ARCHIVE_ACTION]), DataRule.revoked_at.is_(None))
            .values(revoked_at=sa.func.now(), revoked_by_name="test"))
        uow.session.add(DataRule(role_ref=rid, record_type="contacts.contact", action="write", mode="conditions",
                                 condition={"field": "status", "op": "eq", "value": "active"}, created_by_name="test"))
        await uow.commit()
    c = next(c for c in await rows(http, "eve") if c["active"] and c["status"] == "active")
    assert done(await step(http, c, "archive", "eve", reason="a test"))                          # admit
    r = await step(http, await get(http, c["id"]), "reopen", "eve")
    assert r.status_code == 403 and "outside the contacts you may change" in r.text              # deny
