"""Runs migration chains in order, each under a lock of its own (phase-2 plan gap 1).

For each chain, under a PostgreSQL advisory lock (two runners at once: the second waits, then finds the chain at its
head and does nothing):

- a version table: `upgrade head`;
- no version table and none of the chain's tables: `upgrade head` (an empty database);
- no version table but the chain's tables are there (a database made by `create_all` before the chains): ADOPT. The
  chain's `before_adopt` runs first (the hosting application's frozen catch-up statements), then the live tables are
  compared with what the chain's first revision makes, in a scratch schema rolled back afterwards: columns (type,
  nullability, default), primary key, foreign keys, indexes, unique and check constraints, triggers. Equal: stamp the
  first revision, then `upgrade head`. Any difference: refuse, naming each one, and change nothing (one transaction).

A chain's URL guard (the demo: a disposable database only) is the caller's, before it calls `migrate`.
"""
from __future__ import annotations

import secrets
import zlib
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from alembic import command
from alembic.config import Config
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Connection

from uniops_base.migrations.chain import Chain

HERE = Path(__file__).resolve().parent
LOCK_CLASS = 0x55424D  # pg_advisory_lock(class, chain): the class is the base runner's, the chain's from its name


class AdoptRefused(RuntimeError):
    """The live tables differ from the chain's first revision: nothing was changed."""


@dataclass(frozen=True)
class Outcome:
    chain: str
    action: str  # "created" (empty), "adopted", "upgraded", "current"
    before: str | None
    after: str | None


def sync_url(url: str) -> str:
    """The runner is synchronous (psycopg2): an asyncpg URL is turned into a psycopg2 one."""
    return url.replace("postgresql+asyncpg://", "postgresql+psycopg2://", 1)


def config(chain: Chain, connection: Connection | None = None) -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(HERE))
    cfg.set_main_option("version_locations", chain.versions)
    cfg.attributes["chain"] = chain
    if connection is not None:
        cfg.attributes["connection"] = connection
    return cfg


def scripts(chain: Chain) -> ScriptDirectory:
    return ScriptDirectory.from_config(config(chain))


def head(chain: Chain) -> str:
    heads = scripts(chain).get_heads()
    if len(heads) != 1:
        raise RuntimeError(f"chain {chain.name}: {len(heads)} heads ({', '.join(heads) or 'none'}); one is expected")
    return heads[0]


def known(chain: Chain, revision: str) -> bool:
    try:
        return scripts(chain).get_revision(revision) is not None
    except Exception:  # alembic's ResolutionError / CommandError for a revision it does not have
        return False


def first(chain: Chain) -> Any:
    bases = scripts(chain).get_bases()
    if len(bases) != 1:
        raise RuntimeError(f"chain {chain.name}: {len(bases)} first revisions; one is expected")
    return scripts(chain).get_revision(bases[0])


def lock_key(chain: Chain) -> int:
    return zlib.crc32(chain.name.encode()) & 0x7FFFFFFF


def _current(c: Connection, chain: Chain) -> str | None:
    if not inspect(c).has_table(chain.version_table):
        return None
    rows = c.execute(text(f'SELECT version_num FROM "{chain.version_table}"')).scalars().all()
    if len(rows) > 1:
        raise RuntimeError(f"chain {chain.name}: {len(rows)} rows in {chain.version_table}; one is expected")
    return rows[0] if rows else None


def _owned(c: Connection, chain: Chain, schema: str | None = None) -> list[str]:
    return sorted(n for n in inspect(c).get_table_names(schema=schema) if chain.owns(n))


# ---- adopt: the live tables against the first revision's ------------------------------------------------------------

_TRIGGERS = text("""SELECT c.relname, t.tgname FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid
JOIN pg_namespace n ON n.oid = c.relnamespace WHERE NOT t.tgisinternal AND n.nspname = :schema""")


def _signature(c: Connection, schema: str, names: Iterable[str]) -> dict[str, Any]:
    """What adopt compares, per table; a schema name inside a default or a check is taken out."""
    ins = inspect(c)

    def clean(v: Any) -> Any:  # a sequence's or a function's name comes qualified (public. or the scratch schema)
        if v is None:
            return None
        v = str(v)
        for name in (schema, "public"):
            v = v.replace(f'"{name}".', "").replace(f"{name}.", "")
        return v

    triggers: dict[str, set[str]] = {}
    for table, name in c.execute(_TRIGGERS, {"schema": schema}):
        triggers.setdefault(table, set()).add(name)
    out: dict[str, Any] = {}
    for t in names:
        out[t] = {
            "columns": sorted((col["name"], str(col["type"]), col["nullable"], clean(col.get("default")))
                              for col in ins.get_columns(t, schema=schema)),  # a column added later comes last
            "primary key": tuple(ins.get_pk_constraint(t, schema=schema).get("constrained_columns") or ()),
            "foreign keys": sorted((fk.get("name") or "", tuple(fk["constrained_columns"]), fk["referred_table"],
                                    tuple(fk["referred_columns"]), str(sorted((fk.get("options") or {}).items())))
                                   for fk in ins.get_foreign_keys(t, schema=schema)),
            "indexes": sorted((ix["name"], tuple(str(x) for x in ix["column_names"]),
                               tuple(clean(x) for x in ix.get("expressions") or ()), bool(ix["unique"]),
                               clean((ix.get("dialect_options") or {}).get("postgresql_where")))
                              for ix in ins.get_indexes(t, schema=schema)),
            "unique constraints": sorted((u["name"], tuple(u["column_names"]))
                                         for u in ins.get_unique_constraints(t, schema=schema)),
            "check constraints": sorted((ck["name"], clean(ck["sqltext"]))
                                        for ck in ins.get_check_constraints(t, schema=schema)),
            "triggers": sorted(triggers.get(t, ())),
        }
    return out


