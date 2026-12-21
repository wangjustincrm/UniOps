"""Table settings (phase 2 gap 12, ported with no business names): how a list behaves for everyone who opens it, as a versioned
JSON document — a default its repository declares in code (`Repository.table_settings`), and an override an
administrator saves on screen, checked against the list's fields like a saved view (views.py).

Only `live` is built: which rows are "in progress" (rules in the view filter grammar `{field, op, value}`, ORed),
how often the list reads itself again while some are on screen (`every_seconds`), and after how many minutes with
nothing changing it stops (`stop_after_quiet_minutes`; null: no cap). The client does the polling (platform-ui
useLiveInterval); the server only keeps and checks the document and hands the effective one out in the list's /meta.

    {"schema": 1, "live": {"in_progress": [{"field": "status", "op": "in", "value": ["Queued"]}],
                           "every_seconds": 5, "stop_after_quiet_minutes": 3}}

A stored document that no longer fits (a field the list lost, a value its enum no longer has, an older schema) is
read as stale with its reason, and the code default applies, as views.is_stale does. The table is the business code's
model with `TableSettingsMixin`'s columns; the lists, and the permission to change them, come from its subclass of
`TableSettingsService`.
"""
# No `from __future__ import annotations`: FastAPI must see the real types of the router's closures.
from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Annotated, Any, ClassVar

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import String, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, mapped_column

from uniops_base.authorization import authorize, may
from uniops_base.entities import Audited, Versioned
from uniops_base.errors import BusinessError, InvalidInput
from uniops_base.query import MAX_FILTERS, MAX_IN_VALUES
from uniops_base.routes import Router

TABLE_SETTINGS_SCHEMA = 1
# The ops a rule may use: the rows on screen are matched by the client, so only these simple ones.
LIVE_OPS = ("eq", "in", "is_null", "not_null")
EVERY_SECONDS = (5, 60)  # the minimum bounds the load of many people watching one list
DEFAULT_EVERY_SECONDS = 5
QUIET_MINUTES = (1, 30)
DEFAULT_QUIET_MINUTES = 3
_DOC_KEYS = {"schema", "live"}
_LIVE_KEYS = {"in_progress", "every_seconds", "stop_after_quiet_minutes"}
_RULE_KEYS = {"field", "op", "value"}


class TableSettingsMixin(Audited, Versioned):
    """One row per list that has an override (`resource` is unique: the business code's model declares the index)."""
    resource: Mapped[str] = mapped_column(String(100), nullable=False)
    doc: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)


# ── the document ─────────────────────────────────────────────────────────────
def empty_doc() -> dict[str, Any]:
    """A list with no default and no override: nothing is live."""
    return {"schema": TABLE_SETTINGS_SCHEMA, "live": None}


def _bad(message: str, path: str, code: str = "table_settings.bad_doc", **more: Any) -> InvalidInput:
    return InvalidInput(code, message, {"field": path, **more})


def _int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _scalar(v: Any) -> bool:
    return isinstance(v, (str, int, float, bool))


def _not_for_all(repo: Any) -> set[str]:
    """The fields some people do not have: gated ones and those under field access."""
    from uniops_base.field_access import access_fields_of
    model = getattr(repo, "model", None)
    return set(getattr(repo, "gated", {})) | (set(access_fields_of(model)) if model is not None else set())


def _label(repo: Any, name: str) -> str:
    from uniops_base.repository import _humanise
    return repo.labels.get(name) or _humanise(name)


