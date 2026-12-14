"""Row scope: which rows of a record type an actor may read, change or remove (CORE_DESIGN §4.4; M1 §2.6).

This is the mechanism only; which rows is a policy (``ScopePolicy``, records/protocols.py) the module chooses.

* ``Scoped`` marks a record class whose rows are scoped. A module that maps one must name its policy: the
  composition root refuses to start without one (``scope.policy_missing``), and ``AllScope()`` (every row) is a
  choice written down, never a default.
* Every unit of work runs the scope filter and the write guard. Without a policy, touching a Scoped table is
  refused (``scope.policy_missing``), so a forgotten policy can never read as "every row".
* ``ScopeFilter`` (a StatementFilter) narrows every SELECT by the policy's ``read`` criterion and every bulk UPDATE
  or DELETE by ``read`` and ``write``/``delete``. A PART of a Scoped root is narrowed through its root. Raw SQL
  text is refused in a scoped unit of work (it cannot be inspected) unless marked ``unscoped(stmt, reason)``.
* ``ScopeWriteGuard`` (rank 36) checks, before each flush, that a row about to change or go was in scope
  (pre-image, read from the database before the flush writes); ``ScopeWriteBackstop`` (rank 62) checks, before
  commit, that every row inserted or changed is in scope afterwards (post-image). Either fails →
  ``PermissionDenied("scope.write_out_of_scope")`` and the transaction rolls back. Writes are always checked,
  also while the read filter is suspended.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from sqlalchemy import Delete, Table, Update, and_, exists, false, func, inspect, not_, select, tuple_
from sqlalchemy.sql.elements import TextClause
from sqlalchemy.sql.selectable import FromClause, TextualSelect

from platform_core.kernel import PermissionDenied, PlatformError

from .data_filters import is_filterable, mapped_subclasses, tables_in
from .entity import Entity, SoftDelete
from .hooks import HookBase
from .markers import integrity_options, is_integrity, is_unscoped
from .statement_filters import refuse_raw_sql, scope_statement

SCOPE_FILTER = "platform.scope"
Builder = Callable[[FromClause], Any]


class Scoped:
    """Marker: the rows of this record class are scoped by the module's ``ScopePolicy``."""


class AllScope:
    """The policy "every row, for every action". Chosen explicitly by a module; it filters nothing."""

    def builder(self, uow: Any, model: type, action: str) -> Builder | None:
        return None


def scoped_root(cls: type) -> tuple[type, str] | None:
    """(root class, foreign key attribute) when ``cls`` is a PART of a Scoped root."""
    part = getattr(cls, "__part_of__", None)
    if part is not None and issubclass(part.root, Scoped):
        return part.root, part.fk
    return None


class _Classes:
    """Table → mapped class, rebuilt when a table is not known yet (classes are defined at import)."""

    def __init__(self) -> None:
        self._by_table: dict[Table, type] = {}

    def of(self, table: Table) -> type | None:
        if table not in self._by_table:
            self._by_table = {c.__table__: c for c in mapped_subclasses(Entity)}
        return self._by_table.get(table)


_classes = _Classes()


def class_of(table: Table) -> type | None:
    return _classes.of(table)


def _in_scope(b: Builder) -> Builder:
    return lambda t: func.coalesce(b(t), false())


def _keys_clause(cls: type, table: Any, keys: list[tuple[Any, ...]]) -> Any:
    cols = [table.c[cls.__mapper__.get_property(f).columns[0].key] for f in cls.__key_fields__]  # type: ignore[attr-defined]
    if len(cols) == 1:
        return cols[0].in_([k[0] for k in keys])
    return tuple_(*cols).in_(keys)


def _policy(uow: Any) -> Any:
    policy = uow.factory.scope_policy
    if policy is None:
        raise PlatformError("scope.policy_missing")
    return policy


def _builders(uow: Any, cls: type, actions: tuple[str, ...]) -> Builder | None:
    """The criterion for ``cls`` that every action in ``actions`` allows, or None when all of them allow every row."""
    policy = _policy(uow)
    parts = [b for b in (policy.builder(uow, cls, a) for a in actions) if b is not None]
    if not parts:
        return None
    if len(parts) == 1:
        return _in_scope(parts[0])
    return lambda t: and_(*(_in_scope(p)(t) for p in parts))


