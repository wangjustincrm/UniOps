"""The data filter (design §13 H2, §16 A3/A4, §19 "Enforcement"): one place where rows a person may not see are left out
of every ORM statement — a list, a count, an export, a get, an ORM UPDATE or DELETE — instead of a check in each
service.

Filters, one per capability:

- `scoped` — every record type (a class with `record_type=`, records.py). What a person may see is the installed
  `ScopePolicy`'s answer per type; a type the policy has no rule for is unrestricted. The installed policy is
  `Unrestricted` until data scope is real (F5.2), so today no row is left out and the SQL is the same.
- `soft_deleted` — `SoftDeletable` rows with `deleted_at` set (it used to be a Repository.base_query condition, which
  a plain `select()` passed by).
- `inactive_hidden` — `Deactivatable` rows that are not active. Declared, **off**: it would change the pickers; switching
  it on (and where: pickers only?) is a follow-up.

Each filter is a `Specification`: one condition with an SQL side (a criterion for `with_loader_criteria`) and a Python
side (the same test on a loaded row). The SQL side covers every statement that reaches the database; the Python side
covers what never does — `Session.get` answered from the identity map (`DataFilterSession.get`), and the rows
`RecordAccess` and `Repository.get` already hold.

Who is asking is the session's `ScopeContext` (`session.info[CONTEXT]`), set by the unit of work from its actor; the
system actor holds an explicit `UNRESTRICTED` grant. A session with no context that runs a statement on a scoped type
is `MissingContext.mode`: WARN (runs unrestricted, one warning per call site, counted for Health), REFUSE
(`DataScopeMissing`) or ALLOW. Production runs WARN until F5.2; the strict tests run REFUSE.

Not covered, by design (and stated, never silent):
- Core statements on a `__table__` (a column read through `Model.__table__.c`, `__mapper__.columns[...]` or the table
  itself carries no entity, so no criterion is added): `CORE_BYPASS` catches one on a table whose type is restricted
  for this person — REFUSE in the tests, WARN (once per call site) in production. A statement meant to see every row
  (a data rule's own meaning, the platform's bookkeeping) says so: `.execution_options(unscoped=<why>)`. Judged per
  SELECT: a Core read of a restricted table is admitted only where the same SELECT names the mapped class itself in
  its columns or its own FROM (not an alias, not a WHERE, not another arm or subquery). Raw `text()` is not
  inspected: never on a record type's table in a person's session.
- A many-to-one lazy load answered from the identity map (e.g. `shipment.order` when the order is loaded): no statement
  runs. Async code rarely lazy-loads; a test shows the behaviour. One that does run is filtered: once a policy restricts,
  a many-to-one to a hidden target loads as None (today the only relationship between record types is Item.units, a
  one-to-many to its own children).
- Session.refresh / an expired attribute's load (`is_column_load`): it reloads a row the session already holds.

A child record type (`parent=`) has no rule of its own: it follows its parent. Its criterion is derived — its
`parent_key` among the parent's visible keys (`parent_key IN (SELECT key FROM parent WHERE <parent's rule>)`, up to the
root) — so a list of children leaves out those of a hidden parent, and a relationship load (an item's units) carries it
like any other statement. A policy that answers a rule for a child type is refused (`ScopePolicyError`, fail closed).

Turning a filter off:
- `disabled(session, name, reason=...)` — a person's bypass (an admin screen): every use is told to the
  `on_filter_disabled` listeners (the security log, written outside the caller's transaction).
- `integrity(session, reason)` — the platform's own bookkeeping that must see every row whatever the person may see
  (a tree's path rewrite, a "does this code exist" check): `scoped` off (soft-deleted rows stay out), not logged; never
  from api/ (a guard test). It decides only "is there one": what a person is answered comes from rows they may see.
"""
from __future__ import annotations

import logging
import sys
from collections import Counter
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass, field
from typing import Any, Protocol

from sqlalchemy import event, literal, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import Table
from sqlalchemy.orm import Mapper, ORMExecuteState, Session, with_loader_criteria
from sqlalchemy.sql import Select, visitors
from sqlalchemy.sql.selectable import SelectBase
from sqlalchemy.sql.schema import Column
from sqlalchemy.sql.elements import ColumnElement

from uniops_base.actors import Actor
from uniops_base.entities import Deactivatable, SoftDeletable
from uniops_base.errors import BusinessError
from uniops_base.records import RecordType, parent_target, record_type_of

log = logging.getLogger(__name__)

CONTEXT = "data_scope"          # session.info key: the ScopeContext
_OFF = "data_filters_off"       # session.info key: names of filters turned off (a Counter: blocks nest)
_INTEGRITY = "data_integrity"   # session.info key: depth of integrity blocks


