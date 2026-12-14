"""ApplicationService, ReadOnlyAppService, CrudAppService (CORE §4.6 *Application services*), stage-1 subset.

Template methods are final; hooks carry ABP names. The service runs in the caller's unit of work (owned by the
route or the job runner) and never commits. Every write is authorized BEFORE anything is read for update or
written: a refusal leaves no row and exactly one ``denied`` AuditLog row (AuditSink, out of band). Every
successful write appends one ``AuditEntry`` that ``AuditWriter`` stores in the same transaction as the change.

Built: list, get, create, update, deactivate, reactivate, record actions (``@record_action``), ``_refs`` labels from
``ref_labels``, lines of a document (``lines.py``). Not yet: delete, bulk and list actions, action inputs, export, reveal, history, idempotency, acks and
findings, masking, the S3 class checks beyond the DTO ones below.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, ClassVar, Generic, Literal, TypeVar, final, get_args

from pydantic import TypeAdapter
from sqlalchemy import Select, inspect, or_
from sqlalchemy.exc import IntegrityError

from platform_core.access import PermissionChecker
from platform_core.data import ConstraintCodes, Deactivatable, UnitOfWork, column_constraints, field_kind, is_computed, is_masked
from platform_core.domain import ReadOnlyRepository, Repository, sort_columns
from platform_core.kernel import Actor, Clock, InvalidInput, PermissionDenied, PlatformError, bound_args
from platform_core.query import COUNT_CAP, KIND_OPS, ListFields, QuerySpec, QuerySpecIn, condition, validate_spec
from platform_core.records import AuditEntry, RecordRef, WireIn, key_text, wire_name

from .history import ChangeSetOut, read_history
from .lines import LINES, LineModel, check_operations, line_model
from .dtos import ENVELOPE, REFUSAL_CODES, ActionResultDto, OutcomeOut, PagedResultDto, RefOut, RevealOut

TEntity = TypeVar("TEntity")
TGetOutputDto = TypeVar("TGetOutputDto")
TGetListOutputDto = TypeVar("TGetListOutputDto")
TKey = TypeVar("TKey")
TGetListInput = TypeVar("TGetListInput")
TCreateInput = TypeVar("TCreateInput")
TUpdateInput = TypeVar("TUpdateInput")
TProtocol = TypeVar("TProtocol")

MAX_REASON = 2000


@dataclass(frozen=True)
class ServiceDeps:
    """What a service needs beside its UoW; built once by the composition root (``Wiring``)."""

    checker: PermissionChecker
    user_names: Callable[[Iterable[str | None]], Awaitable[Mapping[str, str]]]
    constraint_codes: ConstraintCodes
    integrations: Mapping[type, Any] = field(default_factory=dict)  # protocol → services.integration.Connection


@dataclass(frozen=True)
class RecordActionDef:
    """One thing a user does to one record besides editing it (contract §7.4, ``target: record``)."""

    id: str
    permission: str
    reason: Literal["optional", "required"]
    method: str = ""


def record_action(id: str, *, permission: str, reason: Literal["optional", "required"] = "optional") -> Any:
    """Marks ``async def on_…(self, entity, reason)`` of a ``CrudAppService`` as the action ``id``. The template
    ``run_action`` authorizes, locks the row, compares the version, calls it, saves and audits; ``crud_routes``
    publishes it. The record's own rules belong in the entity; ``refusal_of`` tells the client about them."""
    if not re.fullmatch(r"[a-z][a-z0-9]*(_[a-z0-9]+)*(\.[a-z][a-z0-9]*(_[a-z0-9]+)*)*", id):
        raise TypeError(f"action.id_invalid: {id!r}")

    def mark(fn: Any) -> Any:
        fn.__platform_action__ = RecordActionDef(id, permission, reason, fn.__name__)
        return fn
    return mark


