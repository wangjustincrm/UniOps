"""The database against the code, at start-up (review 12-17): `create_all` makes the tables that are missing but never
adds a column to a table that exists. A database made before a column was added would fail later, at the first
request that touches it (a sign-in that could never finish). So the application refuses to start instead, naming each
missing table and column. There is no migration framework in the base yet (phase 2, Q2: the user's decision): what to
do about it is the hosting application's `advice` (the demo: start its database from empty)."""
from __future__ import annotations

from collections.abc import Iterable

from sqlalchemy import MetaData, text
from sqlalchemy.ext.asyncio import AsyncEngine

_COLUMNS = text("""SELECT table_name, column_name FROM information_schema.columns
WHERE table_schema = current_schema()""")


class SchemaOutOfDate(RuntimeError):
    pass


async def missing(engine: AsyncEngine, metadatas: Iterable[MetaData]) -> list[str]:
    """`table` for a missing table, `table.column` for a missing column; sorted."""
    async with engine.connect() as c:
        rows = (await c.execute(_COLUMNS)).all()
    have: dict[str, set[str]] = {}
    for table, column in rows:
        have.setdefault(table, set()).add(column)
    out: set[str] = set()
    for md in metadatas:
        for t in md.tables.values():
            if t.schema is not None:
                continue  # only the current schema's tables are checked
            if t.name not in have:
                out.add(t.name)
                continue
            out.update(f"{t.name}.{c.name}" for c in t.columns if c.name not in have[t.name])
    return sorted(out)


async def check(engine: AsyncEngine, metadatas: Iterable[MetaData], advice: str | None = None) -> None:
    gone = await missing(engine, metadatas)
    if gone:
        raise SchemaOutOfDate("this database is older than the code: missing " + ", ".join(gone)
                              + (f". {advice}" if advice else ". Bring the database up to date before starting."))


__all__ = ["SchemaOutOfDate", "check", "missing"]
