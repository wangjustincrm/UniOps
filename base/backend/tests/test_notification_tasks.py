"""A notification rule's "Open a task" (docs/design/tasks.md §5, slice 2): one person, role or person the record names;
the title is the event's subject line (values declared safe for a subject), never another value of the record; one
open task per rule step and record; written only if the commit holds; never counted as a mail; the history says who it
is for (channel TASK); Try and the rule's sentence say it; an application without the tasks module neither offers nor
takes it. Each refusal has its admission beside it."""
from __future__ import annotations

from datetime import timedelta

import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import update

from uniops_base.actors import SYSTEM_ACTOR
from uniops_base.app import BaseApp, ModuleDef
from uniops_base.clock import clock
from uniops_base.audit_log import audit_log_module
from uniops_base.email import FakeEmail, guarded, internal_only
from uniops_base.guard import GuardedGateway
from uniops_base.identity.models import User
from uniops_base.notifications import notifications_module
from uniops_base.notifications.models import FAILED, SENT, TASK
from uniops_base.tasks import OPEN, URGENT, Tasks, tasks_module
from tests import test_data_rules as dr
from tests import test_notifications as tn
from tests import test_tasks as tt
from tests.test_identity import identity_tables  # noqa: F401 — the fixture

P, who, RULES, CLOSED = dr.P, dr.who, tn.RULES, tn.CLOSED


def build(*, with_tasks: bool = True, mails_per_commit: int = 20) -> BaseApp:
    holder: dict[str, BaseApp] = {}
    email, switches = FakeEmail(), tn.Switches()

    async def current_actor(x_login: str = dr.Header(default="")):
        async with holder["app"].session_factory() as s:
            return await dr.identity.principal_by_login(s, x_login)

    gate = GuardedGateway(email, settings=switches, guarded=guarded("EXTERNAL", "INTERNAL"),
                          allow=internal_only(switches))
    app = BaseApp(name="ntt", database_url=dr.ASYNC_URL, audit_model=dr.AuditRow, actor=current_actor,
                  grants=dr.identity.grants, network=dr.NETWORK, environ={},
                  modules=[dr.identity.MODULE,
                           ModuleDef(name="led", permissions=dr.Keys(), services=(dr.LedgerService,),
                                     notification_events=(CLOSED, tn.MADE)),
                           audit_log_module(log_model=tn.NtLog, action_model=tn.NtAction, change_model=dr.AuditRow),
                           notifications_module(rule_model=tn.RuleRow, record_model=tn.HistoryRow, email=gate,
                                                internal_domains=lambda: switches.internal_email_domains,
                                                public_url="https://app.example/", title="Demo", backoff=(0, 0),
                                                mails_per_commit=mails_per_commit),
                           *([tasks_module(task_model=tt.Task)] if with_tasks else [])])
    holder["app"] = app
    app.mail, app.switches = email, switches
    return app


async def running(a: BaseApp):
    async with a.engine.begin() as c:
        await c.run_sync(lambda sc: tt.TBase.metadata.drop_all(sc))
        await c.run_sync(lambda sc: tt.TBase.metadata.create_all(sc))
    async for x in tn.running(a):
        yield x


@pytest_asyncio.fixture
async def app(identity_tables, clean):  # noqa: F811
    async for a in running(build()):
        yield a


@pytest_asyncio.fixture
async def http(app):
    async with AsyncClient(transport=ASGITransport(app=app.create(), raise_app_exceptions=False),
                           base_url="http://t") as c:
        yield c


def task(app, id: str = "s1", *, users=(), roles=(), record=(), due_days=None, urgent=False, next=None) -> dict:
    return {"id": id, "kind": "action", "action": "task", "next": next, "config": {
        "users": [str(app.users.get(u, u)) for u in users], "roles": [app.roles[r] for r in roles],
        "record": list(record), "due_days": due_days, "urgent": urgent}}


async def tasks(app) -> list:
    return await tt.tasks(app)


