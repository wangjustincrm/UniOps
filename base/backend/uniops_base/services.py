"""Service base classes (design §13.5): template methods with hooks. The
application services built on them live in app/services/.

Transactions: one per operation. Services work inside the caller's unit of
work and never commit — they flush at most. Only the outermost caller commits:
the HTTP endpoint (exactly once, at the end) or a job's unit (`isolated`).
A service calling another service shares the caller's unit of work.

Authorization: each service declares its keys (`read_permission`,
`write_permission`, or `@requires` on a method)
and checks them itself at the start of the operation, before anything is
written (app/platform/authorization.py). `system_allowed` lets the system
actor through; otherwise it is refused like a person without the key.
"""
from __future__ import annotations

import csv
import io
import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo
from typing import Any, ClassVar, Generic, TypeVar

from pydantic import BaseModel, ValidationError
from sqlalchemy import inspect, select
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm.exc import StaleDataError

from uniops_base.record_types import read_permission_of, register as register_record_type
from uniops_base.relative_dates import as_meta as relative_dates
from uniops_base.actors import Actor
from uniops_base.audit import AuditEntryRead, jsonable
from uniops_base.authorization import authorize, may, note_action
from uniops_base.human_errors import human_errors
from uniops_base.commands import check_version
from uniops_base.entities import Deactivatable, Versioned
from uniops_base.data_filter import acting, action_blocks, export_cap, plural_of, row_reason, spec_for
from uniops_base.errors import BusinessError, InvalidInput, NotFound
from uniops_base.field_access import (access_fields_of, attach, check_writes, field_levels, for_person, hidden, level,
                                      plan_of, reasons_of, whole_value_only, withhold)
from uniops_base.options import ResourceOptions, options
from uniops_base.query import Page, QuerySpec
from uniops_base.record_access import RECORD_ACCESS, RecordAccess
from uniops_base.records import record_type_of
from uniops_base.repository import Repository, _humanise
from uniops_base.resource import ResolvedResource, Resource, resolve
from uniops_base.sensitive import (MaskedRead, mask_change, mask_paths, meta_of, register_parameters,
                                   reveal_permission_of, reveal_value, sensitive_of)
from uniops_base.table_settings import effective_settings, settings_capability
from uniops_base.uow import Savepoint

T = TypeVar("T")
R = TypeVar("R", bound=BaseModel)
C = TypeVar("C", bound=BaseModel)
U = TypeVar("U", bound=BaseModel)

EXPORT_PAGE = 200
# An import is validated in memory as a whole; bigger files are refused.
MAX_IMPORT_BYTES = 2 * 1024 * 1024
MAX_TRANSITION_ROWS = 100  # a page of rows' open transitions (/transitions)
# Cells a spreadsheet would run as a formula (CSV injection). On export such a
# cell gets a leading apostrophe; on import a leading apostrophe before one of
# them is removed again, so an export round-trips.
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


class Service:
    """THE root of every request-scoped application service (design §13.5): lists and CRUD tables
    (ReadOnlyService, CrudService), and the operations a page asks for directly (a
    record's actions, a facade over an engine). Holds the unit of work, its session and actor;
    each public operation checks its permission first (@requires, or self._authorize in its body) — the
    authorization-coverage test refuses one that does not. It never commits: the caller that opened the unit of
    work does, once."""
    # The system actor (jobs) may use this service's operations.
    system_allowed: ClassVar[bool] = False
    # The model whose sensitive paths (platform/sensitive.py) the request bodies of its operations follow, as the audit
    # log keeps them (masked); default: its repository's model.
    parameters_of: ClassVar[type | None] = None

    def __init_subclass__(cls, **kw: Any) -> None:
        super().__init_subclass__(**kw)
        register_parameters(cls.__name__, lambda: cls.parameters_of or getattr(getattr(cls, "repo_cls", None), "model", None))

    def __init__(self, uow) -> None:
        self.uow = uow

    @property
    def s(self):
        """The unit of work's session (read when used: a helper built without a unit of work still works)."""
        return self.uow.session

    @property
    def actor(self) -> Actor:
        return self.uow.actor

    async def _authorize(self, key: str) -> None:
        await authorize(self.uow, key, system=self.system_allowed)

    def audit_reason(self, text: str) -> None:
        """Why: kept with the audit rows this operation writes."""
        self.uow.set_reason(text)


