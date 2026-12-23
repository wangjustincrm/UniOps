"""Connections (phase 2 gaps 5–6, docs/design/connections.md): an outside system's settings, its secret by NAME
only, a schedule, a Test, its runs; the SFTP kind on top of `uniops_base/sftp.py`.

    class Connection(Record, ConnectionMixin, SftpFields, Base, record_type="app.connection", label="Connection",
                     read=CONNECTIONS_READ, write=CONNECTIONS_MANAGE, title="name"):
        __tablename__ = "<prefix>_connections"
    class JobRun(RunRecordMixin, Base): __tablename__ = "<prefix>_job_runs"
    class Setting(SettingRecordMixin, Audited, Base): __tablename__ = "<prefix>_settings"

    SFTP = sftp_kind(gateway=FakeSftp(), environ=os.environ, prefix="APP")
    connections_module(connection_model=Connection, run_model=JobRun, settings_model=Setting, kinds=(SFTP,),
                       prefix="APP", environ=os.environ, latch_role="connections_manager")

The scheduler's loop starts with the application (a start-up hook) unless `loop_seconds` is None, and stops before
the engine is disposed. `app.connections` is the scheduler (tests tick it)."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from uniops_base.app import ModuleDef
from uniops_base.connections.kinds import (
    FAILED, NOT_TRIED, OK, ConnectionKind, SeenKey, Step, TestResult, check_secret_name, secret_name_help,
    secret_name_rule,
)
from uniops_base.connections.models import AFTER_READ, LEAVE, MOVE, ConnectionMixin, SftpFields
from uniops_base.connections.scheduler import JOB, ConnectionJob, ConnectionScheduler, RunFailed
from uniops_base.connections.service import (
    CONNECTIONS_MANAGE, CONNECTIONS_READ, CONNECTIONS_RUN, ConnectionPermissions, ConnectionRead, TestRead, build,
    connection_repository, routers,
)
from uniops_base.connections.sftp_kind import NotStarted, list_read_folder, same_key, sftp_kind
from uniops_base.jobs import Background
from uniops_base.settings_registry import Setting, SettingsRegistry, as_bool
from uniops_base.tasks.kinds import TaskKind

PAUSED_KEY = "connections.automatic_runs_paused"
_REPOSITORIES: dict[type, type] = {}


def connection_list(model: type, kinds: Sequence[ConnectionKind] = ()) -> type:
    """The connection list as the application's saved views see it (views.ViewService.lists["connections"])."""
    if model not in _REPOSITORIES:
        _REPOSITORIES[model] = connection_repository(model, {k.name: k for k in kinds})
    return type("ConnectionList", (), {"read_permission": CONNECTIONS_READ, "repo_cls": _REPOSITORIES[model]})


def latch_task_kind(model: type, role: str) -> TaskKind:
    return TaskKind(key="connections.login_refused", label="Connection login refused", model=model,
                    title="A connection's login was refused",
                    detail="Check the user name, and the password set on the server under the connection's secret "
                           "name; then clear the login latch on the connection's page.",
                    ends="Closes when a manager clears the login latch", assign_role=role, urgent=True)


def connections_module(*, connection_model: type, run_model: type, settings_model: type,
                       kinds: Sequence[ConnectionKind], prefix: str, environ: Mapping[str, str],
                       latch_role: str | None = None, name: str = "connections", path: str = "/connections",
                       loop_seconds: float | None = 30.0, zones: tuple[str, ...] | None = None) -> ModuleDef:
    by_name = {k.name: k for k in kinds}
    if len(by_name) != len(kinds):
        raise ValueError("two connection kinds of the same name")
    registry = SettingsRegistry(settings_model)
    paused = registry.declare(Setting(PAUSED_KEY, True, as_bool, safe=True,
                                      description="Every connection's automatic runs paused (Run now still runs)"))
    latch_kind = latch_task_kind(connection_model, latch_role) if latch_role else None
    built: dict[int, Any] = {}

    def setup(app: Any) -> None:
        background = Background()
        holder: dict[str, Any] = {}
        service, settings_group, latch = build(
            model=connection_model, run_model=run_model, kinds=by_name, environ=environ, prefix=prefix,
            registry=registry, paused_setting=paused, scheduler=_Late(holder), background=background,
            latch_kind=latch_kind, path=path)
        sched = ConnectionScheduler(uow_factory=app.uow_factory, run_model=run_model, model=connection_model,
                                    kinds=by_name, registry=registry, paused_setting=paused, latch=latch)
        holder["s"] = sched
        sched.background = background
        app.connections = sched
        built[id(app)] = (service, settings_group)

        if loop_seconds is not None:
            async def start() -> None:
                background.stop.clear()
                background.spawn(sched.loop(background.stop, loop_seconds), name="connections-scheduler")
            app.startup.append(start)
        app.shutdown.append(background.drain)

    def router(app: Any) -> Any:
        from fastapi import APIRouter
        service, settings_group = built[id(app)]
        both = APIRouter()
        for r in routers(service, settings_group, app.get_uow, path):
            both.include_router(r)
        return both

    return ModuleDef(name=name, setup=setup, app_routers=(router,), permissions=ConnectionPermissions(), zones=zones,
                     task_kinds=(latch_kind,) if latch_kind else ())


class _Late:
    """The scheduler, made after the service that names it."""

    def __init__(self, holder: dict[str, Any]) -> None:
        self._h = holder

    def __getattr__(self, attr: str) -> Any:
        return getattr(self._h["s"], attr)


__all__ = ["AFTER_READ", "CONNECTIONS_MANAGE", "CONNECTIONS_READ", "CONNECTIONS_RUN", "FAILED", "JOB", "LEAVE", "MOVE",
           "NOT_TRIED", "OK", "PAUSED_KEY", "ConnectionJob", "ConnectionKind", "ConnectionMixin", "ConnectionRead",
           "ConnectionScheduler", "NotStarted", "RunFailed", "SeenKey", "SftpFields", "Step", "TestRead", "TestResult",
           "check_secret_name", "connection_list", "connections_module", "latch_task_kind", "list_read_folder",
           "same_key", "secret_name_help", "secret_name_rule", "sftp_kind"]
