"""Tasks, slice 1 (uniops_base/tasks, docs/design/tasks.md §8): one open task per problem, also across two units at
once; a refresh keeps the task; nothing is written unless the commit holds, and a task that cannot be written never
stops the change; the code closes it; a sink gets the same calls. Who sees which: My tasks (mine, my role's counted as
the gate counts it, zones included, never another's; the count is my own), All tasks (its key, a data rule on the task
type), the record named for each reader. Each refusal has its admission beside it."""
from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timezone

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, update
from sqlalchemy.orm import DeclarativeBase

from uniops_base.actors import SYSTEM_ACTOR
from uniops_base.app import BaseApp, ModuleDef
from uniops_base.clock import FixedClock, clock, use_clock
from uniops_base.data_rules import DataRules
from uniops_base.identity.data_rules import opt_in
from uniops_base.identity.models import Role, User
from uniops_base.identity.seed import ensure_role, ensure_user
from uniops_base.records import Record
from uniops_base.registry import Registry
from uniops_base.tasks import (
    DONE, OPEN, PERSON, TASK_RULE_FIELDS, TASKS_MANAGE, TASKS_READ, TaskKind, TaskMixin, Tasks, close_task,
    close_tasks, open_task, tasks_module,
)
from tests import test_data_rules as dr
from tests.test_identity import identity_tables  # noqa: F401 — the fixture

P, who, Ledger = dr.P, dr.who, dr.Ledger
INSIDE, OUTSIDE = dr.INSIDE, dr.OUTSIDE


class TBase(DeclarativeBase):
    pass


class TR(Record):
    __record_registry__ = Registry("tasks test types")


class Task(TR, DataRules, TaskMixin, TBase, record_type="tt.task", label="Task", read=TASKS_READ, write=TASKS_MANAGE,
           rule_fields=TASK_RULE_FIELDS):
    __tablename__ = "tt_tasks"


NO_DUE = TaskKind(key="led.no_due", label="Ledger without a due date", model=Ledger, title="Give this ledger a due date",
                  ends="Closes by itself when the ledger has a due date", assign_role="reader", due_days=3)
OWNED = TaskKind(key="led.check", label="Ledger to check", model=Ledger, title="Check this ledger",
                 detail="Read it through and mark it done.", done_by=PERSON,
                 assign=lambda r: r.owner_id, assign_role="writer")
ZONED = TaskKind(key="led.inside", label="Inside only", model=Ledger, title="Look at this ledger at the office",
                 done_by=PERSON, assign_role="intranet_reader")
SUNK = TaskKind(key="other.sunk", label="Sunk", model=Ledger, title="Elsewhere too", done_by=PERSON,
                assign_role="reader")
ACCOUNT = TaskKind(key="led.account_check", label="Account to check", model=dr.LedgerAccount,
                   title="Check this account", done_by=PERSON, assign_role="task_viewer")
STRAY = TaskKind(key="led.stray", label="Not declared", model=Ledger, title="Nobody declared me", done_by=PERSON,
                 assign_role="reader")


@dataclass
class Sink:
    mirror: bool
    opened: list = field(default_factory=list)
    closed: list = field(default_factory=list)
    fail: bool = False

    async def open(self, session, task) -> None:
        if self.fail:
            raise RuntimeError("the other inbox is down")
        self.opened.append(task)

    async def close(self, session, problems, by) -> None:
        self.closed.append((problems, by))


def build(sinks=None) -> BaseApp:
    holder: dict[str, BaseApp] = {}

    async def current_actor(x_login: str = dr.Header(default="")):
        async with holder["app"].session_factory() as s:
            return await dr.identity.principal_by_login(s, x_login)

    app = BaseApp(name="tasks", database_url=dr.ASYNC_URL, audit_model=dr.AuditRow, actor=current_actor,
                  grants=dr.identity.grants, network=dr.NETWORK, environ={},
                  modules=[dr.identity.MODULE,
                           ModuleDef(name="led", permissions=dr.Keys(), services=(dr.LedgerService,),
                                     task_kinds=(NO_DUE, OWNED, ZONED, SUNK, ACCOUNT)),
                           tasks_module(task_model=Task, sinks=sinks)])
    holder["app"] = app
    return app