def _check_rule(i: int, rule: Any, repo: Any, in_row: set[str] | None) -> dict[str, Any]:
    at = f"doc.live.in_progress[{i}]"
    if not isinstance(rule, dict) or not isinstance(rule.get("field"), str) or not isinstance(rule.get("op"), str):
        raise _bad("each in-progress rule is {field, op, value}", at)
    unknown = set(rule) - _RULE_KEYS
    if unknown:
        raise _bad(f"unknown parts of a rule: {', '.join(sorted(unknown))}", at)
    field, op, value = rule["field"], rule["op"], rule.get("value")
    # A gated field, or one under field access (P1.4), does not exist for some people, and a table setting applies to
    # everyone: refused outright.
    if field not in repo.filterable or field in _not_for_all(repo) or (in_row is not None and field not in in_row):
        raise _bad(f"this list has no field {field!r} its rows carry", f"{at}.field", "table_settings.unknown_field",
                   fields=[field])
    if op not in LIVE_OPS or op not in repo.field_ops(field):
        allowed = [o for o in LIVE_OPS if o in repo.field_ops(field)]
        raise _bad(f"{op!r} is not allowed on {field!r} here (allowed: {', '.join(allowed) or 'none'})", f"{at}.op",
                   allowed=allowed)
    if op in ("is_null", "not_null"):
        if value is not None:
            raise _bad(f"{op} takes no value", f"{at}.value")
        return {"field": field, "op": op, "value": None}
    values = value if op == "in" else [value]
    if op == "in" and (not isinstance(value, list) or not value or len(value) > MAX_IN_VALUES):
        raise _bad(f"in takes a list of 1…{MAX_IN_VALUES} values", f"{at}.value")
    if not all(v is not None and _scalar(v) for v in values):
        raise _bad("a value is text, a number or true / false", f"{at}.value")
    if repo.field_kind(field) == "bool":  # a flag: kept as the filter grammar's text, true / false
        values = [("true" if v else "false") if isinstance(v, bool) else v for v in values]
        value = values if op == "in" else values[0]
    enum = ("true", "false") if repo.field_kind(field) == "bool" else repo.enums.get(field)
    if enum is not None:
        unknown_values = [v for v in values if v not in enum]
        if unknown_values:
            raise _bad(f"{field!r} has no value {', '.join(map(repr, unknown_values))}", f"{at}.value",
                       values=unknown_values)
    return {"field": field, "op": op, "value": list(values) if op == "in" else value}


def check_doc(doc: Any, repo: Any, in_row: set[str] | None = None) -> dict[str, Any]:
    """The document as stored: the current schema, only known keys, the defaults filled in, every rule on a field
    the list filters by (and, given `in_row`, one its rows carry), with an op and values it allows. Raises
    InvalidInput naming the bad part otherwise."""
    if not isinstance(doc, dict) or not _int(doc.get("schema")):
        raise _bad("the table settings have no schema", "doc.schema")
    if doc["schema"] != TABLE_SETTINGS_SCHEMA:
        raise _bad(f"the table settings are schema {doc['schema']}; this server reads {TABLE_SETTINGS_SCHEMA}",
                   "doc.schema", "table_settings.bad_schema")
    unknown = set(doc) - _DOC_KEYS
    if unknown:
        raise _bad(f"unknown parts of the table settings: {', '.join(sorted(unknown))}", "doc")
    live = doc.get("live")
    if live is None:
        return empty_doc()
    if not isinstance(live, dict):
        raise _bad("live is an object or null", "doc.live")
    unknown = set(live) - _LIVE_KEYS
    if unknown:
        raise _bad(f"unknown parts of live: {', '.join(sorted(unknown))}", "doc.live")
    rules = live.get("in_progress")
    if not isinstance(rules, list) or not rules or len(rules) > MAX_FILTERS:
        raise _bad(f"in_progress is a list of 1…{MAX_FILTERS} rules (no rules: set live to null)", "doc.live.in_progress")
    checked = [_check_rule(i, r, repo, in_row) for i, r in enumerate(rules)]
    every = live.get("every_seconds", DEFAULT_EVERY_SECONDS)
    if not _int(every) or not EVERY_SECONDS[0] <= every <= EVERY_SECONDS[1]:
        raise _bad(f"every_seconds is {EVERY_SECONDS[0]}…{EVERY_SECONDS[1]}", "doc.live.every_seconds")
    quiet = live.get("stop_after_quiet_minutes", DEFAULT_QUIET_MINUTES)
    if quiet is not None and (not _int(quiet) or not QUIET_MINUTES[0] <= quiet <= QUIET_MINUTES[1]):
        raise _bad(f"stop_after_quiet_minutes is {QUIET_MINUTES[0]}…{QUIET_MINUTES[1]} or null (no limit)",
                   "doc.live.stop_after_quiet_minutes")
    return {"schema": TABLE_SETTINGS_SCHEMA,
            "live": {"in_progress": checked, "every_seconds": every, "stop_after_quiet_minutes": quiet}}