class ApplicationService:
    def __init__(self, uow: UnitOfWork, deps: ServiceDeps) -> None:
        self.uow = uow
        self.deps = deps
        self._held: frozenset[str] | None = None

    @property
    def current_actor(self) -> Actor:
        return self.uow.ctx.actor

    @property
    def clock(self) -> Clock:
        return self.uow.ctx.clock

    def integration(self, protocol: type[TProtocol]) -> TProtocol:
        """Another module's published service, if this module's ``ModuleDef.uses`` names its protocol."""
        connection = self.deps.integrations.get(protocol)
        if connection is None:
            raise PlatformError("integration.not_wired", {"protocol": protocol.__name__})
        return connection.client(self.uow.ctx)

    async def held_permissions(self) -> frozenset[str]:
        """The actor's effective permissions, read once per service call (never cached across requests)."""
        if self._held is None:
            self._held = await self.deps.checker.permissions.of(self.current_actor)
        return self._held

    async def authorize(self, *keys: str, ref_type: str | None = None, ref_id: str | None = None,
                        code: str = "permission.denied") -> None:
        """All keys required. A refusal: one ``denied`` row through the AuditSink, then 403 ``code``."""
        for key in keys:
            await self.deps.checker.authorize(self.uow.ctx, key, ref_type=ref_type, ref_id=ref_id, code=code)


def _check_masked(cls: Any, mapped: Any) -> None:
    """``masked_fields``: the output members whose column is masked, with their reveal key. Refused at definition:
    ``q`` over one (``field.search_sensitive``: contract §6.6), a sort, filter or default sort by one (they would
    travel in a GET URL; ``query.sensitive_in_url`` until ``POST /-/query`` exists), and a masked member that cannot
    be null (``dto.masked_not_nullable``: the masked value is null)."""
    members = {*cls.get_output_dto.model_fields, *cls.get_list_output_dto.model_fields}
    cls.masked_fields = {name: mapped[name].info.get("reveal") for name in sorted(members)
                         if name in mapped and is_masked(mapped[name])}
    hidden = {name for name in mapped.keys() if is_masked(mapped[name])}
    for attr in cls.searchable:
        if attr in hidden:
            raise TypeError(f"{cls.__name__}: field.search_sensitive ({attr})")
    for attr in (*cls.sortable, *cls.filterable, *(a for a, _ in cls.default_sort)):
        if attr in hidden:
            raise TypeError(f"{cls.__name__}: query.sensitive_in_url ({attr})")
    for dto in {cls.get_output_dto, cls.get_list_output_dto}:
        for name in cls.masked_fields:
            info = dto.model_fields.get(name)
            if info is not None and type(None) not in get_args(info.annotation) and info.annotation is not Any:
                raise TypeError(f"{cls.__name__}: dto.masked_not_nullable ({dto.__name__}.{name})")


def _check_dto(service: str, dto: Any, entity: type, role: str, *, skip: tuple[str, ...] = ()) -> None:
    if not (isinstance(dto, type) and issubclass(dto, WireIn)):
        raise TypeError(f"{service}: dto.not_write_dto ({role})")
    mapped = inspect(entity).columns if hasattr(entity, "__table__") else {}
    columns = set(mapped.keys())
    for name in dto.model_fields:
        if name in columns and is_computed(mapped[name]):
            raise TypeError(f"{service}: field.computed_not_writable ({role}.{name})")
        if name.startswith("_"):
            raise TypeError(f"{service}: dto.reserved_name ({role}.{name})")
        if name == LINES or name in skip:
            continue  # `lines` is checked by line_model
        if name not in columns:
            raise TypeError(f"{service}: field.dto_not_subset ({role}.{name})")
        if name in SYSTEM_FIELDS:
            raise TypeError(f"{service}: dto.system_field ({role}.{name})")


SYSTEM_FIELDS = frozenset({"id", "version", "active", "created_at", "created_by", "created_by_kind", "updated_at",
                           "updated_by", "updated_by_kind", "deactivated_at", "deactivated_by",
                           "deactivated_by_kind", "deleted_at", "deleted_by", "deleted_by_kind"})


