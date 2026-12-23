"""Connections over HTTP (docs/design/connections.md §5–§7): the list and the record (a CrudService), Test, Run now,
Pin host key, Clear login latch, a connection's runs, and the "Automatic runs" switch.

Keys: `connections.read` (see them: the secret's NAME and whether it is set, never its value), `connections.run`
(Test and Run now: they reach the outside system and change no setting), `connections.manage` (everything that
changes one, and the switch). What a person changes is audited; Write on says why; the scheduler's own columns are not
audited."""
# No `from __future__ import annotations`: FastAPI must see the closures' real types.
import logging
from collections.abc import Mapping
from datetime import datetime, time
from typing import Annotated, Any

from fastapi import Depends
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator
from sqlalchemy import or_, select

from uniops_base.authorization import requires
from uniops_base.clock import clock
from uniops_base.commands import check_version, require_reason
from uniops_base.connections.kinds import ConnectionKind, check_secret_name, secret_name_help
from uniops_base.connections.models import AFTER_READ, MAX_MINUTES, MIN_MINUTES
from uniops_base.crud_router import resource_router
from uniops_base.errors import BusinessError, InvalidInput
from uniops_base.permissions import PermissionDefinitionProvider
from uniops_base.query import FilterRule, parse_bool
from uniops_base.repository import Repository
from uniops_base.resource import Resource
from uniops_base.routes import Router
from uniops_base.schedule import describe, format_days, is_overdue, parse_days, window_of
from uniops_base.services import CrudService
from uniops_base.settings_group import SettingsGroup
from uniops_base.settings_router import settings_router
from uniops_base.tasks.kinds import close_task, open_task
from uniops_base.views import Preset

logger = logging.getLogger(__name__)

CONNECTIONS_READ = "connections.read"
CONNECTIONS_RUN = "connections.run"
CONNECTIONS_MANAGE = "connections.manage"
MAX_RUNS = 50

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Text255 = Annotated[str, StringConstraints(strip_whitespace=True, max_length=255)]
Folder = Annotated[str, StringConstraints(strip_whitespace=True, max_length=255)]


class ConnectionPermissions(PermissionDefinitionProvider):
    def define(self, ctx):
        g = ctx.group("connections", "Connections")
        read = g.add(CONNECTIONS_READ, "View connections: their settings, the secret's name (never its value), "
                                       "schedule and runs", sort=1)
        read.child(CONNECTIONS_RUN, "Test a connection and run it now (reaches the outside system)", sort=2)
        read.child(CONNECTIONS_MANAGE, "Create and change connections, turn writing on, pin a host key, clear a "
                                       "login latch, pause automatic runs", sort=3)


def _days(v: Any) -> Any:
    if v is None or v == "" or v == []:
        return None
    if isinstance(v, list):  # the form's day chips
        v = ",".join(str(d) for d in v)
    try:
        return format_days(parse_days(v))
    except ValueError as e:
        raise ValueError(str(e)) from None


class _Fields(BaseModel):
    model_config = ConfigDict(extra="forbid")
    host: Text255 | None = None
    port: Annotated[int, Field(ge=1, le=65535)] | None = None
    username: Annotated[str, StringConstraints(strip_whitespace=True, max_length=120)] | None = None
    secret_name: Annotated[str, StringConstraints(strip_whitespace=True, max_length=120)] | None = None
    host_key: Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)] | None = None
    can_read: bool | None = None
    can_write: bool | None = None
    inbound_folder: Folder | None = None
    outbound_folder: Folder | None = None
    processed_folder: Folder | None = None
    error_folder: Folder | None = None
    after_read: str | None = None
    stable_seconds: Annotated[int, Field(ge=0, le=86400)] | None = None
    schedule_minutes: Annotated[int, Field(ge=MIN_MINUTES, le=MAX_MINUTES)] | None = None
    schedule_paused: bool | None = None
    active_from: time | None = None
    active_to: time | None = None
    active_days: Annotated[str, StringConstraints(max_length=40)] | list[str] | None = None  # "Mon,Fri" or the days
    # why writing is turned on (said in the audit, not a column)
    reason: Annotated[str, StringConstraints(max_length=300)] | None = None

    @field_validator("active_days", mode="before")
    @classmethod
    def _norm_days(cls, v: Any) -> Any:
        return _days(v)


