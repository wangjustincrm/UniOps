"""ISS-0372: the scheduler's "one run at a time" lock is released after every
run, also when the pool holds several connections (PRD VMS.md 2.4.3: the jobs
run every 15 minutes, one run at a time)."""
import asyncio
import logging
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import app.db.session as session_module
from app.core.plant_time import plant_today
from app.models.visit import VisitStatus
from app.services import scheduled_jobs, scheduler

from tests.conftest import _TEST_DB_URL, make_user
from tests.test_scheduled_jobs import _get, _mk_visit, _mk_visitor, captured_emails  # noqa: F401


@pytest.fixture
async def factory(test_engine, monkeypatch):
    """Session factory over a pool that already holds four connections, like a
    service several people are using."""
    engine = create_async_engine(_TEST_DB_URL, pool_size=5, max_overflow=5)
    conns = [await engine.connect() for _ in range(4)]
    for conn in conns:
        await conn.close()
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False, autoflush=False)
    monkeypatch.setattr(scheduler, "AsyncSessionLocal", maker)
    monkeypatch.setattr(session_module, "AsyncSessionLocal", maker)
    yield maker
    await engine.dispose()


async def _locks_held(test_engine) -> int:
    async with test_engine.connect() as conn:
        return (await conn.execute(text(
            "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' "
            "AND ((classid::bigint << 32) | objid::bigint) = :k"
        ), {"k": scheduler._ADVISORY_LOCK_KEY})).scalar_one()


async def _run_once(factory):
    async with factory() as db:
        return await scheduler.run_locked(db)


def _fake_jobs(monkeypatch, body):
    async def _run_all(db, *, now=None):
        await db.execute(text("SELECT 1"))
        await body(db)
        return {"no_shows": 0}
    monkeypatch.setattr(scheduled_jobs, "run_all", _run_all)


async def test_lock_is_free_after_every_run(factory, test_engine, monkeypatch):
    async def _nothing(db):
        pass
    _fake_jobs(monkeypatch, _nothing)
    for i in range(6):
        assert await _run_once(factory) is not None, f"run {i + 1} was skipped"
        assert await _locks_held(test_engine) == 0, f"lock still held after run {i + 1}"


async def test_lock_is_free_after_a_failed_run(factory, test_engine, monkeypatch):
    async def _fail(db):
        raise RuntimeError("boom")
    _fake_jobs(monkeypatch, _fail)
    for _ in range(3):
        with pytest.raises(RuntimeError):
            await _run_once(factory)
        assert await _locks_held(test_engine) == 0


async def test_lock_is_free_after_a_cancelled_run(factory, test_engine, monkeypatch):
    started = asyncio.Event()

    async def _hang(db):
        await db.commit()
        started.set()
        await asyncio.sleep(60)
    _fake_jobs(monkeypatch, _hang)
    task = asyncio.create_task(scheduler._run_tick())
    await asyncio.wait_for(started.wait(), 10)
    assert await _locks_held(test_engine) == 1
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert await _locks_held(test_engine) == 0


async def test_second_run_is_skipped_for_the_whole_first_run(
    factory, test_engine, monkeypatch, caplog, admin,
):
    """Still one run at a time, even when a job commits in the middle: the
    second one is skipped with a warning and the manual run answers 409."""
    started, finish = asyncio.Event(), asyncio.Event()

    async def _slow(db):
        await db.commit()
        started.set()
        await finish.wait()
    _fake_jobs(monkeypatch, _slow)
    _user, admin_client = admin
    first = asyncio.create_task(_run_once(factory))
    try:
        await asyncio.wait_for(started.wait(), 10)
        with caplog.at_level(logging.WARNING, logger=scheduler.__name__):
            for _ in range(5):
                await asyncio.wait_for(scheduler._run_tick(), 10)
        skipped = [r for r in caplog.records if r.levelno == logging.WARNING and "skipped" in r.message]
        assert len(skipped) == 5
        r = await admin_client.post("/api/v1/admin/run-scheduled-jobs")
        assert r.status_code == 409, r.text
    finally:
        finish.set()
    assert await first is not None
    assert await _locks_held(test_engine) == 0


async def test_manual_run_several_times_in_a_row(factory, test_engine, admin):
    _user, admin_client = admin
    for i in range(5):
        r = await admin_client.post("/api/v1/admin/run-scheduled-jobs")
        assert r.status_code == 200, f"manual run {i + 1}: {r.text}"
    assert await _locks_held(test_engine) == 0


async def test_runs_in_a_row_send_each_email_once(factory, test_engine, captured_emails):  # noqa: F811
    """No tick is skipped any more, so every job must remember what it sent."""
    dept = uuid.uuid4()
    host = await make_user(test_engine, role="requester", department_id=dept)
    await make_user(test_engine, role="dept_manager", department_id=dept)
    visitor = await _mk_visitor(test_engine)
    now = datetime.now(timezone.utc)
    tomorrow = await _mk_visit(
        test_engine, host=host, visitor=visitor, status=VisitStatus.confirmed,
        visit_date=plant_today(now) + timedelta(days=1), planned_arrival=now + timedelta(days=1),
    )
    overdue = await _mk_visit(
        test_engine, host=host, visitor=visitor, status=VisitStatus.checked_in,
        visit_date=plant_today(now), planned_arrival=now - timedelta(hours=7),
        planned_departure=now - timedelta(hours=5), actual_arrival=now - timedelta(hours=7),
    )
    for _ in range(3):
        await scheduler._run_tick()
    assert captured_emails["reminder"].count(tomorrow.id) == 1
    assert captured_emails["overdue"].count(overdue.id) == 1
    assert [v for v, _m in captured_emails["escalation"]].count(overdue.id) == 1
    assert (await _get(test_engine, overdue.id)).overdue_escalated_at is not None
