"""ISS-0372: the scheduler's "one run at a time" lock is released after every
run, also when the pool holds several connections (PRD BK-SYNC-03: a background
job every 5 minutes, one instance at a time)."""
import asyncio
import logging
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import delete, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.models.booking import Booking
from app.models.notification import NotificationLog
from app.models.room import MeetingRoom
from app.services import notifications, scheduler

from tests.conftest import _TEST_DB_URL, make_user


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
    yield maker
    await engine.dispose()


async def _locks_held(test_engine) -> int:
    async with test_engine.connect() as conn:
        return (await conn.execute(text(
            "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' "
            "AND ((classid::bigint << 32) | objid::bigint) = :k"
        ), {"k": scheduler._ADVISORY_LOCK_KEY})).scalar_one()


def _fake_job(monkeypatch, body):
    async def _job(db):
        await db.execute(text("SELECT 1"))
        await body(db)
    monkeypatch.setattr(scheduler, "_run_tick_with_session", _job)


async def test_lock_is_free_after_every_run(factory, test_engine, monkeypatch):
    runs = []

    async def _count(db):
        runs.append(1)
    _fake_job(monkeypatch, _count)
    for i in range(6):
        await scheduler._run_tick()
        assert len(runs) == i + 1, f"run {i + 1} was skipped"
        assert await _locks_held(test_engine) == 0, f"lock still held after run {i + 1}"


async def test_lock_is_free_after_a_failed_run(factory, test_engine, monkeypatch, caplog):
    runs = []

    async def _fail(db):
        runs.append(1)
        raise RuntimeError("boom")
    _fake_job(monkeypatch, _fail)
    for i in range(3):
        await scheduler._run_tick()  # logged, not raised: the loop goes on
        assert len(runs) == i + 1
        assert await _locks_held(test_engine) == 0
    assert sum("tick failed" in r.message for r in caplog.records) == 3


async def test_lock_is_free_after_a_cancelled_run(factory, test_engine, monkeypatch):
    started = asyncio.Event()

    async def _hang(db):
        await db.commit()
        started.set()
        await asyncio.sleep(60)
    _fake_job(monkeypatch, _hang)
    task = asyncio.create_task(scheduler._run_tick())
    await asyncio.wait_for(started.wait(), 10)
    assert await _locks_held(test_engine) == 1
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert await _locks_held(test_engine) == 0


async def test_second_run_is_skipped_for_the_whole_first_run(
    factory, test_engine, monkeypatch, caplog,
):
    """Still one run at a time, even when the job commits in the middle."""
    started, finish, runs = asyncio.Event(), asyncio.Event(), []

    async def _slow(db):
        runs.append(1)
        await db.commit()
        started.set()
        await finish.wait()
    _fake_job(monkeypatch, _slow)
    first = asyncio.create_task(scheduler._run_tick())
    try:
        await asyncio.wait_for(started.wait(), 10)
        with caplog.at_level(logging.WARNING, logger=scheduler.__name__):
            for _ in range(5):
                await asyncio.wait_for(scheduler._run_tick(), 10)
        assert len(runs) == 1
        skipped = [r for r in caplog.records if r.levelno == logging.WARNING and "skipped" in r.message]
        assert len(skipped) == 5
    finally:
        finish.set()
    await first
    assert await _locks_held(test_engine) == 0


async def test_tick_survives_an_unreachable_database(monkeypatch, caplog):
    """A database that does not answer when the lock is taken must not end the
    loop: the tick is logged as failed and the next one tries again."""
    engine = create_async_engine(_TEST_DB_URL.rsplit("/", 1)[0] + "/no_such_database")
    monkeypatch.setattr(scheduler, "AsyncSessionLocal", async_sessionmaker(engine, class_=AsyncSession))
    await scheduler._run_tick()
    assert any("tick failed" in r.message for r in caplog.records)
    await engine.dispose()


async def test_runs_in_a_row_send_a_failed_email_once(factory, test_engine, monkeypatch):
    """No tick is skipped any more, so a resent email must not go out again."""
    organizer = await make_user(test_engine, role="requester")
    old = datetime.now(timezone.utc) - timedelta(hours=1)
    room_id, booking_id, log_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    async with factory() as db:
        db.add(MeetingRoom(id=room_id, name="Lock Room", code=f"LK-{room_id.hex[:8]}", capacity=4))
        await db.flush()
        db.add(Booking(
            id=booking_id, room_id=room_id, title="Retry once", organizer_id=organizer.id, attendee_ids=[],
            starts_at=old + timedelta(days=2), ends_at=old + timedelta(days=2, hours=1),
            calendar_uid=f"{booking_id}@uniops", sync_status="failed",
        ))
        await db.flush()
        db.add(NotificationLog(id=log_id, booking_id=booking_id, notif_type="created",
                               recipients=["a@test.com"], status="failed", created_at=old))
        await db.commit()

    sent = []

    async def _send(db, log_entry):
        sent.append(log_entry.id)
        log_entry.status = "sent"
        return True
    monkeypatch.setattr(notifications, "send_notification", _send)
    try:
        for _ in range(3):
            await scheduler._run_tick()
        assert sent.count(log_id) == 1
    finally:
        async with factory() as db:
            await db.execute(delete(NotificationLog).where(NotificationLog.id == log_id))
            await db.execute(delete(Booking).where(Booking.id == booking_id))
            await db.execute(delete(MeetingRoom).where(MeetingRoom.id == room_id))
            await db.commit()
