"""The audit log in the demo (audit-log note slices 1–2): the request log is saved to demo_audit_logs, the Requests list
is the Auditor's (Ada; not the administrator's silently: Q2), the Changes tab follows the reader's own rows (the demo's
data rules) and fields (Phone hidden from a contacts reader), and the three audit tables are append-only."""
from __future__ import annotations

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import DBAPIError

from uniops_base.actors import SYSTEM_ACTOR
from uniops_base.identity import User
from uniops_base.identity.models import UserPermission

from demo_app.contacts.models import Contact
from demo_app.db import AuditRecord, DemoAuditLog
from demo_app.seed import ARCHIVED

INTRANET = "10.10.1.5"  # placeholder (scripts/test.sh: NETWORK_ZONES=intranet=10.10.0.0/16)


def as_(login: str) -> dict[str, str]:
    return {"X-Demo-User": login, "X-Demo-Client-IP": INTRANET}


async def test_a_write_is_in_the_request_log_and_only_the_auditor_reads_it(http, demo):
    r = await http.post("/contacts", json={"name": "Zed Zulu", "email": "zed@example.com"}, headers=as_("ava"))
    assert r.status_code == 201, r.text
    async with demo.session_factory() as s:
        row = (await s.execute(sa.select(DemoAuditLog).where(DemoAuditLog.http_method == "POST"))).scalar_one()
        changes = (await s.execute(sa.select(AuditRecord.entity).where(AuditRecord.audit_log_id == row.id)
                                   .order_by(AuditRecord.id))).scalars().all()
    # the contact, and the task it opens (nobody owns it: contacts/tasks.py), in the same request
    assert (row.user_name, row.route, row.http_status, row.entity_changes) == ("Ava Admin", "/api/v1/contacts", 201, 2)
    assert changes == ["contacts", "demo_tasks"]
    for login in ("ava", "ray"):  # deny: the administrator does not hold it (Q2), nor a reader
        assert (await http.get("/audit-logs", headers=as_(login))).status_code == 403, login
    r = await http.get("/audit-logs", headers=as_("ada"))  # admit: the Auditor
    assert r.status_code == 200  # the write, and the two refused reads above (a failure is always saved)
    assert [(i["user_name"], i["http_status"]) for i in r.json()["items"]] == [
        ("Ray Reader", 403), ("Ava Admin", 403), ("Ava Admin", 201)]
    body = (await http.get(f"/audit-logs/{row.id}/detail", headers=as_("ada"))).json()
    assert [(c["entity"], c["action"]) for c in body["changes"]] == [("contacts", "create"), ("demo_tasks", "create")]


async def contact(http, login: str, cid: int) -> dict:
    r = await http.get(f"/contacts/{cid}", headers=as_(login))
    assert r.status_code == 200, r.text
    return r.json()


async def test_the_changes_tab_follows_the_readers_rows_and_fields(http, demo):
    async with demo.uow_factory(SYSTEM_ACTOR) as uow:
        s = uow.session
        ray = await s.scalar(sa.select(User).where(User.login == "ray"))
        mine = await s.scalar(sa.select(Contact.id).where(Contact.owner_id == ray.user_id).order_by(Contact.id))
        # nobody's and filed nowhere: outside Ray's "own rows, or my unit and below"
        other = await s.scalar(sa.select(Contact.id).where(Contact.owner_id.is_(None), Contact.org_unit_id.is_(None))
                               .order_by(Contact.id))
        s.add(UserPermission(user_ref=ray.id, permission_key="audit.read"))  # the tab, for this test only
        await uow.commit()
    for cid in (mine, other):
        c = await contact(http, "ava", cid)
        r = await http.put(f"/contacts/{cid}?version={c['version']}", headers=as_("ava"),
                           json={"city": "Whitehorse", "phone": "416-555-0199"})
        assert r.status_code == 200, r.text

    async def updates(login: str) -> list[dict]:
        r = await http.get("/audit-changes", params={"filter": "action:eq:update", "page_size": 100},
                           headers=as_(login))
        assert r.status_code == 200, r.text
        return [i for i in r.json()["items"] if i["entity"] == "contacts" and i["user_name"] != "SYSTEM"]

    rows = await updates("ray")  # deny: the contact outside his rows; admit: his own, linked, by its name
    assert [(i["entity_id"], i["record"], i["record_state"]) for i in rows] == [
        (str(mine), {"type": "contacts.contact", "key": mine}, "open")]
    assert rows[0]["record_title"] == (await contact(http, "ray", mine))["name"]
    entry = (await http.get(f"/audit-changes/{rows[0]['id']}", headers=as_("ray"))).json()
    assert "phone" not in entry["after"] and entry["withheld"] == 1 and entry["after"]["city"] == "Whitehorse"  # hidden
    rows = await updates("ava")  # admit: the administrator reads every contact, Phone included
    assert sorted(int(i["entity_id"]) for i in rows) == sorted([mine, other])
    entry = (await http.get(f"/audit-changes/{rows[0]['id']}", headers=as_("ava"))).json()
    assert "phone" in entry["after"] and entry["withheld"] == 0
    other_change = next(i["id"] for i in rows if i["entity_id"] == str(other))
    assert (await http.get(f"/audit-changes/{other_change}", headers=as_("ray"))).status_code == 404  # not his row
    # audit.read_all without contacts.read: every change, never linked, and named by its id (none of the contacts is in
    # her rows, so their current name is not hers to read)
    rows = await updates("ada")
    assert {(i["record"], i["record_state"], i["record_title"]) for i in rows} == {
        (None, "no_access", f"#{mine}"), (None, "no_access", f"#{other}")}
    async with demo.uow_factory(SYSTEM_ACTOR) as uow:  # Ray with every change: the other contact is outside his rows
        uow.session.add(UserPermission(user_ref=ray.id, permission_key="audit.read_all"))
        await uow.commit()
    states = {i["entity_id"]: (i["record_state"], i["record"] is not None) for i in await updates("ray")}
    assert states == {str(mine): ("open", True), str(other): ("not_visible", False)}
    # the export (Q5): the Auditor's; the administrator may read the changes, not export them
    assert (await http.get("/audit-changes/export.csv", headers=as_("ava"))).status_code == 403
    r = await http.get("/audit-changes/export.csv", params={"filter": "action:eq:update"}, headers=as_("ada"))
    assert r.status_code == 200 and r.text.count("Whitehorse") == 0 and r.text.count("Contact,") == 2 + ARCHIVED  # the seed's too
    for login in ("nia", "tom"):  # deny: no audit.read (Tom reads contacts, nothing of the audit log)
        assert (await http.get("/audit-changes", headers=as_(login))).status_code == 403, login


