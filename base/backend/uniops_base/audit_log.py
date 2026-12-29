"""The audit log's read side in the base (docs/design/audit-log.md, slices 1–2: the Requests and Changes tabs), ≈ ABP
Pro's audit log UI, domain-free: the module gives its tables, the base gives the keys, the lists and the details.

    MODULE = audit_log_module(log_model=DemoAuditLog, action_model=DemoAuditLogAction, change_model=AuditRecord)

- Keys (group "Audit", §3.3): `audit.read` (the Changes tab), its child `audit.read_all` (every change, any record,
  deleted ones too), and `audit.requests.read` (the Requests tab: method, route, IP, status, errors, the actions with
  their parameters).
- `GET /audit-logs` (+ meta, suggest): the saved requests and background scopes, newest first; presets All, Failed,
  Changed records, Background, Login-as. Never exported (who did what, with parameters).
- `GET /audit-logs/{id}/detail`: the log, its actions (parameters masked by sensitive.py) and the changes it made
  that the reader may see in the Changes tab (with their values); the others only counted (`changes_hidden`). When
  the reader may not see all it changed (a hidden change, a withheld field), the parameters are left out too
  (`parameters_withheld` says why): the request body carries those values.
- `GET /audit-changes` (+ meta, suggest, export.csv): the Changes tab (§3.5 row access). Without `audit.read_all`, a change is
  listed only when the reader holds its record type's read (and its parents') and the record is still visible to them
  (the list's own data scope, as a subquery: paging and totals stay exact); a part's change follows its root
  (`__part_of__`); a deleted record and a table that is no record type: `audit.read_all` only. Its CSV export (§3.7,
  Q5) needs `audit.export`: the rows as this reader sees them, no before / after, and the export itself always saved.
- `GET /audit-changes/{id}`: one change with its before / after, as the record's history shows them (§3.6): sensitive
  paths masked, fields hidden from the reader left out and counted (`withheld`).
- Each change names its record: its type's label, its title (`title=` of the record type; "#<id>" when there is none
  or the reader may not see that field), and the record to link to while the reader may open it (`record`), or
  `record_state` (deleted, no_access, not_visible, untyped: said in words on the page).
- Search reaches Who, Reason and the table only, never a before / after value.
- Login-as: `impersonator_name` on the row (who acted as `user_name`), a preset and a filter.
- The Security tab, only with `security_model=` (the module's security_log.py table): `audit.security.read`, a child of
  `audit.read`; `GET /audit-security` (+ meta, suggest, one event): refusals, sign-ins and sign-outs, Login-as, accounts
  linked, data filters turned off and every start-up, newest first, in words; filters on level, what, person and time.
  Never exported.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, field_serializer
from sqlalchemy import String, and_, cast, false, or_, select

from uniops_base.app import ModuleDef
from uniops_base.authorization import may, requires
from uniops_base.data_filter import spec_for
from uniops_base.errors import NotFound
from uniops_base.field_access import hidden, plan_of, withhold
from uniops_base.permissions import PermissionDefinitionProvider
from uniops_base.query import FilterRule, Page, QuerySpec
from uniops_base.record_access import RecordAccess
from uniops_base.records import RECORD_TYPES, RecordType
from uniops_base.registry import Registry
from uniops_base.repository import Repository
from uniops_base.resource import Resource
from uniops_base.routes import Router
from uniops_base.sensitive import mask, mask_change, mask_parameters, sensitive_of
from uniops_base.services import ReadOnlyService
from uniops_base.views import Preset

AUDIT_READ = "audit.read"
AUDIT_READ_ALL = "audit.read_all"
AUDIT_REQUESTS_READ = "audit.requests.read"
AUDIT_EXPORT = "audit.export"
AUDIT_SECURITY_READ = "audit.security.read"
KINDS = ("request", "job", "outbox", "intake", "cli")


class AuditPermissions(PermissionDefinitionProvider):
    def __init__(self, *, security: bool = False) -> None:
        self.security = security  # the Security tab: only where the module keeps a security log

    def define(self, ctx):
        g = ctx.group("audit", "Audit")
        changes = g.add(AUDIT_READ, "View the changes of records you can read", sort=1)
        changes.child(AUDIT_READ_ALL, "View every change, of any record, deleted ones too", sort=2)
        changes.child(AUDIT_EXPORT, "Export the changes you see (CSV)", sort=3)
        if self.security:
            changes.child(AUDIT_SECURITY_READ, "View the security log: refusals, sign-ins, Login-as, filters turned off, "
                          "and what the server started with", sort=3)
        g.add(AUDIT_REQUESTS_READ, "View the request log: who called what, from where, the outcome and the parameters",
              sort=4)


class SecurityLogRead(BaseModel):
    """One security event (security_log.py), as the Security tab shows it: the line in words and the detail."""
    model_config = ConfigDict(from_attributes=True)

    id: int
    at: datetime
    level: str
    action: str
    text: str
    user_name: str | None = None
    role: str | None = None
    permission: str | None = None
    route: str | None = None
    client_ip: str | None = None
    correlation_id: str | None = None
    detail: dict[str, Any] | None = None


# Every security event's action and how the Security tab names it: the list's `action` enum (its /meta `enum_labels`),
# so a new event is offered in the filter and named in the list without a web change. tests/test_security_actions.py
# checks that every event the code sends is here and is not worded as a refusal unless it is one.
SECURITY_ACTIONS: dict[str, str] = {
    "permission_denied": "Refused", "transition_refused": "Step refused", "record_file_refused": "File refused",
    "record_print_refused": "Print refused", "data_filter_disabled": "Data filter turned off",
    "server_started": "Server started", "starting_set_applied": "Starting set applied",
    "break_glass_admin": "Break-glass admin", "identity_moved": "Identity moved from identity-api",
    "login_succeeded": "Signed in", "login_failed": "Sign-in failed", "logout": "Signed out",
    "sessions_revoked": "Sessions ended", "impersonation_started": "Login-as started",
    "impersonation_ended": "Login-as ended", "sign_in_account_linked": "Account linked",
    "sign_in_account_unlinked": "Account unlinked", "user_email_changed": "E-mail address changed",
    "idp_sign_in_succeeded": "Provider sign-in", "idp_sign_in_failed": "Provider sign-in failed",
    "idp_client_refused": "Provider refused a client", "idp_account_locked": "Provider account locked",
    "idp_address_locked": "Provider address locked", "idp_account_address_locked": "Provider account locked at an address",
    "idp_address_locked_spray": "Provider address locked (many accounts)",
    "idp_account_unlocked": "Provider account unlocked", "idp_code_sent": "Provider sign-in code sent",
    "idp_code_resend_refused": "Provider code resend refused", "idp_session_ended": "Provider session ended",
    "idp_backchannel_failed": "Provider sign-out not delivered", "backchannel_logout_refused": "Sign-out message refused",
    "idp_password_expired": "Password expired", "idp_password_changed": "Password changed",
    "idp_password_change_refused": "Password change refused", "idp_reset_link_sent": "Password link sent",
    "idp_reset_completed": "Password set by link", "idp_reset_link_refused": "Password link not sent",
    "idp_key_created": "Signing key published", "idp_key_dropped": "Signing key dropped",
    "idp_key_rotated": "Signing key rotated",
    "user_role_granted": "Role given", "user_role_revoked": "Role taken off",
    "user_permissions_changed": "Person's keys changed", "role_permissions_changed": "Role's keys changed",
    "org_unit_role_added": "Role given to a unit", "org_unit_role_removed": "Role taken off a unit",
    "org_unit_member_added": "Unit member added", "org_unit_member_removed": "Unit member removed",
    "user_deactivated": "Person deactivated", "user_reactivated": "Person reactivated",
    "role_retired": "Role retired", "role_default_changed": "Role's Default changed",
    "role_zone_changed": "Role's network zone changed",
    "data_access_changed": "Data access changed", "field_access_changed": "Field access changed",
    "user_sign_in_code_changed": "Sign-in code turned on or off for a person",
    "sign_in_code_mode_changed": "Who is asked for a sign-in code changed",
}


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


class RecordKeyRead(BaseModel):
    type: str
    key: str | int


class ChangeRead(BaseModel):
    """One row of the Changes tab: who changed which record, when, why (no values: they are in the entry)."""
    model_config = ConfigDict(from_attributes=True)

    id: int
    at: datetime
    user_name: str
    impersonator_name: str | None = None  # Login-as: the real person behind user_name
    action: str
    entity: str
    entity_id: str | None = None
    reason: str | None = None
    audit_log_id: uuid.UUID | None = None
    record_type: str | None = None  # the record type's key (a part: its root's); None: a table that is no record type
    record_type_label: str = ""
    record_title: str = ""
    record: RecordKeyRead | None = None  # where to open it: only while the reader may
    # open: the reader may open it · deleted: it is gone · no_access: the reader may not read its type · not_visible:
    # they read the type, not this record (outside their rows) · untyped: a table that is no record type
    record_state: Literal["open", "deleted", "no_access", "not_visible", "untyped"] = "untyped"


class ChangeEntry(ChangeRead):
    """One change with its values, as the record's history shows them (§3.6)."""
    before: dict[str, Any] | None = None
    after: dict[str, Any] | None = None
    withheld: int = 0  # fields hidden from the reader, left out of before / after