# ── Specification (A3) ──────────────────────────────────────────────────────
@dataclass(frozen=True)
class Specification:
    """One condition, two sides that must agree: `where(cls)` an SQL criterion on the mapped class `cls`, `admits(row)`
    the same test on a loaded row. Combine with `&` and `|`."""

    name: str
    sql: Callable[[type], ColumnElement[bool]]
    py: Callable[[Any], bool]

    def where(self, cls: type) -> ColumnElement[bool]:
        return self.sql(cls)

    def admits(self, row: Any) -> bool:
        return bool(self.py(row))

    def __and__(self, other: Specification) -> Specification:
        return Specification(f"({self.name} & {other.name})", lambda c: self.sql(c) & other.sql(c),
                             lambda r: self.admits(r) and other.admits(r))

    def __or__(self, other: Specification) -> Specification:
        return Specification(f"({self.name} | {other.name})", lambda c: self.sql(c) | other.sql(c),
                             lambda r: self.admits(r) or other.admits(r))


# ── who is asking ───────────────────────────────────────────────────────────
@dataclass(frozen=True)
class Grant:
    name: str


UNRESTRICTED = Grant("unrestricted")   # sees every row: the system actor, and every person until F5.2
POLICY = Grant("policy")               # the installed policy decides per type


@dataclass(frozen=True)
class ScopeContext:
    actor: Actor | None
    grant: Grant
    why: str = ""
    # what the policy read for this person, once per unit of work (a unit of work's `prepare`, e.g. identity's data
    # rules): the policy's own; nothing is kept across units of work
    data: dict = field(default_factory=dict, compare=False, hash=False, repr=False)


class ScopePolicy(Protocol):
    name: str

    def grant(self, actor: Actor) -> Grant: ...
    def spec(self, ctx: ScopeContext, record_type: str) -> Specification | None: ...  # None: unrestricted
    # Optional: `requires_context(record_type) -> bool` — a statement on that type with no scope context is refused
    # whatever MISSING.mode says (data rules: an opted-in type, P1.2 §7).
    # Optional: `action_spec(ctx, record_type, action) -> Specification | None` — the rows of an action other than
    # read ("write", "delete", "export", a transition's "move:…"); absent: the same as read. A policy that answers one must answer a subset of
    # read (P1.2 §3.3): an ORM UPDATE / DELETE is filtered by it alone.
    # Optional: `state_fields(record_type) -> Iterable[str]` — the fields the after-change check reads as they were
    # before the change (P1.2 §5.1).


ACTIONS = ("read", "write", "delete", "export")
_ACTION = "data_action"  # session.info key: the action a SELECT serves when it is not a read (an export)


def _policy_spec(ctx: ScopeContext, key: str, action: str) -> Specification | None:
    ask = getattr(_policy, "action_spec", None) if action != "read" else None
    return ask(ctx, key, action) if ask is not None else _policy.spec(ctx, key)


def _strict(classes: list[type]) -> list[str]:
    ask = getattr(_policy, "requires_context", None)
    if ask is None:
        return []
    out = []
    for cls in classes:
        rt = record_type_of(cls)
        while rt is not None and rt.parent is not None:  # a child follows its root
            rt = rt.model.__record_registry__.get(rt.parent)
        if rt is not None and ask(rt.key):
            out.append(cls.__name__)
    return out


class Unrestricted:
    """No data scope yet (until F5.2): every person sees every row."""
    name = "unrestricted"

    def grant(self, actor: Actor) -> Grant:  # noqa: ARG002
        return UNRESTRICTED

    def spec(self, ctx: ScopeContext, record_type: str) -> Specification | None:  # noqa: ARG002
        return None


_policy: ScopePolicy = Unrestricted()


def use_scope_policy(policy: ScopePolicy) -> ScopePolicy:
    """Installs the policy; answers the one it replaced (a test puts it back). A policy that gives a child record type
    a rule of its own is refused here, as far as can be known before a statement runs (`_child_rules`); the check on
    each statement stays as the backstop."""
    global _policy
    if bad := _child_rules(policy):
        raise ScopePolicyError(f"policy {policy.name!r} has a rule for {', '.join(bad)}: a child follows its parent and "
                               "has no rule of its own")
    old, _policy = _policy, policy
    return old


def _child_rules(policy: ScopePolicy) -> list[str]:
    """The child record types the policy gives a rule: those its `types()` names, if it declares them, and those a
    probe with an unknown person answers. A probe that fails (the policy needs a real person) proves nothing either way."""
    from uniops_base.records import record_types_of
    children = {rt.key for rt in record_types_of() if rt.parent is not None}
    declared = getattr(policy, "types", None)
    bad = set(children & set(declared())) if callable(declared) else set()
    probe = ScopeContext(None, POLICY, "install check")
    for key in sorted(children - bad):
        try:
            if policy.spec(probe, key) is not None:
                bad.add(key)
        except Exception:  # noqa: BLE001, S112 — the policy cannot answer without a person: the statement check decides
            continue
    return sorted(bad)


def scope_policy() -> ScopePolicy:
    return _policy


def context_for(actor: Actor) -> ScopeContext:
    """The unit of work's context: the system actor's is an explicit unrestricted grant, a person's the policy's."""
    if actor.is_system:
        return ScopeContext(actor, UNRESTRICTED, "system actor")
    return ScopeContext(actor, _policy.grant(actor))


def set_context(session: AsyncSession | Session, ctx: ScopeContext) -> None:
    sync_of(session).info[CONTEXT] = ctx