async def running(a: BaseApp):
    async with a.engine.begin() as c:
        await c.run_sync(lambda sc: TBase.metadata.drop_all(sc))
        await c.run_sync(lambda sc: TBase.metadata.create_all(sc))
    use_clock(FixedClock(datetime(2026, 12, 15, 17, 0, tzinfo=timezone.utc)))
    a.ids = await dr.seed(a)
    async with a.uow_factory(SYSTEM_ACTOR) as uow:
        s, d = uow.session, a.permissions
        await ensure_role(s, d, "task_viewer", [TASKS_READ])
        await ensure_user(s, "tia", "Tia Tasks", roles=["task_viewer"])
        await ensure_user(s, "lea", "Lea Ledgers", roles=["task_viewer", "reader"])
        await uow.commit()
    async with a.session_factory() as s:
        a.users = dict((await s.execute(select(User.login, User.user_id))).all())
        a.roles = dict((await s.execute(select(Role.key, Role.id))).all())
    yield a
    use_clock(None)
    await a.engine.dispose()
    dr.df.use_scope_policy(dr.df.Unrestricted())


@pytest_asyncio.fixture
async def app(identity_tables, clean):  # noqa: F811
    async for a in running(build()):
        yield a


@pytest_asyncio.fixture
async def http(app):
    async with AsyncClient(transport=ASGITransport(app=app.create(), raise_app_exceptions=False),
                           base_url="http://t") as c:
        yield c


async def ledger(uow, name: str):
    return (await uow.session.execute(select(Ledger).where(Ledger.name == name))).scalar_one()


async def opened(a, kind, name: str, **kw) -> None:
    async with a.uow_factory(SYSTEM_ACTOR) as uow:
        open_task(uow, kind, await ledger(uow, name), **kw)
        await uow.commit()


async def tasks(a) -> list[Task]:
    async with a.uow_factory(SYSTEM_ACTOR) as uow:
        return list((await uow.session.execute(select(Task).order_by(Task.id))).scalars())


async def mine(http, login: str, at: str = INSIDE) -> dict:
    r = await http.get(f"{P}/my-tasks", headers=who(login, at))
    assert r.status_code == 200, r.text
    return r.json()


def titles(page: dict, part: str = "open") -> list[str]:
    return sorted(t["title"] for t in page[part])


# ── open, refresh, close ─────────────────────────────────────────────────────

async def test_a_problem_opens_one_task_and_a_second_call_refreshes_it(app):
    await opened(app, NO_DUE, "Ottawa")
    (t,) = await tasks(app)
    assert (t.kind, t.record_type, t.record_id, t.state) == ("led.no_due", "led.ledger", str(app.ids["Ottawa"]), OPEN)
    assert t.problem == f"led.no_due:led.ledger:{app.ids['Ottawa']}"
    assert (t.assignee_role_id, t.assignee_user_id) == (app.roles["reader"], None)
    assert t.due_on == date(2026, 12, 18) and t.title == "Give this ledger a due date"
    assert "Ottawa" not in (t.title + (t.detail or ""))  # nothing of the record is stored
    await opened(app, NO_DUE, "Ottawa", due_on=date(2027, 1, 5))
    (again,) = await tasks(app)
    assert again.id == t.id and again.due_on == date(2027, 1, 5)
    await opened(app, NO_DUE, "East one")  # another record: another problem
    assert len(await tasks(app)) == 2


async def test_two_units_at_once_leave_one_open_task(app):
    async with app.uow_factory(SYSTEM_ACTOR) as u1, app.uow_factory(SYSTEM_ACTOR) as u2:
        open_task(u1, NO_DUE, await ledger(u1, "Ottawa"))
        open_task(u2, NO_DUE, await ledger(u2, "Ottawa"))
        await asyncio.gather(u1.commit(), u2.commit())
    rows = await tasks(app)
    assert [r.state for r in rows] == [OPEN]