async def test_a_rule_opens_a_task_for_the_record_s_person_with_the_subject_as_title(app, http):
    r = await tn.rule(http, app, name="Owner's task", steps=task(app, record=["owner_id"], due_days=2, urgent=True))
    await tn.close(app)  # Toronto rent, owned by ray
    (t,) = await tasks(app)
    rid = app.ids["Toronto rent"]
    assert (t.kind, t.state, t.assignee_user_id, t.priority) == ("notify.led.ledger.closed", OPEN, app.users["ray"],
                                                                 URGENT)
    assert t.title == f"Ledger {rid} was closed" and "Toronto" not in t.title  # the subject's safe values only
    assert t.due_on == clock().today() + timedelta(days=2) and (t.rule_id, t.rule_step) == (r["id"], "s1")
    assert t.problem == f"notify.led.ledger.closed:led.ledger:{rid}:rule{r['id']}:s1"
    assert app.mail.sent == []  # a task is not a mail
    (h,) = await tn.history(app)
    assert (h.channel, h.status, h.people, h.subject, h.step_id) == (TASK, SENT, "Ray Reader", t.title, "s1")
    assert h.detail == f"Task #{t.id} opened"  # written once the task was
    mine = (await http.get(f"{P}/my-tasks", headers=who("ray"))).json()["open"]
    assert [(m["title"], m["kind_label"], m["can_done"]) for m in mine] == [(t.title, "Ledger closed", True)]
    assert (await http.get(f"{P}/my-tasks", headers=who("wes"))).json()["open"] == []  # not wes's


async def test_the_same_rule_on_the_same_record_keeps_one_open_task_and_two_steps_make_two(app, http):
    await tn.rule(http, app, steps=task(app, record=["owner_id"], next=task(app, "s2", roles=["writer"])))
    await tn.close(app)
    await tn.close(app, status="open")
    await tn.close(app)  # closed again: the open tasks are refreshed, not doubled
    rows = await tasks(app)
    assert sorted((r.rule_step, r.assignee_user_id, r.assignee_role_id) for r in rows) == [
        ("s1", app.users["ray"], None), ("s2", None, app.roles["writer"])]
    assert {h.people for h in await tn.history(app)} == {"Ray Reader", "Writer"}


async def test_a_rolled_back_change_opens_no_task(app, http):
    await tn.rule(http, app, steps=task(app, users=["wes"]))
    await tn.close(app, commit=False)
    assert await tasks(app) == [] and await tn.history(app) == []
    await tn.close(app)  # admit
    assert [t.assignee_user_id for t in await tasks(app)] == [app.users["wes"]]


async def test_nobody_to_give_it_to_opens_nothing_and_says_so(app, http):
    await tn.rule(http, app, steps=task(app, record=["owner_id"]))
    await tn.close(app, "Ottawa")  # no owner
    assert await tasks(app) == []
    (h,) = await tn.history(app)
    assert h.channel == TASK and h.status == "NO_RECIPIENT" and "nobody to give it to" in h.detail


async def test_tasks_are_never_capped_like_mails(identity_tables, clean):  # noqa: F811
    async for a in running(build(mails_per_commit=1)):
        async with AsyncClient(transport=ASGITransport(app=a.create(), raise_app_exceptions=False),
                               base_url="http://t") as http:
            await tn.rule(http, a, steps=task(a, roles=["writer"]))
        async with a.uow_factory(tn.Actor(a.users["ava"], "ava")) as uow:
            with dr.df.integrity(uow.session, "the test writes any row"):
                for name in ("Toronto rent", "Ottawa", "East one"):
                    (await uow.session.get(dr.Ledger, a.ids[name])).status = "done"
            await uow.commit()
        await tn.settle(a)
        assert len(await tasks(a)) == 3
        assert [h.channel for h in await tn.history(a)] == [TASK] * 3  # no closing mail "and 2 more"


async def test_a_task_step_names_one_assignee_and_needs_no_address(app, http):
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        await uow.session.execute(update(User).where(User.login == "nia").values(email=None))
        await uow.commit()
    bad = await http.post(RULES, json={"event": CLOSED.key, "name": "Two", "steps": task(app, users=["wes"],
                                                                                         roles=["writer"])},
                          headers=who("ava"))
    assert bad.status_code == 422 and "a task goes to one person, one role" in bad.text
    bad = await http.post(RULES, json={"event": CLOSED.key, "name": "Mgr", "steps": task(
        app, record=["owner_id:managers"])}, headers=who("ava"))
    assert bad.status_code == 422 and "not their managers" in bad.text
    bad = await http.post(RULES, json={"event": CLOSED.key, "name": "None", "steps": task(app)}, headers=who("ava"))
    assert bad.status_code == 422
    mail = await http.post(RULES, json={"event": CLOSED.key, "name": "Mail", "steps": tn.mail(app, users=["nia"])},
                           headers=who("ava"))
    assert mail.status_code == 422 and "has no e-mail address" in mail.text  # a mail needs one…
    ok = await tn.rule(http, app, name="Nia", steps=task(app, users=["nia"], due_days=0))  # …a task does not
    assert "open a task for Nia Nobody, due today" in ok["sentence"]