class AuditLogDetail(AuditLogRead):
    exceptions: str | None = None
    comments: Any = None
    extra: Any = None
    actions: list[AuditLogActionRead] = []
    changes: list[ChangeEntry] = []
    changes_hidden: int = 0  # the request's changes the reader may not see in the Changes tab
    # The actions' parameters are left out (None) when the reader may not see all of what the request changed: the
    # body carries the values its changes hide (rows past their data rules, fields their field access hides). Why,
    # in words; None: shown.
    parameters_withheld: str | None = None

    @field_serializer("exceptions", when_used="json")
    def _masked_exceptions(self, value: str | None) -> str | None:
        """Emails and phones a stored error quotes, masked (old rows too)."""
        return mask("free_text", value) if value else value


@dataclass(frozen=True)
class Target:
    """A table of the audit trail that names a record: a record type's own rows, or a part of one (its changes follow
    the root, §3.5)."""
    table: str
    model: type
    root: RecordType
    part_fk: str | None = None  # a part: its column that names the root
    root_key: str = "id"  # the root's column that column names


def targets_of(registry: Registry[str, RecordType]) -> dict[str, Target]:
    """table → Target, for every record type of `registry` on a table and every part (`__part_of__`) of one."""
    out: dict[str, Target] = {}
    for key in registry.keys():
        rt = registry.get(key)
        if not rt.virtual:
            out[rt.model.__tablename__] = Target(rt.model.__tablename__, rt.model, rt)
    roots = {t.model: t.root for t in out.values()}
    for model in {t.model for t in out.values()}:
        for mapper in model.registry.mappers:
            cls = mapper.class_
            part = cls.__dict__.get("__part_of__")
            root = roots.get(getattr(part, "root", None))
            if root is not None and cls not in roots and isinstance(getattr(cls, "__tablename__", None), str):
                out.setdefault(cls.__tablename__, Target(cls.__tablename__, cls, root, part.fk, part.key))
    return out


