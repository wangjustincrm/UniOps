"""The audit log's read side in the base (docs/design/audit-log.md, slice 1: the Requests tab), ≈ ABP Pro's audit log
UI, domain-free: the module gives its tables, the base gives the keys,
the lists and the detail.

    MODULE = audit_log_module(log_model=DemoAuditLog, action_model=DemoAuditLogAction, change_model=AuditRecord)

- Keys (group "Audit", §3.3): `audit.read` (the Changes tab, slice 2), its child `audit.read_all` (every change, any
  record, deleted ones too), and `audit.requests.read` (this slice's tab: method, route, IP, status, errors, the
  actions with their parameters).
- `GET /audit-logs` (+ meta, suggest): the saved requests and background scopes, newest first; presets All, Failed,
  Changed records, Background, Login-as. Never exported (who did what, with parameters).
- `GET /audit-logs/{id}/detail`: the log, its actions (parameters masked by sensitive.py) and its entity changes. The
  changes are named (record type, id, action, when) only to `audit.read_all`; anyone else gets their count
  (`changes_hidden`). Before / after values come with slice 2, where row and field access apply to them.
- Login-as: `impersonator_name` on the row (who acted as `user_name`), a preset and a filter.
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, field_serializer
from sqlalchemy import select

from uniops_base.app import ModuleDef
from uniops_base.authorization import may, requires
from uniops_base.errors import NotFound
from uniops_base.permissions import PermissionDefinitionProvider
from uniops_base.query import FilterRule
from uniops_base.repository import Repository
from uniops_base.resource import Resource
from uniops_base.routes import Router
from uniops_base.sensitive import mask, mask_parameters
from uniops_base.services import ReadOnlyService
from uniops_base.views import Preset

AUDIT_READ = "audit.read"
AUDIT_READ_ALL = "audit.read_all"
AUDIT_REQUESTS_READ = "audit.requests.read"
KINDS = ("request", "job", "outbox", "intake", "cli")


class AuditPermissions(PermissionDefinitionProvider):
    def define(self, ctx):
        g = ctx.group("audit", "Audit")
        changes = g.add(AUDIT_READ, "View the changes of records you can read", sort=1)
        changes.child(AUDIT_READ_ALL, "View every change, of any record, deleted ones too", sort=2)
        g.add(AUDIT_REQUESTS_READ, "View the request log: who called what, from where, the outcome and the parameters",
              sort=3)


class AuditLogRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    kind: str
    name: str | None = None
    correlation_id: str
    user_id: uuid.UUID | None = None
    user_name: str | None = None
    impersonator_user_id: uuid.UUID | None = None  # Login-as: the real person behind user_name
    impersonator_name: str | None = None
    role: str | None = None
    client_ip: str | None = None
    network_zones: list[str] | None = None
    browser_info: str | None = None
    http_method: str | None = None
    url: str | None = None
    route: str | None = None
    http_status: int | None = None
    execution_time: datetime
    execution_duration_ms: int | None = None
    error_code: str | None = None
    has_exception: bool = False
    entity_changes: int = 0


class AuditLogActionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    service_name: str
    method_name: str
    parameters: Any = None
    execution_time: datetime
    execution_duration_ms: int | None = None

    @field_serializer("parameters", when_used="json")
    def _masked(self, value: Any) -> Any:
        """Masked when read too (rows written before a path was declared sensitive)."""
        return mask_parameters(self.service_name, value)


class ChangeNamed(BaseModel):
    """A change of the request, named without its values (slice 1)."""
    model_config = ConfigDict(from_attributes=True)

    id: int
    at: datetime
    action: str
    entity: str
    entity_id: str | None = None


class AuditLogDetail(AuditLogRead):
    exceptions: str | None = None
    comments: Any = None
    extra: Any = None
    actions: list[AuditLogActionRead] = []
    changes: list[ChangeNamed] = []
    changes_hidden: int = 0

    @field_serializer("exceptions", when_used="json")
    def _masked_exceptions(self, value: str | None) -> str | None:
        """Emails and phones a stored error quotes, masked (old rows too)."""
        return mask("free_text", value) if value else value


def audit_log_module(*, log_model: type, action_model: type, change_model: type, name: str = "audit") -> ModuleDef:
    """The audit log's lists over a module's own tables (auditing/models.py mixins; the change model is its
    audit_model with `audit_log_id`)."""
    log, action, change = log_model, action_model, change_model

    class AuditLogRepository(Repository):
        model = log
        display_only = {"browser_info": "the request's browser: read in the entry",
                        "url": "the request's address: read in the entry"}
        search_fields = ("correlation_id", "user_name", "impersonator_name", "route", "url", "error_code", "name")
        list_fields = ("id", "kind", "name", "correlation_id", "user_name", "impersonator_name", "role", "client_ip",
                       "http_method", "route", "http_status", "execution_time", "execution_duration_ms",
                       "error_code", "entity_changes")
        labels = {"execution_time": "Time", "execution_duration_ms": "Duration (ms)", "http_method": "Method",
                  "http_status": "Status", "user_name": "User", "impersonator_name": "Login-as by",
                  "correlation_id": "Correlation id", "error_code": "Error", "entity_changes": "Changes",
                  "kind": "Kind", "route": "Route", "client_ip": "IP"}
        enums = {"kind": KINDS, "http_method": ("GET", "POST", "PUT", "PATCH", "DELETE")}
        filterable = {
            "has_exception": FilterRule(log.exceptions.is_not(None), kind="bool",
                                        cast=lambda v: str(v).lower() == "true"),
            "login_as": FilterRule(log.impersonator_user_id.is_not(None), kind="bool",
                                   cast=lambda v: str(v).lower() == "true"),
        }
        default_sort = ("-execution_time",)
        meta_hidden = ("id", "user_id", "impersonator_user_id")  # UUIDs: the rows carry them, never a column
        groupable = ("kind", "user_name", "route", "http_status", "http_method", "error_code")
        suggestable = ("user_name", "route", "error_code")
        presets = (
            Preset("all", "All"),
            Preset("failed", "Failed", {"filters": [{"field": "http_status", "op": "gte", "value": 400}]}),
            Preset("changed", "Changed records", {"filters": [{"field": "entity_changes", "op": "gt", "value": 0}]}),
            Preset("background", "Background", {"filters": [{"field": "kind", "op": "in",
                                                             "value": ["job", "outbox", "intake"]}]}),
            Preset("login_as", "Login-as", {"filters": [{"field": "login_as", "op": "eq", "value": "true"}]}),
        )

    class AuditLogService(ReadOnlyService):
        repo_cls = AuditLogRepository
        read_schema = AuditLogRead
        read_permission = AUDIT_REQUESTS_READ
        # who did what, with parameters: read here, never handed out in bulk; GET /{id} is the detail below (a UUID)
        resource = Resource(path="/audit-logs", tags=("audit",), export=False, get=False)

        def to_read(self, e: Any) -> AuditLogRead:
            out = AuditLogRead.model_validate(e, from_attributes=True)
            out.has_exception = e.exceptions is not None
            return out

        @requires(AUDIT_REQUESTS_READ)
        async def detail(self, id: uuid.UUID) -> AuditLogDetail:
            s = self.uow.session
            row = await s.get(log, id)
            if row is None:
                raise NotFound("AuditLog", id)
            actions = (await s.execute(select(action).where(action.audit_log_id == id)
                                       .order_by(action.id))).scalars().all()
            changes = (await s.execute(select(change).where(change.audit_log_id == id)
                                       .order_by(change.id))).scalars().all()
            named = await may(self.uow, AUDIT_READ_ALL)  # slice 1: named to read_all only, values never
            return AuditLogDetail(**self.to_read(row).model_dump(), exceptions=row.exceptions, comments=row.comments,
                                  extra=row.extra, actions=[AuditLogActionRead.model_validate(a) for a in actions],
                                  changes=[ChangeNamed.model_validate(c) for c in changes] if named else [],
                                  changes_hidden=0 if named else len(changes))

    def detail_router(get_uow):
        from fastapi import Depends
        r = Router(prefix="/audit-logs", tags=["audit"])

        @r.get("/{id}/detail", response_model=AuditLogDetail)
        async def audit_log_detail(id: uuid.UUID, u: Any = Depends(get_uow)):  # noqa: B008
            return await AuditLogService(u).detail(id)

        return r

    return ModuleDef(name=name, services=(AuditLogService,), routers=(detail_router,), permissions=AuditPermissions())