class ConnectionCreate(_Fields):
    name: Name
    kind: Annotated[str, StringConstraints(strip_whitespace=True, max_length=40)]


class ConnectionUpdate(_Fields):
    name: Name | None = None


class ConnectionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    kind: str
    kind_label: str = ""
    host: str | None = None
    port: int | None = None
    username: str | None = None
    secret_name: str | None = None  # a NAME
    secret_present: bool = False  # every variable it names is set on this server (looked up, never read out)
    host_key: str | None = None
    can_read: bool = True
    can_write: bool = False
    inbound_folder: str | None = None
    outbound_folder: str | None = None
    processed_folder: str | None = None
    error_folder: str | None = None
    after_read: str = "leave"
    stable_seconds: int = 0
    schedule_minutes: int
    schedule_paused: bool
    active_from: time | None = None
    active_to: time | None = None
    active_days: str | None = None
    schedule_text: str = ""
    auth_failed_at: datetime | None = None
    auth_failed_reason: str | None = None
    last_run_at: datetime | None = None
    last_run_status: str | None = None
    last_run_summary: str | None = None
    last_error: str | None = None
    next_run_at: datetime | None = None
    overdue: bool = False
    active: bool
    created_at: datetime
    updated_at: datetime | None = None
    version: int


class TestStepRead(BaseModel):
    key: str
    label: str
    state: str
    text: str = ""


class SeenKeyRead(BaseModel):
    line: str
    fingerprint: str
    pinned: bool
    matches: bool


class TestRead(BaseModel):
    ok: bool
    steps: list[TestStepRead]
    host_key: SeenKeyRead | None = None
    latched: bool = False  # this Test's refused login latched the connection


class RunNowRead(BaseModel):
    run_id: int


class PinBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    fingerprint: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    version: int


class VersionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int


class RunRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    trigger: str
    status: str
    started_at: datetime
    finished_at: datetime | None = None
    summary: dict | None = None
    error: str | None = None


class AutomaticRuns(BaseModel):
    paused: bool


class AutomaticRunsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    paused: bool
    reason: Annotated[str, StringConstraints(max_length=300)] | None = None  # turning them on says why


_RULE_FIELDS = ("kind", "host", "port", "username", "secret_name", "host_key", "can_read", "can_write",
                "inbound_folder", "outbound_folder", "processed_folder", "error_folder", "after_read", "stable_seconds")
_LIST_FIELDS = ("name", "kind", "host", "port", "username", "can_read", "can_write", "after_read", "schedule_minutes",
                "schedule_paused", "auth_failed_at", "last_run_at", "last_run_status", "next_run_at", "active",
                "created_at", "updated_at")


def connection_repository(the_model: type, kinds: Mapping[str, ConnectionKind]) -> type:
    model = the_model
    needs_attention = or_(model.schedule_paused.is_(True), model.last_run_status.in_(("FAILED", "PARTIAL")),
                          model.auth_failed_at.is_not(None))

    class ConnectionRepository(Repository):
        model = the_model
        display_only = {"inbound_folder": "a folder path: set in the form",
                        "outbound_folder": "a folder path: set in the form",
                        "processed_folder": "a folder path: set in the form",
                        "error_folder": "a folder path: set in the form",
                        "secret_present": "whether a secret is set: never searched for",
                        "auth_failed_reason": "the last refused login's words",
                        "active_days": "a schedule's days: read with the schedule",
                        "schedule_text": "the schedule in words", "kind_label": "the kind's name",
                        "last_run_summary": "the last run's words", "last_error": "the last error's words",
                        "overdue": "worked out from the schedule when read"}
        search_fields = ("name", "host")
        # never list fields: not echoed in a filter error, not offered as a column or a filter
        meta_hidden = ("secret_name", "host_key")
        list_fields = _LIST_FIELDS
        filterable = {"needs_attention": FilterRule(needs_attention, kind="bool", cast=parse_bool)}
        labels = {"schedule_minutes": "Every (minutes)", "schedule_paused": "Paused", "last_run_at": "Last run",
                  "last_run_status": "Last run status", "next_run_at": "Next run", "after_read": "After read",
                  "stable_seconds": "Stable (seconds)", "auth_failed_at": "Login refused at", "can_read": "Read",
                  "can_write": "Write", "inbound_folder": "Read folder", "processed_folder": "Archive folder",
                  "error_folder": "Error folder", "outbound_folder": "Write folder", "secret_name": "Secret name",
                  "needs_attention": "Needs attention", "active": "Active", "kind_label": "Kind",
                  "schedule_text": "Schedule"}
        enums = {"kind": tuple(kinds), "after_read": AFTER_READ,
                 "last_run_status": ("RUNNING", "SUCCEEDED", "PARTIAL", "FAILED")}
        default_sort = ("name",)
        groupable = ("kind", "can_read", "can_write", "schedule_paused", "last_run_status", "active")
        presets = (Preset("all", "All"),
                   Preset("attention", "Needs attention",
                          {"filters": [{"field": "needs_attention", "op": "eq", "value": "true"}]}),
                   Preset("inactive", "Inactive", {"filters": [{"field": "active", "op": "eq", "value": "false"}]}),
                   Preset("login_refused", "Login refused",
                          {"filters": [{"field": "auth_failed_at", "op": "not_null", "value": None}]}))

    return ConnectionRepository