def grant_system(session: AsyncSession | Session, why: str) -> None:
    """A session opened outside a unit of work by the app itself (a script, a startup read) sees every row, said
    explicitly and why."""
    if not why.strip():
        raise ValueError("grant_system needs a reason")
    set_context(session, ScopeContext(None, UNRESTRICTED, why))


# ── a session with no context ───────────────────────────────────────────────
class DataScopeMissing(BusinessError):
    status_code = 500

    def __init__(self, entities: list[str]) -> None:
        super().__init__("data_scope.missing", "a statement on scoped records ran without a data scope",
                         {"entities": entities})


WARN, REFUSE, ALLOW = "warn", "refuse", "allow"
SITES_EXACT, SITES_SAMPLE = 1000, 64  # WARN: call sites found for the first 1000 misses, then for one in 64


@dataclass
class MissingContext:
    """What a statement on a scoped type does in a session that has no context, and how often it happened (Health)."""

    mode: str = WARN
    count: int = 0
    sites: Counter = field(default_factory=Counter)

    def seen(self, entities: list[str]) -> None:
        if self.mode == REFUSE:
            raise DataScopeMissing(entities)
        if self.mode == ALLOW:
            return
        self.count += 1
        if self.count > SITES_EXACT and self.count % SITES_SAMPLE:
            return  # the count is exact; past the first SITES_EXACT, one in SITES_SAMPLE is attributed (a stack walk each)
        site = _call_site()
        self.sites[site] += 1
        if self.sites[site] == 1:
            log.warning("data scope missing: %s ran on %s with no data scope (unrestricted)", site, ", ".join(entities))


MISSING = MissingContext()

UNSCOPED = "unscoped"  # execution option: this Core statement is meant to see every row; its value says why


class DataScopeBypass(BusinessError):
    status_code = 500

    def __init__(self, tables: list[str]) -> None:
        super().__init__("data_scope.bypass", "a Core statement read a restricted record table without its data scope",
                         {"tables": tables})


@dataclass
class CoreBypass:
    """A Core statement (a column of `Model.__table__`, of `__mapper__.columns`, or the table itself) on a record table
    that is restricted for the person: no criterion reaches it. REFUSE in the tests; WARN logs it once per call site."""

    mode: str = WARN
    sites: Counter = field(default_factory=Counter)

    def seen(self, tables: list[str]) -> None:
        if self.mode == REFUSE:
            raise DataScopeBypass(tables)
        if self.mode == ALLOW:
            return
        site = _call_site()
        self.sites[site] += 1
        if self.sites[site] == 1:
            log.warning("data scope bypassed: %s read %s through Core (no criterion): use the model's attributes",
                        site, ", ".join(tables))


CORE_BYPASS = CoreBypass()


def _record_tables() -> dict[Any, type]:
    """Every record type's table (a real one) → its class; recomputed when a mapper is configured."""
    if "tables" not in _tables_cache:
        out: dict[Any, type] = {}
        from uniops_base.records import Record
        todo = list(Record.__subclasses__())
        while todo:
            c = todo.pop()
            todo.extend(c.__subclasses__())
            if record_type_of(c) is not None and isinstance(getattr(c, "__table__", None), Table):
                out[c.__table__] = c
        _tables_cache["tables"] = out
    return _tables_cache["tables"]


_tables_cache: dict[str, Any] = {}


def _own(el: Any) -> Any:
    """An element's own parts, never into a nested SELECT (each SELECT is judged by itself) nor below an ORM-annotated
    element (an entity's attribute: its plain table underneath is the entity's, filtered)."""
    for child in el.get_children():
        if isinstance(child, SelectBase):
            continue
        yield child
        if not getattr(child, "_annotations", None):
            yield from _own(child)


def _entity_of(el: Any) -> type | None:
    """The mapped class an ORM-annotated element names (`Model`, `Model.attr`, `select_from(Model)`); None for a plain
    Core one, and for an alias (`aliased(Model)`: its FROM is the alias, not the table read through Core)."""
    ann = getattr(el, "_annotations", None)
    ent = ann and (ann.get("parententity") or ann.get("parentmapper"))
    if ent is None or getattr(ent, "is_aliased_class", False) or getattr(ent, "mapper", None) is None:
        return None
    return ent.mapper.class_


def _core_reads(statement: Any) -> set[Any]:
    """The tables some SELECT of the statement reads through Core (a plain Table or a plain Column's table, in any of
    its clauses) without naming the table's mapped class itself, in its columns or its own FROM (`select_from(Model)`).
    Per SELECT: an entity in another SELECT (a union's other arm, a subquery), in the WHERE only, or an alias of the
    class does not filter this one's Core FROM (the reviewer's probes: each returned the hidden row)."""
    out: set[Any] = set()
    for sel in visitors.iterate(statement):
        if not isinstance(sel, Select):
            continue
        named: set[type] = set()
        for top in (*sel._raw_columns, *sel._from_obj):
            for el in (top, *(() if getattr(top, "_annotations", None) else _own(top))):
                if (cls := _entity_of(el)) is not None:
                    named.add(cls)
        for el in _own(sel):
            if getattr(el, "_annotations", None):
                continue
            table = el if isinstance(el, Table) else el.table if isinstance(el, Column) else None
            if isinstance(table, Table):
                cls = _record_tables().get(table)
                if cls is not None and cls not in named:
                    out.add(table)
    return out


