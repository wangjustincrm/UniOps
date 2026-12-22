"""What a module may ask people to do (docs/design/tasks.md §3): the task kinds it declares (`ModuleDef.task_kinds`)
and the calls its code makes, in the business transaction.

    CONTACT_NO_OWNER = TaskKind(key="contacts.no_owner", label="Contact without an owner", model=Contact,
                                title="Give this contact an owner", ends="Closes by itself when the contact has an owner",
                                assign_role="contacts_manager", due_days=3)

    open_task(uow, CONTACT_NO_OWNER, contact)     # a problem appears: its open task, refreshed, or a new one
    close_task(uow, CONTACT_NO_OWNER, contact)    # it is fixed: the open task is done, by the code
    close_tasks(uow, (A, B), order)               # several problems one change settles

- One open task per problem: `<kind>:<record type>:<record id>`. A second `open_task` while one is open refreshes its
  detail, due date and priority; its assignee stays (a person may have taken it over).
- The title and the detail are the kind's own words: no `{placeholder}`, never a value of the record. A role's task is
  shown to every holder of the role, also to one whose data rules hide the record; the record is named at read time,
  for each reader as their access allows.
- Nothing is written until the unit of work commits (the calls raise events, handled before COMMIT): a rolled-back
  change opens and closes nothing. A task that cannot be written never stops the change (engine.py).
- Who: the call's `user` or `role`, else the kind's `assign(record)` (a person the record names: its owner), else the
  kind's `assign_role` (a role's key). An inactive person falls through to the next.
- `done_by`: "code" (only the code closes it: the problem is fixed) or "person" (the assignee marks it Done). Either
  may be dismissed, with a reason, by who manages tasks."""
from __future__ import annotations

import re
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date
from typing import Any

from uniops_base.events import DomainEvent
from uniops_base.records import RecordType, record_type_of
from uniops_base.tasks.models import KIND_MAX, NORMAL, PROBLEM_MAX, URGENT

CODE, PERSON = "code", "person"
NOBODY = "nobody"  # no active person or role to give it to
_KEY = re.compile(r"[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+")
_PLACE = re.compile(r"[{}]")
MAX_DETAIL = 2000


@dataclass(frozen=True)
class TaskKind:
    key: str
    label: str  # "Contact without an owner": the kind in a list
    model: type  # the record type it is about
    title: str  # "Give this contact an owner"
    detail: str | None = None  # what to do, in a sentence or two
    ends: str | None = None  # how it ends, for a code kind: "Closes by itself when the contact has an owner"
    done_by: str = CODE
    assign: Callable[[Any], uuid.UUID | None] | None = None  # a person the record names
    assign_role: str | None = None  # a role's key
    due_days: int | None = None
    urgent: bool = False

    def __post_init__(self) -> None:
        def refuse(why: str) -> None:
            raise ValueError(f"task kind {self.key!r}: {why}")
        if not _KEY.fullmatch(self.key) or len(self.key) > KIND_MAX:
            refuse(f"its key is '<module>.<name>', at most {KIND_MAX} characters")
        if record_type_of(self.model) is None:
            refuse(f"{self.model.__name__} is not a record type")
        if not self.title.strip() or len(self.title) > 255:
            refuse("its title is 1 to 255 characters")
        for name, words in (("title", self.title), ("detail", self.detail), ("ends", self.ends)):
            if words and _PLACE.search(words):
                refuse(f"its {name} has no placeholders: a task stores nothing of its record")
        if self.detail is not None and len(self.detail) > MAX_DETAIL:
            refuse(f"its detail is at most {MAX_DETAIL} characters")
        if self.done_by not in (CODE, PERSON):
            refuse(f"done_by is {CODE!r} or {PERSON!r}")
        if self.done_by == CODE and not self.ends:
            refuse("a kind the code closes says how it ends (ends=), for whoever has it")
        if self.assign is None and self.assign_role is None:
            refuse("say whom it goes to when the call does not: assign= or assign_role=")
        if self.due_days is not None and not 0 <= self.due_days <= 365:
            refuse("due_days is 0 to 365")

    @property
    def record_type(self) -> RecordType:
        return record_type_of(self.model)

    @property
    def priority(self) -> str:
        return URGENT if self.urgent else NORMAL

    def problem(self, record_id: str, rule: tuple[int, str] | None = None) -> str:
        key = f"{self.key}:{self.record_type.key}:{record_id}" + (f":rule{rule[0]}:{rule[1]}" if rule else "")
        if len(key) > PROBLEM_MAX:
            raise ValueError(f"task problem {key[:60]!r}… is longer than {PROBLEM_MAX} characters")
        return key


@dataclass(frozen=True, kw_only=True)
class TaskOpen(DomainEvent):
    kind: TaskKind
    record: Any
    user: uuid.UUID | None = None
    role: int | None = None  # a role's id
    due_on: date | None = None
    rule: tuple[int, str] | None = None  # (rule id, step id): a notification rule's action
    # a rule's task only: its title is the event's subject line (values declared safe for a subject: a number, a
    # state), and its priority the action's
    title: str | None = None
    priority: str | None = None
    # told how it ended, in the same transaction: (session, the task's id or None, why not: None, NOBODY or an error's
    # type name) — a rule's history row is written from it, never before the task is
    answer: Callable[[Any, int | None, str | None], None] | None = None


@dataclass(frozen=True, kw_only=True)
class TaskClose(DomainEvent):
    kinds: tuple[TaskKind, ...]
    record: Any


NOTIFY = "notify."


def _nobody(_record: Any) -> None:
    return None


def notify_kind(event: Any) -> TaskKind:
    """The kind of the tasks a notification rule opens for `event`: who and when come from the rule's action."""
    return TaskKind(key=f"{NOTIFY}{event.key}", label=event.label, model=event.model, title=event.label,
                    done_by=PERSON, assign=_nobody)


def record_id_of(kind: TaskKind, record: Any) -> str:
    if not isinstance(record, kind.model):
        raise TypeError(f"task kind {kind.key!r} is about a {kind.model.__name__}, not a {type(record).__name__}")
    key = getattr(record, kind.record_type.key_field)
    if key is None:
        raise ValueError(f"task kind {kind.key!r}: the record has no {kind.record_type.key_field} yet (flush it first)")
    return str(key)


def open_task(uow: Any, kind: TaskKind, record: Any, *, user: uuid.UUID | None = None, role: int | None = None,
              due_on: date | None = None) -> None:
    """The problem's open task, refreshed, or a new one: written before COMMIT, only if the commit holds."""
    if user is not None and role is not None:
        raise ValueError("a task goes to a person or to a role, not both")
    record_id_of(kind, record)
    uow.events.raise_(TaskOpen(actor=uow.actor, kind=kind, record=record, user=user, role=role, due_on=due_on))


def close_task(uow: Any, kind: TaskKind, record: Any) -> None:
    """The problem is fixed: its open task is done, by the code. Nothing open: nothing happens."""
    close_tasks(uow, (kind,), record)


def close_tasks(uow: Any, kinds: Iterable[TaskKind], record: Any) -> None:
    kinds = tuple(kinds)
    for k in kinds:
        record_id_of(k, record)
    uow.events.raise_(TaskClose(actor=uow.actor, kinds=kinds, record=record))


__all__ = ["CODE", "NOBODY", "NOTIFY", "PERSON", "notify_kind", "TaskClose", "TaskKind", "TaskOpen", "close_task", "close_tasks", "open_task",
           "record_id_of"]
