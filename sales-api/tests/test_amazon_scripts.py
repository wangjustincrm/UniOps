"""The Amazon channel's two scripts (2026-12-17): setup_amazon (through the Configuration services, dry run first,
idempotent) and read_amazon_history (every order historical: nothing queued, no task, stock as for any source; Settled by its
settlement still; newest first; waits out a 429; resumable below the oldest window read whole)."""
from datetime import date, timedelta
from decimal import Decimal

import pytest
import sqlalchemy as sa

from app.integrations.amazon import AmazonThrottled, FakeAmazon
from app.models.config import Connection, Item, ItemPartnerCode, ItemUnit, Partner
from app.models.documents import Document
from app.models.orders import Order
from app.models.transfers import Receipt
from app.platform.actors import SYSTEM_ACTOR
from app.scripts import read_amazon_history, setup_amazon
from app.services.inventory.stock import sync
from app.services.outbound.outbound import Outbound940
from tests.test_amazon_orders import T0, amz, amz_item, amz_order  # noqa: F401 — amz is a fixture
from tests.test_orders import env  # noqa: F401 — the fixture


async def _items(env):  # noqa: F811
    async with env.factory(SYSTEM_ACTOR) as u:
        for code in ("CF0093", "CF0102", "CF0103"):
            u.session.add(Item(item_code=code, sku=f"{code}-SKU", warehouse_held=True, version=1))
            await u.session.flush()
            u.session.add(ItemUnit(item_code=code, unit="EA", factor_ea=Decimal(1), version=1))
        await u.commit()


async def test_setup_makes_the_partner_buyer_parts_and_connections_once_through_the_services(env):  # noqa: F811
    async def count(model, *where):
        async with env.factory(SYSTEM_ACTOR) as u:
            return await u.session.scalar(sa.select(sa.func.count()).select_from(model).where(*where))

    with pytest.raises(SystemExit, match="CF0093"):  # an item missing: nothing is made
        await setup_amazon.run(env.factory, apply=True)
    await _items(env)
    dry = await setup_amazon.run(env.factory, apply=False)
    assert dry["would_make"]["partner"] == ["AmazonCA"] and len(dry["would_make"]["buyer_parts"]) == 5
    assert len(dry["would_make"]["connections"]) == 2 and await count(Partner, Partner.code == "AmazonCA") == 0
    out = await setup_amazon.run(env.factory, apply=True)
    assert out["made"]["partner"] == ["AmazonCA"]
    async with env.factory(SYSTEM_ACTOR) as u:
        s = u.session
        p = (await s.execute(sa.select(Partner).where(Partner.code == "AmazonCA"))).scalar_one()
        assert (p.channel, p.settlement_mode, p.invoice_method, p.abbrev) == ("AMAZON", "MARKETPLACE", "NONE", "AMZ")
        parts = dict((await s.execute(sa.select(ItemPartnerCode.buyer_part, ItemPartnerCode.unit)
                                      .where(ItemPartnerCode.partner_code == "AmazonCA"))).all())
        assert parts["T7-7AH6-4VR4"] == "CASE" and parts["RN-60MN-OSI8"] == "EA" and len(parts) == 5
        conns = {c.kind: c for c in (await s.execute(sa.select(Connection).where(Connection.kind.like("AMAZON%")))).scalars()}
        assert set(conns) == {"AMAZON", "AMAZON_SETTLEMENT"}
        assert all(c.cursor_updated_at is None and c.can_read and not c.can_write and c.secret_name == "SALES_SECRET_AMAZON"
                   for c in conns.values())
        assert conns["AMAZON"].partner_code == "AmazonCA" and conns["AMAZON_SETTLEMENT"].partner_code is None
        assert (conns["AMAZON"].schedule_minutes, conns["AMAZON_SETTLEMENT"].schedule_minutes) == (15, 360)
    again = await setup_amazon.run(env.factory, apply=True)
    assert again["made"] == {"partner": [], "buyer_parts": [], "connections": []}
    assert again["already_there"]["partner"] == ["AmazonCA"] and len(again["already_there"]["buyer_parts"]) == 5


class _ThrottleOnce(FakeAmazon):
    """A 429 on the first items read only (the history waits it out); the windows asked for, in order."""
    hit = False

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.windows: list[tuple] = []

    async def orders_page(self, conn, *, created_after=None, created_before=None, next_token=None, **kw):
        if not next_token:
            self.windows.append((created_after, created_before))
        return await super().orders_page(conn, created_after=created_after, created_before=created_before,
                                         next_token=next_token, **kw)

    async def order_items(self, conn, order_id):
        if not self.hit:
            self.hit = True
            raise AmazonThrottled("429", retry_after=1.0)
        return await super().order_items(conn, order_id)