def _check_core(state: ORMExecuteState, ctx: ScopeContext | None) -> None:
    """CORE_BYPASS: a restricted record table read through Core by a SELECT that does not name its class (_core_reads).
    The name of a select's first entity alone is not one: `select(Model).with_only_columns(<a Core column>)` loses it."""
    if ctx is None or ctx.grant is UNRESTRICTED or state.execution_options.get(UNSCOPED):
        return
    tables = _record_tables()
    bad = sorted(c.__name__ for tab in _core_reads(state.statement)
                 if _scoped_spec(ctx, c := tables[tab]) is not None)
    if bad:
        CORE_BYPASS.seen(bad)


def _call_site() -> str:
    """Who ran the statement: the newest frame of our own code (not the standard library, not a package, not this
    module). An async session runs it in a greenlet of its own, so the caller's frames are the asyncio task's."""
    frames = []
    f = sys._getframe(1)
    while f is not None:
        frames.append(f)
        f = f.f_back
    try:
        import asyncio
        task = asyncio.current_task()
        if task is not None:
            frames += list(reversed(task.get_stack(limit=50)))
    except RuntimeError:  # no running loop
        pass
    for f in frames:
        name = f.f_code.co_filename
        if "site-packages" in name or "/lib/python" in name or name == __file__ or name.startswith("<"):
            continue
        return f"{name.rsplit('/app/', 1)[-1]}:{f.f_lineno}"
    return "?"


# ── the filters ─────────────────────────────────────────────────────────────
@dataclass
class Filter:
    name: str
    applies: Callable[[type], bool]
    spec: Callable[[ScopeContext | None, type], Specification | None]
    on: bool = True
    needs_context: bool = False   # scoped: who is asking matters


class ScopePolicyError(TypeError):
    """The installed policy broke a rule of the filter (a rule for a child type): fail closed."""


def _scoped_spec(ctx: ScopeContext | None, cls: type, action: str = "read") -> Specification | None:
    if ctx is None or ctx.grant is UNRESTRICTED:
        return None
    return _type_spec(ctx, record_type_of(cls), action)


def _type_spec(ctx: ScopeContext, rt: RecordType, action: str = "read") -> Specification | None:
    """A root's rule is the policy's (for the action); a child's is derived from its parent's for the same action (its
    parent_key among the parents' keys that action admits: a note is edited when its contact is). Its Python side
    admits — a row alone cannot tell; a row a filtered statement loaded passed it in SQL, and `DataFilterSession.get`
    asks the database for a child the identity map holds."""
    own = _policy_spec(ctx, rt.key, action)
    if rt.parent is None:
        return own
    if own is not None:
        raise ScopePolicyError(f"policy {_policy.name!r} has a rule for {rt.key}, a child of {rt.parent}: a child follows "
                               "its parent and has no rule of its own")
    parent = rt.model.__record_registry__.get(rt.parent)
    above = _type_spec(ctx, parent, action)
    if above is None:
        return None
    target = parent_target(rt, parent)
    if target is None:
        raise ScopePolicyError(f"{rt.key}: its parent_key names no key of {parent.key}")
    key = parent.model.__mapper__.get_property_by_column(parent.model.__table__.c[target]).key
    pm, pk = parent.model, rt.parent_key
    return Specification(f"{rt.key} under {above.name}",
                         lambda c: getattr(c, pk).in_(select(getattr(pm, key)).where(above.where(pm))),
                         lambda r: True)  # noqa: ARG005


NOT_DELETED = Specification("not_deleted", lambda c: c.deleted_at.is_(None), lambda r: r.deleted_at is None)
ACTIVE = Specification("active", lambda c: c.active.is_(True), lambda r: r.active is True)

SCOPED = Filter("scoped", lambda c: record_type_of(c) is not None, _scoped_spec, needs_context=True)
SOFT_DELETED = Filter("soft_deleted", lambda c: issubclass(c, SoftDeletable), lambda ctx, c: NOT_DELETED)  # noqa: ARG005
INACTIVE_HIDDEN = Filter("inactive_hidden", lambda c: issubclass(c, Deactivatable), lambda ctx, c: ACTIVE,  # noqa: ARG005
                         on=False)  # follow-up: it would hide inactive rows from pickers (and lists) — not decided
FILTERS: dict[str, Filter] = {f.name: f for f in (SCOPED, SOFT_DELETED, INACTIVE_HIDDEN)}


def sync_of(session: AsyncSession | Session) -> Session:
    return session.sync_session if isinstance(session, AsyncSession) else session


def _active(session: Session) -> list[Filter]:
    off = session.info.get(_OFF) or {}
    integrity_ = bool(session.info.get(_INTEGRITY))
    return [f for f in FILTERS.values() if f.on and not off.get(f.name) and not (integrity_ and f is SCOPED)]