async def test_the_code_closes_it_and_the_next_problem_is_a_new_task(app):
    await opened(app, NO_DUE, "Ottawa")
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        close_task(uow, NO_DUE, await ledger(uow, "Ottawa"))
        await uow.commit()
    (t,) = await tasks(app)
    assert t.state == DONE and t.closed_at is not None and t.closed_by is None
    async with app.uow_factory(SYSTEM_ACTOR) as uow:  # closing what is not open does nothing
        close_tasks(uow, (NO_DUE, OWNED), await ledger(uow, "Ottawa"))
        await uow.commit()
    await opened(app, NO_DUE, "Ottawa")
    first, second = await tasks(app)
    assert (first.state, second.state) == (DONE, OPEN) and first.problem == second.problem


async def test_a_rolled_back_change_opens_nothing_and_a_kept_one_does(app):
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        open_task(uow, NO_DUE, await ledger(uow, "Ottawa"))
        await uow.rollback()
    assert await tasks(app) == []
    await opened(app, NO_DUE, "Ottawa")
    assert len(await tasks(app)) == 1


async def test_a_task_that_cannot_be_written_never_stops_the_change(app, monkeypatch, caplog):
    async def broken(self, uow, o, rule):
        raise RuntimeError("secret words of the record")
    monkeypatch.setattr(Tasks, "_write", broken)
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        row = await ledger(uow, "Ottawa")
        row.name = "Ottawa 2"
        open_task(uow, NO_DUE, row)
        await uow.commit()
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        assert await uow.session.scalar(select(func.count()).where(Ledger.name == "Ottawa 2")) == 1
    assert await tasks(app) == []
    assert "RuntimeError" in caplog.text and "secret words" not in caplog.text


async def test_a_kind_no_module_declares_is_a_wiring_mistake(app):
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        open_task(uow, STRAY, await ledger(uow, "Ottawa"))
        with pytest.raises(ValueError, match="declared by no module"):
            await uow.commit()


def test_a_kind_stores_nothing_of_its_record_and_says_how_it_ends():
    with pytest.raises(ValueError, match="no placeholders"):
        TaskKind(key="led.x", label="X", model=Ledger, title="Give {name} an owner", ends="When owned",
                 assign_role="reader")
    with pytest.raises(ValueError, match="says how it ends"):
        TaskKind(key="led.x", label="X", model=Ledger, title="Give it an owner", assign_role="reader")
    with pytest.raises(ValueError, match="assign= or assign_role="):
        TaskKind(key="led.x", label="X", model=Ledger, title="Give it an owner", ends="When owned")
    assert TaskKind(key="led.x", label="X", model=Ledger, title="Give it an owner", ends="When owned",
                    assign_role="reader").problem("7") == "led.x:led.ledger:7"


async def test_the_record_s_person_else_the_kind_s_role_and_an_inactive_person_falls_through(app):
    await opened(app, OWNED, "Toronto rent")  # owned by ray
    await opened(app, OWNED, "Ottawa")  # no owner: the writer role
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        await uow.session.execute(update(User).where(User.login == "dan").values(active=False))
        await uow.commit()
    await opened(app, OWNED, None)  # dan's, but dan is inactive
    rows = {r.record_id: r for r in await tasks(app)}
    assert rows[str(app.ids["Toronto rent"])].assignee_user_id == app.users["ray"]
    assert rows[str(app.ids["Ottawa"])].assignee_role_id == app.roles["writer"]
    assert rows[str(app.ids[None])].assignee_role_id == app.roles["writer"]


# ── sinks ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("mirror", [True, False])
async def test_a_sink_gets_the_same_calls_and_mirror_decides_whether_the_base_writes_too(identity_tables, clean, mirror):  # noqa: F811
    sink = Sink(mirror=mirror)
    async for a in running(build({"other.": sink})):
        await opened(a, SUNK, "Ottawa")
        await opened(a, NO_DUE, "Ottawa")  # not the sink's prefix
        (o,) = sink.opened
        assert (o.problem, o.role_key, o.title) == (f"other.sunk:led.ledger:{a.ids['Ottawa']}", "reader", "Elsewhere too")
        async with a.uow_factory(SYSTEM_ACTOR) as uow:
            close_task(uow, SUNK, await ledger(uow, "Ottawa"))
            await uow.commit()
        assert sink.closed == [([o.problem], None)]
        assert sorted(r.kind for r in await tasks(a)) == (["led.no_due", "other.sunk"] if mirror else ["led.no_due"])