def _differences(live: dict[str, Any], want: dict[str, Any]) -> list[str]:
    out = [f"{t}: not made by the first revision" for t in sorted(set(live) - set(want))]
    out += [f"{t}: missing" for t in sorted(set(want) - set(live))]
    for t in sorted(set(live) & set(want)):
        for part, value in want[t].items():
            have = live[t][part]
            if have == value:
                continue
            if isinstance(value, list) and isinstance(have, list):
                extra = [x for x in have if x not in value]
                lack = [x for x in value if x not in have]
                out.append(f"{t} {part}: only in the database {extra!r}, only in the first revision {lack!r}"
                           if extra or lack else f"{t} {part}: another order")
            else:
                out.append(f"{t} {part}: the database has {have!r}, the first revision makes {value!r}")
    return out


def baseline(c: Connection, chain: Chain) -> dict[str, Any]:
    """What the first revision makes: run in a scratch schema first on the search path (another chain's tables, a
    foreign key's target, still resolve in public), inside a savepoint that is rolled back."""
    schema = f"adopt_{chain.name}_{secrets.token_hex(4)}"
    sp = c.begin_nested()
    try:
        c.execute(text(f'CREATE SCHEMA "{schema}"'))
        c.execute(text(f'SET LOCAL search_path TO "{schema}", public'))
        with Operations.context(MigrationContext.configure(c)):
            first(chain).module.upgrade()
        return _signature(c, schema, _owned(c, chain, schema))
    finally:
        sp.rollback()
        c.execute(text("SET LOCAL search_path TO DEFAULT"))


def differences(c: Connection, chain: Chain) -> list[str]:
    """The live tables against the first revision's: empty means the database is what that revision makes."""
    want = baseline(c, chain)
    return _differences(_signature(c, "public", _owned(c, chain)), want)


# ---- the run --------------------------------------------------------------------------------------------------------

def _one(c: Connection, chain: Chain, on_locked: Callable[[Chain], None] | None) -> Outcome:
    c.execute(text("SELECT pg_advisory_lock(:a, :b)"), {"a": LOCK_CLASS, "b": lock_key(chain)})
    c.commit()
    try:
        if on_locked is not None:
            on_locked(chain)
        before = _current(c, chain)
        c.commit()
        if before is None and _owned(c, chain):
            if chain.before_adopt is not None:
                chain.before_adopt(c)
            gone = differences(c, chain)
            if gone:
                c.rollback()
                raise AdoptRefused(f"chain {chain.name}: the database differs from its first revision, nothing was "
                                   "changed:\n  " + "\n  ".join(gone))
            command.stamp(config(chain, c), first(chain).revision)
            c.commit()
            action = "adopted"
        else:
            action = "created" if before is None else "upgraded"
        command.upgrade(config(chain, c), "head")
        c.commit()
        after = _current(c, chain)
        c.commit()
        if action == "upgraded" and after == before:
            action = "current"
        return Outcome(chain.name, action, before, after)
    finally:
        c.rollback()
        c.execute(text("SELECT pg_advisory_unlock(:a, :b)"), {"a": LOCK_CLASS, "b": lock_key(chain)})
        c.commit()


def migrate(url: str, chains: Sequence[Chain], *, on_locked: Callable[[Chain], None] | None = None) -> list[Outcome]:
    """Each chain in order (the base's before the provider's before a module's): adopt or upgrade, under its lock."""
    engine = create_engine(sync_url(url), future=True)
    try:
        with engine.connect() as c:
            return [_one(c, chain, on_locked) for chain in chains]
    finally:
        engine.dispose()


def downgrade(url: str, chain: Chain, revision: str) -> None:
    engine = create_engine(sync_url(url), future=True)
    try:
        with engine.connect() as c:
            c.execute(text("SELECT pg_advisory_lock(:a, :b)"), {"a": LOCK_CLASS, "b": lock_key(chain)})
            c.commit()
            try:
                command.downgrade(config(chain, c), revision)
                c.commit()
            finally:
                c.rollback()
                c.execute(text("SELECT pg_advisory_unlock(:a, :b)"), {"a": LOCK_CLASS, "b": lock_key(chain)})
                c.commit()
    finally:
        engine.dispose()


__all__ = ["AdoptRefused", "LOCK_CLASS", "Outcome", "baseline", "config", "differences", "downgrade", "first", "head",
           "known", "lock_key", "migrate", "scripts", "sync_url"]