def _needed(session: Session, ctx: ScopeContext | None) -> list[Filter]:
    """The filters that may add something for this context: the fast path is none (a person or the system with an
    unrestricted grant, and no SoftDeletable model)."""
    out = []
    for f in _active(session):
        if f.needs_context:
            if ctx is None or ctx.grant is not UNRESTRICTED:
                out.append(f)
        elif f is SOFT_DELETED:
            if _soft_deletable_mapped():
                out.append(f)
        else:
            out.append(f)
    return out


_soft_cache: dict[str, bool] = {}


def _soft_deletable_mapped() -> bool:
    """Whether any mapped class is SoftDeletable (none in v1): the soft_deleted filter's fast path. Forgotten when a
    mapper is configured (a class mapped later, a test's own model)."""
    if "v" not in _soft_cache:
        todo, found = list(SoftDeletable.__subclasses__()), False
        while todo and not found:
            c = todo.pop()
            found = "__mapper__" in c.__dict__ or hasattr(c, "__mapper__")
            todo.extend(c.__subclasses__())
        _soft_cache["v"] = found
    return _soft_cache["v"]


@event.listens_for(Mapper, "mapper_configured")
def _forget_mapped(*_: Any) -> None:
    _soft_cache.clear()
    _tables_cache.clear()


def touched(statement: Any) -> list[type]:
    """Every mapped class an ORM statement names — selected, joined, in a subquery or the subject of an UPDATE/DELETE."""
    seen: dict[type, None] = {}

    def note(ent: Any) -> None:
        mapper = getattr(ent, "mapper", None)
        if mapper is not None:
            seen.setdefault(mapper.class_, None)
    for el in visitors.iterate(statement):
        ann = getattr(el, "_annotations", None)
        if ann:
            note(ann.get("parententity") or ann.get("parentmapper"))
        if isinstance(el, Select):  # an entity given only as select_from(Model) (a count over its keys)
            note(el._propagate_attrs.get("plugin_subject"))
            for f in el._from_obj:
                fa = getattr(f, "_annotations", None)
                if fa:
                    note(fa.get("parententity") or fa.get("parentmapper"))
    return list(seen)


class DataFilterSession(Session):
    """The session class every session of the module uses (its SESSION_OPTIONS): the filter listens on it, and its
    `get` checks an object the identity map answers (no statement runs then)."""

    def get(self, entity: Any, ident: Any, **kw: Any) -> Any:  # type: ignore[override]
        obj = super().get(entity, ident, **kw)
        if obj is None or not admitted(self, obj):
            return None
        if _derived(self, type(obj)):  # a child's rule is its parent's: a row cannot tell, a statement does
            mapper = type(obj).__mapper__
            pk = mapper.primary_key_from_instance(obj)
            q = select(literal(1)).select_from(type(obj)).where(*(c == v for c, v in zip(mapper.primary_key, pk, strict=True)))
            if self.execute(q).first() is None:
                return None
        return obj


@event.listens_for(DataFilterSession, "do_orm_execute")
def _filter_statement(state: ORMExecuteState) -> None:
    if not (state.is_select or state.is_update or state.is_delete):
        return
    if state.is_column_load:
        return  # a refresh of a row the session holds (it was loaded through the filter)
    session = state.session
    ctx = session.info.get(CONTEXT)
    filters = _needed(session, ctx)
    if not filters:
        return
    classes = touched(state.statement)
    if state.is_update or state.is_delete:  # the subject of an ORM UPDATE/DELETE
        classes += [m.class_ for m in state.all_mappers if m.class_ not in classes]
    if SCOPED in filters:
        _check_core(state, ctx)
    if not classes:
        return
    # the action each class serves: the subject of an UPDATE is written, of a DELETE removed; a SELECT reads, or
    # exports inside `acting(session, "export")`; any other class named (a subquery) is read
    subject = {m.class_ for m in state.all_mappers} if (state.is_update or state.is_delete) else set()
    doing = "write" if state.is_update else "delete" if state.is_delete else session.info.get(_ACTION) or "read"
    options = []
    missing: list[str] = []
    for f in filters:
        for cls in classes:
            if not f.applies(cls):
                continue
            if f.needs_context and ctx is None:
                missing.append(cls.__name__)
                continue
            action = doing if (cls in subject or not subject) else "read"
            spec = f.spec(ctx, cls, action) if f.needs_context else f.spec(ctx, cls)
            if spec is not None:
                options.append(with_loader_criteria(cls, spec.where(cls), include_aliases=True))
    if missing:
        strict = _strict([c for c in classes if c.__name__ in missing])
        if strict:
            raise DataScopeMissing(sorted(set(strict)))
        MISSING.seen(sorted(set(missing)))
    if options:
        state.statement = _with_criteria(state.statement, options)


def _with_criteria(stmt: Any, options: list[Any]) -> Any:
    """`stmt` with the criteria, and every ORM select nested in it too (a count over a subquery, an IN (SELECT …)): an
    option on the outer statement is not applied when an inner select is compiled. A mapper's column_property subquery
    is not a part of the statement (it is the mapper's): a computed fact counts what is under its record — the record
    itself is filtered."""
    def orm_select(el: Any) -> bool:
        return el is not stmt and isinstance(el, Select) and el._propagate_attrs.get("compile_state_plugin") == "orm"

    def nested(el: Any) -> Any:
        return _with_criteria(el, options) if orm_select(el) else None
    # traversed only when there is a nested select (a relationship load carries options a traversal cannot copy)
    out = visitors.replacement_traverse(stmt, {}, nested) if any(orm_select(e) for e in visitors.iterate(stmt)) else stmt
    return out.options(*options) if hasattr(out, "options") else out


