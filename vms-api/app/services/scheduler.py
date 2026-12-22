"""In-process background scheduler.

A single asyncio task started in the FastAPI lifespan that runs the time-based
jobs (`app.services.scheduled_jobs.run_all`) every
`settings.SCHEDULER_INTERVAL_SECONDS`. No external dependency — the monorepo
has no scheduler infrastructure and vms-api runs single-worker uvicorn.

Multi-worker / multi-container safety: a run only happens while it holds a
Postgres advisory lock. If another run holds it, this tick is skipped with a
warning. So even if the service is scaled to N replicas, only one runs the jobs
at a time — no double-emails.

The lock lives on a connection of its own, in a transaction that stays open for
the whole run (ISS-0372). A session-level lock taken on the working session is
not safe: the session gives its connection back to the pool at every commit, so
the unlock can go to another connection, where it does nothing, and the next
runs are skipped. Here there is no unlock to miss: Postgres releases the lock
when the transaction ends, also after an error, a cancelled task or a lost
connection.

A failing tick is logged and swallowed; the loop keeps running so one bad
tick (e.g. transient DB blip) doesn't kill the scheduler for the process
lifetime.
"""
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager

from sqlalchemy import text

from app.core.config import settings
from app.db.session import AsyncSessionLocal
from app.services import scheduled_jobs

log = logging.getLogger(__name__)

# Arbitrary but stable 64-bit key identifying "the VMS scheduler tick". Any
# other process taking this exact advisory lock would contend; we picked a
# value unlikely to collide with other UniOps advisory-lock users.
_ADVISORY_LOCK_KEY = 0x564D_5343_4845_4400  # "VMSCHED\0"


@asynccontextmanager
async def _run_lock(db):
    """Yield whether this run got the lock; hold it until the block ends,
    whatever `db` commits or rolls back meanwhile. Never waits."""
    async with db.bind.connect() as conn:
        got = (await conn.execute(
            text("SELECT pg_try_advisory_xact_lock(:k)"), {"k": _ADVISORY_LOCK_KEY}
        )).scalar_one()
        yield bool(got)


async def run_locked(db) -> dict | None:
    """Run the jobs once under the advisory lock and commit. Returns the
    summary, or None when another run (a tick on any replica, or a manual
    run) holds the lock. Both the background tick and the admin's
    "run now" go through here, so they can never overlap and double-send."""
    async with _run_lock(db) as got:
        if not got:
            log.warning("VMS scheduled jobs skipped: another run is still in progress")
            return None
        try:
            summary = await scheduled_jobs.run_all(db)
            await db.commit()
            return summary
        except BaseException:  # also a cancelled task: undo before the lock goes
            await db.rollback()
            raise


async def _run_tick() -> None:
    """One scheduler iteration. Guarded by an advisory lock so only one
    replica does the work."""
    async with AsyncSessionLocal() as db:
        try:
            summary = await run_locked(db)
        except Exception:
            log.exception("Scheduler tick failed")
            return
        if summary is not None and any(summary.values()):
            log.info("Scheduler tick: %s", summary)


async def _loop() -> None:
    interval = max(60, settings.SCHEDULER_INTERVAL_SECONDS)
    log.info("VMS scheduler started (interval=%ss)", interval)
    try:
        while True:
            await _run_tick()
            await asyncio.sleep(interval)
    except asyncio.CancelledError:
        log.info("VMS scheduler stopping")
        raise


def start(app) -> asyncio.Task | None:
    """Create the background task (call from lifespan startup). Returns the
    task so the caller can cancel it on shutdown, or None when disabled."""
    if not settings.SCHEDULER_ENABLED:
        log.info("VMS scheduler disabled (SCHEDULER_ENABLED=false)")
        return None
    return asyncio.create_task(_loop(), name="vms-scheduler")


async def stop(task: asyncio.Task | None) -> None:
    """Cancel + await the background task (call from lifespan shutdown)."""
    if task is None:
        return
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