async def test_a_failing_sink_keeps_the_base_task_and_the_change(identity_tables, clean):  # noqa: F811
    sink = Sink(mirror=True, fail=True)
    async for a in running(build({"other.": sink})):
        await opened(a, SUNK, "Ottawa")
        assert [r.kind for r in await tasks(a)] == ["other.sunk"]


def test_a_sink_prefix_is_a_module_s_keys():
    with pytest.raises(ValueError, match="ending in '.'"):
        build({"other": Sink(mirror=True)})


# ── My tasks ─────────────────────────────────────────────────────────────────

async def test_my_tasks_are_mine_and_my_roles_never_another_s(app, http):
    await opened(app, OWNED, "Toronto rent")  # ray's own
    await opened(app, NO_DUE, "Ottawa")  # the reader role: ray's, and tom's through the North unit
    await opened(app, OWNED, "Ottawa")  # the writer role: wes's
    ray = await mine(http, "ray")
    assert titles(ray) == ["Check this ledger", "Give this ledger a due date"]
    assert titles(await mine(http, "tom")) == ["Give this ledger a due date"]  # a role through a unit counts
    assert titles(await mine(http, "wes")) == ["Check this ledger"]
    assert (await mine(http, "nia"))["open"] == []  # nobody's tasks for a person with none
    by = {t["kind"]: t for t in ray["open"]}
    assert by["led.no_due"]["ends"] == "Closes by itself when the ledger has a due date"
    assert by["led.no_due"]["assignee_role_id"] == app.roles["reader"] and by["led.no_due"]["assignee"]
    assert by["led.check"]["assignee"] == "Ray Reader"
    assert by["led.no_due"]["can_done"] is False and by["led.check"]["can_done"] is True


async def test_a_role_that_counts_only_from_the_intranet_gives_its_task_only_from_inside(app, http):
    await opened(app, ZONED, "Ottawa")
    assert titles(await mine(http, "zed", INSIDE)) == ["Look at this ledger at the office"]
    assert (await mine(http, "zed", OUTSIDE))["open"] == []
    assert (await http.get(f"{P}/my-tasks/count", headers=who("zed", OUTSIDE))).json() == {"overdue": 0, "today": 0}


async def test_the_record_is_named_for_each_reader(app, http):
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        account = (await uow.session.execute(select(dr.LedgerAccount).where(dr.LedgerAccount.region == "Ontario"))) \
            .scalars().first()
        open_task(uow, ACCOUNT, account)
        await uow.commit()
    key = str(account.id)
    (t,) = (await mine(http, "lea"))["open"]  # lea reads ledgers: the account by its title, a link
    assert t["record"] == {"type": "led.account", "type_label": "Account", "key": key, "title": "Ontario", "open": True}
    (t,) = (await mine(http, "tia"))["open"]  # tia does not: its key alone, no link
    assert t["record"] == {"type": "led.account", "type_label": "Account", "key": key, "title": f"#{key}", "open": False}
    assert t["title"] == "Check this account"


async def test_a_record_past_my_data_rules_is_not_linked_and_its_task_stays_mine(app, http):
    await opened(app, NO_DUE, "Ottawa")
    rid = str(app.ids["Ottawa"])
    (t,) = (await mine(http, "ray"))["open"]  # ray reads every ledger (the seed): a link (a ledger has no title)
    assert (t["record"]["title"], t["record"]["open"]) == (f"#{rid}", True)
    r = await dr.set_cell(http, app, "ava", "conditions", {"field": "name", "op": "eq", "value": "Toronto rent"})
    assert r.status_code == 200, r.text
    (t,) = (await mine(http, "ray"))["open"]  # still his role's task; the record is past his rows now
    assert (t["record"]["title"], t["record"]["open"]) == (f"#{rid}", False)
    assert t["title"] == "Give this ledger a due date"


