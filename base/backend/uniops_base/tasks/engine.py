"""From a call to a task row (docs/design/tasks.md §3). The calls (kinds.py) raise events; here, before COMMIT and in
the business transaction, each one is written:

- One open task per problem, also across units of work: a transaction-scoped advisory lock on the problem, then the
  open row read FOR UPDATE, and the table's partial unique index under both.
- Each call in a SAVEPOINT: a task that cannot be written is logged (its type only) and the change goes on. A wiring
  mistake (a kind no module declares) is raised.
- Sinks: a module that must keep another inbox (another system's shared task table) registers one for its kinds' key
  prefix.
  `mirror=True`: the task is written here too, so it shows in My tasks while people still look in the other inbox;
  False: only there. A sink's call has its own SAVEPOINT: a failing sink does not undo the base's row."""
from __future__ import annotations

import logging
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Protocol

from sqlalchemy import func, select, update

from uniops_base.clock import clock
from uniops_base.data_filter import integrity
from uniops_base.directory import missing as directory_missing
from uniops_base.tasks.kinds import NOBODY, TaskClose, TaskKind, TaskOpen, notify_kind, record_id_of
from uniops_base.tasks.models import DONE, OPEN
from uniops_base.uow import Savepoint

log = logging.getLogger(__name__)
_WHY = "a task is the platform's own bookkeeping: whoever made the change, the task is the same"


@dataclass(frozen=True)
class Opening:
    """What a sink is told: the task as the base would write it."""
    kind: TaskKind
    record_type: str
    record_id: str
    problem: str
    title: str
    detail: str | None
    user: uuid.UUID | None
    role: int | None
    role_key: str | None
    due_on: date | None
    priority: str


class TaskSink(Protocol):
    mirror: bool

    async def open(self, session: Any, task: Opening) -> None: ...

    async def close(self, session: Any, problems: list[str], by: uuid.UUID | None) -> None: ...


