"""PR 1: the disposable database is ICU-based and logs as csv; the pinned versions are the ones installed."""

from __future__ import annotations

from importlib.metadata import version

import pytest
from sqlalchemy import text

pytestmark = pytest.mark.db


async def test_database_uses_icu_root_locale(engine) -> None:
    async with engine.connect() as conn:
        row = (await conn.execute(text(
            "SELECT datlocprovider::text AS datlocprovider, daticulocale FROM pg_database WHERE datname = current_database()"))).one()
    assert row.datlocprovider == "i"
    assert row.daticulocale == "und"


async def test_server_logs_as_csv(engine) -> None:
    async with engine.connect() as conn:
        dest = (await conn.execute(text("SHOW log_destination"))).scalar_one()
        collector = (await conn.execute(text("SHOW logging_collector"))).scalar_one()
    assert dest == "csvlog"
    assert collector == "on"


def test_pins() -> None:
    assert version("pydantic").startswith("2.11.")
    assert version("pglast").startswith("7.")
