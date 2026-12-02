"""A person turning a data filter off is a security event (platform/data_filter.disabled → services/system/security_log):
a sales_log row, step "security", with who, which filter and why — written in a session of its own, so the caller's
unit rolling back keeps it. A refused bypass (no reason) writes nothing."""
from __future__ import annotations

import uuid

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.db.session import SESSION_OPTIONS
from app.models.records import AuditRecord
from app.platform import data_filter as df
from app.platform.actors import Actor
from app.platform.audit import AuditTrail
from app.platform.uow import UnitOfWorkFactory
from app.services.system.security_log import filter_disabled_listener


@pytest.fixture
async def setup(db_engine):
    async with db_engine.begin() as c:
        await c.execute(sa.text("TRUNCATE sales_log RESTART IDENTITY CASCADE"))
    sessions = async_sessionmaker(db_engine, **SESSION_OPTIONS)
    listener = df.on_filter_disabled(filter_disabled_listener(sessions))
    yield UnitOfWorkFactory(sessions, audit=AuditTrail(AuditRecord)), db_engine
    df._disabled_listeners.remove(listener)


async def _rows(engine):
    async with engine.connect() as c:
        return (await c.execute(sa.text("SELECT level, step, message, context FROM sales_log ORDER BY id"))).mappings().all()


async def test_the_bypass_is_logged_with_its_reason_and_kept_when_the_caller_rolls_back(setup):
    uows, engine = setup
    ann = Actor(uuid.uuid4(), "Ann Admin", role="sales_admin")
    with pytest.raises(RuntimeError):
        async with uows(ann) as u:
            async with df.disabled(u.session, "scoped", reason="support case 12: a customer's missing order"):
                raise RuntimeError("the caller's work fails: its unit rolls back")
    [row] = await _rows(engine)
    assert (row["level"], row["step"]) == ("WARNING", "security")
    assert "Ann Admin" in row["message"] and '"scoped"' in row["message"] and "support case 12" in row["message"]
    assert row["context"]["action"] == "data_filter_disabled"
    assert row["context"]["filter"] == "scoped" and row["context"]["reason"].startswith("support case 12")


async def test_a_bypass_without_a_reason_is_refused_and_writes_nothing(setup):
    uows, engine = setup
    async with uows(Actor(uuid.uuid4(), "Ann Admin", role="sales_admin")) as u:
        with pytest.raises(ValueError):
            async with df.disabled(u.session, "scoped", reason=""):
                pass
    assert await _rows(engine) == []
