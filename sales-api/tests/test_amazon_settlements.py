"""Amazon settlements (2026-12-17): the flat file V2 into the tables every gateway shares, and what Finance sees of it.

A synthetic file (made here; no real settlement is committed): one order Sales has, one it has not, a refund and a
service fee. Its lines must add up to its total (else refused). The pass lists the reports (FakeAmazon), stores and
applies each once; the order it names is linked by its amazon-order-id (ORDER_ID) and is Settled by that settlement —
a historical one too; the order not in Sales is "In the gateway, not in Sales" until it comes in, then linked."""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
import pytest_asyncio
import sqlalchemy as sa

from app.domain.amazon_settlement import SettlementFileError, parse_settlement
from app.domain.order_payment import NOT_NEEDED, NOT_SETTLED, SETTLED, payment_status
from app.models.config import Connection
from app.models.gateways import GatewaySettlement, GatewayTransaction
from app.models.orders import Order
from app.models.payment_list import PaymentRow
from app.models.settlement_list import SettlementRow
from app.platform.actors import SYSTEM_ACTOR
from app.services.intake.amazon_settlements import AmazonSettlements
from app.services.intake.intake import ConnectionSnapshot
from app.services.invoicing.print_docs import settlement_pdf
from tests.test_amazon_orders import T0, amz, amz_item, amz_order  # noqa: F401 — amz is a fixture
from tests.test_orders import env  # noqa: F401 — the fixture

COLUMNS = ("settlement-id", "settlement-start-date", "settlement-end-date", "deposit-date", "total-amount", "currency",
           "transaction-type", "order-id", "merchant-order-id", "adjustment-id", "shipment-id", "marketplace-name",
           "amount-type", "amount-description", "amount", "fulfillment-id", "posted-date", "posted-date-time", "sku",
           "quantity-purchased")
SID = "9000000001"
O1, O2 = "702-0000000-0000001", "702-0000000-0000002"
# (transaction-type, order-id, adjustment-id, shipment-id, amount-type, amount-description, amount)
LINES = [
    ("Order", O1, "", "S1", "ItemPrice", "Principal", "79.98"),
    ("Order", O1, "", "S1", "Promotion", "Principal", "-5.00"),
    ("Order", O1, "", "S1", "ItemFees", "Commission", "-12.00"),
    ("Order", O1, "", "S1", "ItemFees", "FBAPerUnitFulfillmentFee", "-10.00"),
    ("Order", O2, "", "S2", "ItemPrice", "Principal", "39.99"),
    ("Order", O2, "", "S2", "ItemFees", "Commission", "-6.00"),
    ("Refund", O1, "A1", "", "ItemPrice", "Principal", "-39.99"),
    ("Refund", O1, "A1", "", "ItemFees", "Commission", "6.00"),
    ("ServiceFee", "", "", "", "Cost of Advertising", "TransactionTotalAmount", "-29.99"),
]
TOTAL = "22.99"  # what the lines add up to


def settlement_file(total: str = TOTAL, lines=LINES) -> bytes:
    rows = ["\t".join(COLUMNS),
            "\t".join([SID, "01.12.2026 00:00:00 UTC", "15.12.2026 00:00:00 UTC", "17.12.2026 00:00:00 UTC", total, "CAD"]
                      + [""] * (len(COLUMNS) - 6))]
    for tt, oid, adj, ship, at, ad, amount in lines:
        rows.append("\t".join([SID, "", "", "", "", "", tt, oid, "", adj, ship, "Amazon.ca", at, ad, amount, "AFN",
                               "10.12.2026", "10.12.2026 15:00:00 UTC", "RN-60MN-OSI8" if oid else "", "1" if oid else ""]))
    return ("\n".join(rows) + "\n").encode()


def test_the_file_parses_and_its_figures_add_up_to_the_deposit():
    sf = parse_settlement(settlement_file())
    txs = sf.transactions()
    assert sorted(t.kind for t in txs) == ["other", "refund", "sale", "sale"]
    sale1 = next(t for t in txs if t.kind == "sale" and t.order_id == O1)
    assert (sale1.amount, sale1.fee_amount) == (Decimal("74.98"), Decimal("22.00"))  # price less promotion; fees kept
    refund = next(t for t in txs if t.kind == "refund")
    assert (refund.amount, refund.fee_amount) == (Decimal("39.99"), Decimal("-6.00"))  # the commission came back
    f = sf.figures()
    assert (f["sales_amount"], f["sales_count"], f["refund_amount"], f["refund_count"]) == (Decimal("114.97"), 2, Decimal("39.99"), 1)
    assert f["net_amount"] == Decimal(TOTAL) and f["sales_amount"] - f["refund_amount"] - f["fee_amount"] == f["net_amount"]
    assert sf.deposit == datetime(2026, 12, 17, tzinfo=timezone.utc) and "Cost of Advertising" in (sf.notes() or "")
    assert len({t.external_id for t in txs}) == 4