class ReadOnlyAppService(ApplicationService, Generic[TEntity, TGetOutputDto, TGetListOutputDto, TKey, TGetListInput]):
    repository_class: ClassVar[type[ReadOnlyRepository]] = ReadOnlyRepository
    get_policy_name: ClassVar[str]
    get_list_policy_name: ClassVar[str | None] = None
    default_sort: ClassVar[tuple[tuple[str, bool], ...]] = ()  # (Python attribute, desc)
    sortable: ClassVar[tuple[str, ...]] = ()
    filterable: ClassVar[Mapping[str, tuple[str, ...]]] = {}
    searchable: ClassVar[tuple[str, ...]] = ()
    masked_fields: ClassVar[Mapping[str, str | None]] = {}  # output members masked, with their reveal key
    # bound by __init_subclass__
    entity: ClassVar[type]
    get_output_dto: ClassVar[type]
    get_list_output_dto: ClassVar[type]
    key_type: ClassVar[type]
    resource: ClassVar[str]
    list_fields: ClassVar[ListFields]
    line_model: ClassVar[LineModel | None] = None  # of a document with lines (CrudAppService)

    def __init_subclass__(cls, **kw: Any) -> None:
        super().__init_subclass__(**kw)
        args = bound_args(cls, ReadOnlyAppService)
        if any(isinstance(a, TypeVar) for a in args):
            return
        cls.entity, cls.get_output_dto, cls.get_list_output_dto, cls.key_type, list_input = args
        if not (isinstance(list_input, type) and issubclass(list_input, QuerySpecIn)) or \
                set(list_input.model_fields) != set(QuerySpecIn.model_fields):
            raise TypeError(f"{cls.__name__}: query.input_wire_member")  # contract §6: one list input
        cls.resource = cls.entity.__record_spec__["key"]
        columns = set(inspect(cls.entity).columns.keys())
        for attr in (*cls.sortable, *cls.filterable, *cls.searchable, *(a for a, _ in cls.default_sort)):
            if attr not in columns:
                raise TypeError(f"{cls.__name__}: query.field_unknown ({attr})")
        mapped = inspect(cls.entity).columns
        _check_masked(cls, mapped)
        for attr, ops in cls.filterable.items():
            refused = set(ops) - KIND_OPS.get(field_kind(mapped[attr]), frozenset())
            if refused:
                raise TypeError(f"{cls.__name__}: query.op_not_for_kind ({attr}: {', '.join(sorted(refused))})")
        cls.list_fields = ListFields(
            sort={wire_name(a): a for a in cls.sortable},
            filter={wire_name(a): (a, frozenset(ops)) for a, ops in cls.filterable.items()},
            search=cls.searchable)
        for name in cls.__dict__:
            if name in _TEMPLATES and cls not in (ReadOnlyAppService, CrudAppService):
                raise TypeError(f"{cls.__name__}: service.template_override ({name})")

    @property
    def repository(self) -> Any:
        repo = self.__dict__.get("_repository")
        if repo is None:
            repo = self.repository_class[self.entity, self.key_type](self.uow)
            self.__dict__["_repository"] = repo
        return repo

    # ── templates ─────────────────────────────────────────────────────────────────────────────────
    @final
    async def get(self, id: TKey) -> TGetOutputDto:
        await self.check_get_policy()
        entity = await self.get_entity_by_id(id)
        await self._load_lines(entity)
        return (await self._envelopes([entity], self.get_output_dto))[0]

    @final
    async def reveal(self, id: TKey, field: str) -> RevealOut:
        """One masked field's value (contract §7.8): the record must be readable, then the field's reveal key is
        needed (403 ``field.reveal_denied``, with its denial row); each reveal leaves one audit row naming the field,
        never the value. A field that is not masked here → 422 ``field.unknown``."""
        await self.check_get_policy()
        entity = await self.get_entity_by_id(id)  # 404 when this actor may not see it
        attr = next((a for a in self.masked_fields if wire_name(a) == field), None)
        if attr is None:
            raise InvalidInput([(("field",), "field.unknown", {})])
        ref = RecordRef(self.resource, key_text(entity))
        key = self.masked_fields[attr]
        if key is None:  # masked for everyone, never revealable
            await self.deps.checker.sink.audit(self.uow.ctx, action=f"{self.resource}.reveal", result="denied",
                                               ref_type=ref.type, ref_id=ref.id)
            raise PermissionDenied("field.reveal_denied", {"field": field})
        await self.authorize(key, ref_type=ref.type, ref_id=ref.id, code="field.reveal_denied")
        self.uow.items["audit"].append(AuditEntry(f"{self.resource}.reveal", ref, "success", {"field": field}))
        value = self.get_output_dto.model_fields[attr]
        wire = TypeAdapter(value.annotation).dump_python(getattr(entity, attr), mode="json")
        return RevealOut(field=field, value=wire, version=getattr(entity, "version", None))

    @final
    async def history(self, id: TKey, *, after: int | None, size: int) -> PagedResultDto:
        """The record's changes, newest first; read by whoever may read the record (contract §11 ``history``)."""
        await self.check_get_policy()
        entity = await self.get_entity_by_id(id)  # 404 when this actor may not see it
        items, next_after = await read_history(self.uow.session, self.deps.user_names, self.resource,
                                               key_text(entity), after, size)
        return PagedResultDto[ChangeSetOut](items=items, total_count=None, next_after=next_after)

    @final
    async def get_list(self, input: TGetListInput) -> PagedResultDto:
        await self.check_get_list_policy()
        spec = validate_spec(input, self.list_fields, default_sort=self.default_sort)  # type: ignore[arg-type]
        query = await self.create_filtered_query(input)
        query = self._apply_spec(query, spec)
        count = await self.repository.get_count(query, cap=COUNT_CAP)
        query = await self.apply_sorting(query, spec)
        rows = await self.repository.get_page(query, offset=spec.offset, limit=spec.limit)
        items = await self._envelopes(rows, self.get_list_output_dto)
        return PagedResultDto[self.get_list_output_dto](  # type: ignore[name-defined]
            items=items, total_count=min(count, COUNT_CAP), total_capped=count > COUNT_CAP)

    # ── hooks ─────────────────────────────────────────────────────────────────────────────────────
    async def check_get_policy(self) -> None:
        await self.authorize(self.get_policy_name, ref_type=self.resource)

    async def check_get_list_policy(self) -> None:
        await self.authorize(self.get_list_policy_name or self.get_policy_name, ref_type=self.resource)

    async def get_entity_by_id(self, id: TKey) -> TEntity:
        return await self.repository.get(id)

    async def create_filtered_query(self, input: TGetListInput) -> Select:
        return self.repository.query()

    async def apply_sorting(self, query: Select, spec: QuerySpec) -> Select:
        return query.order_by(*sort_columns(self.entity, spec.sort))

    def refusals_for(self, entity: TEntity, held: frozenset[str]) -> dict[str, str | None]:
        """Per record operation the code that refuses it now, or None (``_allowed``, ``_refusals``; contract §3.4).
        Read-only services offer no record operation."""
        return {}

    async def ref_labels(self, rows: Sequence[TEntity]) -> Mapping[str, Mapping[Any, str]]:
        """``{reference attribute: {key: label}}`` for one page of rows, read in one go; a key without a label is
        sent as null. Override where a reference should be shown by name."""
        return {}

    async def map_to_get_output_dto(self, entity: TEntity, values: dict[str, Any]) -> TGetOutputDto:
        return self.get_output_dto.model_validate(values)

    # ── internals ─────────────────────────────────────────────────────────────────────────────────
    async def _load_lines(self, entity: TEntity) -> None:
        if self.line_model is not None:
            await self.repository.load(entity, LINES)

    def _line_dtos(self, row: TEntity) -> list[Any] | None:
        """Null where the lines were not read (a list answer), which is not the same as a document without lines."""
        if LINES in inspect(row).unloaded:  # type: ignore[union-attr]
            return None
        dto = self.line_model.output_dto  # type: ignore[union-attr]
        return [dto.model_validate(line) for line in sorted(row.lines, key=lambda line: line.line_no)]  # type: ignore[attr-defined]

    def _apply_spec(self, query: Select, spec: QuerySpec) -> Select:
        conditions = []
        for attr, op, value in spec.filters:
            conditions.append(condition(getattr(self.entity, attr), op, value, zone=self.uow.ctx.locale.zone,
                                        field=wire_name(attr)))
        if spec.q and self.searchable:
            pattern = "%" + spec.q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            conditions.append(or_(*(getattr(self.entity, a).ilike(pattern, escape="\\") for a in self.searchable)))
        return query.where(*conditions) if conditions else query

    async def _envelopes(self, rows: Sequence[TEntity], dto: type) -> list[Any]:
        held = await self.held_permissions()
        name_fields = [n for n in dto.model_fields if n.endswith("_by_name")]
        ids = [getattr(r, n[: -len("_name")], None) for r in rows for n in name_fields]
        names = await self.deps.user_names(ids) if ids else {}
        labels = await self.ref_labels(rows) if rows else {}
        out = []
        for row in rows:
            values: dict[str, Any] = {"id": key_text_or_value(row)}
            for name in dto.model_fields:
                if name in ENVELOPE:
                    continue
                if name == LINES and self.line_model is not None:
                    values[name] = self._line_dtos(row)
                elif name in name_fields:
                    values[name] = names.get(getattr(row, name[: -len("_name")], None) or "")
                else:
                    values[name] = getattr(row, name)
            refusals = self.refusals_for(row, held)
            values["_allowed"] = {op: code is None for op, code in refusals.items()}
            values["_refusals"] = {op: code for op, code in refusals.items() if code in REFUSAL_CODES}
            values["_refs"] = {wire_name(name): RefOut(id=str(key), label=found[key]) if key in found else None
                               for name, found in labels.items() if (key := getattr(row, name)) is not None}
            masked = [name for name in self.masked_fields if name in dto.model_fields]
            for name in masked:  # after every value is read: nothing else sees it (CORE §4.4 Field policy)
                values[name] = None
            values["_masked"] = [wire_name(name) for name in masked]
            out.append(await self.map_to_get_output_dto(row, values))
        return out