async def test_the_history_reads_every_order_historical_with_nothing_queued_or_raised(amz):  # noqa: F811
    e = amz.env
    fake = _ThrottleOnce()
    day = T0 - timedelta(days=30)
    fake.orders = [amz_order(1, updated=day), amz_order(2, updated=day + timedelta(days=9), status="Unshipped"),
                   amz_order(3, updated=day + timedelta(days=2), channel="MFN"),
                   {**amz_order(4, updated=day + timedelta(days=3)), "OrderStatus": "Shipped"}]
    fake.items = {o["AmazonOrderId"]: [amz_item(i, sku="UNKNOWN-SKU" if i == 4 else "RN-60MN-OSI8")]
                  for i, o in enumerate(fake.orders, 1)}
    waits: list[float] = []

    async def sleep(s):
        waits.append(s)

    # Radiant's first receipt is before them all: the "shipped without our 945" stock rule would apply if allowed
    async with e.factory(SYSTEM_ACTOR) as u:
        doc = Document(direction="IN", origin="PARTNER", system="RADIANT", kind="944_EDI", remote_name="944", size=1,
                       content=b"x", sha256="y" * 64, processing_status="Processed")
        u.session.add(doc)
        await u.session.flush()
        u.session.add(Receipt(document_id=doc.id, receipt_date=date(2024, 1, 1), applied=True))
        await u.commit()
    dry = await read_amazon_history.run(e.factory, fake, apply=False, first=day.date(), sleep=sleep, clock=lambda: T0)
    # the dry run reads the newest pages (here three empty weeks: the orders are a month old)
    assert dry["pages"] == read_amazon_history.DRY_PAGES and dry["outcome"]["would_read"] == 0
    assert fake.windows[0][1] == T0 - read_amazon_history.SETTLE_LAG and await e.q("SELECT id FROM sales_orders") == []
    fake.windows.clear()
    out = await read_amazon_history.run(e.factory, fake, apply=True, first=day.date(), sleep=sleep, clock=lambda: T0)
    assert out["done"] and out["outcome"]["created"] == 4 and out["outcome"]["waits"] >= 1 and waits
    assert out["would_be_tasks"]  # the unknown SKU's review: counted, not raised
    assert await amz.tasks() == []
    rows = await e.q("SELECT source_order_id, historical, fulfillment_status, fulfilled_by FROM sales_orders ORDER BY id")
    assert len(rows) == 4 and all(r["historical"] for r in rows)
    # newest first (user 2026-12-17): the windows go back from now to --from, and so do the orders made
    assert [r["source_order_id"][-1] for r in rows] == ["2", "4", "3", "1"]
    starts = [a for a, _ in fake.windows]
    assert starts == sorted(starts, reverse=True) and all(b == fake.windows[i - 1][0] for i, (_, b) in enumerate(fake.windows) if i)
    assert starts[-1] == read_amazon_history.day_start(day.date()) and out["done"]  # stops at --from
    await Outbound940(uow_factory=e.factory, tasks=e.tasks, sftp=None, clock=lambda: T0 + timedelta(days=30)).queue_due()
    assert await e.q("SELECT 1 FROM sales_documents WHERE kind = '940_EDI'") == []
    assert await e.q("SELECT 1 FROM sales_outbox") == []
    # stock follows the order's own facts, historical or not (as for every source): the Amazon-shipped (FBA) order,
    # Shipped with no 945, takes nothing from Radiant; the seller-shipped (MFN) one does
    mfn, fba = "702-0000000-0000003", "702-0000000-0000001"
    async with e.factory(SYSTEM_ACTOR) as u:
        await u.session.execute(sa.update(Order).where(Order.source_order_id.in_((mfn, fba))).values(fulfillment_status="Shipped"))
        await u.commit()
    # the ledger is append-only (other tests' moves stay): only what this sync wrote counts
    [before] = await e.q("SELECT coalesce(max(id), 0) AS id FROM sales_stock_moves")
    async with e.factory(SYSTEM_ACTOR) as u:
        await sync(u)
        await u.commit()

    async def moves(order):
        return await e.q("SELECT 1 FROM sales_stock_moves m JOIN sales_orders o ON o.id = m.order_id "
                         "WHERE m.source_type = 'order_line' AND o.source_order_id = :o AND m.id > :b", o=order, b=before["id"])
    assert [r["fulfilled_by"] for r in rows if r["source_order_id"] in (mfn, fba)] == [None, "AMAZON"]
    assert await moves(fba) == []
    assert len(await moves(mfn)) == 1
    assert out["next"].startswith(f"set the AMAZON connection's cursor to {out['started_at']}")
    # resumable: a second run goes on below where the first got down to (here: done) and keeps its start for the cursor
    again = await read_amazon_history.run(e.factory, fake, apply=True, first=day.date(), sleep=sleep,
                                          clock=lambda: T0 + timedelta(hours=2))
    assert again["to"] == out["through_down"] and again["started_at"] == out["started_at"]
    assert again["outcome"].get("created", 0) == 0 and again["pages"] == 0
    async with e.factory(SYSTEM_ACTOR) as u:
        assert await u.session.scalar(sa.select(sa.func.count()).select_from(Order).where(Order.historical.is_(False))) == 0