async def test_the_count_is_my_own_overdue_and_today(app, http):
    await opened(app, OWNED, "Toronto rent", due_on=date(2026, 12, 15))  # ray's, today
    await opened(app, NO_DUE, "Ottawa", due_on=date(2026, 12, 1))  # the reader role, overdue
    await opened(app, OWNED, "Ottawa", due_on=date(2026, 12, 1))  # the writer role: not ray's
    await opened(app, NO_DUE, "East one", due_on=date(2027, 1, 1))  # later
    assert (await http.get(f"{P}/my-tasks/count", headers=who("ray"))).json() == {"overdue": 1, "today": 1}
    assert (await http.get(f"{P}/my-tasks/count", headers=who("nia"))).json() == {"overdue": 0, "today": 0}
    assert (await http.get(f"{P}/my-tasks/count", headers=who("wes"))).json() == {"overdue": 1, "today": 0}


async def test_done_by_the_assignee_for_a_person_s_kind_only(app, http):
    await opened(app, OWNED, "Toronto rent")  # ray's, done by a person
    await opened(app, NO_DUE, "Ottawa")  # the code closes it
    by = {t["kind"]: t for t in (await mine(http, "ray"))["open"]}
    check, code = by["led.check"], by["led.no_due"]
    r = await http.post(f"{P}/my-tasks/{check['id']}/done", json={"version": check["version"]}, headers=who("wes"))
    assert r.status_code == 404  # not wes's: as if there were none
    r = await http.post(f"{P}/my-tasks/{code['id']}/done", json={"version": code["version"]}, headers=who("ray"))
    assert r.status_code == 409 and r.json()["error"]["code"] == "tasks.closed_by_code"
    assert "Closes by itself" in r.json()["error"]["message"]
    r = await http.post(f"{P}/my-tasks/{check['id']}/done", json={"version": check["version"] + 5}, headers=who("ray"))
    assert r.status_code == 409 and r.json()["error"]["code"] == "entity.stale"
    r = await http.post(f"{P}/my-tasks/{check['id']}/done", json={"version": check["version"]}, headers=who("ray"))
    assert r.status_code == 200, r.text
    assert r.json()["state"] == DONE and r.json()["closed_by_name"] == "Ray Reader"
    page = await mine(http, "ray")
    assert titles(page) == ["Give this ledger a due date"] and titles(page, "closed") == ["Check this ledger"]
    r = await http.post(f"{P}/my-tasks/{check['id']}/done", json={"version": r.json()["version"]}, headers=who("ray"))
    assert r.json()["error"]["code"] == "tasks.not_open"


# ── All tasks ────────────────────────────────────────────────────────────────

async def test_all_tasks_needs_its_key_and_a_data_rule_on_the_task_type_narrows_it(app, http):
    await opened(app, NO_DUE, "Ottawa")
    await opened(app, OWNED, "Toronto rent")
    (check,) = [t for t in await tasks(app) if t.kind == "led.check"]
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        await uow.session.execute(update(Task).where(Task.id == check.id).values(state=DONE, closed_at=func.now()))
        await opt_in(uow.session, "tt.task")  # the roles with tasks.read: all rows
        await uow.commit()
    r = await http.get(f"{P}/tasks", headers=who("ray"))
    assert r.status_code == 403  # no tasks.read: My tasks only
    r = await http.get(f"{P}/tasks", headers=who("tia"))
    assert r.status_code == 200 and len(r.json()["items"]) == 2
    path = f"{P}/identity/roles/{app.roles['task_viewer']}/data-rules/tt.task/read"
    r = await http.put(path, json={"mode": "conditions", "condition": {"field": "state", "op": "eq", "value": OPEN},
                                   "reason": "open only"}, headers=who("ava"))
    assert r.status_code == 200, r.text
    items = (await http.get(f"{P}/tasks", headers=who("tia"))).json()["items"]
    assert [i["kind"] for i in items] == ["led.no_due"]
    assert items[0]["record"]["open"] is False  # tia may not read ledgers: the record is "#id" for her
    assert items[0]["record"]["title"] == f"#{app.ids['Ottawa']}"
    assert len((await http.get(f"{P}/tasks", headers=who("ava"))).json()["items"]) == 2
    assert (await mine(http, "ray"))["open"][0]["title"] == "Give this ledger a due date"  # My tasks: no data rule


def test_the_keys():
    a = build()
    assert TASKS_READ in a.permissions.keys() and TASKS_MANAGE in a.permissions.keys()