def _limit_errors(entity: type, input: Any, at: tuple[str, ...] = ()) -> list[Any]:
    """Every sent value against its column's limits: the same source as the published request schema."""
    columns, errors = inspect(entity).columns, []
    for name in sorted(input.model_fields_set):
        value, col = getattr(input, name), columns.get(name)
        if col is None:
            continue
        limits, loc = column_constraints(col), (*at, wire_name(name))
        if isinstance(value, Decimal) and "decimal" in col.info:
            precision, scale = col.info["decimal"]
            if value != round(value, scale):
                errors.append((loc, "field.invalid", {"scale": scale}))
            elif abs(value) >= 10 ** (precision - scale) or (col.info["positive"] and value <= 0):
                errors.append((loc, "field.out_of_range", {}))
        elif isinstance(value, str):
            if "maxLength" in limits and len(value) > limits["maxLength"]:
                errors.append((loc, "field.too_long", {"max": limits["maxLength"]}))
            elif "pattern" in limits and not re.search(_python_pattern(limits["pattern"]), value):
                errors.append((loc, "field.invalid", {}))
    return errors


def _set_members(entity: Any, input: Any, at: tuple[str, ...] = ()) -> tuple[list[str], list[Any]]:
    """Sets the members the client sent; returns the attributes that changed and the refused members."""
    columns = inspect(type(entity)).columns
    changed, errors = [], []
    for name in sorted(input.model_fields_set - {LINES} - ({"id"} if at else set())):
        value = getattr(input, name)
        if value is None and not columns[name].nullable:
            errors.append(((*at, wire_name(name)), "field.required", {}))
        elif getattr(entity, name) != value:
            setattr(entity, name, value)
            changed.append(name)
    return changed, errors


