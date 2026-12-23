"""Tasks in the demo (docs/design/tasks.md §7): a contact without an owner asks the Contacts manager (Cam) to give it one;
setting an owner, archiving or disabling it closes the task; the seed opens them for the contacts it left nobody's.
My tasks for everyone, All tasks for tasks.read (Ava), Set owner for contacts.manage."""
from __future__ import annotations

import sqlalchemy as sa

from uniops_base.actors import SYSTEM_ACTOR
from uniops_base.identity import User

from demo_app.contacts.models import Contact
from demo_app.contacts.tasks import NO_OWNER
from demo_app.seed import seed_tasks
from demo_app.tasks import Task

INTRANET = "10.10.1.5"  # placeholder (scripts/test.sh: NETWORK_ZONES=intranet=10.10.0.0/16)


def as_(login: str) -> dict[str, str]:
    return {"X-Demo-User": login, "X-Demo-Client-IP": INTRANET}


async def nobodys(demo) -> set[str]:
    """The contacts that need an owner now (Lead or Active, enabled, no owner), by id."""
    async with demo.uow_factory(SYSTEM_ACTOR) as uow:
        ids = (await uow.session.execute(sa.select(Contact.id).where(Contact.owner_id.is_(None), Contact.active,
                                                           Contact.status.in_(("lead", "active"))))).scalars()
        return {str(i) for i in ids}


async def mine(http, login: str) -> dict:
    r = await http.get("/my-tasks", headers=as_(login))
    assert r.status_code == 200, r.text
    return r.json()


async def open_ids(http, login: str = "cam") -> set[str]:
    return {t["record_id"] for t in (await mine(http, login))["open"] if t["kind"] == NO_OWNER.key}


async def contact(http, cid: str) -> dict:
    r = await http.get(f"/contacts/{cid}", headers=as_("ava"))
    assert r.status_code == 200, r.text
    return r.json()


async def act(http, name: str, c: dict, login: str = "ava", **body):
    return await http.post(f"/contacts/actions/{name}", headers=as_(login),
                           json={"ids": {str(c["id"]): c["version"]}, "input": {}, **body})


def done(r) -> bool:
    return r.status_code == 200 and [x["status"] for x in r.json()["results"]] == ["done"]


async def user_id(demo, login: str) -> str:
    async with demo.uow_factory(SYSTEM_ACTOR) as uow:
        return str(await uow.session.scalar(sa.select(User.user_id).where(User.login == login)))


async def test_the_seed_gives_the_contacts_manager_one_task_per_contact_without_an_owner(http, demo):
    want = await nobodys(demo)
    assert len(want) > 5
    assert await open_ids(http) == want                                     # admit: the role's holder, each one once
    m = await mine(http, "cam")
    assert m["closed"] == []                                                # the seed closed nothing it opened
    t = m["open"][0]
    assert (t["title"], t["assignee"], t["done_by"], t["can_done"]) == (
        "Give this contact an owner", "Contacts manager", "code", False)
    assert t["record"]["open"] is True and t["record"]["type"] == "contacts.contact"
    for login in ("ray", "nia", "eve"):                                     # deny: not theirs
        assert await open_ids(http, login) == set()
    assert await seed_tasks(demo) == 0                                      # run again: nothing new


async def test_all_tasks_is_for_tasks_read(http, demo):
    r = await http.get("/tasks", params={"page_size": 200}, headers=as_("ava"))
    assert r.status_code == 200, r.text                                     # admit: the administrator
    assert {i["record_id"] for i in r.json()["items"]} == await nobodys(demo)
    for login in ("cam", "ray", "nia"):                                     # deny: no tasks.read
        assert (await http.get("/tasks", headers=as_(login))).status_code == 403


async def test_setting_an_owner_closes_the_task_and_taking_it_away_opens_a_new_one(http, demo):
    cid = sorted(await open_ids(http), key=int)[0]
    c = await contact(http, cid)
    tom = await user_id(demo, "tom")
    r = await act(http, "set_owner", c, login="ray", input={"owner_id": tom})
    assert r.status_code == 403                                             # deny: a reader may not
    assert done(await act(http, "set_owner", c, login="cam", input={"owner_id": tom}))  # admit: the manager
    assert cid not in await open_ids(http)
    closed = [t for t in (await mine(http, "cam"))["closed"] if t["record_id"] == cid]
    assert closed and closed[0]["state"] == "done" and closed[0]["closed_by_name"] is None  # by the code: fixed
    assert (await contact(http, cid))["owner_name"] == "Tom Toronto"
    c = await contact(http, cid)
    assert done(await act(http, "set_owner", c, login="cam", input={"owner_id": None}))
    assert cid in await open_ids(http)                                      # nobody's again: a new task
    async with demo.uow_factory(SYSTEM_ACTOR) as uow:
        states = sorted((await uow.session.execute(sa.select(Task.state).where(Task.record_id == cid))).scalars())
    assert states == ["done", "open"]