def _derived(s: Session, cls: type) -> bool:
    """Whether `cls` is a child record type whose criterion (its parent's) leaves rows out for this session."""
    rt = record_type_of(cls)
    if rt is None or rt.parent is None or SCOPED not in _active(s):
        return False
    ctx = s.info.get(CONTEXT)
    return ctx is not None and _scoped_spec(ctx, cls) is not None


async def readable_as(session: AsyncSession, ctx: ScopeContext, rt: RecordType, keys: list[Any]) -> set[Any]:
    """Of `keys` (the type's key_field values), those the person of `ctx` may read — their data scope, a child's
    through its parents — asked in this session, so a row written in its transaction and not committed yet counts.
    The session's own person is set aside for the statement (its criterion would narrow theirs): the condition is
    theirs alone. No rule for the type: every key."""
    spec = _scoped_spec(ctx, rt.model) if SCOPED.on else None
    if spec is None or not keys:
        return set(keys)
    column = rt.model.__mapper__.get_property_by_column(rt.model.__mapper__.columns[rt.key_field]).class_attribute
    with integrity(session, "the person asked about decides, not the session's own"):
        return set((await session.execute(select(column).where(column.in_(list(keys)), spec.where(rt.model))))
                   .scalars())


def admitted(session: AsyncSession | Session, row: Any) -> bool:
    """The Python side: whether every active filter admits this loaded row for the session's context."""
    s = sync_of(session)
    cls = type(row)
    ctx = s.info.get(CONTEXT)
    for f in _active(s):
        if not f.applies(cls):
            continue
        if f.needs_context and ctx is None:
            if _strict([cls]):
                raise DataScopeMissing([cls.__name__])
            MISSING.seen([cls.__name__])
            continue
        spec = f.spec(ctx, cls)
        if spec is not None and not spec.admits(row):
            return False
    return True



def spec_for(session: AsyncSession | Session, cls: type, action: str = "read") -> Specification | None:
    """The scoped filter's Specification for this session, class and action (None: unrestricted) — RecordAccess
    asks it."""
    s = sync_of(session)
    if not SCOPED.on or s.info.get(_INTEGRITY) or (s.info.get(_OFF) or {}).get(SCOPED.name):
        return None
    ctx = s.info.get(CONTEXT)
    if ctx is None:
        if _strict([cls]):
            raise DataScopeMissing([cls.__name__])
        MISSING.seen([cls.__name__])
        return None
    return _scoped_spec(ctx, cls, action)


def action_words(session: AsyncSession | Session, cls: type, action: str) -> list[str]:
    """The names of the person's blocks that narrow `action` on `cls` (a refusal's words; empty: none known)."""
    s = sync_of(session)
    ask = getattr(_policy, "action_words", None)
    rt = record_type_of(cls)
    ctx = s.info.get(CONTEXT)
    if ask is None or rt is None or ctx is None or ctx.grant is UNRESTRICTED:
        return []
    return ask(ctx, rt.key, action)


def action_blocks(session: AsyncSession | Session, cls: type, action: str) -> list[dict[str, Any]]:
    """The person's blocks that narrow `action` on `cls`, as {mode, label, condition} (empty: none known)."""
    s = sync_of(session)
    ask = getattr(_policy, "action_blocks", None)
    rt = record_type_of(cls)
    ctx = s.info.get(CONTEXT)
    if ask is None or rt is None or ctx is None or ctx.grant is UNRESTRICTED:
        return []
    return ask(ctx, rt.key, action)


def plural_of(rt: Any) -> str:
    """A record type's label in the plural, lower case ("contacts"): its `plural` capability if declared, else +s."""
    word = getattr(rt, "plural", None) or f"{rt.label}s"
    return word.lower()


def row_reason(rt: Any, action: str, blocks: list[dict[str, Any]]) -> str:
    """Why a person may not edit or remove a record they see, in their words (UX round 3 H1): no block names, no
    "rows" or "cells". A yes/no field's condition reads "You can only edit active contacts, and this one is not
    active."; a block giving nothing, "Your role does not let you remove contacts."; any other condition falls back
    to its label ("You can only edit some contacts (Own), and this one is not one of them."). The admin's explainer
    keeps the technical form."""
    from uniops_base.data_rules import fields_of
    verb = "edit" if action == "write" else "remove"
    many = plural_of(rt)
    given = [b for b in blocks if b.get("mode") != "none"]
    if not given:
        return f"Your role does not let you {verb} {many}."
    if len(given) == 1:
        c = given[0].get("condition") or {}
        rf = fields_of(rt).get(c.get("field")) if isinstance(c, dict) else None
        if rf is not None and rf.kind == "bool" and c.get("op") == "eq" and isinstance(c.get("value"), bool):
            word = rf.label.lower()
            if c["value"]:
                return f"You can only {verb} {word} {many}, and this one is not {word}."
            return f"You can only {verb} {many} that are not {word}, and this one is {word}."
        if rf is not None and rf.kind in ("enum", "text") and c.get("op") == "eq" and isinstance(c.get("value"), str):
            value = dict(rf.choices).get(c["value"], c["value"])
            return f"You can only {verb} {many} whose {rf.label} is {value}, and this one's is not."
    names = list(dict.fromkeys(b["label"] for b in given if b.get("label")))
    which = f" ({', '.join(names)})" if names else ""
    return f"You can only {verb} some {many}{which}, and this one is not one of them."


