"""The Amazon channel's orders (2026-12-17): Amazon.ca orders come into Orders like Shopify's (FakeAmazon, no network).

The two that must hold: an Amazon (FBA) order NEVER queues a 940, and the stock rule "Shipped without our 945 → out of
Radiant" never applies to it. Also: the mapping on a real shape, the item partner code and its unit (case of 6 = 6 EA),
an unknown SKU → Review, Canceled → Cancelled, Shipped → Shipped/Completed "Shipped by Amazon" with nothing raised,
the cursor on unsorted pages, a 429 mid-pass and resuming, the latch on a refused login."""
import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
import pytest_asyncio
import sqlalchemy as sa

from app.domain.order_rules import facts_of, qualifies, send_940_action
from app.domain.order_status import COMPLETED, WAITING_945, display, status_detail
from app.domain.sources import from_amazon
from app.domain.status import Fulfillment as F
from app.integrations.amazon import AmazonAuthFailed, FakeAmazon
from app.models.config import Connection, ItemPartnerCode, Partner
from app.models.documents import Document
from app.models.orders import Order
from app.models.transfers import Receipt
from app.platform.actors import SYSTEM_ACTOR
from app.services.intake.amazon_intake import AmazonIntake, safe_cursor
from app.services.intake.intake import ConnectionSnapshot
from app.services.inventory.stock import sync
from app.services.orders.order_views import detail_facts, status_facts
from app.services.outbound.outbound import Outbound940, eligible_clause
from tests.test_orders import env  # noqa: F401 — the fixture

T0 = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
REAL = json.loads((Path(__file__).parent / "fixtures" / "amazon_order_real_shape.json").read_text())
SKUS = {"RN-60MN-OSI8": ("CF0092", "EA"), "T7-7AH6-4VR4": ("CF0092", "CASE")}


