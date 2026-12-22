"""Tasks over HTTP (docs/design/tasks.md §4, §6).

- **My tasks** (`/my-tasks`): every signed-in person, no key. Open tasks assigned to them, or to a role they hold now,
  counted as the permission gate counts it (identity/access.py's KEY_SOURCES: given or through a unit, and only from
  the network zones the role counts from), and those closed in the last 30 days. Read under `integrity`: a data rule on
  the task type narrows All tasks, never a person's own work. `/my-tasks/count`: the person's own overdue and due today,
  never anyone else's.
- **Done** (`/my-tasks/{id}/done`): by whoever the task is for, only for a kind a person closes (`done_by="person"`).
- **All tasks** (`/tasks`): `tasks.read`, a list like any other: data rules and field access on the task type apply.

The record behind a task is named at read time, for each reader: its title if they may open it (the type's read and
its parents', within their data scope, the title column not hidden), else "#id"."""
from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta
from typing import Annotated, Any

from fastapi import Depends, Query
from pydantic import BaseModel, ConfigDict, StringConstraints
from sqlalchemy import Date, String, and_, bindparam, cast, or_, select
from sqlalchemy.orm.exc import StaleDataError

from uniops_base.authorization import may, requires
from uniops_base.clock import clock
from uniops_base.crud_router import resource_router
from uniops_base.data_filter import integrity, spec_for
from uniops_base.errors import BusinessError, InvalidInput, NotFound
from uniops_base.field_access import hidden, plan_of
from uniops_base.identity.access import counts_from, key_sources
from uniops_base.identity.models import Role, User
from uniops_base.notifications.recipients import people
from uniops_base.permissions import PermissionDefinitionProvider
from uniops_base.record_access import RecordAccess
from uniops_base.records import RecordType
from uniops_base.query import FilterRule
from uniops_base.repository import Repository
from uniops_base.resource import Resource
from uniops_base.routes import Router
from uniops_base.sensitive import mask_change, sensitive_of
from uniops_base.services import ReadOnlyService
from uniops_base.tasks.engine import Tasks
from uniops_base.tasks.kinds import PERSON
from uniops_base.tasks.models import DISMISSED, DONE, OPEN, PRIORITIES, STATES, URGENT
from uniops_base.views import Preset

TASKS_READ = "tasks.read"
TASKS_MANAGE = "tasks.manage"
RECENT_DAYS = 30  # My tasks' "Recently closed"
MAX_MINE = 500  # open tasks one person is shown at once: more is a problem to fix, not a page to scroll
_WHY = "a person's own tasks: whatever the data rules on the task list, their own work is theirs to see"


class TaskPermissions(PermissionDefinitionProvider):
    def define(self, ctx):
        g = ctx.group("tasks", "Tasks")
        g.add(TASKS_READ, "View everyone's tasks (everyone sees their own in My tasks without this key)", sort=1) \
            .child(TASKS_MANAGE, "Reassign, dismiss and change the due date of anyone's task", sort=2)


class RecordRef(BaseModel):
    type: str
    type_label: str
    key: str
    title: str  # its name for this reader, or "#<key>"
    open: bool  # the reader may open it (its link)


class TaskRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    kind: str
    kind_label: str = ""
    title: str
    detail: str | None = None
    ends: str | None = None  # how a code kind ends: "Closes by itself when …"
    done_by: str = PERSON
    record_type: str
    record_id: str
    record: RecordRef | None = None
    assignee_user_id: uuid.UUID | None = None
    assignee_role_id: int | None = None
    assignee: str = ""  # the person's name or the role's label
    assignee_active: bool = True
    state: str
    due_on: date | None = None
    priority: str
    closed_at: datetime | None = None
    closed_by_name: str | None = None
    close_reason: str | None = None
    created_at: datetime
    version: int
    can_done: bool = False


class MyTasks(BaseModel):
    open: list[TaskRead]
    closed: list[TaskRead]  # the last 30 days
    truncated: bool = False  # more open tasks than shown


class MyCount(BaseModel):
    overdue: int
    today: int


class DoneBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int


class ReassignBody(BaseModel):
    """To one person or one role."""
    model_config = ConfigDict(extra="forbid")
    user_id: uuid.UUID | None = None
    role_id: int | None = None
    version: int


class DueBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    due_on: date | None  # None: no due date
    version: int


class Option(BaseModel):
    value: str
    label: str


class Assignees(BaseModel):
    people: list[Option]
    roles: list[Option]


class DismissBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
    version: int


def business_today() -> Any:
    """clock().today() as a bind parameter whose value is read at each execution (a cached statement too)."""
    return bindparam("business_today", type_=Date, callable_=lambda: clock().today(), unique=True)


def _zones(actor: Any) -> frozenset[str]:
    net = actor.network
    return net.zones if net is not None else frozenset()


async def my_roles(uow: Any) -> set[int]:
    """The roles that count for this person on this request, as the permission gate counts them."""
    actor = uow.actor
    if actor.is_system:
        return set()
    zones = _zones(actor)
    return {r.role_id for r in await key_sources(uow.session, actor.user_id)
            if r.role_id is not None and counts_from(r, zones)}


class Describer:
    """Names what a page of tasks points at, for one reader: a few queries per page."""

    def __init__(self, uow: Any, engine: Tasks) -> None:
        self.uow, self.engine = uow, engine
        self._reads: dict[str, bool] = {}

    def types(self) -> dict[str, RecordType]:
        return {k.record_type.key: k.record_type for k in self.engine.kinds.values()}

    async def may_open(self, rt: RecordType) -> bool:
        if rt.key not in self._reads:
            chain = RecordAccess(rt.model.__record_registry__).chain(rt.key)
            self._reads[rt.key] = all([await may(self.uow, r.read) for r in chain])
        return self._reads[rt.key]

    async def __call__(self, rows: list[TaskRead], mine: set[int] | None = None) -> None:
        s, kinds, types = self.uow.session, self.engine.kinds, self.types()
        users = await people(s, (r.assignee_user_id for r in rows if r.assignee_user_id is not None))
        ids = {r.assignee_role_id for r in rows if r.assignee_role_id is not None}
        roles = {x.id: x for x in (await s.execute(select(Role.id, Role.label, Role.active)
                                                   .where(Role.id.in_(ids)))).all()} if ids else {}
        me = self.uow.actor.user_id
        for r in rows:
            k = kinds.get(r.kind)
            r.kind_label = k.label if k else f"{r.kind} (no longer declared)"
            r.ends, r.done_by = (k.ends, k.done_by) if k else (None, PERSON)
            if r.assignee_user_id is not None:
                p = users.get(r.assignee_user_id)
                r.assignee, r.assignee_active = (p.name, p.active) if p else ("Unknown person", False)
            elif r.assignee_role_id is not None:
                q = roles.get(r.assignee_role_id)
                r.assignee, r.assignee_active = (q.label, q.active) if q else ("Unknown role", False)
            r.can_done = mine is not None and r.state == OPEN and r.done_by == PERSON and \
                (r.assignee_user_id == me if r.assignee_user_id is not None else r.assignee_role_id in mine)
        wanted: dict[str, list[TaskRead]] = {}
        for r in rows:
            wanted.setdefault(r.record_type, []).append(r)
        for key, items in wanted.items():
            rt = types.get(key)
            if rt is None:  # no declared kind is about it any more
                for r in items:
                    r.record = RecordRef(type=key, type_label=key, key=r.record_id, title=f"#{r.record_id}", open=False)
                continue
            found: dict[str, Any] = {}
            if await self.may_open(rt):
                found = await self._titles(rt, sorted({r.record_id for r in items}))
            for r in items:
                got = found.get(r.record_id)
                title = f"#{r.record_id}" if got is None or got is True else str(got)
                r.record = RecordRef(type=key, type_label=rt.label, key=r.record_id, title=title, open=got is not None)

    async def _titles(self, rt: RecordType, ids: list[str]) -> dict[str, Any]:
        """{key: its title, or True when it has none to show}: only the rows this reader sees."""
        s, model = self.uow.session, rt.model
        col = model.__mapper__.columns[rt.key_field]
        key = model.__mapper__.get_property_by_column(col).class_attribute
        title = rt.title if rt.title and rt.title not in hidden(plan_of(s, model)) else None
        cols = [cast(key, String)]
        if title:
            tcol = model.__mapper__.columns[title]
            cols.append(model.__mapper__.get_property_by_column(tcol).class_attribute)
        q = select(*cols).where(cast(key, String).in_(ids))
        spec = spec_for(s, model)  # the reader's own rows only: named and linked as on the record's list
        q = q.where(spec.where(model)) if spec is not None else q
        out: dict[str, Any] = {}
        masked = title is not None and title in sensitive_of(model)
        for row in await s.execute(q):
            v = row[1] if title else None
            if masked and v not in (None, ""):
                v = mask_change(model.__tablename__, {title: v})[title]
            out[row[0]] = v if v not in (None, "") else True
        return out