class Tasks:
    def __init__(self, app: Any, *, task_model: type, sinks: Mapping[str, TaskSink] | None = None,
                 directory: Any = None) -> None:
        if directory is None:  # whom a task is for: never a default directory, never "nobody"
            raise directory_missing(["tasks"])
        self.app, self.model, self.sinks, self.directory = app, task_model, dict(sinks or {}), directory
        self.kinds: dict[str, TaskKind] = {}
        for k in (k for m in app.modules for k in getattr(m, "task_kinds", ())):
            if k.key in self.kinds:
                raise ValueError(f"task kind {k.key!r} is declared twice")
            self.kinds[k.key] = k
        for ev in (e for m in app.modules for e in m.notification_events):  # a rule's "Open a task"
            k = notify_kind(ev)
            if k.key in self.kinds:
                raise ValueError(f"task kind {k.key!r} is declared twice")
            self.kinds[k.key] = k
        for prefix in self.sinks:
            if not prefix or not prefix.endswith("."):
                raise ValueError(f"a sink's prefix is a module's keys, ending in '.': {prefix!r}")
        handlers = app.uow_factory.handlers
        handlers.on(TaskOpen, self._opened)
        handlers.on(TaskClose, self._closed)

    def kind(self, key: str) -> TaskKind | None:
        return self.kinds.get(key)

    def _declared(self, kind: TaskKind) -> None:
        if self.kinds.get(kind.key) is not kind:
            raise ValueError(f"task kind {kind.key!r} is declared by no module of this application")

    def _sink(self, key: str) -> TaskSink | None:
        found = [p for p in self.sinks if key.startswith(p)]
        return self.sinks[max(found, key=len)] if found else None

    # ── open ─────────────────────────────────────────────────────────────────
    async def _opened(self, e: TaskOpen, uow: Any) -> None:
        self._declared(e.kind)
        k, s = e.kind, uow.session
        record_id = record_id_of(k, e.record)
        sp = await Savepoint.begin(uow)
        tell = e.answer or (lambda *_: None)
        task_id: int | None = None
        try:
            with integrity(s, _WHY):
                who = await self._assignee(s, e)
                if who is None:
                    log.warning("task %s: nobody to give it to (no active person or role)", k.key)
                    await sp.keep()
                    tell(s, None, NOBODY)
                    return
                user, role, role_key = who
                due = e.due_on if e.due_on is not None else \
                    clock().today() + timedelta(days=k.due_days) if k.due_days is not None else None
                o = Opening(kind=k, record_type=k.record_type.key, record_id=record_id,
                            problem=k.problem(record_id, e.rule), title=(e.title or k.title)[:255], detail=k.detail,
                            user=user, role=role, role_key=role_key, due_on=due, priority=e.priority or k.priority)
                sink = self._sink(k.key)
                if sink is None or sink.mirror:
                    task_id = await self._write(uow, o, e.rule)
            await sp.keep()
        except Exception as err:  # noqa: BLE001 — a task never stops the change it is about
            await sp.undo()
            log.error("task %s could not be opened: %s", k.key, type(err).__name__)
            tell(s, None, type(err).__name__)
            return
        tell(s, task_id, None)
        if sink is not None:
            await self._to_sink(uow, sink, "open", o.problem, lambda: sink.open(s, o))

    async def _assignee(self, s: Any, e: TaskOpen) -> tuple[uuid.UUID | None, int | None, str | None] | None:
        """(person, role id, role key): the call's, else the record's person, else the kind's role. Inactive: next."""
        async def person(uid: uuid.UUID | None) -> uuid.UUID | None:
            if uid is None:
                return None
            p = (await d.people(s, [uid])).get(uid)
            return uid if p is not None and p.active else None

        async def role_by_id(id: int) -> tuple[int, str] | None:
            g = (await d.groups(s, [id])).get(id)
            return (g.id, g.key) if g is not None and g.active else None

        async def role_by_key(key: str) -> tuple[int, str] | None:
            g = await d.group_by_key(s, key)
            return (g.id, g.key) if g is not None else None
        d = self.directory
        if (u := await person(e.user)) is not None:
            return u, None, None
        if e.role is not None and (r := await role_by_id(e.role)) is not None:
            return None, *r
        if e.kind.assign is not None and (u := await person(e.kind.assign(e.record))) is not None:
            return u, None, None
        if e.kind.assign_role is not None and (r := await role_by_key(e.kind.assign_role)) is not None:
            return None, *r
        return None

    async def _lock(self, s: Any, problem: str) -> None:
        await s.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(f"tasks:{problem}", 0))))

    async def _write(self, uow: Any, o: Opening, rule: tuple[int, str] | None) -> int:
        """The open task's id: refreshed, or new."""
        s, m = uow.session, self.model
        await self._lock(s, o.problem)
        open_ = (await s.execute(select(m).where(m.problem == o.problem, m.state == OPEN).with_for_update())) \
            .scalar_one_or_none()
        if open_ is not None:  # refreshed: what to do and by when; who has it stays
            for f, v in (("detail", o.detail), ("due_on", o.due_on), ("priority", o.priority), ("title", o.title)):
                if getattr(open_, f) != v:
                    setattr(open_, f, v)
            await s.flush()
            return open_.id
        s.add(row := m(kind=o.kind.key, record_type=o.record_type, record_id=o.record_id, problem=o.problem, title=o.title,
                detail=o.detail, assignee_user_id=o.user, assignee_role_id=o.role, state=OPEN, due_on=o.due_on,
                priority=o.priority, rule_id=rule[0] if rule else None, rule_step=rule[1] if rule else None))
        await s.flush()
        return row.id

    # ── close ────────────────────────────────────────────────────────────────
    async def _closed(self, e: TaskClose, uow: Any) -> None:
        for k in e.kinds:
            self._declared(k)
        s, m = uow.session, self.model
        problems = [k.problem(record_id_of(k, e.record)) for k in e.kinds]
        sp = await Savepoint.begin(uow)
        try:
            with integrity(s, _WHY):
                for p in sorted(problems):  # one order: two units closing the same problems never wait on each other
                    await self._lock(s, p)
                rows = list((await s.execute(select(m).where(m.problem.in_(problems), m.state == OPEN))).scalars())
                for r in rows:
                    r.state, r.closed_at, r.closed_by, r.closed_by_name = DONE, clock().now(), None, None
                await s.flush()
            await sp.keep()
        except Exception as err:  # noqa: BLE001
            await sp.undo()
            log.error("tasks %s could not be closed: %s", ", ".join(k.key for k in e.kinds), type(err).__name__)
        for k, p in zip(e.kinds, problems, strict=True):
            if (sink := self._sink(k.key)) is not None:
                await self._to_sink(uow, sink, "close", p, lambda sink=sink, p=p: sink.close(s, [p], None))

    @staticmethod
    async def _to_sink(uow: Any, sink: TaskSink, what: str, problem: str, call: Any) -> None:
        sp = await Savepoint.begin(uow)
        try:
            await call()
            await sp.keep()
        except Exception as err:  # noqa: BLE001
            await sp.undo()
            log.error("task sink %s could not %s %s: %s", type(sink).__name__, what, problem.split(":")[0],
                      type(err).__name__)


__all__ = ["Opening", "TaskSink", "Tasks"]
