"""Alembic environment for every chain (platform and each business module); async engine with TimeZone=UTC.

The chain comes from ``config.attributes["chain"]`` (set by manage.py); without it, the platform chain.
Each chain compares only its own schemas, so a module's tables are never "extra" to another chain.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from alembic import context
from sqlalchemy import pool

from platform_core.auditing import EVIDENCE_TABLES, is_partition_name
from platform_core.data import make_engine
from platform_core.kernel import SecretRef
import platform_core.access  # noqa: F401  (maps identity and access onto PlatformBase.metadata)
from platform_core.schema import Chain, platform_chain

config = context.config
chain: Chain = config.attributes.get("chain") or platform_chain(Path(__file__).resolve().parent / "versions")


def include_name(name: str | None, type_: str, parent_names: dict) -> bool:
    if type_ == "schema":
        return name in chain.schemas
    # monthly partitions are created by ensure_partitions, not declared in MetaData
    if type_ == "table" and name is not None:
        return not is_partition_name(name, EVIDENCE_TABLES)
    return True


def _configure(connection) -> None:
    context.configure(connection=connection, target_metadata=list(chain.metadata), include_name=include_name,
                      include_schemas=True, version_table_schema=chain.version_table_schema,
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