def _attr(model: type, column: Any) -> Any:
    """The model's attribute for a table column: a select of it carries the entity, so the data filter reaches it
    (a Core column would not: data_filter.CORE_BYPASS)."""
    return model.__mapper__.get_property_by_column(column).class_attribute


def _pk(model: type) -> Any:
    (pk,) = model.__table__.primary_key.columns
    return _attr(model, pk)


class Reader:
    """What one person may see of the audit trail (§3.5): asked once per request, answers cached."""

    def __init__(self, uow: Any, change: type, registry: Registry[str, RecordType]) -> None:
        self.uow, self.change, self.registry = uow, change, registry
        self.access = RecordAccess(registry)
        self._targets: dict[str, Target] | None = None
        self._reads: dict[str, bool] = {}

    @property
    def targets(self) -> dict[str, Target]:
        if self._targets is None:  # the models are all defined by the first request
            self._targets = targets_of(self.registry)
        return self._targets

    async def may_read_type(self, rt: RecordType) -> bool:
        """The record type's read and its parents' (the record's read contract, record_access.py)."""
        if rt.key not in self._reads:
            self._reads[rt.key] = all([await may(self.uow, r.read) for r in self.access.chain(rt.key)])
        return self._reads[rt.key]

    def _visible_ids(self, t: Target) -> Any:
        """The ids (as text, as the trail keeps them) of the rows of `t` whose record the person sees now: the list's
        own data scope (the session's filter, and the same Specification named here)."""
        s, root = self.uow.session, t.root.model
        spec = spec_for(s, root)
        if t.part_fk is None:
            q = select(cast(_pk(root), String))
            return q.where(spec.where(root)) if spec is not None else q
        roots = select(getattr(root, t.root_key))
        roots = roots.where(spec.where(root)) if spec is not None else roots
        return select(cast(_pk(t.model), String)).where(getattr(t.model, t.part_fk).in_(roots))

    async def where(self) -> Any:
        """The Changes tab's row condition; None: every change (`audit.read_all`)."""
        if await may(self.uow, AUDIT_READ_ALL):
            return None
        c = self.change
        clauses = [and_(c.entity == t.table, c.entity_id.in_(self._visible_ids(t)))
                   for t in self.targets.values() if await self.may_read_type(t.root)]
        return or_(*clauses) if clauses else false()

    async def tables(self) -> list[dict[str, str]]:
        """The record types the reader may filter by (their tables, a part's under its root's label)."""
        all_ = await may(self.uow, AUDIT_READ_ALL)
        return [{"entity": t.table, "label": t.root.label if t.part_fk is None else f"{t.root.label} (part)"}
                for t in self.targets.values() if all_ or await self.may_read_type(t.root)]

    def side(self, e: Any, side: dict[str, Any] | None) -> tuple[dict[str, Any] | None, int]:
        """A before / after as the record's history shows it (§3.6): masked, hidden fields left out and counted."""
        t = self.targets.get(e.entity)
        plan = plan_of(self.uow.session, t.model) if t is not None else {}
        return withhold(mask_change(e.entity, side), plan)

    async def _roots_of_parts(self, entities: list[Any]) -> dict[tuple[str, str | None], Any]:
        """(part table, part id) → the root key its row names now: one query per part table on the page."""
        ids: dict[str, set[str]] = {}
        for e in entities:
            t = self.targets.get(e.entity)
            if t is not None and t.part_fk is not None and e.entity_id is not None:
                ids.setdefault(e.entity, set()).add(e.entity_id)
        out: dict[tuple[str, str | None], Any] = {}
        for table, keys in ids.items():
            t = self.targets[table]
            pk = cast(_pk(t.model), String)
            for part_id, root in await self.uow.session.execute(
                    select(pk, getattr(t.model, t.part_fk)).where(pk.in_(sorted(keys)))):
                out[(table, part_id)] = root
        return out

    async def describe(self, rows: list[ChangeRead], entities: list[Any]) -> None:
        """Each change's record: its type, its title, whether the reader may open it — a few queries per page."""
        s = self.uow.session
        wanted: dict[str, list[tuple[ChangeRead, str | None]]] = {}
        roots = await self._roots_of_parts(entities)
        for row, e in zip(rows, entities, strict=True):
            t = self.targets.get(e.entity)
            if t is None:  # no record type (identity's tables, …): read_all only, named by its table
                row.record_type_label, row.record_title = e.entity, f"#{e.entity_id}"
                continue
            row.record_type, row.record_type_label = t.root.key, t.root.label
            if t.part_fk is None:
                rid = e.entity_id
            else:  # the part's root: from the row, or (a part since deleted) from the change itself
                rid = roots.get((e.entity, e.entity_id), (e.after or e.before or {}).get(t.part_fk))
            wanted.setdefault(t.root.key, []).append((row, None if rid is None else str(rid)))
        for key, items in wanted.items():
            rt = self.registry.get(key)
            model, pk = rt.model, _pk(rt.model)
            ids = sorted({rid for _, rid in items if rid is not None})
            plan = plan_of(s, model)
            title = rt.title if rt.title and rt.title not in hidden(plan) else None
            cols = [cast(pk, String), _attr(model, model.__mapper__.columns[rt.key_field])]
            if title:
                cols.append(_attr(model, model.__mapper__.columns[title]))
            q = select(*cols).where(cast(pk, String).in_(ids))
            spec = spec_for(s, model)  # the reader's own rows only: named and linked as on the list, never past it
            q = q.where(spec.where(model)) if spec is not None else q
            found = {r[0]: r[1:] for r in await s.execute(q)} if ids else {}
            table, gone = model.__tablename__, [i for i in ids if i not in found]
            c = self.change
            deleted = set((await s.execute(select(c.entity_id).where(
                c.entity == table, c.action == "delete", c.entity_id.in_(gone)))).scalars()) if gone else set()
            may_open = await self.may_read_type(rt)
            masked = title is not None and title in sensitive_of(model)
            for row, rid in items:
                row.record_title = f"#{rid}" if rid is not None else ""
                if rid in found:
                    got = found[rid]
                    if title and got[1] not in (None, ""):
                        row.record_title = str(mask_change(table, {title: got[1]})[title] if masked else got[1])
                    row.record_state = "open" if may_open else "no_access"
                    row.record = RecordKeyRead(type=key, key=got[0]) if may_open else None
                elif rid in deleted:
                    row.record_state = "deleted"
                else:
                    row.record_state = "not_visible" if may_open else "no_access"


