"""Monthly partitions of the evidence tables (CORE_DESIGN §4.3): current month plus N ahead.

Used by the migration and by ``migrate --partitions N``. Bounds are UTC month starts; a partition is
named ``<table>_yYYYYmMM``. Creation is idempotent (IF NOT EXISTS), so it can run at any time.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import text

from .trigger import SCHEMA, create_truncate_trigger, qualified

PARTITION_NAME = re.compile(r"^(?P<parent>.+)_y(?P<y>\d{4})m(?P<m>\d{2})$")


def _add_months(d: date, n: int) -> date:
    idx = d.year * 12 + (d.month - 1) + n
    return date(idx // 12, idx % 12 + 1, 1)


def partition_name(table: str, month: date) -> str:
    return f"{table}_y{month.year:04d}m{month.month:02d}"


def months_from(start: date, months_ahead: int) -> list[date]:
    first = date(start.year, start.month, 1)
    return [_add_months(first, i) for i in range(months_ahead + 1)]


def partition_ddl(table: str, month: date) -> str:
    lo, hi = month, _add_months(month, 1)
    return (f"CREATE TABLE IF NOT EXISTS {qualified(partition_name(table, month))} PARTITION OF {qualified(table)} "
            f"FOR VALUES FROM ('{lo.isoformat()} 00:00:00+00') TO ('{hi.isoformat()} 00:00:00+00')")


def ensure_partitions(conn: Any, tables: tuple[str, ...], months_ahead: int, *, today: date | None = None) -> list[str]:
    """Create the partitions of the current UTC month and ``months_ahead`` more for each table.

    ``conn`` is a synchronous SQLAlchemy Connection (Alembic's ``op.get_bind()`` or ``run_sync``)."""
    if months_ahead < 0:
        raise ValueError("months_ahead must be >= 0")
    today = today or datetime.now(UTC).date()
    names = []
    for table in tables:
        for month in months_from(today, months_ahead):
            conn.execute(text(partition_ddl(table, month)))
            conn.execute(text(create_truncate_trigger(partition_name(table, month))))
            names.append(partition_name(table, month))
    return names


LIST_PARTITIONS = """
SELECT c.relname FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid JOIN pg_class p ON p.oid = i.inhparent
JOIN pg_namespace n ON n.oid = p.relnamespace WHERE n.nspname = 'platform' AND p.relname = :table ORDER BY c.relname
"""


def is_partition_name(name: str, parents: tuple[str, ...]) -> bool:
    m = PARTITION_NAME.match(name)
    return bool(m and m.group("parent") in parents)

MIN_FUTURE_PARTITIONS = 2  # readiness fails with fewer future months than this (there is no DEFAULT partition)