def build(*, model: type, run_model: type, kinds: Mapping[str, ConnectionKind], environ: Mapping[str, str],
          prefix: str, registry: Any, paused_setting: Any, scheduler: Any, background: Any,
          latch_kind: Any | None, path: str = "/connections") -> tuple[type, type, Any]:
    """The service, the settings group and the custom routes, over the module's own model and kinds."""
    Repo = connection_repository(model, kinds)

    def kind_of(name: str) -> ConnectionKind:
        k = kinds.get(name)
        if k is None:
            raise InvalidInput("connection.kind", f"not a kind of connection here: {', '.join(kinds)}",
                               {"field": "kind"})
        return k

    def window_check(values: Mapping[str, Any]) -> None:
        start, end = values.get("active_from"), values.get("active_to")
        if (start is None) != (end is None):
            raise InvalidInput("connection.active_window", "give both the start and the end of the active hours, or "
                               "neither", {"field": "active_to" if start is not None else "active_from"})

    async def automatic_runs_on(session: Any) -> bool:
        return not await registry.get(session, paused_setting)

    class ConnectionService(CrudService):
        repo_cls = Repo
        read_schema = ConnectionRead
        create_schema = ConnectionCreate
        update_schema = ConnectionUpdate
        read_permission = CONNECTIONS_READ
        write_permission = CONNECTIONS_MANAGE
        resource = Resource(path=path, tags=("connections",), history=True, export=False, suggest=False)
        unique_constraints = {f"{model.__tablename__}_name_key": ("connection.name_taken", "name")}

        def to_read(self, entity: Any) -> ConnectionRead:
            out = super().to_read(entity)
            k = kinds.get(entity.kind)
            out.kind_label = k.label if k else f"{entity.kind} (not declared)"
            names = k.secret_variables(entity.secret_name) if (k and entity.secret_name) else []
            out.secret_present = bool(names) and all(environ.get(n) for n in names)  # presence only
            out.schedule_text = describe(entity.schedule_minutes, window_of(entity), entity.schedule_paused)
            return out

        async def enrich(self, rows: list[ConnectionRead], entities: list[Any]) -> None:
            if await automatic_runs_on(self.s):
                now = clock().now()
                for r in rows:
                    r.overdue = is_overdue(now, next_run_at=r.next_run_at, minutes=r.schedule_minutes,
                                           active=r.active, paused=r.schedule_paused, window=window_of(r))

        async def meta(self) -> dict[str, Any]:
            out = await super().meta()
            out["kinds"] = [{"value": k.name, "label": k.label, "fields": list(k.fields), "required": list(k.required),
                             "default_minutes": k.default_minutes} for k in kinds.values()]
            out["secret_name_help"] = secret_name_help(prefix)
            return out

        def _check(self, values: Mapping[str, Any]) -> ConnectionKind:
            k = kind_of(values.get("kind") or "")
            k.check_values(values)
            check_secret_name(prefix, values.get("secret_name"))
            window_check(values)
            return k

        async def _writing_on(self, k: ConnectionKind, entity: Any, reason: str | None) -> None:
            why = require_reason(reason, code="connection.write_reason",
                                 message="say why writing is turned on (a few words)")
            if k.on_write_on is not None:
                await k.on_write_on(self.uow, entity)
            self.audit_reason(f"writing turned on: {why}")

        async def validate_create(self, data: ConnectionCreate) -> None:
            values = data.model_dump()
            k = self._check(values)
            if data.can_write:
                await self._writing_on(k, None, data.reason)

        def build(self, values: dict[str, Any]) -> Any:
            values.pop("reason", None)
            k = kinds[values["kind"]]
            if values.get("schedule_minutes") is None:
                values["schedule_minutes"] = k.default_minutes
            for f, default in (("can_read", True), ("can_write", False), ("after_read", "leave"),
                               ("stable_seconds", 0), ("schedule_paused", True)):
                if values.get(f) is None:
                    values[f] = default
            return super().build(values)

        async def before_update(self, entity: Any, changes: dict[str, Any]) -> None:
            reason = changes.pop("reason", None)
            for f in ("can_read", "can_write", "after_read", "stable_seconds", "schedule_minutes", "schedule_paused"):
                if f in changes and changes[f] is None:
                    raise InvalidInput("connection.field_required", f"{f} cannot be empty", {"field": f})
            merged = {f: getattr(entity, f) for f in (*_RULE_FIELDS, "active_from", "active_to")} | changes
            k = self._check(merged)
            if changes.get("can_write") and not entity.can_write:
                await self._writing_on(k, entity, reason)

        async def _load(self, id: int, *, write: bool = False) -> Any:
            entity = await self.repo.get(id, for_update=write)
            await self._see(id, for_write=write)
            return entity

        @requires(CONNECTIONS_RUN)
        async def test(self, id: int) -> TestRead:
            """Reads only; a refused login latches the connection (and opens its task), as a run's does."""
            entity = await self._load(id)
            k = kind_of(entity.kind)
            result = await k.test(entity)
            latched = False
            if result.login_refused is not None and entity.auth_failed_at is None:
                await latch(self.uow, entity.id, result.login_refused)
                latched = True
            logger.info("connection test %s: %s", entity.id, "ok" if result.ok else
                        next((s.key for s in result.steps if s.state != "ok"), "?"))
            return TestRead(ok=result.ok, steps=[TestStepRead(**vars(s)) for s in result.steps],
                            host_key=SeenKeyRead(**vars(result.host_key)) if result.host_key else None,
                            latched=latched)

        @requires(CONNECTIONS_RUN)
        async def run_now(self, id: int) -> RunNowRead:
            """Its run now, whatever its schedule; never beside one already running."""
            entity = await self._load(id)
            if not entity.active:
                raise BusinessError("connection.inactive", "activate the connection before running it")
            if entity.auth_failed_at is not None:
                raise BusinessError("connection.latched", "the last login was refused: clear the login latch first")
            job = scheduler.connection(entity.id)
            run_id = await job.claim(trigger="MANUAL", force=True)
            if run_id is None:
                raise BusinessError("run.already_running", f"{entity.name} is running; wait for it to finish")
            background.spawn(job.execute(run_id), name=f"connection-{entity.id}-run-{run_id}")
            return RunNowRead(run_id=run_id)

        @requires(CONNECTIONS_MANAGE)
        async def pin_host_key(self, id: int, body: PinBody) -> ConnectionRead:
            """Pins the key the server shows now, only when it is the one the person compared (its fingerprint)."""
            entity = await self._load(id, write=True)
            check_version(entity, body.version)
            k = kind_of(entity.kind)
            if k.host_key is None:
                raise BusinessError("connection.no_host_key", f"{k.label} has no host key")
            try:
                seen = await k.host_key(entity)
            except Exception as e:  # noqa: BLE001 — said in words, never the library's text
                raise BusinessError("connection.host_key_unread", k.readable(e)) from None
            if seen.fingerprint != body.fingerprint:
                raise BusinessError("connection.host_key_changed", "The server now shows another key than the one you "
                                    "compared: run the Test again")
            self.audit_reason(f"host key pinned: {seen.fingerprint}")
            entity.host_key = seen.line
            await self.s.flush()
            return await self._read_one(entity)

        @requires(CONNECTIONS_MANAGE)
        async def clear_latch(self, id: int, body: VersionBody) -> ConnectionRead:
            entity = await self._load(id, write=True)
            check_version(entity, body.version)
            if entity.auth_failed_at is None:
                raise BusinessError("connection.not_latched", "this connection's login is not latched")
            self.audit_reason("login latch cleared")
            entity.auth_failed_at, entity.auth_failed_reason = None, None
            await self.s.flush()
            if latch_kind is not None:
                close_task(self.uow, latch_kind, entity)
            return await self._read_one(entity)

        @requires(CONNECTIONS_READ)
        async def runs(self, id: int) -> list[RunRead]:
            await self._load(id)
            m = run_model
            rows = (await self.s.execute(select(m).where(m.job == scheduler.job_name, m.scope == f"connection:{id}")
                                         .order_by(m.started_at.desc(), m.id.desc()).limit(MAX_RUNS))).scalars()
            return [RunRead.model_validate(r) for r in rows]

    async def latch(uow: Any, conn_id: int, words: str) -> None:
        """No login again (runs and Test) until a manager clears it: a refused login repeated every few minutes
        locks the partner's account. Audited (a fact a person must act on); the task asks a manager to look."""
        entity = (await uow.session.execute(select(model).where(model.id == conn_id).with_for_update()
                                            .execution_options(populate_existing=True))).scalar_one()
        if entity.auth_failed_at is not None:
            return
        uow.set_reason("login refused: latched")
        entity.auth_failed_at, entity.auth_failed_reason = clock().now(), words[:300]
        await uow.session.flush()
        if latch_kind is not None:
            open_task(uow, latch_kind, entity)

    class AutomaticRunsSettings(SettingsGroup):
        read_schema = AutomaticRuns
        update_schema = AutomaticRunsUpdate
        fields = {"paused": paused_setting}
        read_permission, write_permission = CONNECTIONS_READ, CONNECTIONS_MANAGE
        tags = ("connections",)

        def reason_for(self, changes: dict[str, Any]) -> str:
            if changes["paused"]:
                return "automatic runs off"
            why = require_reason(self.body.reason, code="connections.runs_reason",
                                 message="say why automatic runs are turned on (a few words)")
            return f"automatic runs on: {why}"

    AutomaticRunsSettings.registry = registry
    AutomaticRunsSettings.path = f"{path.rstrip('/')}-settings"

    return ConnectionService, AutomaticRunsSettings, latch


