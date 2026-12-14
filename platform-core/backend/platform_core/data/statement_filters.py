"""Statement-filter mechanism (CORE_DESIGN §4.2, §4.4 Statement coverage).

The UoW runs every attached StatementFilter on each execute (``do_orm_execute``). This module gives filter
implementations (access, L4) the policy-free mechanism: narrow every SELECT level, UPDATE and DELETE that
reads a scoped table through FROM inspection, and refuse raw SQL text, which cannot be inspected.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from typing import Any

from sqlalchemy.sql import visitors
from sqlalchemy.sql.elements import ColumnClause, ColumnElement, TextClause
from sqlalchemy.sql.selectable import Alias, FromClause, Join, TableClause, TextualSelect

from platform_core.kernel import PlatformError

ScopeBuilder = Callable[[FromClause], ColumnElement[bool]]
SAFE_LITERALS = frozenset({"*", "1"})  # literal_column("*") is count(*) / exists()


class TextRefused(PlatformError):
    """Raw SQL text cannot be inspected for scoped tables: refused unless the statement is an integrity read or
    was marked with ``unscoped(stmt, reason)`` (fail closed)."""

    def __init__(self) -> None:
        super().__init__("data.text_refused")


def _base_table(target: Any) -> Any:
    table = target.element if isinstance(target, Alias) else target
    return table._deannotate() if hasattr(table, "_deannotate") else table


def _targets(from_: Any) -> Iterator[Any]:
    """The scoped candidates of one FROM entry: tables and aliases of tables, through joins.

    Subqueries and CTEs are skipped here because the traversal visits their own SELECT."""
    if isinstance(from_, Join):
        yield from _targets(from_.left)
        yield from _targets(from_.right)
    elif isinstance(from_, Alias) and isinstance(from_.element, TableClause):
        yield from_
    elif isinstance(from_, TableClause):
        yield from_


class _Scopes:
    """Scopes keyed by Table object or by bare table name. A schema-qualified table whose bare name is not
    scoped is refused unless its schema is allowed (fail closed: the filter cannot tell what it is)."""

    def __init__(self, scopes: Mapping[Any, ScopeBuilder], allowed_schemas: frozenset[str] | None):
        self.by_obj = {k: v for k, v in scopes.items() if not isinstance(k, str)}
        self.by_name = {k: v for k, v in scopes.items() if isinstance(k, str)}
        self.by_name.update({k.name: v for k, v in self.by_obj.items()})
        self.allowed_schemas = allowed_schemas

    def builder(self, target: Any) -> ScopeBuilder | None:
        base = _base_table(target)
        found = self.by_obj.get(base) or self.by_name.get(base.name)
        if (found is None and self.allowed_schemas is not None and getattr(base, "schema", None)
                and base.schema not in self.allowed_schemas):
            raise PlatformError("data.schema_refused")
        return found


def refuse_raw_sql(stmt: Any) -> None:
    """Refuse text(), textual selects and literal_column() anywhere in the statement (fail closed)."""
    for elem in visitors.iterate(stmt):
        if isinstance(elem, (TextClause, TextualSelect)):
            raise TextRefused()
        if isinstance(elem, ColumnClause) and getattr(elem, "is_literal", False) and elem.name not in SAFE_LITERALS:
            raise TextRefused()


def scope_statement(stmt: Any, scopes: Mapping[Any, ScopeBuilder], *,
                    allowed_schemas: frozenset[str] | None = frozenset()) -> Any:
    """Return ``stmt`` with the scope criterion of every scoped table added at each level that reads it.

    ``scopes`` maps a Table (or a bare table name) to a builder that receives the FROM object (the table or its
    alias) and returns the criterion on that object's columns. SELECT levels are narrowed through FROM
    inspection (``allowed_schemas=None``: a table that has no scope is simply left alone; a set: a schema-qualified
    table outside it is refused, fail closed); UPDATE and DELETE are narrowed on their target table and on every extra FROM table their WHERE
    or SET clauses reference (UPDATE ... FROM, DELETE ... USING). Raw text anywhere is refused.
    """
    refuse_raw_sql(stmt)
    table_scopes = _Scopes(scopes, allowed_schemas)

    def visit_select(sel: Any) -> None:
        added = []
        for from_ in sel.get_final_froms():
            for target in _targets(from_):
                builder = table_scopes.builder(target)
                if builder is not None:
                    added.append(builder(target))
        if added:
            sel._where_criteria = tuple(sel._where_criteria) + tuple(added)

    def visit_dml(dml: Any) -> None:
        own = dml.table
        added = []
        builder = table_scopes.builder(own)
        if builder is not None:
            added.append(builder(own))
        seen = {id(_base_table(own))}
        for from_ in _dml_extra_froms(dml):
            for target in _targets(from_):
                key = id(target) if isinstance(target, Alias) else id(_base_table(target))
                if key in seen:
                    continue
                seen.add(key)
                builder = table_scopes.builder(target)
                if builder is not None:
                    added.append(builder(target))
        if added:
            dml._where_criteria = tuple(dml._where_criteria) + tuple(added)

    # Executable options (loader options, with_loader_criteria) are not traversable clauses and some cannot
    # be cloned; they are set aside for the traversal and put back on the narrowed statement.
    options = tuple(getattr(stmt, "_with_options", ()))
    if options:
        stmt = stmt._generate()
        stmt._with_options = ()
    narrowed = visitors.cloned_traverse(stmt, {}, {
        "select": visit_select, "update": visit_dml, "delete": visit_dml,
    })
    if options:
        narrowed._with_options = options
    return narrowed


def _dml_extra_froms(dml: Any) -> list[Any]:
    out: list[Any] = []
    for crit in getattr(dml, "_where_criteria", ()):
        out.extend(getattr(crit, "_from_objects", ()))
    values = getattr(dml, "_values", None) or {}
    for value in (values.values() if isinstance(values, dict) else ()):
        out.extend(getattr(value, "_from_objects", ()))
    for value in (v for _, v in (getattr(dml, "_ordered_values", None) or ())):
        out.extend(getattr(value, "_from_objects", ()))
    return out