class ScopeFilter:
    """The StatementFilter ``platform.scope`` (one per unit of work factory that has a policy)."""

    name = SCOPE_FILTER

    def apply(self, stmt: Any, uow: Any, options: Any) -> Any:
        if is_integrity(options) or is_unscoped(options):
            return stmt
        if uow.factory.scope_policy is None:
            # no policy: this unit of work may not touch a Scoped table at all (fail closed, never "every row")
            if any((c := class_of(t)) is not None and (issubclass(c, Scoped) or scoped_root(c) is not None)
                   for t in tables_in(stmt)):
                raise PlatformError("scope.policy_missing")
            return stmt
        if isinstance(stmt, (TextClause, TextualSelect)):
            raise PlatformError("data.text_refused")
        if not is_filterable(stmt):
            refuse_raw_sql(stmt)
            return stmt
        dml = isinstance(stmt, (Update, Delete))
        if not dml and SCOPE_FILTER not in uow.filter_state.active():
            refuse_raw_sql(stmt)
            return stmt
        actions: tuple[str, ...] = ("read", "delete" if isinstance(stmt, Delete) else "write") if dml else ("read",)
        scopes: dict[Table, Builder] = {}
        for table in tables_in(stmt):
            cls = class_of(table)
            if cls is None:
                continue
            if issubclass(cls, Scoped):
                b = _builders(uow, cls, actions)
                if b is not None:
                    scopes[table] = b
            elif (found := scoped_root(cls)) is not None:
                root, fk = found
                b = _builders(uow, root, actions)
                if b is not None:
                    scopes[table] = _through_root(cls, root, fk, b)
        if not scopes:
            refuse_raw_sql(stmt)
            return stmt
        return scope_statement(stmt, scopes, allowed_schemas=None)


def _through_root(part: type, root: type, fk: str, b: Builder) -> Builder:
    root_table = root.__table__  # type: ignore[attr-defined]
    fk_col = part.__mapper__.get_property(fk).columns[0].key  # type: ignore[attr-defined]
    (root_key,) = root.__key_fields__  # type: ignore[attr-defined]
    root_col = root.__mapper__.get_property(root_key).columns[0].key  # type: ignore[attr-defined]
    alias = root_table.alias()
    return lambda t: exists(select(1).select_from(alias).where(alias.c[root_col] == t.c[fk_col], b(alias)))


def _changed(obj: Any, attr: str) -> tuple[Any, Any] | None:
    hist = inspect(obj).attrs[attr].history
    if not hist.has_changes():
        return None
    return (hist.deleted[0] if hist.deleted else None), (hist.added[0] if hist.added else None)


def _write_action(obj: Any, deleted: bool) -> str:
    if deleted:
        return "delete"
    if isinstance(obj, SoftDelete):
        moved = _changed(obj, "deleted_at")
        if moved is not None and moved[0] is None and moved[1] is not None:
            return "delete"  # a soft delete removes the row as far as the actor is concerned
    return "write"


