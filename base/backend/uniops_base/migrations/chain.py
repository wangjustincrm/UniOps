"""A migration chain: one owner's tables, its own Alembic version table and revisions (phase-2 plan gap 1, Q2).

Light on purpose (no Alembic import): a module names its chain beside its models, and the start-up schema check reads
`tables` from it. The runner is `uniops_base.migrations.runner`.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import MetaData, Table


@dataclass(frozen=True)
class Chain:
    """`name`: `alembic_version_<name>` is its version table. `metadata`: the models (it may hold other chains'
    tables too: the filter decides). `versions`: the directory of its revisions. A table is the chain's when its name
    starts with one of `prefixes` and with none of `exclude` (another chain's), so autogenerate and `check` see its own
    tables, an unknown table with its prefix too, and never another owner's. `before_adopt`: run on a database made
    before the chain (no version table, its tables present), before it is compared with the first revision (the
    demo's frozen UPGRADE list). `refuse_unless`: a guard on the URL (the demo: a disposable database only)."""
    name: str
    metadata: MetaData
    versions: str
    prefixes: tuple[str, ...]
    exclude: tuple[str, ...] = ()
    before_adopt: Callable[[Any], None] | None = field(default=None, compare=False)

    @property
    def version_table(self) -> str:
        return f"alembic_version_{self.name}"

    def owns(self, table_name: str) -> bool:
        return table_name.startswith(self.prefixes) and not table_name.startswith(self.exclude)

    @property
    def tables(self) -> dict[str, Table]:
        """The chain's tables in its metadata (what the start-up check compares)."""
        return {n: t for n, t in self.metadata.tables.items() if t.schema is None and self.owns(n)}

    # Alembic's filters (autogenerate, `check`): its own tables and its version table, nothing else
    def include_name(self, name: str | None, type_: str, parent_names: Any) -> bool:  # noqa: ARG002
        if type_ == "schema":
            return name in (None, "public")
        if type_ == "table":
            return name == self.version_table or (name is not None and self.owns(name))
        return True

    def include_object(self, obj: Any, name: str | None, type_: str,  # noqa: ARG002
                       reflected: bool, compare_to: Any) -> bool:
        if type_ == "table":
            return self.include_name(name, "table", {})
        table = getattr(obj, "table", None)
        return table is None or self.include_name(table.name, "table", {})


__all__ = ["Chain"]