class ReadOnlyService(Service, Generic[T, R]):
    repo_cls: ClassVar[type[Repository]]
    read_schema: ClassVar[type[BaseModel]]
    read_permission: ClassVar[str]
    # What this list offers over HTTP and to its page (platform/resource.py): merged over the base classes'.
    resource: ClassVar[Resource] = Resource()
    # The zone a "Visible columns" export writes date-times in, as people read them ("2026-11-17 15:54",
    # the zone named in the header); None: as stored (ISO, UTC). The business code sets it once.
    export_timezone: ClassVar[str | None] = None
    # The record type this list holds, when its records have a page of their own (a key of records.py's
    # RECORD_TYPES; platform/record_types.py): its read_permission is that type's `read` (a guard test holds them
    # equal), which every link to such a record goes by.
    record_type: ClassVar[str | None] = None

    def __init_subclass__(cls, **kw: Any) -> None:
        super().__init_subclass__(**kw)
        if (name := cls.__dict__.get("record_type")) is not None:
            register_record_type(name, cls)
        repo, schema = cls.__dict__.get("repo_cls"), cls.__dict__.get("read_schema")
        if repo is not None and schema is not None and access_fields_of(repo.model):
            # P1.4: the read schema is what leaves the hidden fields out of every answer
            if not (isinstance(schema, type) and issubclass(schema, MaskedRead) and schema.masks is repo.model):
                raise TypeError(f"{cls.__name__}: {repo.model.__name__} declares access fields, so its read schema "
                                f"is a MaskedRead with masks = {repo.model.__name__}")

    def __init__(self, uow) -> None:
        super().__init__(uow)
        self.repo = self.repo_cls(uow)

    def field_plan(self) -> Mapping[str, str]:
        """The person's field plan for this list's record type (P1.4: {field: level} below editable)."""
        return plan_of(self.s, self.repo_cls.model)

    def field_reasons(self) -> Mapping[str, str]:
        """Why each field of the plan is below editable, naming its sources (P1.4 slice 2: the form's reason)."""
        return reasons_of(self.s, self.repo_cls.model)

    def field_levels(self) -> dict[str, Any]:
        """`{field: {level, reason}}` below editable (§4.6), for /allowed and /meta; {} where the type declares none."""
        rt = record_type_of(self.repo_cls.model)
        if rt is None or "fields" not in rt.capabilities:
            return {}
        return field_levels(rt, self.field_plan(), self.field_reasons())

    async def create_meta(self) -> dict[str, Any] | None:
        """Whether this person may create one here (a list with no create: None). CrudService says."""
        return None

    @classmethod
    def resolved(cls) -> ResolvedResource:
        return resolve(cls)

    # ── CSV export: every row the spec selects (a read model: its list columns) ──
    @staticmethod
    def _constraint_refusal(e: DBAPIError) -> BusinessError:
        """Any other rule the database refused (a check, a foreign key, a not-null): a readable refusal,
        never a 500. It names the rule, never the values (they may be a login or a key)."""
        name = _constraint_name(e) or "a database rule"
        return BusinessError("entity.constraint",
                             f"the database refused this record ({name}). If the value is new in this version, "
                             "the server's database may not be upgraded yet.", {"constraint": name})

    def _csv_export_columns(self) -> tuple[str, ...]:
        return tuple(self.repo_cls.list_fields)

    def csv_value(self, entity: T, column: str) -> Any:
        return getattr(entity, column)

    async def export_csv(self, spec: QuerySpec, columns: list[str] | None = None) -> bytes:
        """Every row the spec selects. `columns`: the columns the user sees, in their order and with their
        labels (each a field the rows carry, /meta `in_row`; never a meta_hidden one), from the rows as the
        list reads them; an amount gets its currency column; or one of the page's own columns the resource computes.
        None: the list's own full export (its headers: Resource.export_headers)."""
        await self._authorize_export()
        with acting(self.uow.session, "export"):  # the rows the person's Export cell admits (P1.2 §3.3)
            cap = export_cap(self.uow.session, self.repo.model)
            if cap is not None:  # §3.4: over the cap is refused, never cut (a cut file reads as complete)
                rows = await self.repo.count(spec)
                if rows > cap:
                    raise BusinessError("data_rule.export_cap",
                                        f"narrow the filter: {rows:,} rows; your limit is {cap:,}",
                                        {"rows": rows, "cap": cap}, status_code=403)
            return await self._export(spec, columns)

    async def _export(self, spec: QuerySpec, columns: list[str] | None) -> bytes:
        if columns is not None:
            return await self._export_columns(spec, self._known_columns(columns))
        res = self.resolved()
        gone = hidden(self.field_plan())  # P1.4: a hidden field is not a column of the export
        if res.export_headers == "labels":  # for people: their labels (UX round 3 M2)
            return await self._export_columns(spec, self._label_columns())
        columns = [c for c in res.export_fields or self._csv_export_columns() if c not in gone]
        hide = await self._export_masks()
        rows: list[list[Any]] = []
        page_no = 1
        while True:
            page = await self.repo.list(spec.model_copy(update={"page": page_no, "page_size": EXPORT_PAGE, "within": None}))
            rows.extend([hide(c, self.csv_value(e, c)) for c in columns] for e in page.items)
            if page_no * EXPORT_PAGE >= page.total:
                break
            page_no += 1
        return csv_bytes(columns, rows)


    async def _export_masks(self):
        """How an export writes a column: its sensitive paths whole for whom may reveal them, masked for anyone else."""
        model = self.repo_cls.model
        paths = sensitive_of(model)
        if not paths:
            return lambda c, v: v
        if await may(self.uow, reveal_permission_of(model) or ""):  # P1.4: a masked field stays masked even so
            plan = self.field_plan()
            always = {p: k for p, k in paths.items() if level(plan, p) == "masked"}
            return (lambda c, v: mask_paths({c: v}, always)[c]) if always else (lambda c, v: v)
        return lambda c, v: mask_paths({c: v}, paths)[c]

    async def _authorize_export(self) -> None:
        await self._authorize(self.read_permission)
        if key := self.resolved().export_permission:
            await self._authorize(key)
        note_action(type(self).__name__, "export_csv")

    def _label_columns(self) -> list[str]:
        """A labelled full export's columns (UX round 3 M2): its declared `export_fields` as they are; else a superset
        of any "Visible columns" file — the import's columns first, then every other column the rows carry for
        this person (read-only ones such as Owner; the import ignores them), and the row version LAST, labelled
        "do not edit", so a re-import still refuses a row changed since the export (the stale check is never
        lost to the header style)."""
        res = self.resolved()
        gone = hidden(self.field_plan())
        if res.export_fields:
            return [c for c in res.export_fields if c not in gone]
        own = [c for c in self._csv_export_columns() if c != "version" and c not in gone]
        rows = [f["name"] for f in self.repo_cls.field_meta(self.read_schema, without=sorted(gone)) if f["in_row"]]
        cols = own + [c for c in rows if c not in own and c not in ("id", "version")]
        if "version" in self._csv_export_columns():
            cols.append("version")
        return cols

    def _known_columns(self, columns: list[str]) -> list[str]:
        fields = {f["name"] for f in self.repo_cls.field_meta(self.read_schema) if f["in_row"]}
        fields -= hidden(self.field_plan())
        unknown = [c for c in columns if c not in fields and c not in self.resolved().computed]
        if unknown:
            raise InvalidInput("export.unknown_column", f"this list cannot export {', '.join(unknown)}",
                               {"columns": unknown, "field": "columns"})
        return columns

    @classmethod
    def export_labels(cls, columns: Sequence[str]) -> list[str]:
        """The header of each column as people read it; a date-time says its zone."""
        repo, computed = cls.repo_cls, cls.resolved().computed
        place = f" ({cls.export_timezone.rsplit('/', 1)[-1].replace('_', ' ')})" if cls.export_timezone else ""
        return [computed[c].label if c in computed else VERSION_LABEL if c == "version" else
                (repo.labels.get(c) or _humanise(c)) + (place if repo.field_kind(c) == "datetime" else "") for c in columns]

    async def _export_columns(self, spec: QuerySpec, columns: list[str]) -> bytes:
        computed = self.resolved().computed
        gone = sorted(hidden(self.field_plan()))  # a hidden currency is not added beside its amount
        fields = {f["name"]: f for f in self.repo_cls.field_meta(self.read_schema, without=gone) if f["in_row"]}
        cols: list[str] = []
        for c in columns:  # an amount without its currency column beside it gets one, once
            cols.append(c)
            f = fields.get(c, {})
            cur = f.get("currency_field")
            if f.get("money") and cur and cur not in columns and cur not in cols:
                cols.append(cur)
        zone = ZoneInfo(self.export_timezone) if self.export_timezone else None

        def shown(v: Any) -> Any:  # a date-time in the zone, to the minute; a date as YYYY-MM-DD
            if zone and isinstance(v, datetime):
                return (v if v.tzinfo else v.replace(tzinfo=timezone.utc)).astimezone(zone).strftime("%Y-%m-%d %H:%M")
            return v.isoformat() if isinstance(v, date) and not isinstance(v, datetime) else v

        hide = await self._export_masks()

        def cell(row: Any, entity: Any, c: str) -> Any:  # as the list reads it; a field the row does not carry: the record's
            if c in computed:
                return computed[c].value(row)
            return shown(hide(c, getattr(row, c) if c in self.read_schema.model_fields else getattr(entity, c, None)))
        rows: list[list[Any]] = []
        page_no = 1
        while True:
            page = await self.repo.list(spec.model_copy(update={"page": page_no, "page_size": EXPORT_PAGE, "within": None}))
            entities = list(page.items)
            rows.extend([cell(r, e, c) for c in cols] for r, e in zip(await self._read_all(entities), entities))
            if page_no * EXPORT_PAGE >= page.total:
                break
            page_no += 1
        return csv_bytes(self.export_labels(cols), rows)

    def to_read(self, entity: T) -> R:
        return self.read_schema.model_validate(entity, from_attributes=True)

    async def enrich(self, rows: list[R], entities: list[T]) -> None:
        """Fills what one row cannot know alone (names of other records, a delivery
        status, a link), for the whole page at once: a few queries, never one per
        row. `rows[i]` is `entities[i]` read. Every read goes through it (get, list,
        a detail built on _read_all), so a list and its record never differ."""

    async def _read_all(self, entities: list[T]) -> list[R]:
        rows = [self.to_read(e) for e in entities]
        if rows:
            await self.enrich(rows, entities)
            attach(rows, self.field_plan())  # P1.4: each row is written by the person's plan (MaskedRead)
        return rows

    async def _read_one(self, entity: T) -> R:
        return (await self._read_all([entity]))[0]

    async def get(self, id: int) -> R:
        await self._authorize(self.read_permission)
        await self._see(id)
        return await self._read_one(await self.repo.get(id))

    async def detail(self, id: int) -> Any:
        """The record with its parts (Resource.detail): checked here, read by the list's own `_detail`."""
        await self._authorize(self.read_permission)
        await self._see(id)
        note_action(type(self).__name__, "detail")
        return await self._detail(id)

    async def _see(self, id: int, *, for_write: bool = False) -> None:
        """Data scope for a route by id, after its own permission (so its 403 is what it was). A root record's row is
        filtered by the session itself (data_filter.py: hidden = not found); so is a child's, through its parent's rule. A
        child also walks its parents here (RecordAccess.may_see: the one 404, and the record-access hook's say)."""
        rt = record_type_of(self.repo_cls.model)
        if rt is None or rt.parent is None:
            return
        await self._record_access().may_see(self.uow, rt.key, id, by_pk=True, for_write=for_write)

    def _record_access(self) -> RecordAccess:
        """The read contract of the registry the model's class line registered it in (the app's, or a module's own)."""
        registry = self.repo_cls.model.__record_registry__
        return RECORD_ACCESS if registry is RECORD_ACCESS.types else RecordAccess(registry, visible=RECORD_ACCESS.visible)

    async def _detail(self, id: int) -> Any:
        """The record with its parts; the caller has checked (`detail`, or an operation that answers with it)."""
        raise NotImplementedError(f"{type(self).__name__} has no detail")

    async def _detail_after(self, id: int) -> Any:
        """What an operation answers with, its own permission checked: the record as it now is."""
        await self.uow.session.flush()
        return await self._detail(id)

    async def list(self, spec: QuerySpec) -> Page[R]:
        await self._authorize(self.read_permission)
        page = await self.repo.list(spec)
        return Page[Any](items=await self._read_all(list(page.items)), total=page.total,
                         groups=page.groups, groups_truncated=page.groups_truncated, totals=page.totals)

    async def history(self, id: int) -> list[AuditEntryRead]:
        """A record's audit history, newest first. A record type's history goes through the read contract
        (record_access.py: its read, its parents' read, its row visible; else 403 / 404); another model's, through the
        list's read permission."""
        rt = record_type_of(self.repo_cls.model)
        if rt is not None:
            await self._record_access().may_read(self.uow, rt.key, id, by_pk=True)
        else:
            await self._authorize(self.read_permission)
        trail = self.uow.audit.model
        own = (trail.entity == self.repo_cls.model.__tablename__) & (trail.entity_id == str(id))
        files = self.files_of() if self.resolved().attachments is not None else None
        if files is not None and files.level() != "hidden":  # Q8: its files' uploads, removes and replaces too
            own = own | ((trail.entity == files.m.__tablename__) & trail.entity_id.in_(files.history_ids(id)))
        rows = (await self.s.execute(
            select(trail).where(own)
            .order_by(trail.at.desc(), trail.id.desc()).limit(options(ResourceOptions).history_entries))).scalars().all()
        table = self.repo_cls.model.__tablename__  # personal data in a change: masked (platform/sensitive.py)
        plan = self.field_plan()  # P1.4: a field hidden from the person is left out, said only as a count
        out = []
        for r in rows:
            if r.entity != table:  # a file's row: its name, size, note and removal, never the bytes
                out.append(AuditEntryRead.model_validate(r))
                continue
            before, n1 = withhold(mask_change(table, r.before), plan)
            after, n2 = withhold(mask_change(table, r.after), plan)
            out.append(AuditEntryRead.model_validate(r).model_copy(update={"before": before, "after": after,
                                                                            "withheld": max(n1, n2)}))
        return out

    async def _print_capability(self) -> dict[str, Any] | None:
        from uniops_base.documents.printing import allowed
        return await allowed(self)

    async def print_record(self, id: int) -> tuple[str, bytes, str]:
        """The record's document for this person (Resource.print, documents/printing.py): (file name, bytes, type)."""
        from uniops_base.documents.printing import print_record
        return await print_record(self, id)

    def files_of(self) -> Any:
        """The record's files (Resource.attachments, record_files/service.py) for this request."""
        from uniops_base.record_files.service import FilesOf
        return FilesOf(self, self.resolved().attachments)

    async def reveal(self, id: int, field: str) -> dict[str, Any]:
        """One sensitive path's real value (the "eye"). First the record's read contract (its read key 403, a record not
        visible 404), so a person who may not read it learns nothing of its fields; then the field (masked 403, not a
        sensitive path 422) and the model's reveal permission. The request's audit log says who revealed which field of
        which record — never the value (crud_router saves it always)."""
        model = self.repo_cls.model
        rt = record_type_of(model)
        if rt is not None:
            await self._record_access().may_read(self.uow, rt.key, id, by_pk=True)  # its own registry's, as _see's
        else:
            await self._authorize(self.read_permission)
        paths = sensitive_of(model)
        lv = level(self.field_plan(), field)
        if lv == "masked":
            raise BusinessError("field_access.denied", "you may see this field only masked",
                                {"field": field, "level": "masked", "reason": "You may see this field only masked."},
                                status_code=403)
        if field not in paths or "**" in field or lv == "hidden":
            raise InvalidInput("sensitive.not_sensitive", f"{field!r} is not a field that can be revealed",
                               {"field": field, "allowed": sorted(set(paths) - hidden(self.field_plan()))})
        await self._authorize(reveal_permission_of(model) or "")
        entity = await self.repo.get(id)
        note_action(type(self).__name__, "reveal")
        from uniops_base.auditing.scope import current_scope
        if (scope := current_scope()) is not None:
            scope.log.extra["reveal"] = {"record_type": rt.key if rt else model.__tablename__, "id": id, "field": field}
        return {"field": field, "value": reveal_value(entity, field)}

    async def count(self, spec: QuerySpec) -> int:
        """The list's count alone (the search panel's "Search (42)"): as `list` counts, nothing else."""
        await self._authorize(self.read_permission)
        return await self.repo.count(spec)

    async def suggest(self, field: str, text: str = "") -> list[str]:
        await self._authorize(self.read_permission)
        return await self.repo.suggest(field, text)

    META_VERSION: ClassVar[int] = 1

    async def meta(self) -> dict[str, Any]:
        """The list's fields for the client (design §13.19): name, label, type,
        enum values, what each allows (filter / sort / group) and its
        operators — from the same declaration the list query uses."""
        await self._authorize(self.read_permission)
        repo = self.repo_cls
        plan = self.field_plan()
        denied = [n for n, key in repo.gated.items() if not await may(self.uow, key)] + sorted(hidden(plan))
        whole = whole_value_only(repo.model, plan)
        fields = repo.field_meta(self.read_schema, without=denied)
        for f in fields:  # P1.4 §4.3: a sensitive or masked field: whole value only, never sorted or grouped
            if f["name"] in whole:
                f.update(sortable=False, groupable=False,
                         operators=[o for o in f.get("operators", []) if o in ("eq", "in")])
            if level(plan, f["name"]) in ("read_only", "masked"):
                f["editable"] = False
        levels = self.field_levels()
        for f in fields:
            if f["name"] in levels:
                f["reason"] = levels[f["name"]]["reason"]
        gone = hidden(plan)
        return {"version": self.META_VERSION, "fields": fields,
                "searchable": bool(repo.search_fields or repo.search_related), "default_sort": repo.sort_for(plan),
                # what the search box looks in, for its hint and chip (P1.4: never a hidden field; UX round 4 H1: the
                # labels it reaches through a key too, and which fields match only by their whole value)
                "search_fields": [f for f in (*repo.search_fields, *repo.search_related) if f not in gone
                                  and (f not in repo.search_related or repo.search_related[f].local not in gone)],
                "search_whole": [f for f in repo.search_fields if f in whole and f not in gone],
                **({"field_access": levels} if levels else {}),
                "client_columns": list(repo.client_columns),
                "views": [{**v, "state": for_person(v["state"], gone, whole)}
                          for v in (p.as_dict() for p in repo.presets)],
                "groups": repo.group_labels(), "relative_dates": relative_dates(),
                # How the list behaves for everyone (table_settings.py): the saved override, else the code default.
                "table_settings": await effective_settings(self.uow, type(self)),
                "capabilities": await self.capabilities(), "refs": await self.ref_access(), **await self._sensitive_meta()}

    async def _sensitive_meta(self) -> dict[str, Any]:
        """The list's sensitive paths (platform/sensitive.py) and whether this person may reveal them (the eye)."""
        model = self.repo_cls.model
        if not sensitive_of(model):
            return {}
        revealable = await may(self.uow, reveal_permission_of(model) or "")
        plan = self.field_plan()
        return {"sensitive": [{**s, "revealable": revealable and level(plan, s["path"]) not in ("masked", "hidden")}
                              for s in meta_of(model) if level(plan, s["path"]) != "hidden"]}

    async def ref_access(self) -> dict[str, dict[str, bool]]:
        """Per record type this list's fields name: whether this person may read it (the type's `read`), so a
        link is offered only to whom it would open for — the others see the text."""
        where = {t: None for t in self.repo_cls.detail_refs} | {r.type: r.registry for r in self.repo_cls.refs.values()}
        return {t: {"readable": await may(self.uow, read_permission_of(t, where[t]))} for t in sorted(where)}

    async def capabilities(self) -> dict[str, Any]:
        """What this list offers, and whether this person may use it (the operation itself still checks)."""
        await self._authorize(self.read_permission)
        res = self.resolved()
        registry = res.action_registry()
        return {
            **({"create": made} if (made := await self.create_meta()) is not None else {}),
            "export": {"allowed": await may(self.uow, res.export_permission or self.read_permission),
                       "computed": [{"id": k, "label": c.label} for k, c in res.computed.items()]} if res.export else None,
            "history": res.history,
            # a person's files on a record (record_files/): the caps, the types, whether this person may add them;
            # None: the list takes none, or its files are hidden from this person
            "attachments": await self.files_of().meta() if res.attachments is not None else None,
            "suggest": res.suggest and bool(self.repo_cls.suggestable),
            # Whether this person may change the list's table settings (None: the list has no store for them).
            "table_settings": await settings_capability(self.uow, type(self)),
            # "Print / PDF" (documents/printing.py): its path and whether this person may print; None: it does not print
            "print": await self._print_capability() if res.print is not None else None,
            "files": [{"path": f.path, "media_type": f.media_type, "over": f.over,
                       "allowed": await may(self.uow, f.permission) if f.permission else True} for f in res.files],
            "actions": [{"id": a.id, "allowed": await may(self.uow, a.permission), "label": a.label, "bulk": a.bulk,
                         "reason": a.reason, "confirm": a.confirm, "sends": a.sends} for a in registry.actions.values()]
            if registry is not None else [],
            **({"workflow": wf.meta()} if (wf := res.flow()) is not None else {})}

    async def transitions(self, ids: str) -> dict[str, Any]:
        """A page of rows' open transitions (workflow.py), read in one query: {id: [{id, label, allowed, why_not}]}."""
        await self._authorize(self.read_permission)
        wf = self.resolved().flow()
        if wf is None:
            raise NotFound("workflow", type(self).__name__)
        try:
            wanted = sorted({int(x) for x in ids.split(",") if x.strip()})
        except ValueError:
            raise InvalidInput("request.invalid", "ids is a list of record ids: 1,2,3", {"field": "ids"}) from None
        if not 1 <= len(wanted) <= MAX_TRANSITION_ROWS:
            raise InvalidInput("request.invalid", f"1 to {MAX_TRANSITION_ROWS} records at a time", {"field": "ids"})
        model = self.repo_cls.model
        rows = (await self.uow.session.execute(select(model).where(model.id.in_(wanted)))).scalars().all()
        return {str(k): v for k, v in (await wf.open_for(self.uow, rows)).items()}


