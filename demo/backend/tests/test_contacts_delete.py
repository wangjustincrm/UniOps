"""Deleting a contact for good (base deletion.py, security review #7, option A): the record action "delete" under
`contacts.delete`, in the administrator's starting set (a database made before it gets it through "Apply the
starting set"; then /identity/unheld is empty again) and nobody else's until given. Each refusal beside its admission:
- without the key: 403 for the whole request, naming it;
- with the key, outside the "delete" data rule (Eve's rule says none): skipped, data_rule.delete_denied;
- with the key, something points at it (a task, an attached file, a received file's link): skipped, entity.referenced,
  saying what, in the dry run already;
- a batch: each record on its own (done, skipped, failed side by side), the engine's limit of 500;
- after: the record, its files and its history answer 404, never a 500; the audit row keeps what it was, its phone
  masked when read, for whoever reads every change (audit.read_all)."""
from __future__ import annotations

import sqlalchemy as sa

from uniops_base.actors import SYSTEM_ACTOR
from uniops_base.identity.models import DataRule, Role, User, UserPermission

from demo_app.contacts.models import Contact, ContactFile
from demo_app.db import AuditRecord
from demo_app.files import FileLink, StoredFile
from demo_app.tasks import Task

INTRANET = "10.10.1.5"  # placeholder (scripts/test.sh: NETWORK_ZONES=intranet=10.10.0.0/16)
KEY = "contacts.delete"
PDF = b"%PDF-1.4\n1 0 obj << >> endobj\ntrailer << >>\n%%EOF\n"


def as_(login: str) -> dict[str, str]:
    return {"X-Demo-User": login, "X-Demo-Client-IP": INTRANET}


async def give(demo, login: str) -> None:
    async with demo.uow_factory(SYSTEM_ACTOR, reason="test: the delete key") as uow:
        ref = await uow.session.scalar(sa.select(User.id).where(User.login == login))
        uow.session.add(UserPermission(user_ref=ref, permission_key=KEY))
        await uow.commit()


async def free(demo, n: int = 1, **where) -> list[Contact]:
    """Contacts nothing points at (no task, no file, no link), oldest first."""
    async with demo.uow_factory(SYSTEM_ACTOR) as uow:
        s = uow.session
        pointed = sa.union(sa.select(Task.record_id).where(Task.record_type == "contacts.contact"),
                           sa.select(ContactFile.record_key).where(ContactFile.record_type == "contacts.contact"),
                           sa.select(FileLink.record_key).where(FileLink.record_type == "contacts.contact"))
        q = sa.select(Contact).where(sa.cast(Contact.id, sa.String).not_in(pointed),
                                     *(getattr(Contact, k) == v for k, v in where.items())).order_by(Contact.id)
        return list((await s.execute(q.limit(n))).scalars())


def task(c: Contact, assignee, problem: str = "test") -> Task:
    return Task(kind="contacts.no_owner", record_type="contacts.contact", record_id=str(c.id), problem=problem,
                title="A contact without an owner", assignee_user_id=assignee)


async def delete(http, login: str, rows, *, dry_run: bool = False):
    return await http.post("/contacts/actions/delete", headers=as_(login),
                           json={"ids": {str(c.id): c.version for c in rows}, "dry_run": dry_run})


async def allowed(http, login: str) -> bool:
    meta = (await http.get("/contacts/meta", headers=as_(login))).json()["capabilities"]["actions"]
    return {a["id"]: a["allowed"] for a in meta}["delete"]


async def test_only_the_administrator_holds_the_key_until_it_is_given(http, demo):
    [c] = await free(demo)
    assert await allowed(http, "ava") and await allowed(http, "ivy")  # admit: the administrator's starting set
    for login in ("cam", "ray"):
        assert await allowed(http, login) is False, login
        r = await delete(http, login, [c])
        assert r.status_code == 403 and r.json()["error"]["details"]["permission"] == KEY, (login, r.text)  # deny
    await give(demo, "cam")
    meta = (await http.get("/contacts/meta", headers=as_("cam"))).json()["capabilities"]["actions"]
    assert {a["id"]: a["allowed"] for a in meta}["delete"] is True                                       # admit
    r = await delete(http, "cam", [c])
    assert r.status_code == 200 and r.json()["results"][0]["status"] == "done", r.text