_REPOSITORIES: dict[type, type] = {}


def task_repository(task_model: type) -> type:
    """The task list's repository over the application's table (one class per table): its fields, filters and
    presets, for All tasks and for the application's saved views (`task_list`)."""
    if task_model in _REPOSITORIES:
        return _REPOSITORIES[task_model]

    class TaskRepository(Repository):
        model = task_model
        display_only = {"kind_label": "the kind's name (filter by the kind)", "ends": "the kind's words",
                        "done_by": "the kind's", "record": "named for each reader", "assignee": "read in the row",
                        "assignee_active": "read in the row", "can_done": "My tasks"}
        search_fields = ("title", "kind", "record_id")
        list_fields = ("id", "kind", "title", "record_type", "record_id", "assignee_user_id", "assignee_role_id",
                       "state", "due_on", "priority", "closed_at", "closed_by_name", "created_at")
        labels = {"kind_label": "Kind", "kind": "Kind key", "record": "Record", "record_type": "Record type",
                  "record_id": "Record key", "assignee": "Assigned to", "due_on": "Due", "closed_by_name": "Closed by",
                  "close_reason": "Why dismissed"}
        enums = {"state": STATES, "priority": PRIORITIES}
        meta_hidden = ("assignee_user_id", "assignee_role_id", "can_done", "done_by", "assignee_active")
        default_sort = ("due_on", "id")
        groupable = ("kind", "state", "priority")
        # open and past its due date (the business day, read at each query as My tasks and its count read it; never
        # the database's current_date, a day ahead in the evening); open and given to someone who can no longer act
        # on it
        filterable = {
            "overdue": FilterRule(and_(model.state == OPEN, model.due_on < business_today()), kind="bool",
                                  ops=frozenset({"eq"})),
            "assignee_inactive": FilterRule(and_(model.state == OPEN, or_(
                model.assignee_user_id.in_(select(User.user_id).where(User.active.is_(False))),
                model.assignee_role_id.in_(select(Role.id).where(Role.active.is_(False))))), kind="bool",
                ops=frozenset({"eq"})),
        }
        labels = {**labels, "overdue": "Overdue", "assignee_inactive": "Assigned to an inactive person or role"}
        presets = (Preset("open", "Open", {"filters": [{"field": "state", "op": "eq", "value": OPEN}]}),
                   Preset("overdue", "Overdue", {"filters": [{"field": "overdue", "op": "eq", "value": True}]}),
                   Preset("inactive", "Assigned to an inactive person",
                          {"filters": [{"field": "assignee_inactive", "op": "eq", "value": True}]}),
                   Preset("closed", "Closed", {"filters": [{"field": "state", "op": "in", "value": [DONE, DISMISSED]}]}),
                   Preset("all", "All"))

    _REPOSITORIES[task_model] = TaskRepository
    return TaskRepository


def task_list(task_model: type) -> type:
    """All tasks as the application's saved views see it (views.ViewService.lists["tasks"]): its read key and
    repository."""
    return type("TaskList", (), {"read_permission": TASKS_READ, "repo_cls": task_repository(task_model)})


