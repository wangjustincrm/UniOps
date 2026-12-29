"""From an event to its mails (design §3.1-§3.4). Inside the transaction, just before COMMIT: what happened is taken
together, event by event (so the number of queries does not grow with the records), the event's active rules are read,
their people found and the messages written to the history as QUEUED. After the commit held
(`uow.on_committed`; a rolled-back change tells nobody) one background task sends them and writes each one's outcome.

- The company's own addresses share a mail (`send_internal`), at most `addresses_per_mail` of them: many mail servers
  refuse a whole message with hundreds. Every other address gets a mail of its own (`send_external`), so an outsider
  reads neither the staff's addresses nor another company's, and the external switch stops only those. Each mail has
  its own history row, and fails alone. A person several actions or rules name is told
  once about a record, by the first of them.
- Each record walks the rule's steps (steps.py) as it is at the commit; an action it reaches is a mail, and its history
  row says which step made it. A check that names something gone tells nobody, and the history says so.
- One commit may touch thousands of records (an import). A rule sends mails of their own for the first `mails_per_commit`
  of them; the rest are told together in ONE closing mail ("and 480 more"), to everyone they concern. The history has
  one row for it, whose `detail` says how many records it stands for and why: one row a record would bury the history
  under the import, and say the same sentence each time. What could not be made is counted the same way.
- A mail the server did not take is tried again, 3 times in all; once it took it, never. The guard's refusal is
  SUPPRESSED. There is no outbox table behind this: a server that stops while a mail waits does not send it later,
  and the history then says UNCONFIRMED (models.py).
- A broken event (its `values` raises, say) never stops the business change: what it wrote is undone, the history gets
  a FAILED row and the log the error's type.

Who is told is who may read the record, as its own read route judges (#3): the type's read key and its parents', and
the person's data rules, asked of the record in this transaction (so a record made by this change counts). There is
no request, so no network zone: a key a role gives only from a zone does not count (as for a job). A person the read
refuses is not told, by mail or by a task of their own, and Try says the same. What the mail says is what the event
declares, with a field the reader may not see left out ("—") and a sensitive one masked (events.py `shown`): readers
who see the same fields share a mail."""
from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import timedelta
from typing import Any

from sqlalchemy import select, update

from uniops_base.actors import SYSTEM_ACTOR, Actor
from uniops_base.clock import clock
from uniops_base.data_filter import integrity, readable_as
from uniops_base.email import ExternalEmail, is_internal
from uniops_base.events import DomainEvent, RecordCreated, RecordUpdated
from uniops_base.guard import Suppressed
from uniops_base.jobs import Background
from uniops_base.field_access import defaults_of, plan_in
from uniops_base.notifications.events import (
    CREATED, MANAGERS, UPDATED, NotificationEvent, NotificationRaised, bodies, list_url, message, more_line, more_subject,
    record_url, shown, subject_line, variant,
)
from uniops_base.notifications.flow_events import StepValues, step_values
from uniops_base.directory import missing as directory_missing
from uniops_base.notifications.models import EMAIL, FAILED, NO_RECIPIENT, QUEUED, SENT, SUPPRESSED, TASK
from uniops_base.notifications.recipients import Person, addresses
from uniops_base.notifications.steps import ACTION, TASK_ACTION, Flow, externals, flows, stuck
from uniops_base.outbox import AcceptedThenFailed, NotAccepted
from uniops_base.uow import Savepoint, on_committed
from uniops_base.workflow import StepTaken

log = logging.getLogger(__name__)
BACKOFF_SECONDS = (60, 300)  # between the tries of a mail the server did not take
MAILS_PER_COMMIT = 20  # a rule's own mails for one commit; the records past it share one
ADDRESSES_PER_MAIL = 50  # the company's addresses in one mail
_BATCH = 1000  # records read at once
Values = Mapping[str, Any] | Callable[[Any], Mapping[str, Any]]  # an event's own, or how they are read when needed
_UNIT = "_notifications"  # session.info: the transaction's _Unit


