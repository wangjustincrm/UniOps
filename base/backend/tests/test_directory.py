"""D4 (DIP review 2026-12-24): tasks and notifications read people and roles through the Directory port, never
identity's tables. Pinned against the code before the port: the roles that count for a person (every source, both
zones) and the SQL statements My tasks and All tasks run."""
from __future__ import annotations

import ast
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy import event, select

from uniops_base.actors import SYSTEM_ACTOR
from uniops_base.app import BaseApp, ModuleDef
from uniops_base.directory import Group, Person
from uniops_base.identity.access import counts_from, key_sources
from uniops_base.identity.data_rules import opt_in
from uniops_base.identity.models import Role, User
from uniops_base.identity.seed import ensure_org_unit, ensure_role, ensure_user
from uniops_base.notifications.engine import Notifications
from uniops_base.tasks import Tasks, tasks_module
from uniops_base.tasks.service import my_roles
from tests import test_data_rules as dr
from tests import test_tasks as tt
from tests.test_identity import identity_tables  # noqa: F401 — the fixture

P, who = dr.P, dr.who
INTRANET = frozenset({"intranet"})


@pytest_asyncio.fixture
async def app(identity_tables, clean):  # noqa: F811
    async for a in tt.running(tt.build()):
        async with a.uow_factory(SYSTEM_ACTOR) as uow:
            s, d = uow.session, a.permissions
            await ensure_role(s, d, "default_r", ["led.read"], default=True)
            await ensure_role(s, d, "empty_r", [])  # no key: never a source
            gone = await ensure_role(s, d, "retired_r", ["led.read"])
            await ensure_user(s, "gus", "Gus Everysource",
                              roles=["writer", "intranet_reader", "default_r", "empty_r", "retired_r"])
            gone.active = False
            await ensure_org_unit(s, "GUS", "Gus's team", parent="NORTH", members=["gus"])  # North gives reader
            await opt_in(s, "tt.task")  # All tasks: the roles with tasks.read see every row
            await uow.commit()
        async with a.session_factory() as s:
            a.users = dict((await s.execute(select(User.login, User.user_id))).all())
            a.roles = dict((await s.execute(select(Role.key, Role.id))).all())
        yield a


@pytest_asyncio.fixture
async def http(app):
    async for c in tt.http.__wrapped__(app):
        yield c


async def old_path(s, user_id, zones) -> set[int]:
    """What tasks.service.my_roles computed before the port (key_sources + counts_from), kept here as the reference."""
    return {r.role_id for r in await key_sources(s, user_id) if r.role_id is not None and counts_from(r, zones)}


async def test_the_roles_that_count_are_every_source_by_zone_and_never_a_retired_or_empty_one(app):
    r, gus = app.roles, app.users["gus"]
    outside = {r["writer"], r["reader"], r["default_r"]}  # direct, through North, the Default role
    inside = outside | {r["intranet_reader"]}  # the zoned role only from the intranet
    async with app.session_factory() as s:
        assert await old_path(s, gus, frozenset()) == outside  # the reference, pinned on the old code
        assert await old_path(s, gus, INTRANET) == inside
        assert await app.directory.groups_held(s, gus, frozenset()) == outside  # the port gives the same
        assert await app.directory.groups_held(s, gus, INTRANET) == inside


class Statements:
    def __init__(self, engine) -> None:
        self.engine, self.n = engine.sync_engine, 0

    def _count(self, *_a, **_k) -> None:
        self.n += 1

    def __enter__(self):
        event.listen(self.engine, "before_cursor_execute", self._count)
        return self

    def __exit__(self, *_exc) -> None:
        event.remove(self.engine, "before_cursor_execute", self._count)


async def test_my_tasks_and_all_tasks_run_the_same_number_of_statements(app, http):
    await tt.opened(app, tt.OWNED, "Toronto rent")  # ray's own
    await tt.opened(app, tt.NO_DUE, "Ottawa")  # the reader role
    await tt.opened(app, tt.OWNED, "Ottawa")  # wes's
    await http.get(f"{P}/my-tasks", headers=who("ray"))  # warm: first-request work out of the count
    await http.get(f"{P}/tasks", headers=who("tia"))
    with Statements(app.engine) as mine:
        assert (await http.get(f"{P}/my-tasks", headers=who("ray"))).status_code == 200
    with Statements(app.engine) as every:
        r = await http.get(f"{P}/tasks", headers=who("tia"))
        assert r.status_code == 200 and r.json()["total"] == 3, r.text
    print("statements:", mine.n, every.n)
    assert (mine.n, every.n) == (16, 12)  # pinned on the code before the port (bfe11d54d + D1-D5)