async def test_an_inactive_person_cannot_be_the_owner(http, demo):
    cid = sorted(await open_ids(http), key=int)[0]
    async with demo.uow_factory(SYSTEM_ACTOR) as uow:
        await uow.session.execute(sa.update(User).where(User.login == "nia").values(active=False))
        await uow.commit()
    r = await act(http, "set_owner", await contact(http, cid), login="cam", input={"owner_id": await user_id(demo, "nia")})
    assert r.status_code == 200 and r.json()["results"][0]["status"] != "done", r.text
    assert cid in await open_ids(http)


async def test_archiving_or_disabling_closes_it_and_another_change_keeps_its_due_date(http, demo):
    first, second, third = sorted(await open_ids(http), key=int)[:3]
    c = await contact(http, first)
    step = "archive"
    assert done(await act(http, step, c, reason="moved abroad"))
    assert first not in await open_ids(http)
    c = await contact(http, second)
    r = await http.put(f"/contacts/{second}?version={c['version']}", json={"active": False}, headers=as_("ava"))
    assert r.status_code == 200, r.text
    assert second not in await open_ids(http)
    # a manager's due date stays through a change of anything else (the phone, the status)
    t = next(t for t in (await mine(http, "cam"))["open"] if t["record_id"] == third)
    r = await http.post(f"/tasks/{t['id']}/due", json={"due_on": "2027-03-01", "version": t["version"]},
                        headers=as_("ava"))
    assert r.status_code == 200, r.text
    c = await contact(http, third)
    r = await http.put(f"/contacts/{third}?version={c['version']}", json={"phone": "555-000-0000"}, headers=as_("ava"))
    assert r.status_code == 200, r.text
    t = next(t for t in (await mine(http, "cam"))["open"] if t["record_id"] == third)
    assert t["due_on"] == "2027-03-01"


async def test_a_new_contact_without_an_owner_asks_for_one(http):
    r = await http.post("/contacts", json={"name": "Nell New", "email": "nell@example.com"}, headers=as_("ava"))
    assert r.status_code == 201, r.text
    assert str(r.json()["id"]) in await open_ids(http)


async def test_whom_a_contact_may_be_given_to_is_for_who_changes_contacts(http):
    r = await http.get("/contact-owners", params={"q": "to"}, headers=as_("cam"))
    assert r.status_code == 200, r.text                                     # admit
    assert "Tom Toronto" in [p["name"] for p in r.json()]
    assert (await http.get("/contact-owners", headers=as_("ray"))).status_code == 403  # deny: a reader


async def test_the_migration_s_downgrade_refuses_while_a_task_is_there(http, demo):
    import os
    import pytest
    from uniops_base.migrations import runner
    from demo_app.migrations import DEMO
    url = os.environ["DEMO_DATABASE_URL"]
    db = sa.create_engine(runner.sync_url(url))
    try:
        with db.begin() as c:  # demo04_connections (later) would refuse first: its seeded rows go
            c.execute(sa.text("DELETE FROM demo_connections; DELETE FROM demo_job_runs; DELETE FROM demo_settings"))
        with pytest.raises(Exception, match="nothing was changed: rows in demo_tasks"):  # deny: tasks there
            runner.downgrade(url, DEMO, "demo02_contact_status")
        with db.begin() as c:
            c.execute(sa.text("DELETE FROM demo_tasks"))
        runner.downgrade(url, DEMO, "demo02_contact_status")                            # admit: empty
        with db.connect() as c:
            assert c.execute(sa.text("SELECT to_regclass('demo_tasks')")).scalar() is None
        runner.migrate(url, (DEMO,))
        with db.connect() as c:
            assert c.execute(sa.text("SELECT version_num FROM alembic_version_demo")).scalar() == runner.head(DEMO)
    finally:
        db.dispose()


async def test_all_tasks_keeps_saved_views_for_who_reads_it(http):
    r = await http.post("/views", json={"resource": "tasks", "name": "Mine to check",
                                         "state": {"version": 1, "filters": [{"field": "state", "op": "eq", "value": "open"}]}},
                        headers=as_("ava"))
    assert r.status_code in (200, 201), r.text                              # admit: tasks.read
    assert [v["name"] for v in (await http.get("/views", params={"resource": "tasks"}, headers=as_("ava"))).json()] == [
        "Mine to check"]
    assert (await http.get("/views", params={"resource": "tasks"}, headers=as_("cam"))).status_code == 403  # deny
    meta = (await http.get("/tasks/meta", headers=as_("ava"))).json()
    assert [v["key"] for v in meta["views"]] == ["open", "overdue", "inactive", "closed", "all"]