@dataclass
class _Message:
    row: Any  # its history row, while the transaction is open
    mail: ExternalEmail
    internal: bool
    key: tuple[bool, Any]  # which mail of its message: a part of the company's, or one outside address
    note: str | None = None  # kept in the history beside how it ended
    tries: int = 0
    row_id: int = 0  # once flushed


@dataclass(frozen=True, kw_only=True)
class _Settle(DomainEvent):
    """Everything raised in this round is collected: apply it together."""


@dataclass
class _Tally:
    """What one rule did in this commit."""
    mails: int = 0
    more: int = 0  # records past the cap
    to: dict[str, tuple[str | None, str]] = field(default_factory=dict)  # whom the closing mail tells
    closing: dict[tuple[bool, Any], _Message] = field(default_factory=dict)  # by `key`
    nobody: Any = None  # the history row that says the closing mail had nobody to tell


@dataclass
class _Unit:
    """What one transaction has read and raised."""
    transaction: Any
    rules: dict[str, list[Any]] = field(default_factory=dict)
    flows: dict[str, dict[int, Flow]] = field(default_factory=dict)  # by event, then rule
    named: dict[tuple[int, str], set[uuid.UUID]] = field(default_factory=dict)  # an action's users and role holders
    waiting: list[tuple[NotificationEvent, str, Any, Values | None]] = field(default_factory=list)
    settling: bool = False
    seen: set[tuple[str, str]] = field(default_factory=set)  # one record written twice is one event
    tallies: dict[int, _Tally] = field(default_factory=dict)
    tasks: list[dict[str, Any]] = field(default_factory=list)  # a rule's "Open a task": raised once its rows are kept
    roles: dict[int, str | None] = field(default_factory=dict)  # a role's label, by id
    readers: dict[uuid.UUID, Any] = field(default_factory=dict)  # a person's data scope, None: lacks the read keys