def export_cap(session: AsyncSession | Session, cls: type) -> int | None:
    """The most rows one export of `cls` may hold for this session's person (P1.2 §3.4; None: no cap): the policy's
    `export_cap`, for a type it restricts, where the scoped filter is on."""
    s = sync_of(session)
    ask = getattr(_policy, "export_cap", None)
    rt = record_type_of(cls)
    if ask is None or rt is None or not SCOPED.on or s.info.get(_INTEGRITY) \
            or (s.info.get(_OFF) or {}).get(SCOPED.name):
        return None
    ctx = s.info.get(CONTEXT)
    if ctx is None or ctx.grant is UNRESTRICTED:
        return None
    return ask(ctx, rt.key)


@contextmanager
def acting(session: AsyncSession | Session, action: str):
    """The SELECTs of the block serve `action` (an export reads the rows its export cell admits, §3.3)."""
    if action not in ACTIONS:
        raise ValueError(action)
    s = sync_of(session)
    before = s.info.get(_ACTION)
    s.info[_ACTION] = action
    try:
        yield
    finally:
        s.info[_ACTION] = before


# ── writes: the row checks at flush (P1.2 §3.3, §5.1) ──────────────────────
class RowRefused(BusinessError):
    """A write on a row the person sees but may not change this way (a hidden row is never reached: the one 404)."""
    status_code = 403


REFUSALS = {
    "write_denied": "you may see this record but not change it",
    "delete_denied": "you may see this record but not remove it (delete, deactivate or archive)",
    "out_of_scope": "this change would put the record outside what you may change",
}


def _refused(code: str, rt: RecordType, row: Any) -> RowRefused:
    key = getattr(row, rt.key_field, None)
    return RowRefused(f"data_rule.{code}", REFUSALS[code], {"record_type": rt.key, "id": key})


class _AsOf:
    """A row as a check reads it: its current values, except the given ones (as they were before this flush) — the
    row as stored (every changed field old), or the after-change hybrid (only the state fields old, §5.1)."""

    def __init__(self, row: Any, old: dict[str, Any]) -> None:
        self._row, self._old = row, old

    def __getattr__(self, name: str) -> Any:
        return self._old[name] if name in self._old else getattr(self._row, name)


def row_with(row: Any, **values: Any) -> Any:
    """The row as it would be with these values, for `admits`: the row itself is not touched."""
    return _AsOf(row, values)


def _old_values(session: Session, row: Any) -> dict[str, Any]:
    """The changed column attributes' stored values, by attribute name: from the attribute history, or — a field set
    without being loaded first (no history of its old value) — read from the database."""
    from sqlalchemy import inspect as sa_inspect
    state = sa_inspect(row)
    out: dict[str, Any] = {}
    unknown = []
    for attr in state.mapper.column_attrs:
        h = state.attrs[attr.key].history
        if not h.has_changes():
            continue
        if h.deleted:
            out[attr.key] = h.deleted[0]
        else:
            unknown.append(attr)
    if unknown and state.identity is not None:
        mapper = state.mapper
        cols = [a.columns[0] for a in unknown]
        q = select(*cols).where(*(c == v for c, v in zip(mapper.primary_key, state.identity, strict=True)))
        with session.no_autoflush:
            found = session.execute(q).first()
        for a, v in zip(unknown, found or [None] * len(unknown), strict=True):
            out[a.key] = v
    return out


def _removes(cls: type, old: dict[str, Any], row: Any) -> bool:
    """A removal verb (N3: delete, deactivate, archive): `active` turned off or `deleted_at` set."""
    if issubclass(cls, Deactivatable) and "active" in old and old["active"] is True and row.active is False:
        return True
    return issubclass(cls, SoftDeletable) and "deleted_at" in old and old["deleted_at"] is None \
        and row.deleted_at is not None


def _admits_by_parent(session: Session, ctx: ScopeContext, rt: RecordType, row: Any, action: str) -> bool:
    """A child row: whether its parent is one the action admits (the derived criterion, asked of the database)."""
    parent = rt.model.__record_registry__.get(rt.parent)
    spec = _type_spec(ctx, parent, action)
    if spec is None:
        return True
    target = parent_target(rt, parent)
    value = getattr(row, rt.parent_key, None)
    if target is None or value is None:
        return False
    column = parent.model.__table__.c[target]
    with session.no_autoflush:
        return session.execute(select(literal(1)).select_from(parent.model)
                               .where(column == value, spec.where(parent.model))).first() is not None


