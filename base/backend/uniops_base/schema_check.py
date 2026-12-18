"""The database against the code, at start-up (review 12-17): `create_all` makes the tables that are missing but never
adds a column to a table that exists. A database made before a column was added would fail later, at the first
request that touches it (a sign-in that could never finish). So the application refuses to start instead, naming each
missing table and column. What to do about it is the hosting application's `advice`.

With the migration chains (phase-2 gap 1), `check_heads` also refuses a database whose chain is behind the code's head
(not migrated) or at a revision the code does not know (migrated by newer code), and one whose chain has no version
table at all ("its migrations never ran"). `REQUIRE_VERSIONS` (on by default) is that last rule: the base's own tests,
which make their tables with `create_all`, turn it off in their conftest; such a chain is then checked by its columns
only."""
from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from sqlalchemy import MetaData, text
from sqlalchemy.ext.asyncio import AsyncEngine

_COLUMNS = text("""SELECT table_name, column_name FROM information_schema.columns
WHERE table_schema = current_schema()""")


# Off only where tables are made by create_all on purpose (the base's tests): a chain with no version table refuses.
REQUIRE_VERSIONS = True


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


async def behind(engine: AsyncEngine, chains: Iterable[Any]) -> list[str]:
    """`chain: database X, code Y` for each chain whose version table names another revision than the code's head."""
    from uniops_base.migrations import runner  # Alembic, only where chains are declared
    out: list[str] = []
    async with engine.connect() as c:
        for chain in chains:
            if (await c.execute(text("SELECT to_regclass(:t)"), {"t": chain.version_table})).scalar() is None:
                if REQUIRE_VERSIONS:
                    out.append(f"{chain.name}: its migrations never ran (no {chain.version_table}), code at "
                               f"{runner.head(chain)}")
                continue
            have = (await c.execute(text(f'SELECT version_num FROM "{chain.version_table}"'))).scalars().all()
            want = runner.head(chain)
            if list(have) != [want]:
                known = all(runner.known(chain, h) for h in have)
                out.append(f"{chain.name}: database at {', '.join(have) or 'nothing'}"
                           f"{'' if known else ' (unknown to this code: migrated by newer code?)'}, code at {want}")
    return out


async def check_heads(engine: AsyncEngine, chains: Iterable[Any], advice: str | None = None) -> None:
    late = await behind(engine, list(chains))
    if late:
        raise SchemaOutOfDate("this database is not at the code's migration: " + "; ".join(late)
                              + (f". {advice}" if advice else ". Run the migrations before starting."))


__all__ = ["REQUIRE_VERSIONS", "SchemaOutOfDate", "behind", "check", "check_heads", "missing"]
