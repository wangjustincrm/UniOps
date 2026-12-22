"""The task table's columns, for the application's own declarative base (as notifications/models.py):

    class Task(Record, DataRules, TaskMixin, Base, record_type="app.task", label="Task", read=TASKS_READ,
               write=TASKS_MANAGE, rule_fields=TASK_RULE_FIELDS):
        __tablename__ = "<prefix>_tasks"

A task is about one record (`record_type` + `record_id`) and stores nothing of it: the title and the detail are the
kind's own words, and the record is named at read time, for each reader as their access allows (docs/design/tasks.md §2).
One open task per problem: a partial unique index on `problem` where the state is open."""
from __future__ import annotations

import uuid
from datetime import date, datetime

from sqlalchemy import CheckConstraint, Date, DateTime, Index, Integer, String, Text, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, declared_attr, mapped_column

from uniops_base.data_rules import RuleField
from uniops_base.entities import Audited, Versioned

OPEN, DONE, DISMISSED = "open", "done", "dismissed"
STATES = (OPEN, DONE, DISMISSED)
NORMAL, URGENT = "normal", "urgent"
PRIORITIES = (NORMAL, URGENT)
PROBLEM_MAX = 250
KIND_MAX = 120  # "notify." and a notification event's key (100)


class TaskMixin(Audited, Versioned):
    kind: Mapped[str] = mapped_column(String(KIND_MAX), nullable=False, index=True)
    record_type: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    record_id: Mapped[str] = mapped_column(String(100), nullable=False)
    # what makes it one problem: "<kind>:<record type>:<record id>" (and a rule's step, for a rule's task)
    problem: Mapped[str] = mapped_column(String(PROBLEM_MAX), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)  # the kind's words: never a value of the record
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    assignee_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    assignee_role_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    state: Mapped[str] = mapped_column(String(12), nullable=False, default=OPEN, server_default=OPEN, index=True)
    due_on: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    priority: Mapped[str] = mapped_column(String(10), nullable=False, default=NORMAL, server_default=NORMAL,
                                          index=True)
    rule_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # a notification rule's action opened it
    rule_step: Mapped[str | None] = mapped_column(String(40), nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    closed_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)  # None: by the code
    closed_by_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    close_reason: Mapped[str | None] = mapped_column(String(300), nullable=True)

    @declared_attr.directive
    def __table_args__(cls) -> tuple:  # noqa: N805
        t = cls.__tablename__
        return (
            Index(f"uq_{t}_open_problem", "problem", unique=True, postgresql_where=text(f"state = '{OPEN}'")),
            CheckConstraint("(assignee_user_id IS NULL) <> (assignee_role_id IS NULL)", name=f"ck_{t}_one_assignee"),
            CheckConstraint(f"state IN ('{OPEN}', '{DONE}', '{DISMISSED}')", name=f"ck_{t}_state"),
        )


# What a data rule on the task list may name (docs/design/tasks.md §4): the task's own fields, never the record's.
TASK_RULE_FIELDS = {
    "kind": RuleField("Kind", kind="text"),
    "state": RuleField("State", kind="enum", role="state",
                       choices=((OPEN, "Open"), (DONE, "Done"), (DISMISSED, "Dismissed"))),
    "priority": RuleField("Priority", kind="enum", choices=((NORMAL, "Normal"), (URGENT, "Urgent"))),
    "due_on": RuleField("Due", kind="date"),
    "assignee_user_id": RuleField("Assigned person", kind="person"),
    "record_type": RuleField("Record type", kind="text"),
}

__all__ = ["DISMISSED", "DONE", "KIND_MAX", "NORMAL", "OPEN", "PRIORITIES", "PROBLEM_MAX", "STATES", "TASK_RULE_FIELDS", "URGENT",
           "TaskMixin"]
