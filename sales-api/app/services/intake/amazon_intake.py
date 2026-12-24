"""Amazon pull (Amazon channel, user 2026-12-17; docs/sales/amazon-channel-plan.md §5): one pass over one AMAZON
connection, read-only, into the same orders as Shopify's and the retailers'.

- A latched connection, one whose Read is off, or one with no cursor reads nothing (a person sets where to start).
- Windows of `LastUpdateDate`: from the cursor less OVERLAP to at most WINDOW later and never nearer to now than
  SETTLE_LAG (Amazon wants that). Every page of a window is read first, then its orders, oldest update first.
- An order whose `LastUpdateDate` is what Sales already has is unchanged: no call. Otherwise its items are read and the
  order is upserted (`from_amazon` → `OrderSync.upsert`) in a unit of its own, with the order and its items stored as
  one AMAZON_ORDER_JSON document (identical bytes once) linked to it.
- The cursor never assumes Amazon's order: a window read whole, every order committed → the window's end; a stop
  inside a window whose pages were all read → just below the earliest order not committed (never past a gap); a stop
  while its pages were being read → where it was. Never backwards.
- Amazon's rate limits: a 429 stops the pass (status `throttled`), and so does the pass's budget of pages and item reads
  (status `more_to_read`); the next pass goes on from the cursor. Item reads after the first BURST are spaced.
- A refused login latches the connection (an urgent task); any other failure raises the fetch task.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select, update

from app.domain.sources import SourceError, from_amazon
from app.domain.status import InboundFile
from app.integrations.amazon import AmazonAuthFailed, AmazonThrottled, readable
from app.models.config import Connection, Partner
from app.models.documents import Document
from app.models.orders import Order
from app.platform.actors import SYSTEM_ACTOR
from app.platform.clock import utc_now
from app.platform.pipeline import isolated
from app.services.config.settings import SETTINGS, SHADOW_MODE
from app.services.intake.intake import ConnectionSnapshot
from app.services.orders.orders import OrderSync, link_document
from app.services.system import oplog
from app.services.system.problems import AMAZON_AUTH_FAILED, AMAZON_FETCH_FAILED, problem

STEP = "amazon"
OVERLAP = timedelta(hours=1)        # each window starts an hour before the cursor: a late-indexed change is not missed
WINDOW = timedelta(days=1)
SETTLE_LAG = timedelta(minutes=3)   # Amazon: LastUpdatedBefore at least two minutes in the past
MAX_PAGES = 15                      # per pass (getOrders: about one a minute after a burst of ~20)
MAX_ITEM_READS = 200                # per pass
BURST = 20                          # item reads before they are spaced
SPACING = 2.1                       # seconds between item reads after the burst (Amazon: 0.5 a second)


@dataclass
class AmazonReport:
    windows: int = 0
    pages: int = 0
    orders: int = 0
    created: int = 0
    updated: int = 0
    unchanged: int = 0
    failed: int = 0
    item_reads: int = 0
    status: str = "ok"  # ok | read_off | cursor_not_set | latched | fetch_failed | throttled | more_to_read | not_advanced
    cursor_before: str | None = None
    cursor_after: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    @property
    def text(self) -> str:
        return f"{self.orders} orders, {self.failed} errors" + ("" if self.status == "ok" else f" ({self.status})")


def updated_of(o: dict[str, Any]) -> datetime:
    return datetime.fromisoformat(str(o["LastUpdateDate"]).replace("Z", "+00:00"))


def safe_cursor(cursor: datetime, *, pages_whole: bool, window_end: datetime, unfinished: list[datetime]) -> datetime:
    """Where the cursor may go after a window (never backwards): its end when its pages were read whole and every order
    committed; just below the earliest order left when the pages were whole; else where it was."""
    if not pages_whole:
        return cursor
    if not unfinished:
        return max(cursor, window_end)
    return max(cursor, min(unfinished) - timedelta(seconds=1))


class Stop(Exception):
    """The pass stops here (a 429, the budget, a refused login): the cursor rule decides what was read."""

    def __init__(self, status: str) -> None:
        super().__init__(status)
        self.status = status


class AmazonIntake:
    def __init__(self, *, uow_factory, amazon, tasks, clock: Callable[[], datetime] = utc_now,
                 pause: Callable[[float], Awaitable[Any]] = asyncio.sleep, historical: bool = False):
        self.uow_factory = uow_factory
        self.amazon = amazon
        self.tasks = tasks
        self.clock = clock
        self.pause = pause
        self.historical = historical  # the history script: every order historical, nothing raised (its tasks count only)
        self.budget = MAX_ITEM_READS
        self.item_reads = 0

    async def _log(self, level: str, message: str, conn, run_id, **context) -> None:
        await oplog.write_alone(self.uow_factory, level, STEP, message, run_id=run_id, connection_id=conn.id,
                                context=context or None)

    async def abbrev(self, conn: ConnectionSnapshot) -> str | None:
        """The partner's abbreviation (the Order ref's prefix); also read by read_amazon_history."""
        async with self.uow_factory(SYSTEM_ACTOR) as uow:
            partner = (await uow.session.execute(select(Partner).where(Partner.code == conn.partner_code))).scalar_one_or_none()
        return partner.abbrev if partner else None

    # ── the pass ───────────────────────────────────────────────────────────

    async def run_pass(self, conn: ConnectionSnapshot, *, run_id: int | None = None) -> AmazonReport:
        report = AmazonReport(cursor_before=conn.cursor_updated_at.isoformat() if conn.cursor_updated_at else None)
        report.cursor_after = report.cursor_before
        if conn.auth_failed_at is not None:
            report.status = "latched"
            return report
        if not conn.can_read:
            report.status = "read_off"
            return report
        if conn.cursor_updated_at is None:
            report.status = "cursor_not_set"
            return report
        abbrev = await self.abbrev(conn)
        cursor = conn.cursor_updated_at
        latest = self.clock() - SETTLE_LAG
        self.budget, self.item_reads = MAX_ITEM_READS, 0
        while cursor < latest:
            start, end = cursor - OVERLAP, min(cursor + WINDOW, latest)
            report.windows += 1
            orders, pages_whole, stop = await self._window_pages(conn, report, run_id, start, end)
            unfinished, stopped = await self.read_orders(conn, orders, abbrev, report, run_id)
            stop = stop or stopped
            moved = safe_cursor(cursor, pages_whole=pages_whole, window_end=end, unfinished=unfinished)
            if moved > cursor:
                await self._advance(conn, moved, run_id)
                cursor = moved
                report.cursor_after = moved.isoformat()
            if stop is not None:
                report.status = stop.status
                break
            if unfinished:  # failed orders: the cursor waits below them; the next pass tries them again
                report.status = "not_advanced"
                break
        report.item_reads = self.item_reads
        return report

    async def _window_pages(self, conn, report: AmazonReport, run_id, start: datetime, end: datetime):
        """Every page of one window: (orders, whether the pages were read whole, why it stopped)."""
        orders: list[dict[str, Any]] = []
        token: str | None = None
        while True:
            if report.pages >= MAX_PAGES:
                return orders, False, Stop("more_to_read")
            try:
                page = await self.amazon.orders_page(conn, updated_after=None if token else start,
                                                     updated_before=None if token else end, next_token=token)
            except AmazonThrottled:
                return orders, False, Stop("throttled")
            except AmazonAuthFailed as e:
                await self._latch(conn, str(e), run_id)
                return orders, False, Stop("latched")
            except Exception as e:  # noqa: BLE001 — one connection never stops the cycle
                why = readable(e)
                await self._log("ERROR", f"{conn.name}: reading orders failed: {why}", conn, run_id, error_type=type(e).__name__)
                await self._raise(AMAZON_FETCH_FAILED, conn.id, f"Amazon fetch failed: {conn.name}", why)
                return orders, False, Stop("fetch_failed")
            report.pages += 1
            orders += page.orders
            token = page.next_token
            if not token:
                return orders, True, None

    async def read_orders(self, conn: ConnectionSnapshot, orders: list[dict[str, Any]], abbrev: str | None,
                          report: AmazonReport, run_id) -> tuple[list[datetime], Stop | None]:
        """Each order (oldest update first) read and upserted. Returns the LastUpdateDate of every order not committed,
        and why the reading stopped (a 429, the spent budget, a refused login) — the orders after it are not read."""
        unfinished: list[datetime] = []
        stopped: Stop | None = None
        for o in sorted(orders, key=updated_of):
            if stopped is not None:
                unfinished.append(updated_of(o))
                continue
            try:
                outcome = await self.one(conn, o, abbrev, run_id)
            except Stop as s:
                stopped = s
                unfinished.append(updated_of(o))
                continue
            report.orders += 1
            if outcome is None:
                report.failed += 1
                unfinished.append(updated_of(o))
            else:
                setattr(report, outcome, getattr(report, outcome) + 1)
        return unfinished, stopped

    async def one(self, conn: ConnectionSnapshot, o: dict[str, Any], abbrev: str | None, run_id) -> str | None:
        """One order: "created" / "updated" / "unchanged", None when it failed (logged; a task unless historical)."""
        oid = str(o.get("AmazonOrderId") or "")
        when = updated_of(o)
        async with self.uow_factory(SYSTEM_ACTOR) as uow:
            had = (await uow.session.execute(select(Order.source_updated_at).where(
                Order.partner_code == conn.partner_code, Order.source_order_id == oid))).one_or_none()
        if had is not None and had[0] == when:
            return "unchanged"
        items = await self._items(conn, oid, run_id)
        result = await isolated(f"{conn.name}:order {oid}", lambda uow: self._upsert(uow, conn, o, items, abbrev),
                                uow_factory=self.uow_factory, log=self._order_failed(conn, oid, run_id))
        return result.result if result.ok else None

    async def _items(self, conn, oid: str, run_id) -> list[dict[str, Any]]:
        if self.budget <= 0:
            raise Stop("more_to_read")
        if self.item_reads >= BURST:  # after the burst, spaced (the history script lifts the budget, not this)
            await self.pause(SPACING)
        self.budget -= 1
        try:
            items = await self.amazon.order_items(conn, oid)
            self.item_reads += 1
            return items
        except AmazonThrottled as e:
            raise Stop("throttled") from e
        except AmazonAuthFailed as e:
            await self._latch(conn, str(e), run_id)
            raise Stop("latched") from e

    async def _upsert(self, uow, conn: ConnectionSnapshot, o: dict, items: list[dict], abbrev: str | None) -> str:
        src = from_amazon(o, items, partner_code=conn.partner_code, partner_abbrev=abbrev, historical=self.historical)
        existed = (await uow.session.execute(select(Order.id).where(
            Order.partner_code == src.partner_code, Order.source_order_id == src.source_order_id))).scalar_one_or_none()
        doc_id = await self._store(uow, conn, o, items)
        order = await OrderSync(uow, self.tasks).upsert(src, connection_id=conn.id, document_id=doc_id, received_at=self.clock())
        await link_document(uow.session, doc_id, order.id)
        return "updated" if existed is not None else "created"

    async def _store(self, uow, conn: ConnectionSnapshot, o: dict, items: list[dict]) -> int:
        """The order and its items as Amazon gave them (no buyer: the app has no PII role). Identical bytes once."""
        data = json.dumps({"order": o, "items": items}, ensure_ascii=False, sort_keys=True).encode()
        sha = hashlib.sha256(data).hexdigest()
        s = uow.session
        found = (await s.execute(select(Document.id).where(Document.sha256 == sha, Document.content.is_not(None))
                                 )).scalar_one_or_none()
        if found is not None:
            return found
        doc = Document(direction="IN", origin="PARTNER", system="AMAZON", connection_id=conn.id, kind="AMAZON_ORDER_JSON",
                       remote_name=f"Amazon order {o.get('AmazonOrderId')} as of {o.get('LastUpdateDate')}",
                       size=len(data), sha256=sha, content=data, processing_status=InboundFile.PROCESSED.value,
                       shadow=await SETTINGS.get(s, SHADOW_MODE))
        s.add(doc)
        await s.flush()
        return doc.id

    # ── bookkeeping ────────────────────────────────────────────────────────

    async def _advance(self, conn: ConnectionSnapshot, cursor: datetime, run_id) -> None:
        async with self.uow_factory(SYSTEM_ACTOR) as uow:
            await uow.session.execute(update(Connection).where(Connection.id == conn.id).values(cursor_updated_at=cursor))
            await oplog.write(uow.session, "INFO", STEP, f"{conn.name}: cursor advanced to {cursor.isoformat()}",
                              run_id=run_id, connection_id=conn.id)
            await uow.commit()

    def _order_failed(self, conn, oid: str, run_id):
        async def log(outcome) -> None:
            why = outcome.message if isinstance(outcome.error, SourceError) else f"{outcome.error_type}: {outcome.message}"
            await self._log("ERROR", f"{conn.name}: Amazon order {oid} failed: {why}", conn, run_id, order_id=oid)
            if not self.historical:
                await self._raise(AMAZON_FETCH_FAILED, conn.id, f"Amazon order failed: {conn.name}",
                                  f"Order {oid}: {why}. The cursor stays below it until it imports.")
        return log

    async def _raise(self, event, entity, title, description) -> None:
        async with self.uow_factory(SYSTEM_ACTOR) as uow:
            await self.tasks.raise_problem(uow.session, event, entity, problem(event, title, description))
            await uow.commit()

    async def _latch(self, conn, reason: str, run_id) -> None:
        async with self.uow_factory(SYSTEM_ACTOR, reason="amazon auth failed") as uow:
            c = await uow.session.get(Connection, conn.id, with_for_update=True)  # audited, like the Shopify latch
            c.auth_failed_at, c.auth_failed_reason = self.clock(), reason
            await oplog.write(uow.session, "ERROR", STEP, f"{conn.name}: login refused; connection latched: {reason}",
                              run_id=run_id, connection_id=conn.id)
            await self.tasks.raise_problem(uow.session, AMAZON_AUTH_FAILED, conn.id, problem(
                AMAZON_AUTH_FAILED, f"Amazon login refused: {conn.name}",
                f"{reason}. The connection is skipped until someone clears it on the Connections page.", urgent=True))
            await uow.commit()
