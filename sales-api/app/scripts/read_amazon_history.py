"""Reads the Amazon.ca orders since a day (read only) into Sales' history (Amazon channel, user 2026-12-17; plan §8).

Through the same path as the connection's own pass (`AmazonIntake.one`: `from_amazon` → `OrderSync.upsert`, the order
and its items kept as one AMAZON_ORDER_JSON document), by `PurchaseDate` in windows of WINDOW, **newest first** (user
2026-12-17: the recent orders show in Orders and Home first): from now back to `--from`, each window's orders newest
first too.
- every order it reads is **historical**: never sent, never chased for payment (Payment shows Settled only when an
  Amazon settlement holds it); stock as for every source (app/services/inventory/stock.py: an Amazon-shipped order
  never takes Radiant's stock, a seller-shipped one Shipped with no 945 does);
- problems are counted for the report, never raised as tasks (`ReportedProblems`); nothing is queued, nothing is
  written to Amazon;
- slow on purpose: Amazon's rate limits (getOrders about one page a minute, items 0.5 a second) are waited out, not
  failed on — about 8–9 hours for 15 000 orders. It can be stopped and started again: each window read whole is noted
  in the operations log ("amazon history", context `through_down`), and `--apply` goes on below the oldest one. The
  notes of an earlier oldest-first run (context `through`) are not resumed from (it starts from now; an order read
  twice is unchanged).

Afterwards (the documented step, printed as `next`): set the AMAZON connection's cursor to the `started_at` the run
prints (the first run's start, carried over by every resumed run), so the live pass reads every order that changed
while the history was read.

    python -m app.scripts.read_amazon_history                      # dry run: reads the newest pages, counts, writes nothing
    python -m app.scripts.read_amazon_history --apply              # needs automatic runs off and the shadow run off
    python -m app.scripts.read_amazon_history --apply --with-automatic-runs   # goes on with automatic runs on (below)

`--with-automatic-runs` (user 2026-12-18): a resumed run may go on while automatic runs are on, once the AMAZON
connection's cursor is set to the first run's `started_at`: the live pass then reads only orders changed since, and the
history reads windows below where it got to, so the two never read the same window. A first run, a cursor not set, or
the shadow run on is still refused.
    python -m app.scripts.read_amazon_history --apply --from 2024-12-19 --to 2025-06-30
"""
from __future__ import annotations

import asyncio
import collections
import os
from collections.abc import Awaitable, Callable
from datetime import date, datetime, time, timedelta, timezone
from typing import Any

from sqlalchemy import select

from app.integrations.amazon import AmazonThrottled
from app.models.config import Connection
from app.models.documents import LogEntry
from app.platform.actors import SYSTEM_ACTOR
from app.platform.clock import utc_now
from app.scripts.base import ScriptArgs, script_main
from app.scripts.import_zoho_history import ReportedProblems, refuse_unless_quiet
from app.services.config.settings import SETTINGS, SHADOW_MODE
from app.services.intake.amazon_intake import SETTLE_LAG, AmazonIntake, Stop, updated_of
from app.services.intake.intake import ConnectionSnapshot
from app.services.system import oplog

STEP = "amazon history"
FIRST_DAY = date(2024, 12, 19)    # the first Amazon.ca order
WINDOW = timedelta(days=7)        # by PurchaseDate
DRY_PAGES = 3                     # a dry run reads this many pages, no items
WAIT = 60.0                       # seconds after a 429 when Amazon names no time
ATTEMPTS = 30                     # 429s in a row on one call before the run stops (resumable)


def day_start(d: date) -> datetime:
    return datetime.combine(d, time.min, tzinfo=timezone.utc)


async def _resume_from(uow_factory, conn_id: int) -> tuple[datetime | None, datetime | None]:
    """Where an earlier newest-first run got down to (the oldest window it read whole) and when the first such run
    began; (None, None) when there is none. An earlier oldest-first run's notes (context `through`) are not resumed."""
    async with uow_factory(SYSTEM_ACTOR) as u:
        ctx = (await u.session.execute(select(LogEntry.context).where(
            LogEntry.step == STEP, LogEntry.connection_id == conn_id, LogEntry.context.has_key("through_down"))
            .order_by(LogEntry.id.desc()).limit(1))).scalar_one_or_none() or {}
    down, began = ctx.get("through_down"), ctx.get("started_at")
    return (datetime.fromisoformat(down) if down else None, datetime.fromisoformat(began) if began else None)


async def _patient(call: Callable[[], Awaitable[Any]], sleep, n: collections.Counter) -> Any:
    """`call`, waiting out Amazon's 429s (ATTEMPTS at most: then the run stops where it is, to be started again)."""
    for _ in range(ATTEMPTS):
        try:
            return await call()
        except AmazonThrottled as e:
            n["waits"] += 1
            await sleep(e.retry_after or WAIT)
        except Stop as e:
            if e.status != "throttled":
                raise
            n["waits"] += 1
            await sleep(WAIT)
    raise Stop("throttled")