# ── who manages tasks (slice 3) ──────────────────────────────────────────────

async def manager(app) -> None:
    """mo: tasks.manage (and so tasks.read); the type opted in, the roles with tasks.read seeing all."""
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        s, d = uow.session, app.permissions
        await ensure_role(s, d, "task_manager", [TASKS_READ, TASKS_MANAGE])
        await ensure_user(s, "mo", "Mo Manager", roles=["task_manager"])
        await opt_in(s, "tt.task")
        await uow.commit()


async def one(app, kind) -> Task:
    (t,) = [t for t in await tasks(app) if t.kind == kind.key]
    return t


async def test_reassign_change_due_and_dismiss_need_tasks_manage(app, http):
    await manager(app)
    await opened(app, NO_DUE, "Ottawa")
    t = await one(app, NO_DUE)
    url = f"{P}/tasks/{t.id}"
    for login in ("tia", "ray"):  # tasks.read alone; the assignee's role
        r = await http.post(f"{url}/dismiss", json={"reason": "no", "version": t.version}, headers=who(login))
        assert r.status_code == 403, (login, r.text)
    r = await http.post(f"{url}/reassign", json={"user_id": str(app.users["wes"]), "version": t.version},
                        headers=who("mo"))
    assert r.status_code == 200, r.text
    assert (r.json()["assignee"], r.json()["assignee_role_id"]) == ("Wes Writer", None)
    assert titles(await mine(http, "wes")) == ["Give this ledger a due date"]  # now wes's…
    assert (await mine(http, "ray"))["open"] == []  # …and no longer the reader role's
    v = r.json()["version"]
    r = await http.post(f"{url}/due", json={"due_on": "2027-02-01", "version": v}, headers=who("mo"))
    assert r.status_code == 200 and r.json()["due_on"] == "2027-02-01"
    r = await http.post(f"{url}/due", json={"due_on": None, "version": v}, headers=who("mo"))
    assert r.json()["error"]["code"] == "entity.stale"  # the version it was read at
    v = (await one(app, NO_DUE)).version
    r = await http.post(f"{url}/dismiss", json={"reason": "  ", "version": v}, headers=who("mo"))
    assert r.status_code == 422  # a reason is required
    r = await http.post(f"{url}/dismiss", json={"reason": "Ottawa is closing", "version": v}, headers=who("mo"))
    assert r.status_code == 200, r.text
    assert (r.json()["state"], r.json()["close_reason"], r.json()["closed_by_name"]) == (
        "dismissed", "Ottawa is closing", "Mo Manager")
    assert titles(await mine(http, "wes"), "closed") == ["Give this ledger a due date"]
    r = await http.post(f"{url}/due", json={"due_on": None, "version": r.json()["version"]}, headers=who("mo"))
    assert r.json()["error"]["code"] == "tasks.not_open"


async def test_reassign_to_one_active_person_or_role(app, http):
    await manager(app)
    await opened(app, NO_DUE, "Ottawa")
    t = await one(app, NO_DUE)
    url = f"{P}/tasks/{t.id}/reassign"
    both = {"user_id": str(app.users["wes"]), "role_id": app.roles["writer"], "version": t.version}
    assert (await http.post(url, json=both, headers=who("mo"))).json()["error"]["code"] == "tasks.one_assignee"
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        await uow.session.execute(update(User).where(User.login == "dan").values(active=False))
        await uow.commit()
    r = await http.post(url, json={"user_id": str(app.users["dan"]), "version": t.version}, headers=who("mo"))
    assert r.json()["error"]["code"] == "tasks.inactive_assignee"
    r = await http.post(url, json={"role_id": app.roles["writer"], "version": t.version}, headers=who("mo"))
    assert r.status_code == 200 and r.json()["assignee"] == "Writer"