def routers(service: type, settings_group: type, get_uow: Any, path: str = "/connections") -> list[Any]:
    UoW = Annotated[Any, Depends(get_uow)]
    custom = Router(prefix=path, tags=["connections"])

    @custom.post("/{id}/test", response_model=TestRead)
    async def test(id: int, u: UoW) -> TestRead:
        return await service(u).test(id)

    @custom.post("/{id}/run", response_model=RunNowRead)
    async def run_now(id: int, u: UoW) -> RunNowRead:
        return await service(u).run_now(id)

    @custom.post("/{id}/pin-host-key", response_model=ConnectionRead)
    async def pin(id: int, body: PinBody, u: UoW) -> ConnectionRead:
        return await service(u).pin_host_key(id, body)

    @custom.post("/{id}/clear-latch", response_model=ConnectionRead)
    async def clear(id: int, body: VersionBody, u: UoW) -> ConnectionRead:
        return await service(u).clear_latch(id, body)

    @custom.get("/{id}/runs", response_model=list[RunRead])
    async def runs(id: int, u: UoW) -> list[RunRead]:
        return await service(u).runs(id)

    return [resource_router(service, uow=get_uow, custom=custom), settings_router(settings_group, uow=get_uow)]


__all__ = ["CONNECTIONS_MANAGE", "CONNECTIONS_READ", "CONNECTIONS_RUN", "AutomaticRuns", "AutomaticRunsUpdate",
           "ConnectionCreate", "ConnectionPermissions", "ConnectionRead", "ConnectionUpdate", "RunRead", "TestRead",
           "build", "connection_repository", "routers"]