def stale_reason(doc: Any, repo: Any, in_row: set[str] | None = None) -> str | None:
    """Why a stored document no longer fits its list (None: it does)."""
    try:
        check_doc(doc, repo, in_row)
    except InvalidInput as e:
        return e.message
    return None


def default_doc(repo: Any) -> dict[str, Any]:
    """The code default of a repository (checked when its class was defined), or nothing live."""
    return getattr(repo, "table_settings", None) or empty_doc()


def in_row(svc: Any) -> set[str]:
    """The fields each row of the list carries (its read schema): what the client can match on screen."""
    return set(svc.read_schema.model_fields)


def candidates(svc: Any) -> list[dict[str, Any]]:
    """The fields a rule may use (read schema ∩ filterable − gated, hidden ones included), with their label, the ops
    allowed and the enum values."""
    repo = svc.repo_cls
    gated = _not_for_all(repo)
    out = []
    for name in svc.read_schema.model_fields:
        if name not in repo.filterable or name in gated:
            continue
        ops = [o for o in LIVE_OPS if o in repo.field_ops(name)]
        if ops:
            kind = repo.field_kind(name)
            # a flag's values as the filter grammar keeps them (text): the form shows them as Yes / No
            values = ["true", "false"] if kind == "bool" else list(repo.enums.get(name, ()))
            named = {"enum_labels": dict(e)} if isinstance(e := repo.enums.get(name), Mapping) else {}
            out.append({"name": name, "label": _label(repo, name), "type": kind, "ops": ops, "enum_values": values,
                        **named})
    return out


# ── where a list's override is kept: registered by the business code's subclass ──
_STORES: dict[type, tuple[type["TableSettingsService"], str]] = {}


def _store_of(svc_cls: type) -> tuple[type["TableSettingsService"], str] | None:
    for klass in svc_cls.__mro__:  # a subclass of a registered list is that list
        if klass in _STORES:
            return _STORES[klass]
    return None


async def effective_settings(uow: Any, svc_cls: type) -> dict[str, Any]:
    """What a list's /meta carries: the saved override when it still fits, else the code default."""
    default = default_doc(svc_cls.repo_cls)
    store = _store_of(svc_cls)
    if store is None:
        return default
    cls, key = store
    row = (await uow.session.execute(select(cls.model).where(cls.model.resource == key))).scalar_one_or_none()
    if row is None or stale_reason(row.doc, svc_cls.repo_cls, in_row(svc_cls)) is not None:
        return default
    return row.doc


async def settings_capability(uow: Any, svc_cls: type) -> dict[str, bool] | None:
    """`capabilities.table_settings` of a list's /meta: whether this person may change them (None: not offered)."""
    store = _store_of(svc_cls)
    if store is None:
        return None
    return {"allowed": await may(uow, store[0].write_permission)}


# ── DTOs ─────────────────────────────────────────────────────────────────────
class TableSettingsWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    doc: dict[str, Any]


class SavedSettings(BaseModel):
    doc: dict[str, Any]
    version: int
    updated_by_name: str | None
    updated_at: datetime | None


class TableSettingsRead(BaseModel):
    resource: str
    effective: dict[str, Any]
    default: dict[str, Any]
    saved: SavedSettings | None
    # The saved document no longer fits the list: the default applies; the reason says what to change.
    stale: bool
    stale_reason: str | None
    candidates: list[dict[str, Any]]


