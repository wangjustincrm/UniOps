"""Data filters (M1 §2.6 K30; CORE_DESIGN §4.4a): rows a mixin marks are left out of every read.

``DataFilterDef(name, mixin, criterion)`` names a filter; ``SOFT_DELETE_FILTER`` hides soft-deleted rows. The UoW
runs one ``DataFilterSet`` (a StatementFilter) over every SELECT, UPDATE and DELETE it executes: every table of a
class deriving from an active filter's mixin is narrowed by that filter's criterion, at each level that reads it
(joins, subqueries, relationship loads). Integrity reads and ``unscoped`` statements are not filtered; raw text
is left alone here (data filters are a convenience: the scope filter is the one that refuses raw text).

A filter is suspended only through ``domain.data_filters.data_filter.disable(...)``, which holds the token, asks
for a reason and a permission, and writes an audit row (``FilterState.suspend`` refuses anything else).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Delete, Select, Table, Update, and_
from sqlalchemy.sql import visitors
from sqlalchemy.sql.elements import ColumnElement, TextClause
from sqlalchemy.sql.selectable import FromClause, TextualSelect

from platform_core.kernel import PlatformError

from .entity import SoftDelete
from .markers import is_integrity, is_suspension_token, is_unscoped
from .statement_filters import scope_statement

Criterion = Callable[[FromClause], ColumnElement[bool]]


@dataclass(frozen=True)
class DataFilterDef:
    """``name`` is ``<area>.<name>``; the ``platform.`` prefix is the library's own. ``audited=False`` is for a
    convenience filter that hides nothing for security: disabling it then needs a reason but no permission."""

    name: str
    mixin: type
    criterion: Criterion
    audited: bool = True
    disable_permission: str | None = None


SOFT_DELETE_FILTER = DataFilterDef("platform.soft_delete", SoftDelete, lambda t: t.c.deleted_at.is_(None))


def mapped_subclasses(mixin: type) -> Iterator[type]:
    """Every mapped class (it has a ``__table__``) that is or derives from ``mixin``, across all bases."""
    seen: set[type] = set()
    stack = [mixin]
    while stack:
        cls = stack.pop()
        if cls in seen:
            continue
        seen.add(cls)
        stack.extend(cls.__subclasses__())
        if isinstance(getattr(cls, "__table__", None), Table):
            yield cls


def tables_in(stmt: Any) -> set[Table]:
    return {e for e in visitors.iterate(stmt) if isinstance(e, Table)}


def is_filterable(stmt: Any) -> bool:
    return isinstance(stmt, (Select, Update, Delete)) and not isinstance(stmt, (TextClause, TextualSelect))


class FilterState:
    """Per UoW: which attached filters are suspended (a count each, so ``disable`` blocks nest)."""

    def __init__(self, attached: Iterable[str]):
        self.attached = frozenset(attached)
        self._suspended: dict[str, int] = {}

    def active(self) -> frozenset[str]:
        return frozenset(n for n in self.attached if not self._suspended.get(n))

    def suspend(self, names: Iterable[str], *, token: object) -> None:
        if not is_suspension_token(token):
            raise PlatformError("data.filter_forged")
        for n in names:
            self._suspended[n] = self._suspended.get(n, 0) + 1

    def resume(self, names: Iterable[str], *, token: object) -> None:
        if not is_suspension_token(token):
            raise PlatformError("data.filter_forged")
        for n in names:
            self._suspended[n] = max(0, self._suspended.get(n, 0) - 1)


class DataFilterSet:
    """The one StatementFilter that runs every data filter (name ``platform.data_filters``)."""

    name = "platform.data_filters"

    def __init__(self, defs: Sequence[DataFilterDef]):
        names = [d.name for d in defs]
        dup = sorted({n for n in names if names.count(n) > 1})
        if dup:
            raise PlatformError("filter.duplicate", {"names": ",".join(dup)})
        self.defs = tuple(defs)

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(d.name for d in self.defs)

    def apply(self, stmt: Any, uow: Any, options: Any) -> Any:
        if is_integrity(options) or is_unscoped(options) or not is_filterable(stmt):
            return stmt
        active = uow.filter_state.active()
        touched = tables_in(stmt)
        criteria: dict[Table, list[Criterion]] = {}
        for d in self.defs:
            if d.name not in active:
                continue
            for cls in mapped_subclasses(d.mixin):
                if cls.__table__ in touched:
                    criteria.setdefault(cls.__table__, []).append(d.criterion)
        if not criteria:
            return stmt
        scopes = {t: _all_of(cs) for t, cs in criteria.items()}
        return scope_statement(stmt, scopes, allowed_schemas=None)


def _all_of(criteria: list[Criterion]) -> Criterion:
    if len(criteria) == 1:
        return criteria[0]
    return lambda t: and_(*(c(t) for c in criteria))


__all__ = ["DataFilterDef", "DataFilterSet", "FilterState", "SOFT_DELETE_FILTER", "mapped_subclasses", "tables_in"]