def test_a_file_whose_lines_do_not_add_up_is_refused():
    with pytest.raises(SettlementFileError, match="add up"):
        parse_settlement(settlement_file(total="23.00"))
    with pytest.raises(SettlementFileError):
        parse_settlement(b"order-id\tamount\n1\t2\n")  # not a settlement file


def test_the_payment_rule_in_python_settles_a_marketplace_order():
    rule = dict(draft=False, cancelled=False, settled=False, invoice_sent=False, invoice_date=None, terms=None,
                today=date(2026, 12, 17))
    assert payment_status(**rule) == NOT_SETTLED
    assert payment_status(**rule, marketplace_settled=True) == SETTLED
    assert payment_status(**rule, historical=True) == NOT_NEEDED
    assert payment_status(**rule, historical=True, marketplace_settled=True) == SETTLED  # what the settlement proves


@pytest_asyncio.fixture
async def stl(amz):  # noqa: F811
    e = amz.env
    async with e.factory(SYSTEM_ACTOR) as u:
        conn = Connection(name="Amazon settlements", kind="AMAZON_SETTLEMENT", host="sellingpartnerapi-na.amazon.com",
                          after_read="LEAVE", can_write=False, secret_name="SALES_SECRET_AMAZON",
                          cursor_updated_at=T0 - timedelta(days=20), version=1)
        u.session.add(conn)
        await u.session.flush()
        await u.commit()
    amz.fake.report_list.append({"reportId": "R1", "reportType": "GET_V2_SETTLEMENT_REPORT_DATA_FLAT_FILE_V2",
                                 "processingStatus": "DONE", "createdTime": "2026-12-09T10:00:00Z", "reportDocumentId": "D1"})
    amz.fake.documents["D1"] = settlement_file()
    intake = AmazonSettlements(uow_factory=e.factory, gateway=amz.fake, clock=lambda: T0 + timedelta(hours=1))

    async def run():
        async with e.factory(SYSTEM_ACTOR) as u:
            snap = ConnectionSnapshot.of(await u.session.get(Connection, conn.id))
        return await intake.run_pass(snap)

    async def payment(source_id):
        async with e.factory(SYSTEM_ACTOR) as u:
            return (await u.session.execute(sa.select(
                Order.payment_status_sql, Order.auto_settlement_label_sql, Order.auto_settled_on_sql, Order.auto_settlement_id_sql)
                .where(Order.source_order_id == source_id))).one()

    async def rows(model, *where):
        async with e.factory(SYSTEM_ACTOR) as u:
            return list((await u.session.execute(sa.select(model).where(*where))).scalars())

    amz.stl_run, amz.payment, amz.rows, amz.stl_conn = run, payment, rows, conn.id
    return amz


