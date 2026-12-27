"""Tasks (phase 2 gap 4, docs/design/tasks.md): what someone must do about one record, one open task per problem.

    ModuleDef(name="contacts", …, task_kinds=(CONTACT_NO_OWNER,))     # kinds.py: TaskKind
    open_task(uow, CONTACT_NO_OWNER, contact) / close_task(…)          # in the business transaction
    tasks_module(task_model=Task)                                      # models.py: the table, as a record type
    ViewService.lists = {…, "tasks": task_list(Task)}                 # All tasks' saved views and presets

`sinks`: per kind-key prefix ("orders."), another inbox the module's tasks also (mirror=True) or only go to
(engine.py's TaskSink)."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from uniops_base.app import ModuleDef
from uniops_base.deletion import Reference
from uniops_base.tasks.engine import Opening, Tasks, TaskSink
from uniops_base.tasks.kinds import CODE, PERSON, TaskKind, close_task, close_tasks, open_task
from uniops_base.tasks.models import DISMISSED, DONE, NORMAL, OPEN, TASK_RULE_FIELDS, URGENT, TaskMixin
from uniops_base.tasks.service import TASKS_MANAGE, TASKS_READ, TaskPermissions, routers, task_list


def tasks_module(*, task_model: type, sinks: Mapping[str, TaskSink] | None = None, name: str = "tasks",
                 zones: tuple[str, ...] | None = None) -> ModuleDef:
    """`task_model`: the application's table (TaskMixin), a record type whose read is TASKS_READ."""
    engines: dict[int, Tasks] = {}  # one per application built with this module

    def setup(app: Any) -> None:
        engines[id(app)] = Tasks(app, task_model=task_model, sinks=sinks, directory=app.directory)
        app.tasks = engines[id(app)]

    def router(app: Any) -> Any:
        from fastapi import APIRouter
        both = APIRouter()
        for r in routers(engines[id(app)], app.get_uow):
            both.include_router(r)
        return both

    return ModuleDef(name=name, setup=setup, app_routers=(router,), permissions=TaskPermissions(), zones=zones,
                     needs_directory=True,
                     references=(Reference("task", "tasks", task_model, key_column="record_id"),))


__all__ = ["CODE", "DISMISSED", "DONE", "NORMAL", "OPEN", "PERSON", "TASKS_MANAGE", "TASKS_READ", "TASK_RULE_FIELDS",
           "URGENT", "Opening", "TaskKind", "TaskMixin", "TaskPermissions", "TaskSink", "Tasks", "close_task",
           "close_tasks", "open_task", "task_list", "tasks_module"]