def _t(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def amz_order(n: int, *, updated: datetime = T0, status: str = "Shipped", channel: str = "AFN", total: str | None = "39.99",
              city: str = "Testville") -> dict:
    o = {"AmazonOrderId": f"702-0000000-{n:07d}", "PurchaseDate": _t(updated - timedelta(hours=5)), "LastUpdateDate": _t(updated),
         "OrderStatus": status, "FulfillmentChannel": channel, "SalesChannel": "Amazon.ca", "OrderType": "StandardOrder",
         "ShipServiceLevel": "Expedited", "MarketplaceId": "A2EUQ1WTGCTBG2",
         "ShippingAddress": {"City": city, "PostalCode": "A1A 1A1", "StateOrRegion": "ON", "CountryCode": "CA"}}
    if total is not None:
        o["OrderTotal"] = {"CurrencyCode": "CAD", "Amount": total}
    return o


def amz_item(n: int, sku: str = "RN-60MN-OSI8", qty: int = 1, price: str = "39.99", shipped: int | None = None,
             promo: str = "0.00") -> dict:
    return {"OrderItemId": str(10_000_000 + n), "SellerSKU": sku, "ASIN": "B0TESTASIN", "Title": "Niuriss 700g",
            "QuantityOrdered": qty, "QuantityShipped": qty if shipped is None else shipped,
            "ItemPrice": {"CurrencyCode": "CAD", "Amount": price}, "ItemTax": {"CurrencyCode": "CAD", "Amount": "0.00"},
            "PromotionDiscount": {"CurrencyCode": "CAD", "Amount": promo}}


async def _nothing(_s):
    return None


@pytest_asyncio.fixture
async def amz(env):  # noqa: F811
    async with env.factory(SYSTEM_ACTOR) as u:
        s = u.session
        s.add(Partner(code="AmazonCA", name="Amazon CA", abbrev="AMZ", channel="AMAZON", settlement_mode="MARKETPLACE",
                      sending_mode="AUTOMATIC", delay_minutes=0, invoice_method="NONE", dc_routing_required=False, version=1))
        await s.flush()
        for part, (item, unit) in SKUS.items():
            s.add(ItemPartnerCode(partner_code="AmazonCA", buyer_part=part, item_code=item, unit=unit, version=1))
        conn = Connection(name="Amazon CA", kind="AMAZON", host="sellingpartnerapi-na.amazon.com", after_read="LEAVE",
                          can_write=False, secret_name="SALES_SECRET_AMAZON", partner_code="AmazonCA",
                          cursor_updated_at=T0 - timedelta(hours=6), version=1)
        s.add(conn)
        await s.flush()
        await u.commit()
    fake = FakeAmazon()
    clock = SimpleNamespace(now=T0 + timedelta(hours=1))
    intake = AmazonIntake(uow_factory=env.factory, amazon=fake, tasks=env.tasks, clock=lambda: clock.now, pause=_nothing)

    async def snap():
        async with env.factory(SYSTEM_ACTOR) as u:
            return ConnectionSnapshot.of(await u.session.get(Connection, conn.id))

    async def pull():
        return await intake.run_pass(await snap())

    def add(o, items):
        fake.orders.append(o)
        fake.items[o["AmazonOrderId"]] = items

    async def tasks():
        return await env.q("SELECT title FROM tasks ORDER BY id")

    return SimpleNamespace(env=env, fake=fake, clock=clock, intake=intake, snap=snap, pull=pull, add=add, conn_id=conn.id,
                           tasks=tasks, order=env.order)


# ── mapping ──────────────────────────────────────────────────────────────

def test_from_amazon_reads_the_real_shape():
    src = from_amazon(REAL["order"], REAL["items"], partner_code="AmazonCA", partner_abbrev="AMZ")
    h = src.header
    assert (src.source_type, src.source_order_id, src.source_order_number) == ("AMAZON", "702-0000000-0000001", "702-0000000-0000001")
    assert h["fulfilled_by"] == "AMAZON" and h["source_cancelled_at"] is None and h["historical"] is False
    assert h["ship_to"] == {"city": "Testville", "province": "ON", "zip": "A1A 1A1", "country": "CA"}
    assert h["contact"] == {} and h["currency"] == "CAD" and h["total"] == Decimal("39.99")
    assert h["subtotal"] == Decimal("236.82") - Decimal("23.68") and h["discount"] == Decimal("23.68")
    assert h["order_date"] == date(2024, 12, 19)  # 06:41 UTC is the 19th in Toronto too
    [ln] = src.lines
    assert ln.quantity == 6 and ln.unit is None and ln.unit_price == Decimal("39.47")  # ItemPrice is the line's total
    assert ln.identifiers["buyer_part"] == "RN-60MN-OSI8" and ln.identifiers["quantity_shipped"] == 6
    cancelled = from_amazon(REAL["cancelled"], [], partner_code="AmazonCA", partner_abbrev="AMZ")
    assert cancelled.header["total"] is None and cancelled.header["source_cancelled_at"] is not None
    mfn = from_amazon({**REAL["order"], "FulfillmentChannel": "MFN"}, REAL["items"], partner_code="AmazonCA", partner_abbrev="AMZ")
    assert mfn.header["fulfilled_by"] is None  # the seller ships it: the 940 way


# ── the order pipeline ───────────────────────────────────────────────────

async def test_an_amazon_order_comes_in_as_shipped_by_amazon_and_completes_with_nothing_raised(amz):
    amz.add(amz_order(1, status="Unshipped"), [amz_item(1, qty=2, price="79.98", shipped=0)])
    r = await amz.pull()
    assert (r.status, r.created) == ("ok", 1)
    o, [ln] = await amz.order("702-0000000-0000001")
    assert (o.source_type, o.fulfilled_by, o.fulfillment_status, o.invoice_status) == ("AMAZON", "AMAZON", "Pending", "Not Required")
    assert o.source_reference == "AMZ-702-0000000-0000001" and o.review_reason is None  # no street address needed
    assert (ln.item_code, ln.order_unit, ln.qty_ea, ln.unit_price) == ("CF0092", "EA", 2, Decimal("39.99"))
    d = display(status_facts(o))
    assert d.order_status == WAITING_945 and status_detail(d, status_facts(o), detail_facts(o))[0] == "Amazon ships it"
    # Amazon ships it: the next read moves it to Shipped, lines shipped, Completed — no task, no 940, no 945.
    amz.fake.orders[0] = amz_order(1, updated=T0 + timedelta(minutes=30))
    amz.fake.items["702-0000000-0000001"] = [amz_item(1, qty=2, price="79.98")]
    amz.clock.now += timedelta(hours=1)
    assert (await amz.pull()).updated == 1
    o, [ln] = await amz.order("702-0000000-0000001")
    assert o.fulfillment_status == "Shipped" and ln.shipped_ea == 2 and ln.line_status == "Shipped"
    d = display(status_facts(o))
    assert d.order_status == COMPLETED and status_detail(d, status_facts(o), detail_facts(o))[0] == "Shipped by Amazon"
    assert await amz.tasks() == []
    assert await amz.env.q("SELECT 1 FROM sales_documents WHERE kind IN ('940_EDI', '945_EDI')") == []
    docs = await amz.env.q("SELECT kind, system FROM sales_documents ORDER BY id")
    assert {(d["kind"], d["system"]) for d in docs} == {("AMAZON_ORDER_JSON", "AMAZON")}


async def test_the_case_of_six_listing_is_six_ea_and_an_unknown_sku_goes_to_review(amz):
    amz.add(amz_order(2), [amz_item(2, sku="T7-7AH6-4VR4", qty=1, price="209.82")])
    amz.add(amz_order(3, updated=T0 + timedelta(minutes=1)), [amz_item(3, sku="ZZ-NOT-KNOWN")])
    await amz.pull()
    o, [ln] = await amz.order("702-0000000-0000002")
    assert (ln.order_unit, ln.factor_ea, ln.qty_ea) == ("CASE", Decimal(6), 6) and o.fulfillment_status == "Shipped"
    o, [ln] = await amz.order("702-0000000-0000003")
    assert o.fulfillment_status == "Review" and "item not in the Item Master" in o.review_reason
    assert "buyer_part=ZZ-NOT-KNOWN" in o.review_reason
    assert [t["title"] for t in await amz.tasks()] == [f"Order {o.label} needs review"]


async def test_a_cancelled_amazon_order_is_cancelled(amz):
    amz.add(amz_order(4, status="Canceled", total=None), [amz_item(4, qty=0, shipped=0)])
    await amz.pull()
    o, _ = await amz.order("702-0000000-0000004")
    assert o.fulfillment_status == "Cancelled" and o.source_cancelled_at is not None


# ── must-have 1: never a 940 ─────────────────────────────────────────────

async def test_an_amazon_order_never_queues_a_940(amz):
    amz.add(amz_order(5, status="Unshipped"), [amz_item(5, shipped=0)])
    await amz.pull()
    o, _ = await amz.order("702-0000000-0000005")
    assert o.fulfillment_status == "Pending" and o.historical is False
    far = T0 + timedelta(days=30)
    async with amz.env.factory(SYSTEM_ACTOR) as u:
        partner = (await u.session.execute(sa.select(Partner).where(Partner.code == "AmazonCA"))).scalar_one()
        order = await u.session.get(Order, o.id)
        assert qualifies(*facts_of(order, partner), far) == (False, "shipped by the marketplace, not by our warehouse")
        found = (await u.session.execute(sa.select(Order.id).join(Partner, Partner.code == Order.partner_code)
                                         .where(eligible_clause(far)))).scalars().all()
        assert o.id not in found
    assert send_940_action("Pending", source_type="AMAZON", historical=False, has_945=False, fulfilled_by="AMAZON") is None
    out = Outbound940(uow_factory=amz.env.factory, tasks=amz.env.tasks, sftp=None, clock=lambda: far)
    await out.queue_due()
    assert await amz.env.q("SELECT 1 FROM sales_documents WHERE kind = '940_EDI'") == []
    assert await amz.env.q("SELECT 1 FROM sales_outbox") == []


# ── must-have 2: no Radiant stock move ───────────────────────────────────

async def test_a_shipped_amazon_order_never_takes_stock_out_of_radiant(amz):
    async with amz.env.factory(SYSTEM_ACTOR) as u:  # Radiant's first receipt: the rule starts there
        doc = Document(direction="IN", origin="PARTNER", system="RADIANT", kind="944_EDI", remote_name="944", size=1, content=b"x",
                       sha256="x" * 64, processing_status="Processed")
        u.session.add(doc)
        await u.session.flush()
        u.session.add(Receipt(document_id=doc.id, receipt_date=date(2026, 1, 1), applied=True))
        await u.session.commit()
    amz.add(amz_order(6), [amz_item(6, qty=3, price="119.97")])
    await amz.pull()
    o, _ = await amz.order("702-0000000-0000006")
    assert o.fulfillment_status == "Shipped"
    async with amz.env.factory(SYSTEM_ACTOR) as u:
        await sync(u)
        await u.commit()
    assert await amz.env.q("SELECT 1 FROM sales_stock_moves WHERE order_id = :o", o=o.id) == []
    # the rule itself still applies to an order of ours shipped with no 945
    async with amz.env.factory(SYSTEM_ACTOR) as u:
        await u.session.execute(sa.update(Order).where(Order.id == o.id).values(fulfilled_by=None))
        await u.commit()
    async with amz.env.factory(SYSTEM_ACTOR) as u:
        await sync(u)
        await u.commit()
    assert len(await amz.env.q("SELECT 1 FROM sales_stock_moves WHERE order_id = :o AND source_type = 'order_line'",
                               o=o.id)) == 1


# ── the cursor, throttling, the latch ────────────────────────────────────

def test_the_cursor_moves_only_as_far_as_proven():
    c, end = T0, T0 + timedelta(days=1)
    assert safe_cursor(c, pages_whole=True, window_end=end, unfinished=[]) == end
    assert safe_cursor(c, pages_whole=True, window_end=end, unfinished=[T0 + timedelta(hours=5), T0 + timedelta(hours=2)]) \
        == T0 + timedelta(hours=2) - timedelta(seconds=1)
    assert safe_cursor(c, pages_whole=False, window_end=end, unfinished=[]) == c  # a page not read: nothing is proven
    assert safe_cursor(c, pages_whole=True, window_end=end, unfinished=[T0 - timedelta(hours=1)]) == c  # never backwards


async def test_an_unsorted_page_and_a_429_mid_pass_leave_the_cursor_below_the_gap_and_the_next_pass_goes_on(amz):
    amz.fake.page_size = 2
    times = [T0 - timedelta(hours=h) for h in (1, 4, 2, 3)]  # not in LastUpdateDate order, as Amazon may give them
    for i, t in enumerate(times, start=10):
        amz.add(amz_order(i, updated=t), [amz_item(i)])
    amz.fake.throttle = {"order_items": 2}  # the third item read is refused (429)
    r = await amz.pull()
    assert r.status == "throttled" and r.created == 2
    # oldest first: the -4h and -3h orders are in; the -2h one is the gap → the cursor stops just below it
    assert (await amz.snap()).cursor_updated_at == T0 - timedelta(hours=2) - timedelta(seconds=1)
    amz.fake.throttle = {}
    r = await amz.pull()
    assert r.status == "ok" and r.created == 2 and r.unchanged >= 0
    assert len(await amz.env.q("SELECT 1 FROM sales_orders WHERE source_type = 'AMAZON'")) == 4
    assert (await amz.snap()).cursor_updated_at == amz.clock.now - timedelta(minutes=3)


async def test_a_429_while_reading_pages_moves_nothing(amz):
    amz.fake.page_size = 1
    for i in (20, 21):
        amz.add(amz_order(i, updated=T0 - timedelta(hours=1)), [amz_item(i)])
    amz.fake.throttle = {"orders_page": 1}
    before = (await amz.snap()).cursor_updated_at
    r = await amz.pull()
    assert r.status == "throttled" and (await amz.snap()).cursor_updated_at == before


async def test_a_refused_login_latches_the_connection(amz):
    amz.fake.fail = {"orders_page": AmazonAuthFailed("Login with Amazon refused the credentials (invalid_grant)")}
    r = await amz.pull()
    assert r.status == "latched"
    snap = await amz.snap()
    assert snap.auth_failed_at is not None
    assert [t["title"] for t in await amz.tasks()] == ["Amazon login refused: Amazon CA"]
    assert (await amz.pull()).status == "latched"  # skipped until someone clears it


async def test_an_unchanged_order_costs_no_call(amz):
    amz.add(amz_order(30, updated=T0 - timedelta(hours=1)), [amz_item(30)])
    await amz.pull()
    async with amz.env.factory(SYSTEM_ACTOR) as u:  # read again from before it
        await u.session.execute(sa.update(Connection).where(Connection.id == amz.conn_id)
                                .values(cursor_updated_at=T0 - timedelta(hours=6)))
        await u.commit()
    amz.fake.calls.clear()
    r = await amz.pull()
    assert r.unchanged == 1 and not [c for c in amz.fake.calls if c[0] == "order_items"]


@pytest.mark.parametrize("status", ["Pending", "Unshipped", "PartiallyShipped"])
async def test_not_shipped_yet_stays_pending(amz, status):
    amz.add(amz_order(40, status=status), [amz_item(40, qty=2, shipped=1 if status == "PartiallyShipped" else 0)])
    await amz.pull()
    o, _ = await amz.order("702-0000000-0000040")
    assert o.fulfillment_status == F.PENDING.value


@pytest.mark.parametrize(("kind", "path", "params", "seen"), [
    ("AMAZON", "/orders/v0/orders", {"MaxResultsPerPage": "1"}, "orders_seen"),
    ("AMAZON_SETTLEMENT", "/reports/2021-06-30/reports",
     {"reportTypes": "GET_V2_SETTLEMENT_REPORT_DATA_FLAT_FILE_V2", "pageSize": "1"}, "reports_seen"),
])
async def test_the_connection_test_reads_one_of_what_the_connection_reads(kind, path, params, seen):
    """Orders: one order (getOrders). Settlements: one settlement report listed — a read-only GET, nothing requested."""
    import httpx

    from app.integrations.amazon import HttpAmazon
    calls: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.url.host == "api.amazon.com":
            return httpx.Response(200, json={"access_token": "t", "expires_in": 3600})
        return httpx.Response(200, json={"payload": {"Orders": [{}]}, "reports": [{}]})

    client = HttpAmazon(secret=lambda n: "x", transport=httpx.MockTransport(answer))
    conn = SimpleNamespace(kind=kind, host="sellingpartnerapi-na.amazon.com", secret_name="SALES_SECRET_AMAZON", id=1)
    info = await client.test(conn)
    assert info[seen] == 1 and info["login"] == "accepted"
    [api] = [r for r in calls if r.url.host != "api.amazon.com"]
    assert (api.method, api.url.path) == ("GET", path)
    assert {k: api.url.params[k] for k in params} == params