async def parent_admits(session: AsyncSession, row: Any, action: str = "write") -> bool:
    """A child row: whether the person's `action` cell admits its parent, as the flush will judge it (True for a type
    without a parent and wherever the flush check is off) — so a question can say so before the step is taken."""
    if getattr(_policy, "action_spec", None) is None or SCOPED not in _active(sync_of(session)):
        return True
    ctx = session.info.get(CONTEXT)
    rt = record_type_of(type(row))
    if ctx is None or ctx.grant is UNRESTRICTED or rt is None or rt.parent is None:
        return True
    return await session.run_sync(lambda s: _admits_by_parent(s, ctx, rt, row, action))


@event.listens_for(DataFilterSession, "before_flush")
def _check_writes(session: Session, flush_context: Any, instances: Any) -> None:  # noqa: ARG001
    """Each row this flush creates, changes or deletes, against the person's cells (§3.3, §5.1):
    - created: the write cell admits the new row (state fields as given: you create only in an allowed state);
    - changed: before — the write cell admits the row as stored (a removal verb: the delete cell); after — the write
      cell admits the row with its new values but its state fields as they were ("judged by where it starts");
    - deleted: the delete cell admits the row as stored.
    A child follows its parent for the same action (the parent row, asked of the database). Off where the scoped filter
    is (the system, `integrity`, a logged bypass) and for a type the policy does not restrict."""
    if getattr(_policy, "action_spec", None) is None or SCOPED not in _active(session):
        return
    ctx = session.info.get(CONTEXT)
    if ctx is None or ctx.grant is UNRESTRICTED:
        return
    state_of = getattr(_policy, "state_fields", None)
    todo = [(o, "new") for o in session.new] + [(o, "dirty") for o in session.dirty] \
        + [(o, "deleted") for o in session.deleted]
    for row, how in todo:
        cls = type(row)
        rt = record_type_of(cls)
        if rt is None or rt.virtual:
            continue
        if how == "dirty" and not session.is_modified(row, include_collections=False):
            continue
        old = _old_values(session, row) if how == "dirty" else {}
        if rt.parent is not None:
            action = "write" if how == "new" else "delete" if how == "deleted" or _removes(cls, old, row) else "write"
            if not _admits_by_parent(session, ctx, rt, row, action):
                raise _refused("delete_denied" if action == "delete" else "write_denied", rt, row)
            continue
        write = _policy_spec(ctx, rt.key, "write")
        if how == "new":
            if write is not None and not write.admits(row):
                raise _refused("out_of_scope", rt, row)
            continue
        before = _AsOf(row, old)
        if how == "deleted" or _removes(cls, old, row):
            remove = _policy_spec(ctx, rt.key, "delete")
            if remove is not None and not remove.admits(before):
                raise _refused("delete_denied", rt, row)
            continue
        if write is None:
            continue
        if not write.admits(before):
            raise _refused("write_denied", rt, row)
        states = set(state_of(rt.key)) if state_of is not None else set()
        if not write.admits(_AsOf(row, {k: v for k, v in old.items() if k in states})):
            raise _refused("out_of_scope", rt, row)


# ── turning a filter off ────────────────────────────────────────────────────
DisabledListener = Callable[[Actor | None, str, str], Awaitable[None]]
_disabled_listeners: list[DisabledListener] = []


def on_filter_disabled(listener: DisabledListener) -> DisabledListener:
    if listener not in _disabled_listeners:
        _disabled_listeners.append(listener)
    return listener


def off_filter_disabled(listener: DisabledListener) -> None:
    """No longer told; with none left a bypass is refused again (fail closed)."""
    if listener in _disabled_listeners:
        _disabled_listeners.remove(listener)


@asynccontextmanager
async def disabled(session: AsyncSession | Session, name: str, *, reason: str):
    """A person's bypass of one filter, for this session, for the block. Told to the listeners first (the security
    log, in its own transaction: a rollback here keeps the record); a listener that fails stops the bypass, and with no
    listener registered the bypass is refused (fail closed)."""
    if name not in FILTERS:
        raise KeyError(name)
    if not reason or not reason.strip():
        raise ValueError("disabling a data filter needs a reason")
    if not _disabled_listeners:
        raise RuntimeError("no listener records a data filter's bypass (the security log): refused")
    s = sync_of(session)
    ctx = s.info.get(CONTEXT)
    for listener in list(_disabled_listeners):
        await listener(ctx.actor if ctx else None, name, reason)
    off = s.info.setdefault(_OFF, Counter())
    off[name] += 1
    try:
        yield
    finally:
        off[name] -= 1


@contextmanager
def integrity(session: AsyncSession | Session, reason: str):
    """The platform's bookkeeping that must see every row whatever the person may see (a tree's paths, a uniqueness
    check): the `scoped` filter off for the block — soft-deleted rows stay out. Not a person's bypass, so not logged,
    and never used from api/ (a guard test). It answers "is there one"; what the person is answered must come from rows
    they may see. `reason` says why, in the code."""
    if not reason or not reason.strip():
        raise ValueError("integrity needs a reason")
    s = sync_of(session)
    s.info[_INTEGRITY] = s.info.get(_INTEGRITY, 0) + 1
    try:
        yield
    finally:
        s.info[_INTEGRITY] -= 1