# ── the port itself: no directory is refused, another directory is used ───────

class FakeDirectory:
    """People and groups that live nowhere near identity's tables."""

    def __init__(self) -> None:
        self.asked: list[tuple] = []
        self.ivy = Person(uuid.uuid4(), "Ivy Elsewhere", "ivy@example.com", True)

    async def people(self, session, ids):
        return {i: self.ivy for i in ids if i == self.ivy.user_id}

    async def find_people(self, session, q, *, limit, with_email=False):
        return [self.ivy][:limit]

    async def groups(self, session, ids):
        return {i: Group(i, f"g{i}", f"Group {i}", i != 9) for i in ids}

    async def active_groups(self, session):
        return [Group(1, "g1", "Group 1", True)]

    async def group_by_key(self, session, key):
        return Group(1, key, key, True)

    async def groups_held(self, session, user_id, zones):
        self.asked.append((user_id, zones))
        return {1, 2}

    async def group_members(self, session, ids):
        return {self.ivy.user_id}

    async def managers_of(self, session, ids):
        return {}

    def inactive_assignee(self, user_column, role_column):
        return None  # its people are not in the application's database


async def _nobody():
    return None


async def _grants(*_a, **_k):
    return False


def _app(*modules) -> BaseApp:
    return BaseApp(name="dir", database_url=dr.ASYNC_URL, audit_model=dr.AuditRow, actor=_nobody, grants=_grants,
                   environ={}, modules=list(modules))


def test_tasks_without_a_directory_are_refused_at_build_and_with_one_take_it():
    with pytest.raises(ValueError, match="app.directory_missing: tasks"):
        _app(tasks_module(task_model=tt.Task))
    fake = FakeDirectory()
    a = _app(ModuleDef(name="people_elsewhere", directory=fake), tasks_module(task_model=tt.Task))
    assert a.directory is fake and a.tasks.directory is fake  # the engine took it at build


def test_two_directories_are_refused():
    with pytest.raises(ValueError, match="app.directory_duplicate"):
        _app(ModuleDef(name="a", directory=FakeDirectory()), ModuleDef(name="b", directory=FakeDirectory()))


def test_an_engine_never_falls_back_to_a_default_directory():
    app = SimpleNamespace(modules=(), shutdown=[], uow_factory=SimpleNamespace(handlers=SimpleNamespace(on=lambda *a: None)))
    with pytest.raises(ValueError, match="app.directory_missing: tasks"):
        Tasks(app, task_model=tt.Task, directory=None)
    with pytest.raises(ValueError, match="app.directory_missing: notifications"):
        Notifications(app, rule_model=object, record_model=object, email=None, internal_domains=frozenset,
                      public_url="", title="t", directory=None)


async def test_my_roles_are_the_directory_s_for_the_request_s_zones():
    fake, me = FakeDirectory(), uuid.uuid4()
    actor = SimpleNamespace(is_system=False, user_id=me, network=SimpleNamespace(zones=INTRANET))
    assert await my_roles(SimpleNamespace(actor=actor, session=None), fake) == {1, 2}
    assert fake.asked == [(me, INTRANET)]
    system = SimpleNamespace(is_system=True)
    assert await my_roles(SimpleNamespace(actor=system, session=None), fake) == set()  # the system has no tasks
    assert fake.asked == [(me, INTRANET)]  # and asks nobody


def test_tasks_and_notifications_reach_identity_only_where_documented():
    base = Path(__file__).resolve().parents[1] / "uniops_base"
    reach = {}
    for p in [*sorted((base / "tasks").glob("*.py")), *sorted((base / "notifications").glob("*.py"))]:
        for n in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
            if isinstance(n, ast.ImportFrom) and (n.module or "").startswith("uniops_base.identity"):
                reach.setdefault(p.relative_to(base).as_posix(), {})[n.module] = sorted(a.name for a in n.names)
    assert reach == {
        # All tasks' assignee_inactive filter (D4a leftover: see Directory.inactive_assignee)
        "tasks/service.py": {"uniops_base.identity.models": ["Role", "User"]},
        # what a person may see of a record's fields and people's names in the explainer: identity's field rules (D4b)
        "notifications/service.py": {"uniops_base.identity.data_rules": ["DataRuleService", "Words", "unseen_fields"]},
    }