async def test_a_database_made_before_the_key_gets_it_through_the_starting_set(http, demo):
    """As on :5198 before this release: the administrator role was made without contacts.delete, so nobody holds it,
    /identity/unheld names it, and Delete is offered to nobody. Ava applies the starting set: unheld is empty again,
    and Ava and Ivy see Delete; nothing else changes by itself."""
    from uniops_base.identity.models import Role, RolePermission
    admin = await demo_id(demo, Role, Role.key, "admin")
    async with demo.uow_factory(SYSTEM_ACTOR) as uow:
        await uow.session.execute(sa.delete(RolePermission).where(RolePermission.role_ref == admin,
                                                                  RolePermission.permission_key == KEY))
        await uow.commit()
    unheld = (await http.get("/identity/unheld", headers=as_("ava"))).json()
    assert [k["key"] for k in unheld["keys"]] == [KEY], unheld
    assert await allowed(http, "ava") is False                                                            # deny
    r = await http.get(f"/identity/roles/{admin}/starting-set", headers=as_("ava"))
    assert [k["key"] for k in r.json()["missing"]] == [KEY], r.text
    r = await http.post(f"/identity/roles/{admin}/starting-set", json={"reason": "after the release"},
                        headers=as_("ava"))
    assert r.status_code == 200 and r.json()["missing"] == [], r.text
    assert (await http.get("/identity/unheld", headers=as_("ava"))).json()["keys"] == []
    assert await allowed(http, "ava") and await allowed(http, "ivy")                                      # admit
    assert await allowed(http, "cam") is False


async def demo_id(demo, model, column, value) -> int:
    async with demo.session_factory() as s:
        return await s.scalar(sa.select(model.id).where(column == value))


async def test_the_delete_data_rule_refuses_a_holder_outside_it(http, demo):
    """Eve's role says Delete: none. With the key she is still refused, record by record; Cam (no rule) is not."""
    [c] = await free(demo, active=True)
    await give(demo, "eve")
    await give(demo, "cam")
    seen = (await http.get(f"/contacts/{c.id}", headers=as_("eve")))
    if seen.status_code == 404:  # outside Eve's View rows: pick one she sees
        eves = {x["id"] for x in (await http.get("/contacts?page_size=200", headers=as_("eve"))).json()["items"]}
        c = [x for x in await free(demo, 200, active=True) if x.id in eves][0]
    r = await delete(http, "eve", [c])
    row = r.json()["results"][0]
    assert r.status_code == 200 and (row["status"], row["code"]) == ("skipped", "data_rule.delete_denied"), r.text  # deny
    assert (await http.get(f"/contacts/{c.id}", headers=as_("eve"))).status_code == 200                 # still there
    r = await delete(http, "cam", [c])
    assert r.json()["results"][0]["status"] == "done", r.text                                         # admit


async def test_what_points_at_a_contact_stops_its_delete_and_the_dry_run_says_so(http, demo):
    await give(demo, "cam")
    a, b, d, c = await free(demo, 4)
    async with demo.uow_factory(SYSTEM_ACTOR, reason="test: references") as uow:
        uow.session.add(task(a, await uow.session.scalar(sa.select(User.user_id).where(User.login == "cam"))))
        f = StoredFile(direction="IN", origin="CONNECTION", kind="OTHER", status="PROCESSED", remote_name="n.csv",
                       content=b"a,b", has_content=True, sha256="0" * 64)
        uow.session.add(f)
        await uow.session.flush()
        uow.session.add(FileLink(record_type="contacts.contact", record_key=str(d.id), file_id=f.id))
        await uow.commit()
    r = await http.post(f"/contacts/{b.id}/files", files={"file": ("x.pdf", PDF, "application/octet-stream")},
                        headers=as_("cam"))
    assert r.status_code == 201, r.text
    # Cam reads neither tasks nor files: that there are some, never how many; the contact's own files: counted
    for x, words in ((a, "at least one task points at this contact"), (b, "1 attached file points at this contact"),
                     (d, "at least one received file points at this contact")):
        for dry in (True, False):
            row = (await delete(http, "cam", [x], dry_run=dry)).json()["results"][0]
            assert (row["status"], row["code"]) == ("skipped", "entity.referenced"), row               # deny
            assert row["reason"].startswith(words), row
        assert (await http.get(f"/contacts/{x.id}", headers=as_("cam"))).status_code == 200
    row = (await delete(http, "cam", [c], dry_run=True)).json()["results"][0]
    assert row["status"] == "done"                                                                    # admit (dry)
    assert (await http.get(f"/contacts/{c.id}", headers=as_("cam"))).status_code == 200                 # kept nothing


async def test_a_reader_of_tasks_and_files_is_told_how_many_who_is_not_only_that_some_do(http, demo):
    """Review of 151085ac4: a count only of rows the person may read (Ava: tasks.read, files.read); Cam (neither) is
    told that something points at it, never how many."""
    await give(demo, "cam")
    [c] = await free(demo)
    async with demo.uow_factory(SYSTEM_ACTOR, reason="test: references") as uow:
        cam = await uow.session.scalar(sa.select(User.user_id).where(User.login == "cam"))
        uow.session.add_all([task(c, cam, "one"), task(c, cam, "two")])
        f = StoredFile(direction="IN", origin="CONNECTION", kind="OTHER", status="PROCESSED", remote_name="n.csv",
                       content=b"a,b", has_content=True, sha256="1" * 64)
        uow.session.add(f)
        await uow.session.flush()
        uow.session.add(FileLink(record_type="contacts.contact", record_key=str(c.id), file_id=f.id))
        await uow.commit()
    said = {login: (await delete(http, login, [c], dry_run=True)).json()["results"][0]["reason"] for login in ("ava", "cam")}
    assert said["ava"] == "2 tasks and 1 received file point at this contact: it cannot be deleted", said      # admit
    assert said["cam"] == "at least one task and at least one received file point at this contact: it cannot be deleted", said      # deny
    assert not any(ch.isdigit() for ch in said["cam"]), said


