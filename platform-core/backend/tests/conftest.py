"""Shared fixtures. The database is the disposable one created by scripts/test.sh (PLATFORM_DATABASE_URL)."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest
from hypothesis import settings
from sqlalchemy import pool, text

from platform_core.data import UnitOfWorkFactory, default_data_hooks, make_engine, make_sessionmaker
from platform_core.kernel import Actor, ActorKind, ExecutionContext, FixedClock, Locale, Origin, SystemClock

from .models import ALL_TABLES, SpikeBase

BACKEND = Path(__file__).resolve().parents[1]
settings.register_profile("m0", database=None, deadline=None)
settings.load_profile("m0")


def db_url() -> str:
    url = os.environ.get("PLATFORM_DATABASE_URL")
    if not url:
        pytest.exit("PLATFORM_DATABASE_URL is not set: run scripts/test.sh (disposable stack)", returncode=3)
    return url


def run_manage(*args: str, url: str | None = None) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    if url is not None:
        env["PLATFORM_DATABASE_URL"] = url
    return subprocess.run([sys.executable, "manage.py", *args], cwd=BACKEND, env=env, capture_output=True,
                          text=True, timeout=300)


@pytest.fixture(scope="session", autouse=True)
def prepared_database() -> None:
    """Migrate the platform tables (the real CLI) and create the test tables once per session."""
    proc = run_manage("migrate")
    assert proc.returncode == 0, proc.stdout + proc.stderr

    async def create() -> None:
        engine = make_engine(db_url(), poolclass=pool.NullPool)
        async with engine.begin() as conn:
            await conn.run_sync(SpikeBase.metadata.drop_all)
            await conn.run_sync(SpikeBase.metadata.create_all)
        await engine.dispose()

    asyncio.run(create())


@pytest.fixture
async def engine():
    eng = make_engine(db_url(), poolclass=pool.NullPool)
    async with eng.begin() as conn:
        await conn.execute(text("TRUNCATE " + ", ".join(ALL_TABLES) + " RESTART IDENTITY CASCADE"))
    yield eng
    await eng.dispose()


def make_ctx(*roles: str, clock=None, actor_id: str = "u1") -> ExecutionContext:
    actor = Actor(id=actor_id, name="User One", kind=ActorKind.USER, roles=frozenset(roles))
    return ExecutionContext(actor=actor, correlation_id="corr-1", causation_id=None,
                            clock=clock or SystemClock("America/Toronto"),
                            locale=Locale("en", "America/Toronto"), origin=Origin.TEST)


@pytest.fixture
def ctx() -> ExecutionContext:
    return make_ctx("unit:1")


@pytest.fixture
def fixed_ctx() -> ExecutionContext:
    return make_ctx("unit:1", clock=FixedClock(datetime(2026, 12, 7, 15, 0, tzinfo=UTC), "America/Toronto"))


@pytest.fixture
def factory(engine) -> UnitOfWorkFactory:
    return UnitOfWorkFactory(make_sessionmaker(engine), default_data_hooks())


async def count_rows(engine, table: str) -> int:
    async with engine.connect() as conn:
        return int((await conn.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one())