async def test_a_settlement_settles_its_orders_and_shows_in_settlements_and_payments(stl):
    stl.add(amz_order(1), [amz_item(1, qty=2, price="79.98")])
    await stl.pull()
    assert (await stl.payment(O1))[0] == NOT_SETTLED  # shipped by Amazon, its money not paid out yet: no Waiting
    r = await stl.stl_run()
    assert r.status == "ok" and r.transactions == 4 and r.cursor_after.startswith("2026-12-09T10:00:00")
    [st] = await stl.rows(GatewaySettlement)
    assert (st.gateway, st.external_id, st.state, st.net_amount, st.fee_amount) == ("AMAZON", SID, "Deposited", Decimal(TOTAL), Decimal("51.99"))
    assert {b["amount_type"] for b in st.raw["breakdown"]} >= {"ItemPrice", "ItemFees", "Cost of Advertising"}
    o1 = (await stl.order(O1))[0]
    linked = await stl.rows(GatewayTransaction, GatewayTransaction.order_id == o1.id)
    assert sorted(t.kind for t in linked) == ["refund", "sale"] and {t.match_method for t in linked} == {"ORDER_ID"}
    status, label, day, sid = await stl.payment(O1)
    assert (status, label, day, sid) == (SETTLED, f"Amazon settlement {SID}", date(2026, 12, 16), st.id)  # 17 Dec 00:00 UTC
    # Settlements: the order not in Sales is the one unmatched transaction
    [row] = await stl.rows(SettlementRow)
    assert (row.gateway, row.unmatched_count, row.matched_net, row.difference, row.issue) == (
        "Amazon", 1, Decimal("34.99"), Decimal("39.99"), "Unmatched transactions")
    # By type: on the record only, never a list field or a CSV column
    from app.services.payments.settlement_list import SettlementRowRepository, SettlementRowService
    assert "breakdown" not in SettlementRowRepository.list_fields and not hasattr(row, "breakdown")
    from tests.test_orders import OP
    async with stl.env.factory(OP) as u:
        detail = await SettlementRowService(u).detail(row.id)
    assert any(b.amount_type == "Cost of Advertising" and b.amount == Decimal("-29.99") for b in detail.breakdown)
    # Payments: Amazon's transactions with their order and no issue; the other one "not in Sales"
    pay = await stl.rows(PaymentRow, PaymentRow.method == "Amazon")
    mine = [p for p in pay if p.order_id == o1.id]
    assert sorted(p.kind for p in mine) == ["refund", "sale"] and {p.issue for p in mine} == {None}
    assert mine[0].order_ref == o1.source_reference
    [other] = [p for p in pay if p.order_id is None and p.kind == "sale"]
    assert (other.issue, other.sales_amount) == ("In the gateway, not in Sales", Decimal("39.99"))
    async with stl.env.factory(SYSTEM_ACTOR) as u:
        pdf = await settlement_pdf(u.session, row)
    assert pdf.startswith(b"%PDF")
    # the order comes into Sales later: the next pass links it (the report is not fetched again)
    stl.add(amz_order(2, updated=T0 + timedelta(minutes=10)), [amz_item(2)])
    stl.clock.now += timedelta(hours=1)
    await stl.pull()
    fetched = sum(1 for m, _ in stl.fake.calls if m == "report_document")
    r2 = await stl.stl_run()
    assert r2.matched == 1 and r2.transactions == 0  # applied once
    assert sum(1 for m, _ in stl.fake.calls if m == "report_document") == fetched
    [row] = await stl.rows(SettlementRow)
    assert (row.unmatched_count, row.difference, row.issue) == (0, Decimal("0.00"), None)
    assert (await stl.payment(O2))[0] == SETTLED


async def test_a_historical_amazon_order_is_settled_by_its_settlement_and_otherwise_not_needed(stl):
    stl.add(amz_order(1), [amz_item(1, qty=2, price="79.98")])
    stl.add(amz_order(3), [amz_item(3)])
    await stl.pull()
    async with stl.env.factory(SYSTEM_ACTOR) as u:
        await u.session.execute(sa.update(Order).values(historical=True))
        await u.commit()
    await stl.stl_run()
    assert (await stl.payment(O1))[0] == SETTLED
    assert (await stl.payment("702-0000000-0000003"))[0] == NOT_NEEDED


async def test_old_orders_without_a_settlement_are_marked_settled_and_the_mark_can_be_undone(stl):
    from app.scripts.settle_old_marketplace_orders import REFERENCE, run as settle_old
    old3, old4, new5 = (f"702-0000000-000000{i}" for i in (3, 4, 5))
    stl.add(amz_order(1), [amz_item(1, qty=2, price="79.98")])  # in the settlement
    for i in (3, 4, 5):
        stl.add(amz_order(i), [amz_item(i)])
    await stl.pull()
    async with stl.env.factory(SYSTEM_ACTOR) as u:
        day = await u.session.scalar(sa.select(Order.order_date).where(Order.source_order_id == old3))
        await u.session.execute(sa.update(Order).values(historical=True))
        await u.session.execute(sa.update(Order).where(Order.source_order_id == old4).values(fulfillment_status="Cancelled"))
        await u.session.execute(sa.update(Order).where(Order.source_order_id == new5).values(order_date=day + timedelta(days=1)))
        await u.commit()
    await stl.stl_run()
    kw = {"partner": (await stl.order(O1))[0].partner_code, "before": day + timedelta(days=1), "settled_on": day}
    dry = await settle_old(stl.env.factory, apply=False, **kw)
    assert (dry["found"], dry["settled"]) == (1, 0) and (await stl.payment(old3))[0] == NOT_NEEDED
    assert (await settle_old(stl.env.factory, apply=True, **kw))["settled"] == 1
    o3 = (await stl.order(old3))[0]
    assert (await stl.payment(old3))[0] == SETTLED and (o3.settled_on, o3.settled_reference, o3.settled_amount) == (day, REFERENCE, None)
    # its settlement's order keeps the derived one; a cancelled order and one from --before on are left
    assert (await stl.order(O1))[0].settled_on is None and (await stl.payment(O1))[1] == f"Amazon settlement {SID}"
    assert [(await stl.payment(x))[0] for x in (old4, new5)] == [NOT_NEEDED, NOT_NEEDED]
    assert (await settle_old(stl.env.factory, apply=True, **kw))["found"] == 0  # once
    from app.schemas.orders import UnsettleIn
    from app.services.orders.order_payment import unsettle_check, unsettle_run
    async with stl.env.factory(SYSTEM_ACTOR) as u:
        o = await u.session.get(Order, o3.id)
        assert await unsettle_check(u, o) is None
        await unsettle_run(u, o, UnsettleIn(reason="its settlement file came"))
        await u.commit()
    assert (await stl.payment(old3))[0] == NOT_NEEDED
    with pytest.raises(SystemExit, match="not a marketplace partner"):
        await settle_old(stl.env.factory, apply=False, **{**kw, "partner": "NOBODY"})