async def test_a_manager_acts_only_on_the_tasks_their_data_rules_show(app, http):
    await manager(app)
    await opened(app, NO_DUE, "Ottawa")
    await opened(app, OWNED, "Toronto rent")
    path = f"{P}/identity/roles/{await dr.role_id(app, 'task_manager')}/data-rules/tt.task/read"
    r = await http.put(path, json={"mode": "conditions", "condition": {"field": "kind", "op": "eq", "value": "led.check"},
                                   "reason": "checks only"}, headers=who("ava"))
    assert r.status_code == 200, r.text
    hidden, shown = await one(app, NO_DUE), await one(app, OWNED)
    r = await http.post(f"{P}/tasks/{hidden.id}/due", json={"due_on": None, "version": hidden.version}, headers=who("mo"))
    assert r.status_code == 404  # as if there were none
    r = await http.post(f"{P}/tasks/{shown.id}/due", json={"due_on": None, "version": shown.version}, headers=who("mo"))
    assert r.status_code == 200, r.text


async def test_the_presets_overdue_and_assigned_to_an_inactive_person(app, http):
    await manager(app)
    await opened(app, OWNED, "Toronto rent", due_on=date(2020, 1, 1))  # ray's, long overdue
    await opened(app, NO_DUE, "Ottawa", due_on=date(2099, 1, 1))  # the reader role, later
    await opened(app, OWNED, None)  # dan's
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        await uow.session.execute(update(User).where(User.login == "dan").values(active=False))
        await uow.commit()

    async def kinds(**f) -> list[str]:
        r = await http.get(f"{P}/tasks", params={"filter": [f"{k}:eq:{str(v).lower()}" for k, v in f.items()]},
                           headers=who("mo"))
        assert r.status_code == 200, r.text
        return sorted(i["record_id"] for i in r.json()["items"])
    assert await kinds(overdue=True) == [str(app.ids["Toronto rent"])]
    assert await kinds(assignee_inactive=True) == [str(app.ids[None])]
    items = (await http.get(f"{P}/tasks", headers=who("mo"))).json()["items"]
    dans = [i for i in items if i["record_id"] == str(app.ids[None])]
    assert dans[0]["assignee_active"] is False and dans[0]["assignee"] == "Dan Direct"
    presets = {p["key"] for p in (await http.get(f"{P}/tasks/meta", headers=who("mo"))).json()["views"]}
    assert {"open", "overdue", "inactive", "closed"} <= presets



async def test_overdue_and_the_count_are_the_business_day_late_in_the_evening(app, http):
    """23:30 in the business zone is the next day in UTC (and in a database on UTC): a task due today is not overdue
    yet, in the preset as in the count; the day is read at each query, never frozen in a cached statement."""
    await manager(app)
    await opened(app, OWNED, "Toronto rent", due_on=date(2026, 12, 15))  # ray's, due "today"
    await opened(app, OWNED, None, due_on=date(2026, 12, 14))  # dan's, a day late

    async def overdue() -> list[str]:
        r = await http.get(f"{P}/tasks", params={"filter": ["overdue:eq:true"]}, headers=who("mo"))
        assert r.status_code == 200, r.text
        return sorted(i["record_id"] for i in r.json()["items"])
    use_clock(FixedClock(datetime(2026, 12, 16, 4, 30, tzinfo=timezone.utc)))  # 23:30 on Dec 15 in Toronto
    assert clock().today() == date(2026, 12, 15)
    assert await overdue() == [str(app.ids[None])]  # due today: not overdue
    assert (await http.get(f"{P}/my-tasks/count", headers=who("ray"))).json() == {"overdue": 0, "today": 1}
    use_clock(FixedClock(datetime(2026, 12, 16, 5, 30, tzinfo=timezone.utc)))  # past midnight there: Dec 16
    assert await overdue() == sorted([str(app.ids[None]), str(app.ids["Toronto rent"])])
    assert (await http.get(f"{P}/my-tasks/count", headers=who("ray"))).json() == {"overdue": 1, "today": 0}

async def test_whom_a_task_may_be_given_to_is_for_who_manages_tasks(app, http):
    await manager(app)
    assert (await http.get(f"{P}/tasks/assignees", params={"q": "wes"}, headers=who("tia"))).status_code == 403
    r = await http.get(f"{P}/tasks/assignees", params={"q": "wes"}, headers=who("mo"))
    assert r.status_code == 200 and [p["label"] for p in r.json()["people"]] == ["Wes Writer"]
    assert "Writer" in [x["label"] for x in r.json()["roles"]]