@pytest.mark.parametrize("statement", ["UPDATE demo_audit SET reason = 'x'", "DELETE FROM demo_audit_logs",
                                       "TRUNCATE demo_audit_log_actions"])
async def test_the_audit_tables_are_append_only(http, demo, statement):
    await http.post("/contacts", json={"name": "Zed Zulu"}, headers=as_("ava"))
    with pytest.raises(DBAPIError, match="append-only"):
        async with demo.engine.begin() as c:
            await c.execute(sa.text(statement))
    async with demo.engine.begin() as c:  # admit: a recorded break-glass lets this transaction through
        await c.execute(sa.text("SELECT demo_break_glass('a test', 'test.sh')"))
        await c.execute(sa.text(statement))


# ── the Security tab (audit.security.read: the Auditor's alone) ───────────────────────────────────────────────────────
async def test_the_security_tab_is_the_auditors_and_filters_by_level_action_person_and_time(http, demo):
    assert (await http.get("/identity/users", headers=as_("ray"))).status_code == 403  # a refusal to read
    for login in ("ava", "ray"):  # deny: the administrator holds audit.read but not this key
        assert (await http.get("/audit-security", headers=as_(login))).status_code == 403, login
    r = await http.get("/audit-security", headers=as_("ada"))  # admit
    assert r.status_code == 200, r.text
    refusals = [x for x in r.json()["items"] if x["action"] == "permission_denied"]
    assert any(x["user_name"] == "Ray Reader" and x["permission"] == "identity.users.read" for x in refusals)
    assert all(set(x) >= {"at", "level", "text", "detail"} for x in r.json()["items"])
    for f, ok in (("level:eq:WARNING", lambda x: x["level"] == "WARNING"),
                  ("action:eq:permission_denied", lambda x: x["action"] == "permission_denied"),
                  ("user_name:eq:Ray Reader", lambda x: x["user_name"] == "Ray Reader")):
        items = (await http.get("/audit-security", params={"filter": f}, headers=as_("ada"))).json()["items"]
        assert items and all(ok(x) for x in items), f
    later = (await http.get("/audit-security", params={"filter": "at:gte:2999-01-01T00:00:00Z"},
                            headers=as_("ada"))).json()
    assert later["items"] == []  # nothing from the future: the time filter applies
    meta = (await http.get("/audit-security/meta", headers=as_("ada"))).json()
    assert {f["name"] for f in meta["fields"]} >= {"at", "level", "action", "user_name"}


async def test_a_requests_parameters_are_withheld_when_the_reader_cannot_see_what_it_changed(http, demo):
    """The body carries the values its changes hold: when the reader may not see a change of the request (here a
    sign-in account linked: identity's table, all-changes readers only), its parameters are left out and the detail
    says why; a reader who sees every change gets them."""
    async with demo.uow_factory(SYSTEM_ACTOR) as uow:
        s = uow.session
        ray = await s.scalar(sa.select(User).where(User.login == "ray"))
        nia = await s.scalar(sa.select(User.id).where(User.login == "nia"))
        for key in ("audit.read", "audit.requests.read"):  # the request log, without every change: this test only
            s.add(UserPermission(user_ref=ray.id, permission_key=key))
        await uow.commit()
    r = await http.post(f"/identity/users/{nia}/sign-in-accounts", headers=as_("ava"),
                        json={"issuer": "https://idp.example/dex", "subject": "nia-secret-subject", "reason": "test"})
    assert r.status_code == 200, r.text
    async with demo.session_factory() as s:
        log_id = await s.scalar(sa.select(DemoAuditLog.id).where(DemoAuditLog.http_method == "POST",
                                                                 DemoAuditLog.url.like("%sign-in-accounts%")))
    url = f"/audit-logs/{log_id}/detail"
    ray_sees = (await http.get(url, headers=as_("ray"))).json()  # deny: a change he may not see
    assert ray_sees["changes_hidden"] >= 1 and ray_sees["actions"], ray_sees
    assert all(a["parameters"] is None for a in ray_sees["actions"]) and "nia-secret-subject" not in str(ray_sees)
    assert ray_sees["parameters_withheld"].startswith("Parameters withheld: you cannot see")
    ada_sees = (await http.get(url, headers=as_("ada"))).json()  # admit: the Auditor sees every change
    assert ada_sees["changes_hidden"] == 0 and ada_sees["parameters_withheld"] is None
    assert "nia-secret-subject" in str([a["parameters"] for a in ada_sees["actions"]])