# ── the service ──────────────────────────────────────────────────────────────
class TableSettingsService:
    """`lists` maps a resource key (the list's path, e.g. "contacts") to its read service class — the same registry as
    the views; `write_permission` is the key to change a list's settings. Reading them needs the list's read
    permission. The subclass that sets `model` and `lists` is the store /meta reads."""
    model: ClassVar[type]
    lists: ClassVar[Mapping[str, type]]
    write_permission: ClassVar[str]

    def __init_subclass__(cls, **kw: Any) -> None:
        super().__init_subclass__(**kw)
        if "lists" in cls.__dict__:
            for key, svc in cls.lists.items():
                _STORES[svc] = (cls, key)

    def __init__(self, uow) -> None:
        self.uow = uow
        self.s = uow.session

    async def _list(self, resource: str) -> type:
        svc = self.lists.get(resource)
        if svc is None:
            raise InvalidInput("table_settings.unknown_resource", f"no list {resource!r}", {"field": "resource"})
        await authorize(self.uow, svc.read_permission)
        return svc

    async def _row(self, resource: str, *, for_update: bool = False):
        q = select(self.model).where(self.model.resource == resource)
        if for_update:
            q = q.with_for_update()
        return (await self.s.execute(q)).scalar_one_or_none()

    def _read(self, resource: str, svc: type, row) -> TableSettingsRead:
        default = default_doc(svc.repo_cls)
        reason = stale_reason(row.doc, svc.repo_cls, in_row(svc)) if row is not None else None
        return TableSettingsRead(
            resource=resource, default=default, effective=row.doc if row is not None and reason is None else default,
            # "Saved by X on date": the last change, or the first save.
            saved=SavedSettings(doc=row.doc, version=row.version, updated_by_name=row.updated_by_name or row.created_by_name,
                                updated_at=row.updated_at or row.created_at) if row is not None else None,
            stale=reason is not None, stale_reason=reason, candidates=candidates(svc))

    @staticmethod
    def _check_version(row, version: int | None) -> None:
        if row is not None and version != row.version:
            raise BusinessError("entity.stale", "the table settings were changed elsewhere; reload them",
                                {"version": row.version})
        if row is None and version is not None:
            raise BusinessError("entity.stale", "the table settings were reset elsewhere; reload them", {"version": None})

    async def get(self, resource: str) -> TableSettingsRead:
        svc = await self._list(resource)
        return self._read(resource, svc, await self._row(resource))

    async def save(self, resource: str, doc: dict[str, Any], version: int | None) -> TableSettingsRead:
        """Saves the override (optimistic: `version` is the saved one's, none when nothing is saved yet)."""
        svc = await self._list(resource)
        await authorize(self.uow, self.write_permission)
        checked = check_doc(doc, svc.repo_cls, in_row(svc))
        row = await self._row(resource, for_update=True)
        self._check_version(row, version)
        if row is None:
            row = self.model(resource=resource, doc=checked, version=1)
            self.s.add(row)
        else:
            row.doc = checked
        try:
            await self.s.flush()
        except IntegrityError as e:  # two first saves at once
            raise BusinessError("entity.stale", "the table settings were changed elsewhere; reload them") from e
        return self._read(resource, svc, row)

    async def reset(self, resource: str, version: int | None) -> TableSettingsRead:
        """Back to the code default: the override is deleted (an audit row says who and when)."""
        svc = await self._list(resource)
        await authorize(self.uow, self.write_permission)
        row = await self._row(resource, for_update=True)
        if row is not None:
            self._check_version(row, version)
            await self.s.delete(row)
            await self.s.flush()
        return self._read(resource, svc, None)


# ── HTTP ─────────────────────────────────────────────────────────────────────
def table_settings_router(service_cls: type[TableSettingsService], *, uow: Callable[..., Any]) -> APIRouter:
    """`/table-settings?resource=…`: one list's settings. Each write commits by itself."""
    r = Router(prefix="/table-settings", tags=["table-settings"])
    UoW = Annotated[Any, Depends(uow)]
    Resource = Annotated[str, Query(max_length=100)]

    @r.get("", response_model=TableSettingsRead)
    async def get(u: UoW, resource: Resource):
        return await service_cls(u).get(resource)

    @r.put("", response_model=TableSettingsRead)
    async def save(u: UoW, resource: Resource, data: TableSettingsWrite, version: Annotated[int | None, Query()] = None):
        return await service_cls(u).save(resource, data.doc, version)

    @r.delete("", response_model=TableSettingsRead)
    async def reset(u: UoW, resource: Resource, version: Annotated[int | None, Query()] = None):
        return await service_cls(u).reset(resource, version)

    return r
