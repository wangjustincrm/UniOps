"""Tasks (phase-2 gap 4, docs/design/tasks.md §7): the base's task table on the demo's base, and the module that writes
and lists it. My tasks for every signed-in person; All tasks for tasks.read (the administrator, the seed); Reassign,
Change due date and Dismiss for tasks.manage. What asks people to do something is the contacts module's
(contacts/tasks.py: a contact without an owner)."""
from __future__ import annotations

from uniops_base.data_rules import DataRules
from uniops_base.records import Record
from uniops_base.tasks import TASK_RULE_FIELDS, TASKS_MANAGE, TASKS_READ, TaskMixin, tasks_module

from demo_app.db import DemoBase


class Task(Record, DataRules, TaskMixin, DemoBase, record_type="tasks.task", label="Task", read=TASKS_READ,
           write=TASKS_MANAGE, rule_fields=TASK_RULE_FIELDS):
    __tablename__ = "demo_tasks"


MODULE = tasks_module(task_model=Task)