async def run(uow_factory, amazon, *, apply: bool, first: date = FIRST_DAY, last: date | None = None,
              sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep, clock: Callable[[], datetime] = utc_now,
              with_automatic_runs: bool = False) -> dict[str, Any]:
    if apply and not with_automatic_runs:
        await refuse_unless_quiet(uow_factory)
    async with uow_factory(SYSTEM_ACTOR) as u:
        c = (await u.session.execute(select(Connection).where(Connection.kind == "AMAZON")
                                     .order_by(Connection.active.desc(), Connection.id).limit(1))).scalar_one()
        conn = ConnectionSnapshot.of(c)
        shadow = await SETTINGS.get(u.session, SHADOW_MODE)
    now = clock()
    bottom = day_start(first)
    top = min(day_start(last + timedelta(days=1)) if last else now, now - SETTLE_LAG)
    down, began = await _resume_from(uow_factory, conn.id) if apply else (None, None)
    if apply and with_automatic_runs:  # only beside the live pass, never over the same orders
        if shadow:
            raise SystemExit("the shadow run is on: turn it off first (nothing would be applied)")
        if down is None or began is None:
            raise SystemExit("--with-automatic-runs only goes on with an earlier run: start it with automatic runs off")
        if c.cursor_updated_at is None or c.cursor_updated_at > began:
            raise SystemExit("--with-automatic-runs needs the AMAZON connection's cursor set to the first run's started_at "
                             f"({began.isoformat()}) or earlier")
    if down is not None:  # go on below the oldest window an earlier run read whole
        top = min(top, down)
    started_at = began or now  # a resumed run keeps the first run's start: the live cursor goes there
    problems = ReportedProblems()
    intake = AmazonIntake(uow_factory=uow_factory, amazon=amazon, tasks=problems, clock=clock, pause=sleep, historical=True)
    abbrev = await intake.abbrev(conn)
    n: collections.Counter = collections.Counter()
    pages = 0
    at = top
    while at > bottom:  # newest first: each window ends where the one before began
        lo = max(at - WINDOW, bottom)
        orders: list[dict[str, Any]] = []
        token: str | None = None
        while True:
            page = await _patient(lambda t=token, a=lo, b=at: amazon.orders_page(
                conn, created_after=None if t else a, created_before=None if t else b, next_token=t), sleep, n)
            pages += 1
            orders += page.orders
            token = page.next_token
            if not token or (not apply and pages >= DRY_PAGES):
                break
        n["read"] += len(orders)
        if not apply:
            n["would_read"] += len(orders)
            if pages >= DRY_PAGES:
                break
            at = lo
            continue
        failed = 0
        for o in sorted(orders, key=lambda o: (str(o.get("PurchaseDate") or ""), updated_of(o)), reverse=True):
            intake.budget = 1 << 30  # the history is limited by Amazon's pace, not a pass's budget
            problems.current = str(o.get("AmazonOrderId") or "")
            outcome = await _patient(lambda o=o: intake.one(conn, o, abbrev, None), sleep, n)
            if outcome is None:
                failed += 1
            n[outcome or "failed"] += 1
        if failed:  # the window is not noted: the next run reads it again (an order already in is unchanged: no call)
            break
        async with uow_factory(SYSTEM_ACTOR) as u:
            await oplog.write(u.session, "INFO", STEP, f"{conn.name}: Amazon history read down to {lo.isoformat()}",
                              connection_id=conn.id, context={"through_down": lo.isoformat(), "orders": len(orders),
                                                                 "started_at": started_at.isoformat()})
            await u.commit()
        at = lo
    done = at <= bottom
    return {"connection": conn.name, "from": bottom.isoformat(), "to": top.isoformat(), "through_down": at.isoformat(),
            "done": done, "pages": pages, "started_at": started_at.isoformat(), "item_reads": intake.item_reads,
            "outcome": dict(n), "would_be_tasks": dict(problems.raised),
            "next": (f"set the AMAZON connection's cursor to {started_at.isoformat()} (Connections → Reset cursor): the "
                     "first run's start, so the live pass reads every order that changed while the history was read"
                     if done else "run it again with --apply: it goes on below through_down")}


async def main(args: ScriptArgs) -> dict[str, Any]:
    from app.core.deps import uow_factory
    from app.integrations.amazon import HttpAmazon
    first = date.fromisoformat(args.value("from")) if args.value("from") else FIRST_DAY
    last = date.fromisoformat(args.value("to")) if args.value("to") else None
    return await run(uow_factory, HttpAmazon(secret=os.environ.get), apply=args.apply, first=first, last=last,
                     with_automatic_runs=args.flag("with-automatic-runs"))


if __name__ == "__main__":
    script_main(main, takes_values=("from", "to"))
