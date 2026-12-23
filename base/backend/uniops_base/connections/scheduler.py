"""The connections' scheduler (docs/design/connections.md §5): one job per connection, single flight per
`connection:<id>` (jobs.py), due by its own schedule (schedule.py) unless automatic runs are paused, the connection
is inactive or its login is latched. What a run did is written on the connection with a Core UPDATE: bookkeeping,
not a change a person made (no audit row, no new version: an open edit form stays valid).

A run's error is the kind's words (`ConnectionKind.readable`), never the library's or the remote server's text: that
text could carry what the server answered, or a value it should not."""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Mapping
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

from sqlalchemy import select, update

from uniops_base.actors import SYSTEM_ACTOR
from uniops_base.connections.kinds import ConnectionKind
from uniops_base.jobs import RunSummary, Schedule, ScheduledJob
from uniops_base.schedule import is_due, next_run, window_of

logger = logging.getLogger(__name__)

JOB = "connection"
LOCK_KEY = 0x434F4E4E  # "CONN"; scoped by hashtext(scope)
PREFIX = "RunFailed: "


class RunFailed(Exception):
    """A run that failed, in the kind's words."""


def snapshot(row: Any) -> SimpleNamespace:
    """The connection's columns as they were when the run began (no session held during the run)."""
    return SimpleNamespace(**{c.key: getattr(row, c.key) for c in row.__table__.columns})


class ConnectionJob(ScheduledJob):
    name = JOB
    lock_key = LOCK_KEY

    def __init__(self, conn_id: int, *, sched: ConnectionScheduler, **kw: Any) -> None:
        super().__init__(**kw)
        self.conn_id, self.sched = conn_id, sched
        self.scope = f"connection:{conn_id}"

    async def audit_label(self, session: Any) -> str:
        c = await session.get(self.sched.model, self.conn_id)
        return f"connection {c.name}" if c is not None else f"connection {self.conn_id}"

    async def due(self, session: Any, now: Any) -> bool:
        c = await session.get(self.sched.model, self.conn_id)
        if c is None or not c.active or c.auth_failed_at is not None or await self.sched.paused(session):
            return False
        return is_due(now, next_run_at=c.next_run_at, paused=c.schedule_paused, window=window_of(c))

    async def run_once(self, run: Any) -> RunSummary:
        async with self.uow_factory(SYSTEM_ACTOR) as uow:
            c = snapshot(await uow.session.get(self.sched.model, self.conn_id))
        kind = self.sched.kinds.get(c.kind)
        if kind is None:
            raise RunFailed(f"{c.kind} is not a kind of connection here")
        try:
            return await kind.run(c, run)
        except kind.auth_failed as e:
            words = kind.readable(e)
            await self.sched.latched(self.conn_id, words)
            raise RunFailed(words) from None
        except Exception as e:  # noqa: BLE001 — in words; the cause's text stays out of the run and the log
            raise RunFailed(kind.readable(e)) from None

    async def on_closed(self, run: Any) -> None:
        t = self.sched.model.__table__
        error = run.error[len(PREFIX):] if run.error and run.error.startswith(PREFIX) else run.error
        summary = (run.summary or {}).get("text") or error or None
        async with self.uow_factory(SYSTEM_ACTOR) as uow:
            minutes = (await uow.session.execute(select(t.c.schedule_minutes).where(t.c.id == self.conn_id))
                       ).scalar_one_or_none()
            if minutes is None:
                return
            await uow.session.execute(update(t).where(t.c.id == self.conn_id).values(
                last_run_at=run.finished_at, last_run_status=run.status,
                last_run_summary=str(summary)[:300] if summary else None, last_error=error,
                next_run_at=next_run(run.started_at, minutes)))
            await uow.commit()


class ConnectionScheduler:
    """Ticks every active connection's job (each when due)."""
    job_name = JOB

    def __init__(self, *, uow_factory: Callable[..., Any], run_model: type, model: type,
                 kinds: Mapping[str, ConnectionKind], registry: Any, paused_setting: Any,
                 latch: Callable[..., Any]) -> None:
        self.uow_factory, self.run_model, self.model, self.kinds = uow_factory, run_model, model, kinds
        self.registry, self.paused_setting, self._latch = registry, paused_setting, latch

    async def paused(self, session: Any) -> bool:
        return bool(await self.registry.get(session, self.paused_setting))

    async def latched(self, conn_id: int, words: str) -> None:
        async with self.uow_factory(SYSTEM_ACTOR) as uow:
            await self._latch(uow, conn_id, words)
            await uow.commit()

    def connection(self, conn_id: int) -> ConnectionJob:
        async def unused() -> Schedule:  # due by the connection's own fields (ConnectionJob.due)
            return Schedule(interval=timedelta(minutes=1))
        return ConnectionJob(conn_id, sched=self, run_model=self.run_model, uow_factory=self.uow_factory,
                             schedule=unused)

    async def active(self) -> list[int]:
        async with self.uow_factory(SYSTEM_ACTOR) as uow:
            m = self.model
            return list((await uow.session.execute(select(m.id).where(m.active.is_(True)).order_by(m.name))).scalars())

    async def tick(self) -> list[Any]:
        runs = [await self.connection(cid).tick() for cid in await self.active()]
        return [r for r in runs if r is not None]

    async def loop(self, stop: asyncio.Event, tick_seconds: float = 30.0) -> None:
        """Ticks until `stop` is set; one failing tick never ends the loop."""
        while not stop.is_set():
            try:
                await self.tick()
            except Exception:  # noqa: BLE001 — a job never raises; belt and braces
                logger.exception("connections: a tick failed")
            try:
                await asyncio.wait_for(stop.wait(), timeout=tick_seconds)
            except TimeoutError:
                pass


__all__ = ["JOB", "LOCK_KEY", "ConnectionJob", "ConnectionScheduler", "RunFailed", "snapshot"]