async def test_the_history_resumes_below_its_own_notes_and_not_from_an_oldest_first_run(amz):  # noqa: F811
    """A newest-first run's note (`through_down`) is where the next run goes on, keeping that run's start; an earlier
    oldest-first run's note (`through`) is not: the run starts from now."""
    from app.services.system import oplog
    e = amz.env
    day = T0 - timedelta(days=30)
    fake = _ThrottleOnce()
    fake.orders = [amz_order(1, updated=day + timedelta(days=1)), amz_order(2, updated=day + timedelta(days=20))]
    fake.items = {o["AmazonOrderId"]: [amz_item(i)] for i, o in enumerate(fake.orders, 1)}

    async def sleep(s):
        pass

    async with e.factory(SYSTEM_ACTOR) as u:
        conn_id = await u.session.scalar(sa.select(Connection.id).where(Connection.kind == "AMAZON"))
        await oplog.write(u.session, "INFO", read_amazon_history.STEP, "an oldest-first run", connection_id=conn_id,
                          context={"through": (day + timedelta(days=25)).isoformat(), "started_at": (T0 - timedelta(days=9)).isoformat()})
        await u.commit()
    assert await read_amazon_history._resume_from(e.factory, conn_id) == (None, None)  # not resumed: from now
    down, began = day + timedelta(days=10), T0 - timedelta(days=2)
    async with e.factory(SYSTEM_ACTOR) as u:
        await oplog.write(u.session, "INFO", read_amazon_history.STEP, "a newest-first run, stopped", connection_id=conn_id,
                          context={"through_down": down.isoformat(), "started_at": began.isoformat()})
        await u.commit()
    out = await read_amazon_history.run(e.factory, fake, apply=True, first=day.date(), sleep=sleep, clock=lambda: T0)
    assert out["to"] == down.isoformat() and out["started_at"] == began.isoformat() and out["done"]
    assert all(b <= down for _, b in fake.windows)
    created = [r["source_order_id"] for r in await e.q("SELECT source_order_id FROM sales_orders")]
    assert created == ["702-0000000-0000001"]  # the newer one was above the note: an earlier run's


async def test_with_automatic_runs_goes_on_only_beside_the_live_pass(amz):  # noqa: F811
    """User 2026-12-18: the history may go on with automatic runs on, but only a resumed run, and only once the AMAZON
    cursor is at (or before) the first run's start: then the live pass and the history never read the same window."""
    from app.services.config.settings import SCHEDULER_PAUSED, SETTINGS
    from app.services.system import oplog
    e = amz.env
    day = T0 - timedelta(days=30)
    fake = _ThrottleOnce()
    fake.orders = [amz_order(1, updated=day + timedelta(days=1))]
    fake.items = {o["AmazonOrderId"]: [amz_item(i)] for i, o in enumerate(fake.orders, 1)}

    async def sleep(s):
        pass

    async def go(**kw):
        return await read_amazon_history.run(e.factory, fake, apply=True, first=day.date(), sleep=sleep, clock=lambda: T0, **kw)

    async with e.factory(SYSTEM_ACTOR) as u:
        await SETTINGS.set(u.session, SCHEDULER_PAUSED, False)  # automatic runs on
        await u.commit()
    with pytest.raises(SystemExit, match="automatic runs are on"):
        await go()
    with pytest.raises(SystemExit, match="only goes on with an earlier run"):
        await go(with_automatic_runs=True)  # a first run: refused
    began = T0 - timedelta(days=2)
    async with e.factory(SYSTEM_ACTOR) as u:
        conn = await u.session.scalar(sa.select(Connection).where(Connection.kind == "AMAZON"))
        await oplog.write(u.session, "INFO", read_amazon_history.STEP, "a newest-first run, stopped", connection_id=conn.id,
                          context={"through_down": (day + timedelta(days=10)).isoformat(), "started_at": began.isoformat()})
        conn.cursor_updated_at = began + timedelta(hours=1)  # after the start: the live pass would skip what changed between
        await u.commit()
    with pytest.raises(SystemExit, match="cursor set to the first run's started_at"):
        await go(with_automatic_runs=True)
    assert await e.q("SELECT id FROM sales_orders") == []
    async with e.factory(SYSTEM_ACTOR) as u:
        (await u.session.scalar(sa.select(Connection).where(Connection.kind == "AMAZON"))).cursor_updated_at = began
        await u.commit()
    out = await go(with_automatic_runs=True)  # the admission half
    assert out["done"] and len(await e.q("SELECT id FROM sales_orders")) == 1