def routers(engine: Tasks, get_uow: Any) -> list[Any]:
    model = engine.model

    def read(e: Any) -> TaskRead:
        return TaskRead.model_validate(e)

    def mine_where(uid: uuid.UUID, roles: set[int]) -> Any:
        return or_(model.assignee_user_id == uid, model.assignee_role_id.in_(roles)) if roles \
            else model.assignee_user_id == uid

    TaskRepository = task_repository(model)

    class TaskService(ReadOnlyService):
        repo_cls = TaskRepository
        read_schema = TaskRead
        read_permission = TASKS_READ
        # who was asked to do what: read here, never handed out in bulk
        resource = Resource(path="/tasks", tags=("tasks",), get=True, suggest=False, export=False, history=True)

        def to_read(self, e: Any) -> Any:
            return read(e)

        async def enrich(self, rows: list[Any], entities: list[Any]) -> None:
            await Describer(self.uow, engine)(rows)

        # ── who manages tasks (tasks.manage): on the tasks their data rules show them, open ones only ─────────
        async def _open(self, id: int, version: int) -> Any:
            e = (await self.s.execute(select(model).where(model.id == id))).scalar_one_or_none()  # the data rules apply
            if e is None:
                raise NotFound("Task", id)
            if e.state != OPEN:
                raise BusinessError("tasks.not_open", "This task is already closed")
            if e.version != version:
                raise BusinessError("entity.stale", "this task was changed by someone else; reload it")
            return e

        async def _saved(self, e: Any) -> TaskRead:
            try:
                await self.s.flush()
            except StaleDataError as err:
                raise BusinessError("entity.stale", "this task was changed by someone else; reload it") from err
            r = read(e)
            await Describer(self.uow, engine)([r])
            return r

        @requires(TASKS_MANAGE)
        async def assignees(self, q: str) -> Assignees:
            """Whom a task may be given to: the active people whose name contains `q` (the first 50), every active role."""
            with integrity(self.s, "a task may be given to anyone who is active"):
                people = (await self.s.execute(
                    select(User.user_id, User.display_name)
                    .where(User.active, User.display_name.icontains(q.strip(), autoescape=True))
                    .order_by(User.display_name).limit(50))).all()
                roles = (await self.s.execute(select(Role.id, Role.label).where(Role.active).order_by(Role.label))).all()
            return Assignees(people=[Option(value=str(p.user_id), label=p.display_name) for p in people],
                             roles=[Option(value=str(r.id), label=r.label) for r in roles])

        @requires(TASKS_MANAGE)
        async def reassign(self, id: int, body: ReassignBody) -> TaskRead:
            if (body.user_id is None) == (body.role_id is None):
                raise InvalidInput("tasks.one_assignee", "Give it to one person or one role", {"field": "user_id"})
            e = await self._open(id, body.version)
            if body.user_id is not None:
                ok = (await self.s.execute(select(User.active).where(User.user_id == body.user_id))).scalar()
                if not ok:
                    raise InvalidInput("tasks.inactive_assignee", "This person is not an active user",
                                       {"field": "user_id"})
            else:
                ok = (await self.s.execute(select(Role.active).where(Role.id == body.role_id))).scalar()
                if not ok:
                    raise InvalidInput("tasks.inactive_assignee", "This role is retired or does not exist",
                                       {"field": "role_id"})
            e.assignee_user_id, e.assignee_role_id = body.user_id, body.role_id
            return await self._saved(e)

        @requires(TASKS_MANAGE)
        async def due(self, id: int, body: DueBody) -> TaskRead:
            e = await self._open(id, body.version)
            e.due_on = body.due_on
            return await self._saved(e)

        @requires(TASKS_MANAGE)
        async def dismiss(self, id: int, body: DismissBody) -> TaskRead:
            """"This is not a problem": closed with the reason. A code kind may open it again when its check runs."""
            e = await self._open(id, body.version)
            e.state, e.closed_at, e.close_reason = DISMISSED, clock().now(), body.reason
            e.closed_by, e.closed_by_name = self.uow.actor.user_id, self.uow.actor.name
            return await self._saved(e)

    class MyTaskService:
        def __init__(self, uow: Any) -> None:
            self.uow, self.s = uow, uow.session

        def _me(self) -> uuid.UUID:
            if self.uow.actor.is_system:
                raise BusinessError("tasks.no_person", "only a person has tasks", status_code=403)
            return self.uow.actor.user_id

        async def mine(self) -> MyTasks:
            uid, roles = self._me(), await my_roles(self.uow)
            since = clock().now() - timedelta(days=RECENT_DAYS)
            m = model
            with integrity(self.s, _WHY):
                opened = list((await self.s.execute(
                    select(m).where(mine_where(uid, roles), m.state == OPEN)
                    .order_by(m.due_on.asc().nulls_last(), (m.priority != URGENT), m.id).limit(MAX_MINE + 1)))
                    .scalars())
                closed = list((await self.s.execute(
                    select(m).where(mine_where(uid, roles), m.state != OPEN, m.closed_at >= since)
                    .order_by(m.closed_at.desc(), m.id.desc()).limit(MAX_MINE))).scalars())
            out = MyTasks(open=[read(e) for e in opened[:MAX_MINE]], closed=[read(e) for e in closed],
                          truncated=len(opened) > MAX_MINE)
            await Describer(self.uow, engine)(out.open + out.closed, roles)
            return out

        async def count(self) -> MyCount:
            """Only the person's own: never a number about anyone else's tasks."""
            uid, roles = self._me(), await my_roles(self.uow)
            today, m = clock().today(), model
            with integrity(self.s, _WHY):
                due = list((await self.s.execute(select(m.due_on).where(
                    mine_where(uid, roles), m.state == OPEN, m.due_on <= today))).scalars())
            return MyCount(overdue=sum(d < today for d in due), today=sum(d == today for d in due))

        async def done(self, id: int, version: int) -> TaskRead:
            uid, roles = self._me(), await my_roles(self.uow)
            m = model
            with integrity(self.s, _WHY):
                e = (await self.s.execute(select(m).where(m.id == id, mine_where(uid, roles)))).scalar_one_or_none()
                if e is None:  # not theirs: the same answer as no such task
                    raise NotFound("Task", id)
                k = engine.kinds.get(e.kind)
                if e.state != OPEN:
                    raise BusinessError("tasks.not_open", "This task is already closed")
                if k is None or k.done_by != PERSON:
                    raise BusinessError("tasks.closed_by_code",
                                        (k.ends if k and k.ends else "This task closes by itself when the problem is fixed"))
                if e.version != version:
                    raise BusinessError("entity.stale", "this task was changed by someone else; reload it")
                actor = self.uow.actor
                e.state, e.closed_at, e.closed_by, e.closed_by_name = DONE, clock().now(), uid, actor.name
                await self.s.flush()
            r = read(e)
            await Describer(self.uow, engine)([r], roles)
            return r

    custom = Router(prefix="/my-tasks", tags=["tasks"])

    @custom.get("", response_model=MyTasks)
    async def my_tasks(u: Any = Depends(get_uow)) -> MyTasks:  # noqa: B008
        return await MyTaskService(u).mine()

    @custom.get("/count", response_model=MyCount)
    async def my_count(u: Any = Depends(get_uow)) -> MyCount:  # noqa: B008
        return await MyTaskService(u).count()

    @custom.post("/{id}/done", response_model=TaskRead)
    async def done(id: int, body: DoneBody, u: Any = Depends(get_uow)) -> TaskRead:  # noqa: B008
        return await MyTaskService(u).done(id, body.version)

    manage = Router(prefix="/tasks", tags=["tasks"])

    @manage.get("/assignees", response_model=Assignees)
    async def assignees(q: Annotated[str, Query(max_length=100)] = "",
                        u: Any = Depends(get_uow)) -> Assignees:  # noqa: B008
        return await TaskService(u).assignees(q)

    @manage.post("/{id}/reassign", response_model=TaskRead)
    async def reassign(id: int, body: ReassignBody, u: Any = Depends(get_uow)) -> TaskRead:  # noqa: B008
        return await TaskService(u).reassign(id, body)

    @manage.post("/{id}/due", response_model=TaskRead)
    async def change_due(id: int, body: DueBody, u: Any = Depends(get_uow)) -> TaskRead:  # noqa: B008
        return await TaskService(u).due(id, body)

    @manage.post("/{id}/dismiss", response_model=TaskRead)
    async def dismiss(id: int, body: DismissBody, u: Any = Depends(get_uow)) -> TaskRead:  # noqa: B008
        return await TaskService(u).dismiss(id, body)

    return [custom, resource_router(TaskService, uow=get_uow, custom=manage)]


__all__ = ["RECENT_DAYS", "TASKS_MANAGE", "TASKS_READ", "MyCount", "MyTasks", "RecordRef", "TaskPermissions",
           "TaskRead", "my_roles", "routers"]