@dataclass
class RowIssue:
    row: int  # 1-based data row (the header is row 0)
    column: str | None
    code: str
    message: str


@dataclass
class RowPlan:
    row: int
    key: str
    action: str  # create | update | unchanged
    before: dict[str, Any] | None = None
    after: dict[str, Any] | None = None


@dataclass
class ImportReport:
    ok: bool
    dry_run: bool
    written: bool
    errors: list[RowIssue] = field(default_factory=list)
    rows: list[RowPlan] = field(default_factory=list)

    @property
    def counts(self) -> dict[str, int]:
        out = {"create": 0, "update": 0, "unchanged": 0}
        for r in self.rows:
            out[r.action] += 1
        return out


class CrudService(ReadOnlyService[T, R], Generic[T, R, C, U]):
    create_schema: ClassVar[type[BaseModel]]
    update_schema: ClassVar[type[BaseModel]]
    write_permission: ClassVar[str]
    # CSV: the columns exported and accepted, and the natural key that decides
    # create vs update on import (e.g. "code").
    csv_columns: ClassVar[tuple[str, ...]] = ()
    # One column, or several for a composite natural key (e.g. partner + buyer part).
    csv_key: ClassVar[str | tuple[str, ...] | None] = None
    # Database unique constraints / indexes whose violation is a refusal, not
    # a bug: constraint name → (error code, field). The service's own check
    # gives the message first; this catches what races past it.
    unique_constraints: ClassVar[Mapping[str, tuple[str, str]]] = {}

    @property
    def model(self) -> type:
        return self.repo.model

    # ── hooks ────────────────────────────────────────────────────────────────
    async def validate_create(self, data: C) -> None:
        """Raise BusinessError to refuse."""

    async def before_update(self, entity: T, changes: dict[str, Any]) -> None:
        """`changes` holds only the fields the client sent; raise to refuse."""

    async def after_delete(self, entity: T) -> None:
        """Only for SoftDeletable entities (none in v1)."""

    def build(self, values: dict[str, Any]) -> T:
        """The new entity from validated values (create and CSV import). Override
        for values that are not plain columns (e.g. an item's units)."""
        return self.model(**values)

    async def apply_changes(self, entity: T, changes: dict[str, Any]) -> None:
        """Apply validated changes (update and CSV import); see `build`."""
        for k, v in changes.items():
            setattr(entity, k, v)

    @property
    def _key_columns(self) -> tuple[str, ...]:
        if not self.csv_key:
            return ()
        return (self.csv_key,) if isinstance(self.csv_key, str) else tuple(self.csv_key)

    # ── writes ───────────────────────────────────────────────────────────────
    def _reason(self, operation: str) -> None:
        """The audit rows of a CRUD write carry the operation as their reason,
        unless the caller already gave one."""
        if not self.uow.session.info.get("audit_reason"):
            self.uow.set_reason(operation)

    async def create(self, data: C) -> R:
        await self._authorize(self.write_permission)
        self._reason("create")
        await self.validate_create(data)
        check_writes(self.model, self.field_plan(), data.model_dump(exclude_unset=True),  # P1.4 §4.2
                     reasons=self.field_reasons())
        entity = self.build(data.model_dump())
        try:
            async with self.uow.session.begin_nested():
                await self.repo.add(entity)
        except IntegrityError as e:
            raise (self._unique_refusal(e) or self._constraint_refusal(e)) from e
        return await self._read_one(entity)

    async def update(self, id: int, data: U, version: int | None = None) -> R:
        await self._authorize(self.write_permission)
        self._reason("update")
        entity = await self.repo.get(id, for_update=True)
        await self._see(id, for_write=True)  # after the lock: the walk reads the row the lock answered
        if isinstance(entity, Versioned):
            check_version(entity, version)
        # exclude_unset: a field sent as null is cleared, an absent field is untouched.
        changes = data.model_dump(exclude_unset=True)
        check_writes(self.model, self.field_plan(), changes, entity, self.field_reasons())  # P1.4 §4.2
        await self.before_update(entity, changes)
        await self.apply_changes(entity, changes)
        try:
            await self.uow.session.flush()
        except StaleDataError as e:
            raise BusinessError("entity.stale", "this record was changed by someone else; reload it") from e
        except IntegrityError as e:
            raise (self._unique_refusal(e) or self._constraint_refusal(e)) from e
        return await self._read_one(entity)

    async def deactivate(self, id: int) -> R:
        await self._authorize(self.write_permission)
        self._reason("deactivate")
        entity = await self.repo.get(id, for_update=True)
        await self._see(id, for_write=True)  # after the lock: the walk reads the row the lock answered
        if not isinstance(entity, Deactivatable):
            raise TypeError(f"{type(entity).__name__} is not Deactivatable")
        entity.active = False
        await self.uow.session.flush()
        return await self._read_one(entity)

    async def allowed(self, id: int) -> dict[str, Any]:
        """What the person may do to this one record now (UX round 2 H3), from the same engine as the operations: its
        write key, then the data rules of Edit (`write`) and of Delete (`remove`: deactivate, archive, delete). Each
        {allowed, code, reason}; a screen shows the record read-only, and the removal verbs disabled, with the reason.
        The operations still decide on their own."""
        await self._authorize(self.read_permission)
        await self._see(id)
        entity = await self.repo.get(id)
        model = self.repo_cls.model
        rt = record_type_of(model)
        label = (rt.label if rt else model.__name__).lower()
        out: dict[str, Any] = {}
        if not await may(self.uow, self.write_permission):
            many = plural_of(rt) if rt else f"{label}s"
            no = {"allowed": False, "code": "auth.forbidden",
                  "reason": f"Your role lets you view {many}, not change them."}
            out = {"write": no, "remove": no}
        else:
            for verb, action, what in (("write", "write", "change it"), ("remove", "delete", "remove it")):
                spec = spec_for(self.uow.session, model, action) if rt is not None and rt.parent is None else None
                if spec is None or spec.admits(entity):
                    out[verb] = {"allowed": True, "code": None, "reason": None}
                    continue
                blocks = action_blocks(self.uow.session, model, action)
                out[verb] = {"allowed": False, "code": f"data_rule.{action}_denied",
                             "reason": row_reason(rt, action, blocks) if blocks else
                             f"You may see this {label} but not {what}."}
        if not isinstance(entity, Deactivatable):
            out.pop("remove", None)
        if self.resolved().attachments is not None:  # whether its files may be changed now, and why not
            out["files"] = await self.files_of().allowed(entity, out["write"])
        if (wf := self.resolved().flow()) is not None:  # its open transitions, each allowed or why not
            out["transitions"] = (await wf.open_for(self.uow, [entity]))[entity.id]
        if levels := self.field_levels():  # P1.4 §4.6: a form leaves out the hidden, shows read-only with the reason
            out["fields"] = levels
        return out

    async def create_meta(self) -> dict[str, Any] | None:
        """May this person create one: the write key, and (P1.4) no field they may not set is required on create —
        Eve, with Email read-only, cannot make a contact; the page says why rather than failing on Save."""
        rt = record_type_of(self.model)
        label = (rt.label if rt else self.model.__name__).lower()
        if not await may(self.uow, self.write_permission):
            return {"allowed": False, "reason": f"You may not create a {label}: that needs {self.write_permission}."}
        required = {n for n, f in self.create_schema.model_fields.items() if f.is_required()}
        for name, lv in self.field_levels().items():
            if name not in required:
                continue
            if lv["level"] == "hidden":
                return {"allowed": False,
                        "reason": f"You cannot create a {label}: a field you may not set is required."}
            words = access_fields_of(rt)[name].label
            why = (lv["reason"] or "").partition(": ")[2]
            sources = f" ({why.rstrip('.')})" if why else ""
            return {"allowed": False,
                    "reason": f"You cannot create a {label}: {words} is required, and you may not set it{sources}."}
        return {"allowed": True, "reason": None}

    # ── CSV ──────────────────────────────────────────────────────────────────
    async def import_csv(self, file: bytes, *, dry_run: bool) -> ImportReport:
        """Validates every row first. Any error: the full list, nothing
        written. Otherwise all rows are written in this unit of work (the
        caller commits once). `dry_run` returns the per-row plan only."""
        if not self.csv_key or not self.csv_columns:
            raise TypeError(f"{type(self).__name__} declares no CSV columns/key")
        await self._authorize(self.write_permission)
        report = ImportReport(ok=False, dry_run=dry_run, written=False)
        if len(file) > MAX_IMPORT_BYTES:
            report.errors.append(RowIssue(0, None, "csv.too_large",
                                          f"the file is larger than {MAX_IMPORT_BYTES // 1024} KB"))
            return report
        try:
            text = file.decode("utf-8-sig")
        except UnicodeDecodeError:
            report.errors.append(RowIssue(0, None, "csv.encoding", "the file is not UTF-8"))
            return report
        reader = csv.DictReader(io.StringIO(text))
        known = self._csv_export_columns()
        # a file exported with labels ("Name", not "name") reads back: each label names its column, and the labelled
        # export's read-only columns (Owner, Created…) are ignored, not refused (UX round 3 M2)
        shown = self._label_columns() if self.resolved().export_headers == "labels" else []
        readonly = {c for c in shown if c not in known}
        cols = [*known, *sorted(readonly)]
        labels = dict(zip(cols, self.export_labels(cols), strict=True))
        by_label = {lbl.strip().casefold(): c for c, lbl in labels.items()}
        if reader.fieldnames:
            reader.fieldnames = [h if h in known else by_label.get(h.strip().casefold(), h) for h in reader.fieldnames]
        header = reader.fieldnames or []
        versioned = issubclass(self.model, Versioned)
        gone = hidden(self.field_plan())  # P1.4: a hidden field is a column the file may not have
        unknown = [h for h in header if (h not in known and h not in readonly) or h in gone]
        for h in unknown:
            report.errors.append(RowIssue(0, h, "csv.unknown_column", f"unknown column {h!r}"))
        keys = self._key_columns
        for kc in keys:
            if kc not in header:
                report.errors.append(RowIssue(0, kc, "csv.missing_key", f"column {kc!r} is required"))
        if len(set(header)) != len(header):
            report.errors.append(RowIssue(0, None, "csv.duplicate_column", "a column appears twice"))
        if report.errors:
            return report

        # Keys match after trimming and case-folding ("abc " is "ABC"). Writing
        # locks the rows, so nothing changes between this read and the flush.
        q = select(self.model) if dry_run else select(self.model).with_for_update()
        existing: dict[str, Any] = {}
        ambiguous: set[str] = set()
        for e in (await self.uow.session.execute(q)).scalars():
            k = tuple(_norm_key(getattr(e, kc)) for kc in keys)
            if k in existing:
                ambiguous.add(k)
            existing[k] = e
        seen: set[str] = set()
        planned: list[tuple[RowPlan, Any, dict[str, Any]]] = []

        for i, raw in enumerate(reader, start=1):
            if None in raw:  # more cells than header columns
                report.errors.append(RowIssue(i, None, "csv.extra_cells", "the row has more cells than the header"))
                continue
            values = {k: _csv_in(v) for k, v in raw.items() if k not in readonly}
            sent_version = values.pop("version", None)
            empty = [kc for kc in keys if values.get(kc) is None or not str(values[kc]).strip()]
            if empty:
                report.errors.append(RowIssue(i, empty[0], "csv.missing_key", "the key is empty"))
                continue
            for kc in keys:
                values[kc] = str(values[kc]).strip()
            key = " / ".join(values[kc] for kc in keys)
            nkey = tuple(_norm_key(values[kc]) for kc in keys)
            if nkey in seen:
                report.errors.append(RowIssue(i, keys[0], "csv.duplicate_key", f"{key!r} appears twice"))
                continue
            seen.add(nkey)
            if nkey in ambiguous:
                report.errors.append(RowIssue(i, keys[0], "csv.ambiguous_key",
                                              f"{key!r} matches more than one existing record"))
                continue
            current = existing.get(nkey)
            if current is not None and versioned and sent_version is not None:
                if str(current.version) != str(sent_version).strip():
                    report.errors.append(RowIssue(
                        i, "version", "entity.stale",
                        f"{key!r} was changed since this file was exported (version {current.version}, "
                        f"file has {sent_version}); export again"))
                    continue
            if current is not None:
                for kc in keys:
                    values[kc] = getattr(current, kc)  # keep the stored spelling
            try:
                if current is None:
                    data = self.create_schema.model_validate(values)
                    await self.validate_create(data)
                    check_writes(self.model, self.field_plan(), data.model_dump(exclude_unset=True),
                                 reasons=self.field_reasons())
                    changes = data.model_dump()
                    planned.append((RowPlan(i, key, "create", None, jsonable(changes)), None, changes))
                else:
                    # The key identifies the row; it is never an update field.
                    data = self.update_schema.model_validate(
                        {k: v for k, v in values.items() if k not in keys})
                    sent = data.model_dump(exclude_unset=True)
                    changes = {k: v for k, v in sent.items() if not self._same(current, k, v)}
                    check_writes(self.model, self.field_plan(), changes, current, self.field_reasons())
                    if changes:
                        await self.before_update(current, changes)
                    before = {k: jsonable(getattr(current, k)) for k in changes}
                    action = "update" if changes else "unchanged"
                    planned.append((RowPlan(i, key, action, before, jsonable(changes)), current, changes))
            except ValidationError as e:
                # in people's words, by the column's label: "Name is missing" (UX round 4 H2)
                for col, words in human_errors(e, (self.create_schema, self.update_schema), labels):
                    report.errors.append(RowIssue(i, col, "csv.invalid", words))
            except BusinessError as e:
                # a field refusal says why, naming the role, as the write refusal does (UX round 3 M1)
                why = e.details.get("reason") if e.code == "field_access.denied" else None
                report.errors.append(RowIssue(i, e.details.get("field"), e.code, why or e.message))

        report.rows = [p for p, _, _ in planned]
        if report.errors:
            report.rows = []
            return report
        report.ok = True
        if dry_run:
            return report
        self._reason("import.csv")

        # Row by row in savepoints, so a database constraint (another unique
        # column, a foreign key) is reported against its row. Any such error:
        # nothing is kept — the caller only commits an ok report.
        for plan, entity, changes in planned:
            if plan.action == "unchanged":
                continue
            try:
                async with Savepoint.of(self.uow):
                    if plan.action == "create":
                        self.uow.session.add(self.build(changes))
                    else:
                        await self.apply_changes(entity, changes)
                    await self.uow.session.flush()
            except DBAPIError as e:  # constraint, value too long, … (not a lost connection)
                if e.connection_invalidated:
                    raise
                refusal = self._unique_refusal(e)
                if refusal is not None:
                    report.errors.append(RowIssue(plan.row, refusal.details.get("field"), refusal.code, refusal.message))
                    continue
                detail = str(getattr(e.orig, "args", [e])[0]).splitlines()[0]
                report.errors.append(RowIssue(plan.row, None, "csv.rejected_by_database", detail))
            except StaleDataError:
                report.errors.append(RowIssue(plan.row, "version", "entity.stale",
                                              f"{plan.key!r} was changed by someone else; export again"))
        if report.errors:
            report.ok = False
            report.rows = []
            return report
        report.written = True
        return report

    def csv_value(self, entity: T, column: str) -> Any:
        """A column's export value (override for values that are not plain columns)."""
        return getattr(entity, column)

    def _same(self, entity: T, key: str, value: Any) -> bool:
        """Whether an imported value equals the stored one (override for values
        that are not plain columns)."""
        return getattr(entity, key) == value

    def _unique_refusal(self, e: DBAPIError) -> BusinessError | None:
        hit = self.unique_constraints.get(_constraint_name(e) or "")
        if hit is None:
            return None
        code, field = hit
        return BusinessError(code, f"a record with this {field} already exists", {"field": field})

    def _csv_export_columns(self) -> tuple[str, ...]:
        """The declared columns, plus `version` for a Versioned model so an
        edited export is refused when the record changed meanwhile."""
        if issubclass(self.model, Versioned) and "version" not in self.csv_columns:
            return (*self.csv_columns, "version")
        return self.csv_columns