async def entries(reader: Reader, rows: list[Any]) -> list[ChangeEntry]:
    """Changes with their values (§3.6) and their records named."""
    out = []
    for e in rows:
        before, n1 = reader.side(e, e.before)
        after, n2 = reader.side(e, e.after)
        out.append(ChangeEntry.model_validate(e).model_copy(update={"before": before, "after": after,
                                                                    "withheld": max(n1, n2)}))
    await reader.describe(out, rows)
    return out


def audit_log_module(*, log_model: type, action_model: type, change_model: type, name: str = "audit",
                     record_types: Registry[str, RecordType] = RECORD_TYPES,
                     security_model: type | None = None) -> ModuleDef:
    """The audit log's lists over a module's own tables (auditing/models.py mixins; the change model is its
    audit_model with `audit_log_id`). `record_types`: where the module's record types are registered."""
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
            total = len((await s.execute(select(change.id).where(change.audit_log_id == id))).all())
            reader = Reader(self.uow, change, record_types)
            q = select(change).where(change.audit_log_id == id).order_by(change.id)
            if (seen := await reader.where()) is not None:  # as in the Changes tab: the rest only counted
                q = q.where(seen)
            visible = list((await s.execute(q)).scalars())
            shown = await entries(reader, visible)
            hidden, fields = total - len(visible), sum(e.withheld for e in shown)
            withheld = None
            if hidden or fields:
                parts = ([f"{hidden} of its changes" if hidden < total else "its changes"] if hidden else []) + (
                    [f"{fields} field{'s' if fields != 1 else ''}"] if fields else [])
                withheld = f"Parameters withheld: you cannot see {' and '.join(parts)}."
            reads = [AuditLogActionRead.model_validate(a) for a in actions]
            if withheld:
                for a in reads:
                    a.parameters = None
            return AuditLogDetail(**self.to_read(row).model_dump(), exceptions=row.exceptions, comments=row.comments,
                                  extra=row.extra, actions=reads, changes=shown, changes_hidden=hidden,
                                  parameters_withheld=withheld)

    class ChangeRepository(Repository):
        model = change
        # Who, Reason and the table: never a before / after value (§3.6: a hidden value is never searched)
        search_fields = ("user_name", "impersonator_name", "reason", "entity")
        list_fields = ("id", "at", "user_name", "impersonator_name", "action", "entity", "entity_id", "reason")
        labels = {"at": "Time", "user_name": "Who", "impersonator_name": "Login-as by", "action": "Action",
                  "entity": "Table", "entity_id": "Record id", "reason": "Reason", "record_type_label": "Record type",
                  "record_title": "Record"}
        enums = {"action": ("create", "update", "delete")}
        filterable = {"login_as": FilterRule(change.impersonator_user_id.is_not(None), kind="bool",
                                             cast=lambda v: str(v).lower() == "true")}
        default_sort = ("-at",)
        meta_hidden = ("id",)
        groupable = ("user_name", "action", "entity")
        suggestable = ("user_name",)
        presets = (Preset("all", "All"),
                   Preset("login_as", "Login-as", {"filters": [{"field": "login_as", "op": "eq", "value": "true"}]}))

        def __init__(self, uow) -> None:
            super().__init__(uow)
            self.seen: Any = None  # the reader's row condition (§3.5), set by the service before every read

        def base_query(self):
            q = super().base_query()
            return q.where(self.seen) if self.seen is not None else q

    class ChangeService(ReadOnlyService):
        """The Changes tab (§3.4–§3.6): `audit.read`, the rows by the reader's record access."""
        repo_cls = ChangeRepository
        read_schema = ChangeRead
        read_permission = AUDIT_READ
        # one change with its values is GET /audit-changes/{id} below (ChangeEntry). The export (Q5: audit.export) is the
        # list as this reader sees it — their rows, the records named as on the page, never a before / after value — and
        # is itself always kept in the request log, with what was asked
        resource = Resource(path="/audit-changes", tags=("audit",), get=False, export_permission=AUDIT_EXPORT,
                            export_audited=True, export_headers="labels",
                            export_fields=("at", "user_name", "impersonator_name", "action", "record_type_label",
                                           "record_title", "entity_id", "reason"))

        def __init__(self, uow) -> None:
            super().__init__(uow)
            self.reader = Reader(uow, change, record_types)

        async def _scope(self) -> None:
            await self._authorize(AUDIT_READ)
            self.repo.seen = await self.reader.where()

        async def list(self, spec: QuerySpec) -> Page[Any]:
            await self._scope()
            return await super().list(spec)

        async def count(self, spec: QuerySpec) -> int:
            await self._scope()
            return await super().count(spec)

        async def suggest(self, field: str, text: str = "") -> list[str]:
            await self._scope()
            return await super().suggest(field, text)

        async def export_csv(self, spec: QuerySpec, columns: list[str] | None = None) -> bytes:
            await self._scope()
            from uniops_base.auditing.scope import current_scope
            if (scope := current_scope()) is not None:  # what was taken: the query, never a value
                scope.log.extra["export"] = {"list": "audit-changes",
                                             "query": spec.model_dump(mode="json", exclude_defaults=True)}
            return await super().export_csv(spec, columns)

        async def meta(self) -> dict[str, Any]:
            out = await super().meta()
            out["record_types"] = await self.reader.tables()  # the Record type filter: the types this reader may read
            return out

        async def enrich(self, rows: list[Any], entities: list[Any]) -> None:
            await self.reader.describe(rows, entities)

        @requires(AUDIT_READ)
        async def entry(self, id: int) -> ChangeEntry:
            await self._scope()
            row = (await self.uow.session.execute(self.repo.base_query().where(change.id == id))).scalar_one_or_none()
            if row is None:  # not there, or not the reader's: one answer
                raise NotFound("Change", id)
            return (await entries(self.reader, [row]))[0]

    def detail_router(get_uow):
        from fastapi import Depends
        r = Router(prefix="/audit-logs", tags=["audit"])

        @r.get("/{id}/detail", response_model=AuditLogDetail)
        async def audit_log_detail(id: uuid.UUID, u: Any = Depends(get_uow)):  # noqa: B008
            return await AuditLogService(u).detail(id)

        return r

    def entry_router(get_uow):
        from fastapi import Depends
        r = Router(prefix="/audit-changes", tags=["audit"])

        @r.get("/{id}", response_model=ChangeEntry)
        async def audit_change(id: int, u: Any = Depends(get_uow)):  # noqa: B008
            return await ChangeService(u).entry(id)

        return r

    services: tuple[type, ...] = (AuditLogService, ChangeService)
    if security_model is not None:  # the Security tab (security_log.py's table): audit.security.read
        sec = security_model

        class SecurityLogRepository(Repository):
            model = sec
            search_fields = ("text", "user_name", "permission", "route", "correlation_id")
            list_fields = ("at", "level", "action", "text", "user_name", "role", "permission", "route", "client_ip",
                           "correlation_id")
            labels = {"at": "Time", "level": "Level", "action": "What", "text": "Event", "user_name": "Person",
                      "role": "Role", "permission": "Permission", "route": "Route", "client_ip": "IP",
                      "correlation_id": "Correlation id"}
            enums = {"level": ("INFO", "WARNING"), "action": SECURITY_ACTIONS}
            default_sort = ("-at",)
            meta_hidden = ("id", "user_id", "detail")
            groupable = ("level", "action", "user_name")
            suggestable = ("user_name", "permission", "route")
            presets = (Preset("all", "All"),
                       Preset("refusals", "Refusals", {"filters": [{"field": "action", "op": "eq",
                                                                      "value": "permission_denied"}]}),
                       Preset("warnings", "Warnings", {"filters": [{"field": "level", "op": "eq",
                                                                      "value": "WARNING"}]}))

        class SecurityLogService(ReadOnlyService):
            repo_cls = SecurityLogRepository
            read_schema = SecurityLogRead
            read_permission = AUDIT_SECURITY_READ
            resource = Resource(path="/audit-security", tags=("audit",), export=False)

        services += (SecurityLogService,)
    return ModuleDef(name=name, services=services, routers=(detail_router, entry_router),
                     permissions=AuditPermissions(security=security_model is not None))