async def test_try_says_who_would_get_the_task_and_opens_nothing(app, http):
    r = await tn.rule(http, app, steps=task(app, record=["owner_id"], next=task(app, "s2", roles=["writer"])))
    got = await http.get(f"{RULES}/{r['id']}/try", params={"record": app.ids["Toronto rent"]}, headers=who("ava"))
    assert got.status_code == 200, got.text
    body = got.json()
    assert [(s["action"], s["people"]) for s in body["path"]] == [
        ("task", ["Ray Reader (owner)"]), ("task", ["everyone with the role Writer"])]
    assert "2 tasks opened" in body["summary"] and "Nothing was sent or opened" in body["summary"]
    assert await tasks(app) == []


async def test_without_the_tasks_module_a_rule_neither_offers_nor_takes_a_task(identity_tables, clean):  # noqa: F811
    async for a in running(build(with_tasks=False)):
        async with AsyncClient(transport=ASGITransport(app=a.create(), raise_app_exceptions=False),
                               base_url="http://t") as http:
            keys = [x["key"] for x in (await http.get(f"{RULES}/options", headers=who("ava"))).json()["actions"]]
            assert keys == ["email"]
            r = await http.post(RULES, json={"event": CLOSED.key, "name": "T", "steps": task(a, users=["wes"])},
                                headers=who("ava"))
            assert r.status_code == 422 and "no task list" in r.text
            await tn.rule(http, a, steps=tn.mail(a, users=["wes"]))  # admit: a mail still is


async def test_the_options_offer_a_task_with_the_tasks_module(app, http):
    keys = [x["key"] for x in (await http.get(f"{RULES}/options", headers=who("ava"))).json()["actions"]]
    assert keys == ["email", "task"]


async def test_a_task_that_cannot_be_written_is_failed_in_the_history_and_the_change_is_kept(app, http, monkeypatch):
    async def broken(self, uow, o, rule):
        raise RuntimeError("secret words of the record")
    monkeypatch.setattr(Tasks, "_write", broken)
    await tn.rule(http, app, steps=task(app, users=["wes"]))
    await tn.close(app)
    assert await tasks(app) == []
    (h,) = await tn.history(app)
    assert (h.channel, h.status, h.detail) == (TASK, FAILED, "The task could not be opened (RuntimeError)")
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        with dr.df.integrity(uow.session, "the test reads any row"):
            assert (await uow.session.get(dr.Ledger, app.ids["Toronto rent"])).status == "done"  # the change held


async def test_a_test_of_a_rule_that_only_opens_tasks_sends_nothing_and_says_why(app, http):
    only = await tn.rule(http, app, name="Only", steps=task(app, users=["wes"]))
    r = await http.post(f"{RULES}/{only['id']}/test", headers=who("ava"))
    assert r.status_code == 409 and r.json()["error"]["code"] == "notification.test_tasks_only"
    assert "Use Try to see who would get the task" in r.json()["error"]["message"]
    await tn.settle(app)
    assert app.mail.sent == [] and await tasks(app) == []
    both = await tn.rule(http, app, name="Both", steps=tn.mail(app, users=["ray"], next=task(app, "s2", users=["wes"])))
    r = await http.post(f"{RULES}/{both['id']}/test", headers=who("ava"))
    assert r.status_code == 204, r.text
    await tn.settle(app)
    (m,) = app.mail.sent  # the mail is tested, to the asker only…
    assert m.to == ("ava@co.example",) and "This rule also opens tasks: a test opens none." in m.body_text
    assert await tasks(app) == []  # …and no task is opened


async def test_a_role_s_task_is_opened_only_when_a_holder_may_read_the_record(app, http):
    """#3 limit, option C: Wes (the writer role's one holder) reads Ottawa only; a role task for Toronto rent is not
    opened, and the history says why."""
    only = {"field": "name", "op": "eq", "value": "Ottawa"}
    assert (await dr.set_cell(http, app, "ava", "conditions", only, role="writer")).status_code == 200
    await tn.rule(http, app, steps=task(app, roles=["writer"]))
    await tn.close(app)  # Toronto rent: no holder of writer may read it
    assert await tasks(app) == []                                                                 # deny
    (h,) = await tn.history(app)
    assert h.channel == TASK and h.status == "NO_RECIPIENT" and "nobody holding the role may read" in h.detail
    await tn.close(app, "Ottawa")
    assert [t.assignee_role_id for t in await tasks(app)] == [app.roles["writer"]]                 # admit



async def test_a_role_with_no_active_holder_opens_no_task_and_says_so(app, http):
    await tn.rule(http, app, steps=task(app, roles=["unrelated"]))  # a role nobody holds
    await tn.close(app)
    assert await tasks(app) == []
    (h,) = await tn.history(app)
    assert h.status == "NO_RECIPIENT" and h.detail == "No task was opened: the role has no active holders"