async def test_seller_central_files_import_the_same_way_once(stl, tmp_path):
    from app.scripts.import_amazon_settlements import run as import_files
    stl.add(amz_order(1), [amz_item(1, qty=2, price="79.98")])
    await stl.pull()
    (tmp_path / "old.txt").write_bytes(settlement_file())
    (tmp_path / "bad.txt").write_bytes(settlement_file(total="1.00"))
    dry = await import_files(stl.env.factory, [str(tmp_path)], apply=False)
    assert [s["settlement"] for s in dry["settlements"]] == [SID] and dry["refused"][0]["file"] == "bad.txt"
    assert await stl.rows(GatewaySettlement) == []
    from app.services.config.settings import SCHEDULER_PAUSED, SETTINGS
    for paused in (False, True):  # like every import: refused while automatic runs are on
        async with stl.env.factory(SYSTEM_ACTOR) as u:
            await SETTINGS.set(u.session, SCHEDULER_PAUSED, paused)
            await u.commit()
        if not paused:
            with pytest.raises(SystemExit, match="automatic runs are on"):
                await import_files(stl.env.factory, [str(tmp_path)], apply=True)
            assert await stl.rows(GatewaySettlement) == []
    out = await import_files(stl.env.factory, [str(tmp_path)], apply=True)
    assert out["settlements"][0]["changed"] is True and (await stl.payment(O1))[0] == SETTLED
    again = await import_files(stl.env.factory, [str(tmp_path / "old.txt")], apply=True)
    assert again["settlements"][0]["changed"] is False and len(await stl.rows(GatewaySettlement)) == 1
    assert len(await stl.env.q("SELECT 1 FROM sales_documents WHERE kind = 'GATEWAY_REPORT'")) == 1  # stored once


async def test_a_settlement_links_only_the_orders_of_its_own_seller_account(stl):
    """As the base matches the connection's own transactions: the orders are those of the partner(s) whose AMAZON
    connection reads the same seller account (the same secret), not any Amazon partner's."""
    stl.add(amz_order(1), [amz_item(1, qty=2, price="79.98")])
    await stl.pull()
    async with stl.env.factory(SYSTEM_ACTOR) as u:
        (await u.session.get(Connection, stl.stl_conn)).secret_name = "SALES_SECRET_AMAZON_OTHER"
        await u.commit()
    await stl.stl_run()
    [sale] = await stl.rows(GatewayTransaction, GatewayTransaction.invoice_number == O1, GatewayTransaction.kind == "sale")
    assert sale.order_id is None  # another account's settlement: AmazonCA's order is not its
    async with stl.env.factory(SYSTEM_ACTOR) as u:
        (await u.session.get(Connection, stl.stl_conn)).secret_name = "SALES_SECRET_AMAZON"
        await u.commit()
    intake = AmazonSettlements(uow_factory=stl.env.factory, gateway=stl.fake, clock=lambda: T0 + timedelta(hours=2))
    assert await intake.match(stl.stl_conn + 1) == 0  # another connection's id: none of its transactions
    assert await intake.match(stl.stl_conn) == 2  # the sale and the refund of O1