def _python_pattern(pattern: str) -> str:
    """PostgreSQL ``~`` and ECMA ``$`` match only at the end; Python's also before a final newline."""
    return pattern[:-1] + r"\Z" if pattern.endswith("$") and not pattern.endswith("\\$") else pattern


def key_text_or_value(entity: Any) -> Any:
    keys = entity.get_keys()
    return keys[0] if len(keys) == 1 else dict(zip(type(entity).__key_fields__, keys))


class CrudAppService(ReadOnlyAppService[TEntity, TGetOutputDto, TGetListOutputDto, TKey, TGetListInput],
                     Generic[TEntity, TGetOutputDto, TGetListOutputDto, TKey, TGetListInput, TCreateInput,
                             TUpdateInput]):
    repository_class: ClassVar[type[Repository]] = Repository
    create_policy_name: ClassVar[str | None] = None  # None → the operation is not offered
    update_policy_name: ClassVar[str | None] = None  # also deactivate and reactivate (the record's write key)
    create_input: ClassVar[type]
    update_input: ClassVar[type]
    actions: ClassVar[Mapping[str, RecordActionDef]] = {}

    def __init_subclass__(cls, **kw: Any) -> None:
        super().__init_subclass__(**kw)
        actions = dict(cls.actions)
        for fn in cls.__dict__.values():
            action = getattr(fn, "__platform_action__", None)
            if action is None:
                continue
            if action.id in actions or action.id in _TEMPLATES:
                raise TypeError(f"{cls.__name__}: action.id_taken ({action.id})")
            actions[action.id] = action
        cls.actions = actions
        args = bound_args(cls, CrudAppService)
        if any(isinstance(a, TypeVar) for a in args):
            return
        cls.create_input, cls.update_input = args[5], args[6]
        _check_dto(cls.__name__, cls.create_input, cls.entity, "create")
        _check_dto(cls.__name__, cls.update_input, cls.entity, "update")
        cls.line_model = line_model(cls.__name__, cls.entity, cls.create_input, cls.update_input, cls.get_output_dto)
        if cls.line_model is not None:
            for role in ("create", "update"):
                _check_dto(cls.__name__, getattr(cls.line_model, f"{role}_input"), cls.line_model.entity, f"line {role}",
                           skip=("key", "id"))

    # ── templates ─────────────────────────────────────────────────────────────────────────────────
    @final
    async def create(self, input: TCreateInput) -> TGetOutputDto:
        await self.check_create_policy()
        self.check_input(input)
        entity = await self.map_to_entity(input)
        if self.line_model is not None:
            entity.lines = []  # type: ignore[attr-defined]  # known to be empty, not "not read"
        self._write_lines(entity, input)
        await self.on_creating(entity, input)
        await self._save(self.repository.insert(entity))
        self._audit("create", entity, {"version": getattr(entity, "version", None)})
        await self.on_created(entity)
        return (await self._envelopes([entity], self.get_output_dto))[0]

    @final
    async def update(self, id: TKey, input: TUpdateInput, *, version: int | None) -> TGetOutputDto:
        await self.check_update_policy()
        self.check_input(input)
        entity = await self._get_for(id, "write", version)
        changed = await self.map_to_existing_entity(input, entity)
        if self._write_lines(entity, input):
            changed.append(LINES)
        await self.on_updating(entity, input)
        await self._save(self.repository.update(entity))
        self._audit("update", entity, {"version": getattr(entity, "version", None),
                                       "fields": ",".join(sorted(wire_name(f) for f in changed))})
        await self.on_updated(entity)
        return (await self._envelopes([entity], self.get_output_dto))[0]

    @final
    async def deactivate(self, id: TKey, *, version: int | None, reason: str) -> TGetOutputDto:
        return await self._lifecycle("deactivate", id, version=version, reason=reason)

    @final
    async def reactivate(self, id: TKey, *, version: int | None, reason: str) -> TGetOutputDto:
        return await self._lifecycle("reactivate", id, version=version, reason=reason)

    @final
    async def run_action(self, action: str, id: TKey, *, version: int | None, reason: str | None) -> ActionResultDto:
        """One record action. Sending it twice has one effect: the second carries a version that is gone → 409."""
        spec = self.actions[action]
        await self.authorize(spec.permission, ref_type=self.resource, ref_id=str(id))
        if reason is not None or spec.reason == "required":
            reason = check_reason(reason)
        entity = await self._get_for(id, action, version)
        await getattr(self, spec.method)(entity, reason)
        await self._save(self.repository.update(entity))
        self._audit(action, entity, {"version": getattr(entity, "version", None), "reason": reason})
        record = (await self._envelopes([entity], self.get_output_dto))[0]
        return ActionResultDto[self.get_output_dto](  # type: ignore[name-defined]
            outcomes=[OutcomeOut(id=key_text(entity), ok=True)], record=record)

    # ── hooks ─────────────────────────────────────────────────────────────────────────────────────
    async def check_create_policy(self) -> None:
        await self.authorize(_offered(self.create_policy_name, "create"), ref_type=self.resource)

    async def check_update_policy(self) -> None:
        await self.authorize(_offered(self.update_policy_name, "update"), ref_type=self.resource)

    def check_input(self, input: Any) -> None:
        """Every sent text member against its column's limits (``column_constraints``, the same source as the
        published request schema): too long → ``field.too_long``, pattern → ``field.invalid``; all at once."""
        errors = _limit_errors(self.entity, input)
        lines = getattr(input, LINES, None) if self.line_model else None
        if lines is not None:
            check_operations(lines)
            for line in lines.add:
                errors += _limit_errors(self.line_model.entity, line, (LINES, line.key))  # type: ignore[union-attr]
            for line in getattr(lines, "update", ()):
                errors += _limit_errors(self.line_model.entity, line, (LINES, str(line.id)))  # type: ignore[union-attr]
        elif self.line_model and LINES in input.model_fields_set:
            errors.append(((LINES,), "field.required", {}))  # absent means unchanged; null means nothing
        if errors:
            raise InvalidInput(errors)

    async def map_to_entity(self, input: TCreateInput) -> TEntity:
        return self.entity(**input.model_dump(exclude_unset=True, exclude={LINES}))  # type: ignore[attr-defined]

    async def map_to_existing_entity(self, input: TUpdateInput, entity: TEntity) -> list[str]:
        """Sets the members the client sent (PATCH); ``null`` on a NOT NULL column → 422 ``field.required``.
        Returns the attributes whose value changed."""
        changed, errors = _set_members(entity, input)
        if errors:
            raise InvalidInput(errors)
        return changed

    def refusals_for(self, entity: TEntity, held: frozenset[str]) -> dict[str, str | None]:
        keys = {action.id: action.permission for action in self.actions.values()}
        if self.update_policy_name is not None:
            ops = ("update", "deactivate", "reactivate") if isinstance(entity, Deactivatable) else ("update",)
            keys = dict.fromkeys(ops, self.update_policy_name) | keys
        return {op: self.refusal_of(entity, op) if key in held else "permission.denied" for op, key in keys.items()}

    def refusal_of(self, entity: TEntity, op: str) -> str | None:
        """Why the record itself refuses ``op`` to this actor now, or None. It informs the client; the entity
        enforces, so an override asks the entity instead of repeating its rules."""
        if op == "deactivate" and not entity.active:  # type: ignore[attr-defined]
            return "record.not_active"
        if op == "reactivate" and entity.active:  # type: ignore[attr-defined]
            return "record.already_active"
        return None

    async def on_creating(self, entity: TEntity, input: TCreateInput) -> None: ...
    async def on_created(self, entity: TEntity) -> None: ...
    async def on_updating(self, entity: TEntity, input: TUpdateInput) -> None: ...
    async def on_updated(self, entity: TEntity) -> None: ...

    # ── internals ─────────────────────────────────────────────────────────────────────────────────
    async def _get_for(self, id: TKey, action: str, version: int | None) -> TEntity:
        """The locked root with its lines: the lock of the root is the lock of its lines."""
        entity = await self.repository.get_for(id, action, version=version)
        await self._load_lines(entity)
        return entity

    def _write_lines(self, entity: TEntity, input: Any) -> bool:
        """Applies ``input.lines`` to the root's lines; True when anything changed. An id that is not a line of this
        root answers the same whatever it belongs to."""
        lines = getattr(input, LINES, None) if self.line_model else None
        if lines is None:
            return False
        model: LineModel = self.line_model  # type: ignore[assignment]
        own = {line.id: line for line in entity.lines}  # type: ignore[attr-defined]
        last = max((line.line_no for line in own.values()), default=0)
        remove, errors, changed = list(getattr(lines, "remove", ())), [], bool(lines.add)
        for patch in getattr(lines, "update", ()):
            if patch.id not in own or patch.id in remove:
                errors.append(((LINES, str(patch.id)), "field.ref_invalid", {}))
                continue
            done, refused = _set_members(own[patch.id], patch, (LINES, str(patch.id)))
            changed, errors = changed or bool(done), errors + refused
        errors += [((LINES, str(id)), "field.ref_invalid", {}) for id in remove if id not in own]
        if errors:
            raise InvalidInput(errors)
        for id in remove:
            entity.lines.remove(own[id])  # type: ignore[attr-defined]
            self.uow.session.sync_session.delete(own[id])  # now, so the version hook sees it before the flush
            changed = True
        for number, line in enumerate(lines.add, last + 1):
            values = line.model_dump(exclude_unset=True, exclude={"key"})
            entity.lines.append(model.entity(line_no=number, **{model.root_key: entity.id}, **values))  # type: ignore[attr-defined]
        return changed

    async def _lifecycle(self, op: str, id: TKey, *, version: int | None, reason: str) -> TGetOutputDto:
        await self.check_update_policy()
        reason = check_reason(reason)
        entity = await self._get_for(id, "write", version)
        if not isinstance(entity, Deactivatable):
            raise PlatformError("record.lifecycle_unsupported", status=404)
        getattr(entity, op)(self.uow)  # 409 record.not_active / record.already_active
        await self._save(self.repository.update(entity))
        self._audit(op, entity, {"version": getattr(entity, "version", None), "reason": reason})
        return (await self._envelopes([entity], self.get_output_dto))[0]

    async def _save(self, step: Awaitable[Any]) -> None:
        try:
            await step
            await self.uow.flush()
        except IntegrityError as exc:
            raise self.deps.constraint_codes.translate(exc) from None

    def _audit(self, op: str, entity: TEntity, safe: Mapping[str, Any]) -> None:
        ref = RecordRef(self.resource, key_text(entity))
        self.uow.items["audit"].append(AuditEntry(f"{self.resource}.{op}", ref, "success",
                                                  {k: v for k, v in safe.items() if v is not None}))


def _offered(policy: str | None, op: str) -> str:
    if policy is None:
        raise PlatformError("route.not_found", {"op": op}, status=404)
    return policy


def check_reason(reason: str | None) -> str:
    """``_reason``: 1–2000 characters after trimming (contract §1.2, §7.3)."""
    text = (reason or "").strip()
    if not text:
        raise InvalidInput([(("_reason",), "field.required", {})])
    if len(text) > MAX_REASON:
        raise InvalidInput([(("_reason",), "field.too_long", {"max": MAX_REASON})])
    return text


_TEMPLATES = frozenset({"get", "get_list", "history", "reveal", "create", "update", "deactivate", "reactivate", "run_action"})