class ScopeWriteGuard(HookBase):
    """Rank 36 (before each flush): the rows about to change or go are in scope now (pre-image), and the rows
    inserted or changed are handed to the backstop (post-image)."""

    name = "platform.scope_write"
    rank = 36

    def before_flush(self, uow: Any) -> None:
        session = uow.session
        sync = session.sync_session
        checked = {(c, k, a) for c, k, a in uow.items.get("scope_checked", ())}
        pre: dict[tuple[type, str], list[tuple[Any, ...]]] = {}
        posted: list[Any] = []

        def need(cls: type, key: tuple[Any, ...], action: str) -> None:
            if None in key or (cls, key, action) in checked:
                return
            checked.add((cls, key, action))
            uow.items["scope_checked"].append((cls, key, action))
            pre.setdefault((cls, action), []).append(key)

        for obj, deleted in [*((o, False) for o in session.dirty), *((o, True) for o in session.deleted)]:
            cls = type(obj)
            if not deleted and not session.is_modified(obj, include_collections=False):
                continue
            if issubclass(cls, Scoped):
                action = _write_action(obj, deleted)
                need(cls, _original_keys(obj), action)
                if action == "write":
                    posted.append(obj)
            elif (found := scoped_root(cls)) is not None:
                root, fk = found
                for root_id in _fk_values(obj, fk):
                    need(root, (root_id,), "write")
        for obj in session.new:
            cls = type(obj)
            if issubclass(cls, Scoped):
                posted.append(obj)
            elif (found := scoped_root(cls)) is not None:
                root, fk = found
                for root_id in _fk_values(obj, fk):
                    need(root, (root_id,), "write")
        for (cls, action), keys in pre.items():
            b = _builders(uow, cls, (action,))
            if b is None:
                continue
            table = cls.__table__  # type: ignore[attr-defined]
            out = select(1).select_from(table).where(_keys_clause(cls, table, keys), not_(b(table))).limit(1)
            if sync.execute(out, execution_options=integrity_options("platform.scope_write")).first() is not None:
                raise PermissionDenied("scope.write_out_of_scope", {"record": cls.__tablename__})  # type: ignore[attr-defined]
        if posted:
            uow.items["scope_writes"].extend(posted)


def _original_keys(obj: Any) -> tuple[Any, ...]:
    """The key the row has in the database now (a changed key reads its old value)."""
    state = inspect(obj)
    out = []
    for f in type(obj).__key_fields__:
        hist = state.attrs[f].history
        out.append(hist.deleted[0] if hist.deleted else getattr(obj, f))
    return tuple(out)


def _fk_values(obj: Any, fk: str) -> set[Any]:
    hist = inspect(obj).attrs[fk].history
    values = {*(hist.deleted or ()), *(hist.added or ()), *(hist.unchanged or ())}
    values.discard(None)
    return values


class ScopeWriteBackstop(HookBase):
    """Rank 62 (before commit): every row inserted or changed in this unit of work is in scope afterwards."""

    name = "platform.scope_backstop"
    rank = 62
    consumes = ("scope_writes",)

    async def before_commit(self, uow: Any) -> None:
        by_class: dict[type, set[tuple[Any, ...]]] = {}
        for obj in uow.unread("scope_writes", self):
            state = inspect(obj)
            if state.deleted or state.was_deleted or state.detached:
                continue
            by_class.setdefault(type(obj), set()).add(obj.get_keys())
        for cls, keys in by_class.items():
            b = _builders(uow, cls, ("write",))
            if b is None:
                continue
            table = cls.__table__  # type: ignore[attr-defined]
            out = select(1).select_from(table).where(_keys_clause(cls, table, sorted(keys, key=repr)), not_(b(table)))
            if await uow.integrity("platform.scope_backstop").exists(out):
                raise PermissionDenied("scope.write_out_of_scope", {"record": cls.__tablename__})  # type: ignore[attr-defined]


async def in_scope(uow: Any, entity: Any, action: str) -> bool:
    """Whether a loaded row passes the policy for ``action`` (an integrity read; used by ``Repository.get_for``)."""
    cls = type(entity)
    b = _builders(uow, cls, (action,))
    if b is None:
        return True
    table = cls.__table__
    stmt = select(1).select_from(table).where(_keys_clause(cls, table, [entity.get_keys()]), b(table))
    return await uow.integrity("platform.scope_action").exists(stmt)


def scoped_classes(base: type) -> list[type]:
    """The Scoped classes (and PARTs of Scoped roots) mapped on ``base``."""
    out = []
    for mapper in base.registry.mappers:  # type: ignore[attr-defined]
        cls = mapper.class_
        if issubclass(cls, Scoped) or scoped_root(cls) is not None:
            out.append(cls)
    return out


__all__ = ["AllScope", "SCOPE_FILTER", "ScopeFilter", "ScopeWriteBackstop", "ScopeWriteGuard", "Scoped", "in_scope",
           "scoped_classes", "scoped_root"]
