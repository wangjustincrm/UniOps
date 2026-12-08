"""Command line: ``python manage.py migrate [--check] [--partitions N]``.

A stand-in for the bootstrap CLI (rank 8.3, built in M2/M3); it lives outside the platform package.
The database URL comes from PLATFORM_DATABASE_URL (a SecretRef) and is never printed.

Chains: the platform chain first, then each business module of ``apps.MODULE_CHAINS`` in order; a module chain
runs in the module's own schema (created first), keeps its own version table and is recorded in
``platform.app_registry``.

migrate                 upgrade every chain to head, then create the evidence partitions N months ahead (default 3)
migrate --partitions N  the same with N months ahead; safe to run at any time to extend them
migrate --check         on an EMPTY database: upgrade; `alembic check` per chain (server defaults included) must
                        find no difference; CHECK constraint names must match MetaData; readiness (every chain at
                        head, evidence and TRUNCATE triggers, current month plus 2 future partitions); downgrade
                        the newest revision of every chain; upgrade again; check again
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import UTC, datetime
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import CheckConstraint, pool, text

from platform_core.auditing import (EVIDENCE_TABLES, LIST_PARTITIONS, MIN_FUTURE_PARTITIONS, TRIGGER_EXISTS,
                                    ensure_partitions, months_from, partition_name, trigger_name,
                                    truncate_trigger_name)
from platform_core.data import make_engine
from platform_core.kernel import SecretRef
from platform_core.schema import Chain, platform_chain

from apps import MODULE_CHAINS

HERE = Path(__file__).resolve().parent
DEFAULT_PARTITIONS_AHEAD = 3
PLATFORM = platform_chain(HERE / "migrations" / "versions")


def chains() -> tuple[Chain, ...]:
    return (PLATFORM, *MODULE_CHAINS)


def _url() -> str:
    return SecretRef("PLATFORM_DATABASE_URL").resolve().get_secret_value()


def alembic_config(url: str, partitions_ahead: int = DEFAULT_PARTITIONS_AHEAD, chain: Chain = PLATFORM) -> Config:
    cfg = Config(str(HERE / "alembic.ini"))
    cfg.set_main_option("version_locations", str(chain.versions))
    cfg.attributes["url"] = url
    cfg.attributes["partitions_ahead"] = partitions_ahead
    cfg.attributes["chain"] = chain
    return cfg


def head_of(chain: Chain) -> str:
    return ScriptDirectory.from_config(alembic_config("unused", chain=chain)).get_current_head()


def upgrade_all(url: str, partitions_ahead: int) -> None:
    """Platform first (it owns platform.app_registry), then each module in its own schema."""
    for chain in chains():
        if chain.version_table_schema is not None:
            _run(lambda conn, s=chain.version_table_schema: conn.execute(text(f'CREATE SCHEMA IF NOT EXISTS "{s}"')),
                 url)
        command.upgrade(alembic_config(url, partitions_ahead, chain), "head")
        if chain is not PLATFORM:
            _run(lambda conn, k=chain.key: conn.execute(text(REGISTER_APP), {"key": k, "at": datetime.now(UTC)}),
                 url)


def downgrade_newest_all(url: str, partitions_ahead: int) -> None:
    for chain in reversed(chains()):
        command.downgrade(alembic_config(url, partitions_ahead, chain), "-1")


def check_all(url: str, partitions_ahead: int) -> None:
    for chain in chains():
        command.check(alembic_config(url, partitions_ahead, chain))


REGISTER_APP = "INSERT INTO platform.app_registry (app_key, created_at) VALUES (:key, :at) ON CONFLICT DO NOTHING"


def _run(coro_fn, url: str):
    async def go():
        engine = make_engine(url, poolclass=pool.NullPool)
        try:
            async with engine.begin() as conn:
                return await coro_fn(conn)
        finally:
            await engine.dispose()
    return asyncio.run(go())


async def _user_tables(conn) -> list[str]:
    rows = await conn.execute(text("SELECT schemaname || '.' || tablename FROM pg_tables "
                                   "WHERE schemaname NOT IN ('pg_catalog', 'information_schema') ORDER BY 1"))
    return [r[0] for r in rows]


def extend_partitions(url: str, months_ahead: int) -> list[str]:
    async def go(conn):
        return await conn.run_sync(lambda c: ensure_partitions(c, EVIDENCE_TABLES, months_ahead))
    return _run(go, url)


def readiness(url: str) -> list[str]:
    """Problems that keep /health/ready at 503 (M0 subset): version, triggers, partitions."""
    async def go(conn):
        problems = []
        for chain in chains():
            table = f'"{chain.version_table_schema}".alembic_version' if chain.version_table_schema else "alembic_version"
            version = (await conn.execute(text(f"SELECT max(version_num) FROM {table}"))).scalar()
            if version != head_of(chain):
                problems.append(f"schema.not_at_head: {chain.key} {version} != {head_of(chain)}")
        months = months_from(datetime.now(UTC).date(), MIN_FUTURE_PARTITIONS)
        for table in EVIDENCE_TABLES:
            for name in (trigger_name(table), truncate_trigger_name(table)):
                n = (await conn.execute(text(TRIGGER_EXISTS), {"table": table, "name": name})).scalar()
                if n != 1:
                    problems.append(f"evidence.trigger_missing: {table}.{name}")
            parts = {r[0] for r in await conn.execute(text(LIST_PARTITIONS), {"table": table})}
            if partition_name(table, months[0]) not in parts:
                problems.append(f"evidence.partition_missing: {partition_name(table, months[0])}")
            missing_future = [partition_name(table, m) for m in months[1:] if partition_name(table, m) not in parts]
            if missing_future:  # no DEFAULT partition: running out of months would refuse every insert
                problems.append(f"evidence.partitions_low: {table} lacks {', '.join(missing_future)}")
        return problems
    return _run(go, url)


CHECKS_IN_DB = """
SELECT conname FROM pg_constraint WHERE conrelid = CAST(:table AS regclass) AND contype = 'c' ORDER BY 1
"""


def check_constraint_problems(url: str) -> list[str]:
    """`alembic check` does not compare CHECK constraints: compare their names with MetaData here."""
    async def go(conn):
        problems = []
        for table in [t for chain in chains() for md in chain.metadata for t in md.sorted_tables]:
            want = {str(c.name) for c in table.constraints if isinstance(c, CheckConstraint)}
            have = set((await conn.execute(text(CHECKS_IN_DB), {"table": table.fullname})).scalars())
            problems += [f"schema.check_missing: {table.fullname}.{n}" for n in sorted(want - have)]
            problems += [f"schema.check_extra: {table.fullname}.{n}" for n in sorted(have - want)]
        return problems
    return _run(go, url)


def _expect_checks(url: str) -> None:
    problems = check_constraint_problems(url)
    if problems:
        raise SystemExit("check constraints differ: " + "; ".join(problems))


def migrate(partitions_ahead: int) -> None:
    url = _url()
    upgrade_all(url, partitions_ahead)
    names = extend_partitions(url, partitions_ahead)
    heads = ", ".join(f"{c.key}={head_of(c)}" for c in chains())
    print(f"migrate: at head ({heads}); {len(names)} evidence partitions present ({partitions_ahead} months ahead)")


def migrate_check(partitions_ahead: int) -> int:
    url = _url()
    tables = _run(_user_tables, url)
    if tables:
        print(f"migrate --check: refused, the database is not empty ({len(tables)} tables)")
        return 2
    steps = [
        ("upgrade head", lambda: upgrade_all(url, partitions_ahead)),
        ("alembic check (no autogenerate difference)", lambda: check_all(url, partitions_ahead)),
        ("check constraints match MetaData", lambda: _expect_checks(url)),
        ("readiness", lambda: _expect_ready(url)),
        ("downgrade newest revision", lambda: downgrade_newest_all(url, partitions_ahead)),
        ("upgrade head again", lambda: upgrade_all(url, partitions_ahead)),
        ("alembic check again", lambda: check_all(url, partitions_ahead)),
        ("check constraints again", lambda: _expect_checks(url)),
        ("readiness again", lambda: _expect_ready(url)),
    ]
    for label, step in steps:
        step()
        print(f"migrate --check: OK {label}")
    heads = ", ".join(f"{c.key}={head_of(c)}" for c in chains())
    print(f"migrate --check: PASSED at heads {heads}")
    return 0


def _expect_ready(url: str) -> None:
    problems = readiness(url)
    if problems:
        raise SystemExit("readiness failed: " + "; ".join(problems))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="manage.py")
    sub = parser.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("migrate")
    m.add_argument("--check", action="store_true")
    m.add_argument("--partitions", type=int, default=DEFAULT_PARTITIONS_AHEAD, metavar="N")
    args = parser.parse_args(argv)
    if args.partitions < 1:
        parser.error("--partitions must be >= 1")
    if args.check:
        return migrate_check(args.partitions)
    migrate(args.partitions)
    return 0


if __name__ == "__main__":
    sys.exit(main())