async def test_a_mixed_batch_goes_record_by_record_and_the_engines_limit_holds(http, demo):
    await give(demo, "cam")
    a, b, gone = await free(demo, 3)
    async with demo.uow_factory(SYSTEM_ACTOR, reason="test: references") as uow:
        uow.session.add(task(b, await uow.session.scalar(sa.select(User.user_id).where(User.login == "cam"))))
        await uow.commit()
    assert (await delete(http, "cam", [gone])).json()["counts"]["done"] == 1
    r = await delete(http, "cam", [a, b, gone])
    by = {x["id"]: (x["status"], x["code"]) for x in r.json()["results"]}
    assert by == {a.id: ("done", None), b.id: ("skipped", "entity.referenced"), gone.id: ("failed", "entity.not_found")}, by
    assert (await http.get(f"/contacts/{a.id}", headers=as_("cam"))).status_code == 404               # a went
    assert (await http.get(f"/contacts/{b.id}", headers=as_("cam"))).status_code == 200               # b stayed
    r = await http.post("/contacts/actions/delete", headers=as_("cam"), json={"ids": {str(i): 1 for i in range(1, 502)}})
    assert r.status_code == 422 and r.json()["error"]["code"] == "action.too_many", r.text


async def test_after_a_delete_its_pages_answer_not_found_and_the_audit_keeps_it_masked(http, demo):
    await give(demo, "cam")
    [c] = [x for x in await free(demo, 50) if x.phone][:1]
    assert (await delete(http, "cam", [c])).json()["results"][0]["status"] == "done"
    for url in (f"/contacts/{c.id}", f"/contacts/{c.id}/files", f"/contacts/{c.id}/audit", f"/contacts/{c.id}/allowed"):
        r = await http.get(url, headers=as_("cam"))
        assert r.status_code == 404 and r.json()["error"]["code"] == "entity.not_found", (url, r.status_code, r.text)
    async with demo.uow_factory(SYSTEM_ACTOR) as uow:
        row = (await uow.session.execute(sa.select(AuditRecord).where(
            AuditRecord.entity == "contacts", AuditRecord.entity_id == str(c.id), AuditRecord.action == "delete"))).scalar_one()
    assert row.reason == "delete" and row.before["name"] == c.name and row.after is None
    # the trail of a record nobody sees any more: whoever reads every change (Ada, audit.read_all), its phone masked;
    # whoever reads the changes of the records they see now (Ava, audit.read) no longer (audit_log.Reader, §3.5)
    r = await http.get(f"/audit-changes/{row.id}", headers=as_("ada"))
    assert r.status_code == 200, r.text
    shown = r.json()
    assert c.name in str(shown) and c.phone not in str(shown), shown                                   # masked when read
    assert (await http.get(f"/audit-changes/{row.id}", headers=as_("ava"))).status_code == 404



async def test_a_count_says_a_number_only_when_the_data_rules_show_every_one(http, demo):
    """Review item 5: Ava holds tasks.read, but her role's task rule shows only urgent tasks. Two tasks point at the
    contact, one urgent: she sees one, so she is told only that some do; once both are urgent, how many."""
    [c] = await free(demo)
    async with demo.uow_factory(SYSTEM_ACTOR, reason="test: references") as uow:
        s = uow.session
        cam = await s.scalar(sa.select(User.user_id).where(User.login == "cam"))
        one, two = task(c, cam, "one"), task(c, cam, "two")
        one.priority = "urgent"
        s.add_all([one, two])
        admin = await s.scalar(sa.select(Role.id).where(Role.key == "admin"))
        await s.execute(sa.update(DataRule).where(
            DataRule.role_ref == admin, DataRule.record_type == "tasks.task", DataRule.action == "read",
            DataRule.revoked_at.is_(None)).values(revoked_at=sa.func.now(), revoked_by_name="test"))
        s.add(DataRule(role_ref=admin, record_type="tasks.task", action="read", mode="conditions",
                       condition={"field": "priority", "op": "eq", "value": "urgent"}, created_by_name="test"))
        await uow.commit()

    async def said() -> str:
        return (await delete(http, "ava", [c], dry_run=True)).json()["results"][0]["reason"]
    assert (await said()).startswith("at least one task points at this contact"), await said()        # deny: 1 of 2
    async with demo.uow_factory(SYSTEM_ACTOR, reason="test: both urgent") as uow:
        await uow.session.execute(sa.update(Task).where(Task.record_id == str(c.id)).values(priority="urgent"))
        await uow.commit()
    assert (await said()).startswith("2 tasks point at this contact"), await said()                   # admit
