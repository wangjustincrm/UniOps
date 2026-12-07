"""Alembic environment: one version chain, platform tables first; async engine with TimeZone=UTC."""

from __future__ import annotations

import asyncio

from alembic import context
from sqlalchemy import pool

from platform_core.auditing import EVIDENCE_TABLES, PlatformBase, is_partition_name
from platform_core.data import make_engine
from platform_core.kernel import SecretRef

config = context.config
target_metadata = PlatformBase.metadata


def include_name(name: str | None, type_: str, parent_names: dict) -> bool:
    # monthly partitions are created by ensure_partitions, not declared in MetaData
    if type_ == "table" and name is not None:
        return not is_partition_name(name, EVIDENCE_TABLES)
    return True


def _configure(connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata, include_name=include_name,
                      compare_type=True, compare_server_default=True)
    with context.begin_transaction():
        context.run_migrations()


async def _run() -> None:
    url = config.attributes.get("url") or SecretRef("PLATFORM_DATABASE_URL").resolve().get_secret_value()
    engine = make_engine(url, poolclass=pool.NullPool)
    try:
        async with engine.connect() as conn:
            await conn.run_sync(_configure)
    finally:
        await engine.dispose()


if context.is_offline_mode():
    raise SystemExit("offline migrations are not supported")
asyncio.run(_run())