class Notifications:
    def __init__(self, app: Any, *, rule_model: type, record_model: type, email: Any,
                 internal_domains: Callable[[], frozenset[str]], public_url: str, title: str,
                 backoff: tuple[float, ...] = BACKOFF_SECONDS, mails_per_commit: int = MAILS_PER_COMMIT,
                 addresses_per_mail: int = ADDRESSES_PER_MAIL, directory: Any = None) -> None:
        if mails_per_commit < 1 or addresses_per_mail < 1:
            raise ValueError("mails_per_commit and addresses_per_mail are at least 1")
        self.mails_per_commit, self.addresses_per_mail = mails_per_commit, addresses_per_mail
        self.app, self.rule_model, self.record_model = app, rule_model, record_model
        self.email, self.internal_domains = email, internal_domains
        self.public_url, self.title, self.backoff = public_url, title, backoff
        self.events: dict[str, NotificationEvent] = {}
        for ev in (e for m in app.modules for e in m.notification_events):
            if ev.key in self.events:
                raise ValueError(f"notification event {ev.key!r} is declared twice")
            self.events[ev.key] = ev
        if directory is None:  # whom a rule tells: never a default directory, never "nobody"
            raise directory_missing(["notifications"])
        self.directory = directory
        self.background = Background()
        self._waiting: list[_Message] = []
        app.shutdown.append(self.background.drain)
        handlers = app.uow_factory.handlers
        handlers.on(RecordCreated, self._written)
        handlers.on(RecordUpdated, self._written)
        handlers.on(NotificationRaised, self._raised)
        handlers.on(StepTaken, self._stepped)
        handlers.on(_Settle, self._settle)

    # ── before the commit ────────────────────────────────────────────────────
    def _unit(self, session: Any) -> _Unit:
        tx = session.sync_session.get_transaction()
        if (unit := session.info.get(_UNIT)) is None or unit.transaction is not tx:
            unit = session.info[_UNIT] = _Unit(tx)
        return unit

    async def _written(self, e: RecordCreated | RecordUpdated, uow: Any) -> None:
        on = CREATED if isinstance(e, RecordCreated) else UPDATED
        for ev in self.events.values():
            if ev.on != on or ev.record_type.key != e.record_type or e.record_id is None:
                continue
            if on == UPDATED and ev.fields and not set(ev.fields) & set(e.fields):
                continue
            self._wait(uow, ev, e.record_id, None, None)

    async def _raised(self, e: NotificationRaised, uow: Any) -> None:
        if self.events.get(e.event.key) is not e.event:
            raise ValueError(f"notification event {e.event.key!r} is declared by no module of this application")
        self._wait(uow, e.event, str(getattr(e.record, e.event.record_type.key_field)), e.record, e.values)

    async def _stepped(self, e: StepTaken, uow: Any) -> None:
        for ev in self.events.values():
            if ev.step == (e.workflow.name, e.transition.id) and isinstance(e.record, ev.model):
                self._wait(uow, ev, str(getattr(e.record, ev.record_type.key_field)), e.record, step_values(ev, e))

    def _wait(self, uow: Any, ev: NotificationEvent, record_id: str, record: Any,
              values: Values | None) -> None:
        unit = self._unit(uow.session)
        unit.waiting.append((ev, record_id, record, values))
        if not unit.settling:  # dispatched in the next round: after every event of this one
            unit.settling = True
            uow.events.raise_(_Settle(actor=uow.actor))

    async def _settle(self, _: _Settle, uow: Any) -> None:
        unit = self._unit(uow.session)
        waiting, unit.waiting, unit.settling = unit.waiting, [], False
        by_event: dict[str, dict[Any, tuple[str, Any, Any]]] = {}
        for n, (ev, record_id, record, values) in enumerate(waiting):
            # one the base raised counts once a record; one a module raised, each time
            by_event.setdefault(ev.key, {}).setdefault(record_id if values is None else n, (record_id, record, values))
        with integrity(uow.session, "who is told of a record does not depend on what its writer may see"):
            for key, found in by_event.items():
                items = [x for x in found.values() if x[2] is not None or (key, x[0]) not in unit.seen]
                for i in range(0, len(items), _BATCH):
                    await self._apply(uow, unit, self.events[key], items[i:i + _BATCH])

    async def _apply(self, uow: Any, unit: _Unit, ev: NotificationEvent,
                     items: list[tuple[str, Any, Values | None]]) -> None:
        s = uow.session
        if ev.key not in unit.rules:
            m = self.rule_model
            unit.rules[ev.key] = list((await s.execute(select(m).where(m.event == ev.key, m.active.is_(True))
                                                       .order_by(m.id))).scalars())
        rules = unit.rules[ev.key]
        if not rules:
            return
        before = {r.id: replace(t, to=dict(t.to), closing=dict(t.closing))
                  for r in rules for t in [unit.tallies.setdefault(r.id, _Tally())]}
        sp = await Savepoint.begin(uow)
        unit.tasks = []
        try:
            made = await self._records(s, unit, ev, rules, items)
            await sp.keep()
        except Exception as err:  # noqa: BLE001 — a notification never stops the change it is about
            await sp.undo()
            unit.tallies.update(before)
            unit.tasks = []
            self._failed(s, ev, items[0][0] if len(items) == 1 else None, len(items), err)
            await s.flush()
            return
        if made:
            on_committed(s, lambda: self._later(made))
        if unit.tasks:  # written by the tasks module before COMMIT, in its own SAVEPOINT (tasks/engine.py)
            from uniops_base.tasks.kinds import TaskOpen  # here: the tasks module is optional
            for t in unit.tasks:
                uow.events.raise_(TaskOpen(actor=uow.actor, **t))
            unit.tasks = []

    def _failed(self, s: Any, ev: NotificationEvent, record_id: str | None, records: int, err: Exception) -> None:
        log.error("notification event %s could not be made for %d record(s): %s", ev.key, records, type(err).__name__)
        of = f" for {records} records" if records > 1 else ""
        self._row(s, ev, None, record_id, status=FAILED,
                  detail=f"The message could not be made{of} ({type(err).__name__})")

    async def _records(self, s: Any, unit: _Unit, ev: NotificationEvent, rules: list[Any],
                       items: list[tuple[str, Any, Values | None]]) -> list[_Message]:
        """The history rows and the mails of these records: the first of each rule one by one, the rest together."""
        loaded = await self._load(s, ev, [i for i, record, _ in items if record is None])
        ways = await self._flows(s, unit, ev, rules)
        # (record id, the record, its values, the rule, the actions it reached, whether they still have mails of their own)
        hits: list[tuple[str, Any, Any, Any, list[dict[str, Any]], bool]] = []
        pairs: list[tuple[Any, Any, dict[str, Any]]] = []
        broken: list[tuple[str, Exception]] = []
        lost: dict[int, list[str]] = {}
        for record_id, record, values in items:
            try:
                if record is None:
                    record = loaded[record_id]
                    if ev.when is not None and not ev.when(record):
                        continue
                    unit.seen.add((ev.key, record_id))
                mine = []
                for rule in rules:
                    path = ways[rule.id].path(record, values.before if isinstance(values, StepValues) else None)
                    if stuck(path):
                        lost.setdefault(rule.id, []).append(record_id)
                    elif found := [n for n, _ in path if n["kind"] == ACTION]:
                        mine.append((rule, found, unit.tallies[rule.id].mails < self.mails_per_commit))
                # the text is needed only while some rule still sends this record a mail of its own
                read = ev.values if values is None else values if callable(values) else None
                if read is not None and any(own or _tasks(found) for _, found, own in mine):
                    values = ev.check_values(read(record))
            except Exception as err:  # noqa: BLE001 — this record's alone: the others are still told
                broken.append((record_id, err))
                unit.seen.add((ev.key, record_id))
                continue
            for rule, found, own in mine:
                mails = len(found) - len(_tasks(found))  # a task is not a mail: never capped, never in the closing one
                unit.tallies[rule.id].mails += mails
                unit.tallies[rule.id].more += not own and mails > 0
                hits.append((record_id, record, values, rule, found, own))
                pairs += [(record, rule, n) for n in found]
        reached = iter(await self._reached(s, unit, ev, pairs))
        rows: list[tuple[Any, _Message]] = []
        told: set[str] = set()
        last: Any = None
        for record_id, record, values, rule, found, own in hits:
            if last != (record_id, id(values)):  # another record: everyone may be told again
                told, last = set(), (record_id, id(values))
            for node in found:
                if node.get("action") == TASK_ACTION:
                    await self._task(s, unit, ev, rule, record, record_id, values, node, next(reached),
                                     (ways[rule.id].order[node["id"]], node["id"]))
                    continue
                people = [p for p in next(reached) if p.email]
                who = {p.email.lower(): (p.name, p.email) for p in people}
                plans = {p.email.lower(): self._plan(unit, ev, p) for p in people}
                outside = addresses(externals(rule.external).get(node["id"]))
                who |= {a.lower(): (None, a) for a in outside if a.lower() not in who}
                new = {k: v for k, v in who.items() if k not in told}
                told |= set(new)
                step = (ways[rule.id].order[node["id"]], node["id"])
                if not own:
                    unit.tallies[rule.id].to |= new
                elif new:
                    groups: dict[tuple[str, ...], dict[str, tuple[str | None, str]]] = {}
                    plan = {k: plans[k] if k in plans else self._outside(ev) for k in new}
                    for k, v in new.items():  # who sees the same fields reads the same mail
                        groups.setdefault(variant(ev, plan[k]), {})[k] = v
                    for part in groups.values():
                        vals = shown(ev, values, plan[next(iter(part))])
                        rows += self._write(s, ev, rule, record_id, part, subject_line(f"{self.title}: ", ev, vals),
                                            message(ev, vals), f"You were told by the notification rule “{rule.name}”.",
                                            url=record_url(self.public_url, ev, record_id), step=step)
                else:
                    self._row(s, ev, rule, record_id, step=step, status=NO_RECIPIENT,
                              detail="Everyone was already told, by an earlier step or another rule"
                              if who else "Nobody to tell: no active person with an e-mail address")
        for rule in rules:
            if ids := lost.get(rule.id):
                self._row(s, ev, rule, ids[0] if len(ids) == 1 else None, status=FAILED,
                          detail=f"A check of this rule names something that is no longer there: {len(ids)} "
                                 f"record{'s' if len(ids) > 1 else ''} could not be judged, and nobody was told")
        for rule in rules:
            if unit.tallies[rule.id].more:
                rows += self._close(s, ev, rule, unit.tallies[rule.id])
        for record_id, err in broken[:self.mails_per_commit]:
            self._failed(s, ev, record_id, 1, err)
        if rest := broken[self.mails_per_commit:]:
            self._failed(s, ev, None, len(rest), rest[0][1])
        await s.flush()
        for row, m in rows:
            m.row_id = row.id
        return [m for _, m in rows]

    async def _task(self, s: Any, unit: _Unit, ev: NotificationEvent, rule: Any, record: Any, record_id: str,
                    values: Any, node: dict[str, Any], reached: list[Person], step: tuple[int, str]) -> None:
        """A rule's "Open a task": for its one person or role, raised once this event's rows are kept. Its history row
        names who it is for; the title is the event's subject line, of values declared safe for one."""
        from uniops_base.tasks.kinds import NOBODY
        from uniops_base.tasks.models import NORMAL, URGENT
        c, tasks = node["config"], getattr(self.app, "tasks", None)
        kind = tasks.kind(f"notify.{ev.key}") if tasks is not None else None
        if kind is None:
            self._row(s, ev, rule, record_id, step=step, channel=TASK, status=FAILED,
                      detail="No task was opened: this application has no task list")
            return
        role = c["roles"][0] if c.get("roles") else None
        person = reached[0] if role is None and reached else None
        if role is not None and role not in unit.roles:
            g = (await self.directory.groups(s, [role])).get(role)
            unit.roles[role] = g.label if g is not None and g.active else None
        if (person is None and role is None) or (role is not None and unit.roles[role] is None):
            self._row(s, ev, rule, record_id, step=step, channel=TASK, status=NO_RECIPIENT,
                      detail="No task was opened: nobody to give it to (no active person or role)")
            return
        holders = unit.named[(rule.id, node["id"])] if role is not None else set()
        if role is not None and not any(p.user_id in holders for p in reached):
            # #3 limit (C): a role's task is one row every holder sees; open none when no holder may read the record
            self._row(s, ev, rule, record_id, step=step, channel=TASK, status=NO_RECIPIENT,
                      detail="No task was opened: nobody holding the role may read this record" if holders
                      else "No task was opened: the role has no active holders")
            return
        plan = self._plan(unit, ev, person) if person is not None else self._outside(ev)  # a role's: no one reader's
        title = subject_line("", ev, shown(ev, values, plan)) if isinstance(values, Mapping) else ev.label
        days, whom = c.get("due_days"), person.name if person else unit.roles[role]

        def answer(session: Any, task_id: int | None, why: str | None) -> None:
            """The history row, once the tasks module wrote the task (or could not): never before."""
            if why is None:
                self._row(session, ev, rule, record_id, step=step, channel=TASK, status=SENT, subject=title,
                          people=whom, detail=f"Task #{task_id} opened" if task_id is not None else "A task was opened")
            elif why == NOBODY:
                self._row(session, ev, rule, record_id, step=step, channel=TASK, status=NO_RECIPIENT, subject=title,
                          detail="No task was opened: nobody to give it to (no active person or role)")
            else:  # the error's type only: never its text
                self._row(session, ev, rule, record_id, step=step, channel=TASK, status=FAILED, subject=title,
                          people=whom, detail=f"The task could not be opened ({why})")
        unit.tasks.append({"kind": kind, "record": record, "user": person.user_id if person else None, "role": role,
                           "due_on": clock().today() + timedelta(days=days) if days is not None else None,
                           "rule": (rule.id, step[1]), "title": title, "priority": URGENT if c.get("urgent") else NORMAL,
                           "answer": answer})

    def _close(self, s: Any, ev: NotificationEvent, rule: Any, tally: _Tally) -> list[tuple[Any, _Message]]:
        """The one mail for the records past the cap. Records that come later in the same commit (another handler wrote
        them) join it: its row and its mail are written again, never a second one."""
        many = f"{tally.more} more record{'s' if tally.more > 1 else ''}"
        why = f"One mail for {many} (a rule sends at most {self.mails_per_commit} separate mails per change)"
        if not tally.to:
            if tally.nobody is None:
                tally.nobody = self._row(s, ev, rule, None, status=NO_RECIPIENT)
            tally.nobody.detail = f"{why}. Nobody to tell, or everyone was already told by another rule"
            return []
        made = self._write(s, ev, rule, None, tally.to, more_subject(f"{self.title}: ", ev, tally.more),
                           [more_line(ev, tally.more), f"To keep your mailbox usable, one change sends at most "
                            f"{self.mails_per_commit} mails of their own for each rule: these records share this one."],
                           f"You were told by the notification rule “{rule.name}”.",
                           url=list_url(self.public_url, ev), link=f"Open the list in {self.title}", note=why)
        new = []
        for row, m in made:
            if (old := tally.closing.get(m.key)) is None:
                tally.closing[m.key] = m
                new.append((row, m))
            else:  # the first one's row, with what is true now
                s.expunge(row)
                old.mail, old.note = m.mail, m.note
                old.row.subject, old.row.people, old.row.external, old.row.detail = (row.subject, row.people,
                                                                                    row.external, row.detail)
        return new

    @staticmethod
    async def _load(s: Any, ev: NotificationEvent, record_ids: list[str]) -> dict[str, Any]:
        if not record_ids:
            return {}
        rt = ev.record_type
        key, column = {"int": int, "uuid": uuid.UUID, "str": str}[rt.id_type], getattr(rt.model, rt.key_field)
        rows = await s.execute(select(rt.model).where(column.in_([key(i) for i in record_ids])))
        return {str(getattr(r, rt.key_field)): r for r in rows.scalars()}

    async def _flows(self, s: Any, unit: _Unit, ev: NotificationEvent, rules: list[Any]) -> dict[int, Flow]:
        if ev.key not in unit.flows:
            made, _ = await flows(s, ev.record_type, [r.steps for r in rules], [k for k, _ in ev.before])
            unit.flows[ev.key] = dict(zip([r.id for r in rules], made, strict=True))
        return unit.flows[ev.key]

    async def reached(self, s: Any, ev: NotificationEvent, pairs: list[tuple[Any, Any, dict[str, Any]]]) \
            -> list[list[Person]]:
        """Whom these actions would tell, outside any commit ("Try this rule")."""
        return await self._reached(s, _Unit(None), ev, pairs)

    async def _reached(self, s: Any, unit: _Unit, ev: NotificationEvent,
                       pairs: list[tuple[Any, Any, dict[str, Any]]]) -> list[list[Person]]:
        """For each (record, rule, action): the active people it tells, by name. The same number of queries however
        many there are."""
        offered = ev.people()

        def sources(node: dict[str, Any]) -> list[str]:
            return [x for x in node["config"].get("record", []) if x in offered]
        for _, rule, node in pairs:
            if (key := (rule.id, node["id"])) not in unit.named:
                unit.named[key] = ({uuid.UUID(u) for u in node["config"].get("users", [])}
                                   | await self.directory.group_members(s, node["config"].get("roles", [])))
        managers = await self.directory.managers_of(s, {i for record, _, node in pairs for x in sources(node) if x.endswith(MANAGERS)
                                         for i in [getattr(record, x.removesuffix(MANAGERS))] if i is not None})
        found: list[set[uuid.UUID]] = []
        for record, rule, node in pairs:
            ids = set(unit.named[(rule.id, node["id"])])
            for x in sources(node):
                if (who := getattr(record, x.removesuffix(MANAGERS))) is not None:
                    ids |= managers.get(who, set()) if x.endswith(MANAGERS) else {who}
            found.append(ids)
        known = await self.directory.people(s, {i for ids in found for i in ids})
        out = [sorted((known[i] for i in ids if i in known and known[i].active), key=lambda p: (p.name, p.user_id))
               for ids in found]
        return await self._readers(s, unit, ev, [record for record, _, _ in pairs], out)

    async def _readers(self, s: Any, unit: _Unit, ev: NotificationEvent, records: list[Any],
                       people: list[list[Person]]) -> list[list[Person]]:
        """Of each record's people, those who may read it, as its read route judges (see the module)."""
        rt, chain = ev.record_type, [ev.record_type]
        while chain[-1].parent is not None:
            chain.append(chain[-1].model.__record_registry__.get(chain[-1].parent))
        for p in {p.user_id: p for ps in people for p in ps}.values():
            if p.user_id not in unit.readers:
                actor = Actor(user_id=p.user_id, name=p.name)  # no request: no network zone
                held = [await self.app.check_permission(s, actor, t.read) for t in chain]
                unit.readers[p.user_id] = await self.app.uow_factory.context_of(s, actor) if all(held) else None
        keys = list({getattr(r, rt.key_field) for r in records})
        seen = {u: await readable_as(s, unit.readers[u], rt, keys)
                for u in {p.user_id for ps in people for p in ps} if unit.readers[u] is not None}
        return [[p for p in ps if getattr(r, rt.key_field) in seen.get(p.user_id, ())]
                for r, ps in zip(records, people, strict=True)]

    @staticmethod
    def _plan(unit: _Unit, ev: NotificationEvent, person: Person) -> Any:
        return plan_in(unit.readers.get(person.user_id), ev.model)

    @staticmethod
    def _outside(ev: NotificationEvent) -> Any:
        """An external address: no person, so the fields' own defaults (a field hidden by default stays out)."""
        return defaults_of(ev.record_type) if "fields" in ev.record_type.capabilities else {}

    def _write(self, s: Any, ev: NotificationEvent, rule: Any, record_id: str | None,
               to: Mapping[str, tuple[str | None, str]], subject: str, paragraphs: list[str], footer: str, *,
               url: str | None = None, link: str | None = None, note: str | None = None,
               step: tuple[int, str] | None = None, test: bool = False) -> list[tuple[Any, _Message]]:
        """The history rows of one rule's mails, and the mails (which address goes in which: the module's head).
        The caller flushes, then gives each mail its row's id."""
        text, html = bodies(paragraphs, url, link or f"Open in {self.title}", footer)
        domains, size, out = self.internal_domains(), self.addresses_per_mail, []
        ours = [v for v in to.values() if is_internal([v[1]], domains)]
        parts = [ours[i:i + size] for i in range(0, len(ours), size)]
        mails = [((True, n), part, f"Part {n} of {len(parts)} of one message" if len(parts) > 1 else None)
                 for n, part in enumerate(parts, 1)]
        mails += [((False, k), [v], None) for k, v in to.items() if not is_internal([v[1]], domains)]
        for key, part, which in mails:
            said = ". ".join(x for x in (note, which) if x) or None
            row = self._row(s, ev, rule, record_id, step=step, status=QUEUED, subject=subject, test=test, detail=said,
                            people=", ".join(n for n, _ in part if n) or None,
                            external=", ".join(a for n, a in part if not n) or None)
            out.append((row, _Message(row, ExternalEmail(to=tuple(a for _, a in part), subject=subject, body_text=text,
                                                         body_html=html), key[0], key, said)))
        return out

    def _row(self, s: Any, ev: NotificationEvent, rule: Any, record_id: str | None, *, step: tuple[int, str] | None = None,
             **values: Any) -> Any:
        row = self.record_model(event=ev.key, rule_id=rule.id if rule else None, rule_name=rule.name if rule else None,
                                channel=values.pop("channel", EMAIL), record_type=ev.record_type.key, record_id=record_id,
                                step=step[0] if step else None, step_id=step[1] if step else None, **values)
        s.add(row)
        return row

    async def test(self, s: Any, ev: NotificationEvent, rule: Any, me: Any, *, tasks: bool = False) -> None:
        """The rule's mail with sample values, to one person only: whoever asked for it. `tasks`: the rule also opens
        tasks, which a test does not."""
        made = self._write(
            s, ev, rule, None, {me.email.lower(): (me.name, me.email)},
            subject_line(f"[Test] {self.title}: ", ev, ev.samples()),
            [*message(ev, ev.samples()), *(["This rule also opens tasks: a test opens none."] if tasks else [])],
            f"This is a test of the notification rule “{rule.name}”, sent only to you. Nothing happened to any record.",
            test=True)
        await s.flush()
        for row, m in made:
            m.row_id = row.id
        on_committed(s, lambda: self._later([m for _, m in made]))

    # ── after the commit ─────────────────────────────────────────────────────
    def _later(self, messages: list[_Message]) -> None:
        """One task per commit: every message of it is here before the loop runs again."""
        if not self._waiting:
            asyncio.get_running_loop().call_soon(self._start)
        self._waiting += messages

    def _start(self) -> None:
        messages, self._waiting = self._waiting, []
        self.background.spawn(self._send_all(messages), name="notifications")

    async def _send_all(self, waiting: list[_Message]) -> None:
        """One after the other. What the server did not take is tried again after a pause, all of it together."""
        for pause in (*self.backoff, None):
            waiting = [m for m in waiting if not await self._send(m, last=pause is None)]
            if not waiting:
                return
            try:
                await asyncio.wait_for(self.background.stop.wait(), pause)
            except TimeoutError:
                continue
            for m in waiting:
                await self._outcome(m, FAILED, "Not sent: the server stopped before the next try")
            return

    async def _send(self, m: _Message, *, last: bool) -> bool:
        """Whether this message is settled."""
        m.tries += 1
        try:
            await (self.email.send_internal if m.internal else self.email.send_external)(m.mail)
        except NotAccepted:
            if not last:
                return False
            await self._outcome(m, FAILED, f"The mail server did not take it ({m.tries} tries)")
        except Suppressed as e:
            await self._outcome(m, SUPPRESSED, f"Not sent: {e.refused.reason}")
        except AcceptedThenFailed:
            await self._outcome(m, FAILED, "The mail server failed after it took the message: it may have arrived")
        except Exception as e:  # noqa: BLE001 — never an address or a text in the log
            log.error("a notification could not be sent: %s", type(e).__name__)
            await self._outcome(m, FAILED, f"It could not be sent ({type(e).__name__})")
        else:
            await self._outcome(m, SENT, None)
        return True

    async def _outcome(self, m: _Message, status: str, detail: str | None) -> None:
        r = self.record_model
        detail = ". ".join(x for x in (m.note, detail) if x) or None
        try:
            async with self.app.uow_factory(SYSTEM_ACTOR) as uow:
                await uow.session.execute(update(r).where(r.id == m.row_id).values(
                    status=status, detail=detail, attempts=m.tries,
                    sent_at=clock().now() if status == SENT else None).execution_options(synchronize_session=False))
                await uow.commit()
        except Exception as e:  # noqa: BLE001 — the mail is what it is: the next one still goes
            log.error("a notification's outcome could not be written: %s", type(e).__name__)


def _tasks(found: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [n for n in found if n.get("action") == TASK_ACTION]


__all__ = ["BACKOFF_SECONDS", "MAILS_PER_COMMIT", "Notifications"]
