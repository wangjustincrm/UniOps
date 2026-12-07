"""M0 command line: ``python manage.py migrate [--check] [--partitions N]``.

A stand-in for the bootstrap CLI (rank 8.3, built in M2/M3); it lives outside the platform package.
The database URL comes from PLATFORM_DATABASE_URL (a SecretRef) and is never printed.

migrate                 upgrade to head, then create the evidence partitions N months ahead (default 3)
migrate --partitions N  the same with N months ahead; safe to run at any time to extend them
migrate --check         on an EMPTY database: upgrade; `alembic check` (server defaults included) must find no
                        difference; CHECK constraint names must match MetaData; readiness (head, evidence and
                        TRUNCATE triggers, current month plus 2 future partitions); downgrade the newest
                        revision; upgrade again; check again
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
                                    PlatformBase, ensure_partitions, months_from, partition_name, trigger_name,
                                    truncate_trigger_name)
from platform_core.data import make_engine
from platform_core.kernel import SecretRef

HERE = Path(__file__).resolve().parent
DEFAULT_PARTITIONS_AHEAD = 3


def _url() -> str:
    return SecretRef("PLATFORM_DATABASE_URL").resolve().get_secret_value()


def alembic_config(url: str, partitions_ahead: int = DEFAULT_PARTITIONS_AHEAD) -> Config:
    cfg = Config(str(HERE / "alembic.ini"))
    cfg.attributes["url"] = url
    cfg.attributes["partitions_ahead"] = partitions_ahead
    return cfg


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
    rows = await conn.execute(text("SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY 1"))
    return [r[0] for r in rows]


def extend_partitions(url: str, months_ahead: int) -> list[str]:
    async def go(conn):
        return await conn.run_sync(lambda c: ensure_partitions(c, EVIDENCE_TABLES, months_ahead))
    return _run(go, url)


def readiness(url: str, head: str) -> list[str]:
    """Problems that keep /health/ready at 503 (M0 subset): version, triggers, partitions."""
    async def go(conn):
        problems = []
        version = (await conn.execute(text("SELECT version_num FROM alembic_version"))).scalar()
        if version != head:
            problems.append(f"schema.not_at_head: {version} != {head}")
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
        for table in PlatformBase.metadata.sorted_tables:
            want = {str(c.name) for c in table.constraints if isinstance(c, CheckConstraint)}
            have = set((await conn.execute(text(CHECKS_IN_DB), {"table": table.name})).scalars())
            problems += [f"schema.check_missing: {table.name}.{n}" for n in sorted(want - have)]
            problems += [f"schema.check_extra: {table.name}.{n}" for n in sorted(have - want)]
        return problems
    return _run(go, url)


def _expect_checks(url: str) -> None:
    problems = check_constraint_problems(url)
    if problems:
        raise SystemExit("check constraints differ: " + "; ".join(problems))


def migrate(partitions_ahead: int) -> None:
    url = _url()
    command.upgrade(alembic_config(url, partitions_ahead), "head")
    names = extend_partitions(url, partitions_ahead)
    print(f"migrate: at head; {len(names)} evidence partitions present ({partitions_ahead} months ahead)")


def migrate_check(partitions_ahead: int) -> int:
    url = _url()
    tables = _run(_user_tables, url)
    if tables:
        print(f"migrate --check: refused, the database is not empty ({len(tables)} tables)")
        return 2
    cfg = alembic_config(url, partitions_ahead)
    head = ScriptDirectory.from_config(cfg).get_current_head()
    steps = [
        ("upgrade head", lambda: command.upgrade(cfg, "head")),
        ("alembic check (no autogenerate difference)", lambda: command.check(cfg)),
        ("check constraints match MetaData", lambda: _expect_checks(url)),
        ("readiness", lambda: _expect_ready(url, head)),
        ("downgrade newest revision", lambda: command.downgrade(cfg, "-1")),
        ("upgrade head again", lambda: command.upgrade(cfg, "head")),
        ("alembic check again", lambda: command.check(cfg)),
        ("check constraints again", lambda: _expect_checks(url)),
        ("readiness again", lambda: _expect_ready(url, head)),
    ]
    for label, step in steps:
        step()
        print(f"migrate --check: OK {label}")
    print(f"migrate --check: PASSED at head {head}")
    return 0


def _expect_ready(url: str, head: str) -> None:
    problems = readiness(url, head)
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