# The row version in a labelled export: kept so a re-import can refuse a row changed since the export
VERSION_LABEL = "Row version (do not edit)"


def csv_bytes(header: Sequence[Any], rows: Iterable[Sequence[Any]]) -> bytes:
    """THE way a CSV export is written: every cell through the formula guard (_csv_cell), the header
    too, and UTF-8 with a BOM, so Excel on Windows reads é and à (not ANSI); the import reads it back."""
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow([_csv_cell(x) for x in header])
    for r in rows:
        w.writerow([_csv_cell(x) for x in r])
    return out.getvalue().encode("utf-8-sig")


def _csv_cell(v: Any) -> str:
    if v is None:
        return ""
    v = jsonable(v)
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (dict, list)):  # a jsonb column: JSON text, so the import can read it back
        return json.dumps(v, ensure_ascii=False, sort_keys=True)
    s = str(v)
    if s.startswith(_FORMULA_START) and not _is_number(s):
        return "'" + s
    return s


def _csv_in(v: str | None) -> str | None:
    if v is None or v == "":
        return None
    if v.startswith("'") and v[1:].startswith(_FORMULA_START):
        return v[1:]
    return v


def _is_number(s: str) -> bool:
    try:
        Decimal(s)
    except ArithmeticError:
        return False
    return s.strip() == s


def _constraint_name(e: DBAPIError) -> str | None:
    """The violated constraint's name from the driver error (asyncpg keeps it
    on the cause, psycopg on `diag`)."""
    orig = getattr(e, "orig", None)
    for x in (orig, getattr(orig, "__cause__", None), getattr(orig, "diag", None)):
        name = getattr(x, "constraint_name", None)
        if name:
            return name
    return None


def _norm_key(v: Any) -> str:
    return str(v).strip().casefold()


def changed_columns(entity: Any) -> list[str]:
    """Names of column attributes with pending changes (useful in hooks)."""
    state = inspect(entity)
    return [a.key for a in state.mapper.column_attrs if state.attrs[a.key].history.has_changes()]
