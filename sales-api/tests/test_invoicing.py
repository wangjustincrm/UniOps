"""P6: delivery confirmation and invoices (FR-OB-19, 30 … 35; AC-OB-40 … 45).
P5's fixture (writes ON) with the guarded SFTP and email gateways around
in-memory fakes: a put lands in the fake store, an email in the fake outbox —
only when the guard lets it through."""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest
import pytest_asyncio
import sqlalchemy as sa

from app.container import build_container
from app.domain.status import Fulfillment as F
from app.integrations.email import FakeEmail
from app.models.config import Partner
from app.models.orders import Order
from app.models.records import AuditRecord, OutboxRecord
from app.platform.actors import SYSTEM_ACTOR
from app.platform.audit import AuditTrail
from app.platform.authorization import PermissionDenied
from app.platform.errors import BusinessError
from app.platform.outbox import Outbox, OutboxWorker
from app.platform.uow import UnitOfWorkFactory
from app.services.invoicing.invoice_views import InvoiceService
from app.services.invoicing.invoicing import SEND_INVOICE, Invoicing
from app.services.config.settings import INVOICE_CONNECTION_ID, SETTINGS, SHADOW_MODE
from app.schemas.invoices import ConfirmIn, DeliveredLine, InvoiceEdit, ReleaseIn, ReturnIn
from tests import acting
from tests.test_orders import OP, env, po, run_850  # noqa: F401 — env is a fixture (p4_edi needs it)
from tests.test_outbound import edi as p4_edi  # noqa: F401 — a fixture
from tests.test_shipments import store_945, x945
from app.services.outbound.shipments import Shipments

NOV5 = datetime(2026, 11, 5, 17, 0, tzinfo=timezone.utc)  # 12:00 in Toronto, the 850's requested date


@pytest_asyncio.fixture
async def p6(p4_edi):  # noqa: F811 — the P4 fixture, extended
    edi = p4_edi
    mail, refused = FakeEmail(), []

    async def sink(r):
        refused.append(r)
    gw = build_container(edi.settings, real_sftp=lambda: edi.store, real_email=lambda: mail,
                         real_shopify=lambda: edi.env.shop, refusal_sink=sink)
    clock = SimpleNamespace(now=NOV5)
    inv = Invoicing(uow_factory=edi.env.factory, tasks=edi.env.tasks, sftp=gw.sftp, email=gw.email, clock=lambda: clock.now)
    ships = Shipments(uow_factory=edi.env.factory, tasks=edi.env.tasks, shopify=gw.shopify, outbound=edi.out,
                      clock=lambda: clock.now)
    worker = OutboxWorker(Outbox(OutboxRecord), {SEND_INVOICE: inv.outbox_kind()}, edi.env.factory)
    async with edi.env.factory(SYSTEM_ACTOR) as u:
        await SETTINGS.set(u.session, INVOICE_CONNECTION_ID, edi.conn_id)  # the fake store stands in for TrueCommerce
        await u.commit()
    return SimpleNamespace(edi=edi, inv=inv, ships=ships, worker=worker, mail=mail, refused=refused, clock=clock,
                           q=edi.env.q, factory=edi.env.factory, store=edi.store)


async def shipped_850(t, number="PO-1", partner="LBL", qty=10, shipped=None, extra=None, price="50"):
    """An 850 order, 940 accepted, a 945 shipping `shipped` EA (default all)."""
    await run_850(t.edi.env, {"PurchaseOrder": [po(partner, number, [
        {"Line": 1, "BuyerPart": {"LBL": "L-555", "SOB": "S-777", "WMT": "W-999"}[partner], "Quantity": qty, "UOM": "CA",
         "UnitPrice": price}],
        ship_to_gln="0012345000011") | (extra or {})]})
    o, _ = await t.edi.env.order(number)
    async with t.factory(SYSTEM_ACTOR) as u:
        (await u.session.get(Order, o.id)).fulfillment_status = F.ACCEPTED_940.value
        await u.commit()
    ea = qty * 6 if shipped is None else shipped
    await store_945(t, x945(f"{o.order_number:09d}", ["LX*1", f"W12*CP*{qty * 6}*{ea}*0*EA**VN*CF0092", "N9*LT*LOT-1"],
                            header=["DTM*011*20261102"], ctl=f"{900000000 + o.id}"), f"945-{number}.edi")
    await t.ships.process_945s()
    return o


async def inv_status(t, oid):
    return (await t.q("SELECT invoice_status FROM sales_orders WHERE id = :i", i=oid))[0]["invoice_status"]


async def tasks(t, type_):
    return [r["description"] for r in await t.q("SELECT description FROM tasks WHERE type = :t", t=f"sales_{type_}")]


async def order_version(u, id: int) -> int:
    """The order's version now (what a page opened now would send)."""
    return (await u.session.execute(sa.text("SELECT version FROM sales_orders WHERE id = :i"), {"i": id})).scalar_one()


async def confirm(t, oid, *, when=date(2026, 11, 5), lines=None):
    async with t.factory(OP) as u:
        out = await InvoiceService(u).confirm(t.inv, ConfirmIn(order_id=oid, version=await order_version(u, oid), confirmed_date=when, lines=lines or []))
        await u.commit()
        return out


async def send(t, invoice_id):
    """As the page does: a sent one again, with why."""
    async with t.factory(OP) as u:
        d = await InvoiceService(u).detail(invoice_id)
        again = d.status == "Sent"
        out = await acting.send_invoice(u, t.inv, invoice_id, d.version, again=again, reason="lost in the mail" if again else None)
        await u.commit()
        return out


# ── the worklist (FR-OB-31, AC-OB-41 / 43) ───────────────────────────────────

async def test_ac41_shipped_and_the_requested_date_reached_both_needed(p6):
    early = await shipped_850(p6, "PO-1")
    await run_850(p6.edi.env, {"PurchaseOrder": [po("LBL", "PO-2", [{"Line": 1, "BuyerPart": "L-555", "Quantity": 1, "UOM": "CA"}])]})
    unshipped, _ = await p6.edi.env.order("PO-2")
    p6.clock.now = NOV5 - timedelta(days=2)
    await p6.inv.advance()
    assert await inv_status(p6, early.id) == "Awaiting Requested Date"   # shipped, before its date
    p6.clock.now = NOV5
    r = await p6.inv.advance()
    assert r.waiting == 1 and await inv_status(p6, early.id) == "Waiting for Delivery Confirmation"
    assert await inv_status(p6, unshipped.id) == "Pending"                  # past its date, not shipped


async def test_walmart_uses_do_not_deliver_after(p6):
    o = await shipped_850(p6, "W-2", partner="WMT", extra={"DoNotDeliverAfter": "2026-11-20"})
    async with p6.factory(SYSTEM_ACTOR) as u:
        (await u.session.get(Order, o.id)).requested_delivery_date = date(2026, 11, 1)
        await u.commit()
    await p6.inv.advance()
    assert await inv_status(p6, o.id) == "Awaiting Requested Date"
    p6.clock.now = datetime(2026, 11, 20, 17, tzinfo=timezone.utc)
    await p6.inv.advance()
    assert await inv_status(p6, o.id) == "Waiting for Delivery Confirmation"


async def test_ac43_unconfirmed_for_30_days_stays_and_nothing_escalates(p6):
    o = await shipped_850(p6)
    await p6.inv.advance()
    p6.clock.now = NOV5 + timedelta(days=31)
    await p6.inv.advance()
    assert await inv_status(p6, o.id) == "Waiting for Delivery Confirmation"
    assert await p6.q("SELECT 1 FROM tasks WHERE type LIKE 'sales_invoice%'") == []


async def confirm_many(t, *ids, date_=None, send=False, uow=None):
    """The bulk confirmation: the record action, by the versions seen now."""
    from app.platform.bulk_actions import ActionIn, run_action
    from app.services.orders.order_actions import ORDER_ACTIONS
    async with t.factory(OP) as u:
        seen = {i: (await u.session.execute(sa.text("SELECT version FROM sales_orders WHERE id = :i"), {"i": i})).scalar_one_or_none() or 1 for i in ids}
        out = await run_action(u, ORDER_ACTIONS, "confirm_delivery", ActionIn(ids=seen, input={"confirmed_date": date_, "send": send}),
                               SimpleNamespace(invoicing=t.inv))
        events = [e.entity_id for e in u.events.drain() if getattr(e, "machine", "") == "test"]
        dispatched = {e.entity_id for e in u.events.dispatched}
        await u.commit()
    if uow is not None:
        uow.update(events=events, dispatched=dispatched)
    return out.results


# ── confirmation and the invoice (AC-OB-42, FR-OB-30, 35) ────────────────────

async def test_ac42_nothing_without_a_confirmation_and_the_invoice_states_what_was_delivered(p6):
    o = await shipped_850(p6)
    await p6.inv.advance()
    assert await p6.q("SELECT 1 FROM sales_invoices") == []
    [line] = await p6.q("SELECT id FROM sales_order_lines WHERE order_id = :o", o=o.id)
    out = await confirm(p6, o.id, lines=[DeliveredLine(order_line_id=line["id"], delivered_qty=54)])
    assert (out.invoice_number, out.invoice_date, out.status) == (f"IN-{o.order_number}", date(2026, 11, 5), "Ready")
    [ln] = out.lines
    assert (ln.qty, ln.uom, ln.unit_price, ln.amount) == (9, "CA", Decimal("50.00000"), Decimal("450.00"))  # 54 of 60 EA
    assert out.total == Decimal("450.00")


async def test_a_part_case_is_never_invoiced_silently_short(p6):
    o = await shipped_850(p6, shipped=58)
    await p6.inv.advance()
    out = await confirm(p6, o.id)
    assert out.status == "Blocked" and out.lines[0].qty == 9
    [t] = await tasks(p6, "invoice_hold")
    assert "58 EA is not a whole number of cases of 6" in t
    with pytest.raises(BusinessError):
        await send(p6, out.id)
    async with p6.factory(OP) as u:
        await InvoiceService(u).release(p6.inv, ReleaseIn(order_id=o.id, version=await order_version(u, o.id), reason="customer accepts 9 cases"))
        await u.commit()
    assert await inv_status(p6, o.id) == "Ready"


async def test_bulk_confirmation_takes_the_shipped_quantity_and_one_failure_stops_nothing(p6):
    a = await shipped_850(p6, "PO-1")
    b = await shipped_850(p6, "PO-3")
    await p6.inv.advance()
    res = await confirm_many(p6, a.id, 999999, b.id, date_="2026-11-05")
    assert [(r.id, r.status) for r in res] == [(a.id, "done"), (999999, "failed"), (b.id, "done")]
    assert await inv_status(p6, a.id) == await inv_status(p6, b.id) == "Ready"


async def test_an_order_that_fails_in_bulk_leaves_no_event_behind(p6, monkeypatch):
    """Review 2026-11-24 (the 965b7923 bug, here): what a failed order raised before it failed must not be dispatched."""
    from app.platform.errors import BusinessError
    from app.platform.events import StatusChanged
    a, b = await shipped_850(p6, "PO-1"), await shipped_850(p6, "PO-3")
    await p6.inv.advance()
    real = p6.inv.confirm

    async def confirm_then_fail(uow, oid, **kw):
        out = await real(uow, oid, **kw)
        uow.events.raise_(StatusChanged(actor=uow.actor, machine="test", entity="order", entity_id=oid, old="a", new="b"))
        if oid == a.id:
            raise BusinessError("test.refused", "refused after its writes")
        return out
    monkeypatch.setattr(p6.inv, "confirm", confirm_then_fail)
    kept: dict = {}
    res = await confirm_many(p6, a.id, b.id, date_="2026-11-05", uow=kept)
    assert [r.status for r in res] == ["failed", "done"] and kept["events"] == [b.id] and a.id not in kept["dispatched"]
    assert await inv_status(p6, a.id) != "Ready" and await inv_status(p6, b.id) == "Ready"


async def test_with_no_date_each_order_takes_its_due_date(p6):
    o = await shipped_850(p6, "PO-1")
    await p6.inv.advance()
    [row] = await p6.q("SELECT requested_delivery_date d FROM sales_orders WHERE id = :i", i=o.id)
    assert row["d"] is not None
    [res] = await confirm_many(p6, o.id)
    assert (res.status, res.note) == ("done", None) and await inv_status(p6, o.id) == "Ready"
    [inv] = await p6.q("SELECT invoice_date d FROM sales_invoices WHERE order_id = :i", i=o.id)
    assert inv["d"] == row["d"]


async def test_confirm_and_send_queues_the_invoice_once(p6):
    o = await shipped_850(p6, "PO-1")
    await p6.inv.advance()
    async with p6.factory(OP) as u:
        await InvoiceService(u).confirm(p6.inv, ConfirmIn(order_id=o.id, version=await order_version(u, o.id), confirmed_date=date(2026, 11, 5), send=True))
        await u.commit()
    assert await inv_status(p6, o.id) == "Queued"
    assert len(await p6.q("SELECT 1 FROM sales_outbox WHERE kind = 'send_invoice'")) == 1


async def test_confirm_and_send_leaves_a_blocked_invoice_for_a_person(p6):
    o = await shipped_850(p6, "PO-1", shipped=1)  # part of a case: the invoice needs a decision
    await p6.inv.advance()
    [res] = await confirm_many(p6, o.id, send=True)
    assert (res.status, res.note) == ("done", None) and await inv_status(p6, o.id) == "Blocked"
    assert await p6.q("SELECT 1 FROM sales_outbox WHERE kind = 'send_invoice'") == []


async def test_confirm_and_send_needs_the_invoice_permission_too(p6):
    o = await shipped_850(p6, "PO-1")
    await p6.inv.advance()
    asked = []

    async def no_invoice_work(session, actor, key):
        asked.append(key)
        return key != "sales.invoice.manage"
    factory = UnitOfWorkFactory(p6.factory.session_factory, permissions=no_invoice_work, audit=AuditTrail(AuditRecord))
    async with factory(OP) as u:
        with pytest.raises(PermissionDenied):
            await InvoiceService(u).confirm(p6.inv, ConfirmIn(order_id=o.id, version=await order_version(u, o.id), confirmed_date=date(2026, 11, 5), send=True))
    assert await inv_status(p6, o.id) == "Waiting for Delivery Confirmation"
    async with factory(OP) as u:  # a plain confirmation still works with order work alone
        await InvoiceService(u).confirm(p6.inv, ConfirmIn(order_id=o.id, version=await order_version(u, o.id), confirmed_date=date(2026, 11, 5)))
        await u.commit()
    assert await inv_status(p6, o.id) == "Ready"


async def test_fr35_an_edit_is_audited_and_the_amount_follows(p6):
    o = await shipped_850(p6)
    await p6.inv.advance()
    out = await confirm(p6, o.id)
    async with p6.factory(OP) as u:
        ed = await InvoiceService(u).edit(p6.inv, out.id, InvoiceEdit(lines=[{"id": out.lines[0].id, "unit_price": "48.5"}],
                                                                       reason="agreed promo price"), out.version)
        await u.commit()
    assert ed.lines[0].amount == Decimal("485.00") and ed.total == Decimal("485.00")
    assert await p6.q("SELECT 1 FROM sales_audit WHERE reason = 'invoice edited: agreed promo price'")


async def test_confirming_and_a_return_need_order_operate_and_invoice_work_stays_on_invoice_manage(p6):
    from app.platform.authorization import PermissionDenied
    o = await shipped_850(p6)
    await p6.inv.advance()

    async def only(*keys):
        async def check(session, actor, key):  # noqa: ARG001
            return key in keys
        p6.factory.permissions = check
    await only("sales.read", "sales.invoice.manage")   # invoice.manage alone no longer confirms
    with pytest.raises(PermissionDenied):
        await confirm(p6, o.id)
    await only("sales.read", "sales.order.operate")    # an operator without invoice.manage does
    out = await confirm(p6, o.id)
    assert await inv_status(p6, o.id) == "Ready"
    [line] = await p6.q("SELECT id FROM sales_order_lines WHERE order_id = :o", o=o.id)
    async with p6.factory(OP) as u:
        body = ReturnIn(order_id=o.id, version=await order_version(u, o.id), kind="Returned", reason="damaged",
                        lines=[{"order_line_id": line["id"], "qty_ea": 1}])
        await InvoiceService(u).record_return(p6.inv, body)
        await u.commit()
    await only("sales.read")
    with pytest.raises(PermissionDenied):
        async with p6.factory(OP) as u:
            await InvoiceService(u).record_return(p6.inv, body)
    await only("sales.read", "sales.order.operate")    # sending and editing stay with invoice.manage
    with pytest.raises(PermissionDenied):
        await send(p6, out.id)


# ── sending (FR-OB-30, 33, 34; A.9, A.12) ────────────────────────────────────

async def test_an_810_is_put_through_the_guard_and_a_resend_keeps_one_document(p6):
    o = await shipped_850(p6)
    await p6.inv.advance()
    out = await confirm(p6, o.id)
    await send(p6, out.id)
    r = await p6.worker.run_once()
    assert r.done == 1, await p6.q("SELECT error FROM sales_invoices")
    assert await inv_status(p6, o.id) == "Sent"
    [(path, data)] = [(p, d) for p, d in p6.store.files.items() if "/810-" in p]
    assert path.startswith(f"/prod/in/810-LBL-{o.order_number}-PO-1-")
    import json
    body = json.loads(data)["Invoice"][0]
    assert (body["AccountingID"], body["Invoice"], body["InvoiceDate"], body["Items"][0]["QuantityShipped"]) == (
        "LBL", str(o.order_number), "2026-11-05", 10)
    await send(p6, out.id)  # resend: stays Sent
    await p6.worker.run_once()
    [inv] = await p6.q("SELECT send_count FROM sales_invoices")
    assert inv["send_count"] == 2 and await inv_status(p6, o.id) == "Sent"
    assert await p6.q("SELECT count(*) n FROM sales_documents WHERE kind = '810_JSON'") == [{"n": 1}]
    assert await p6.q("SELECT file_status FROM sales_documents WHERE kind = '810_JSON'") == [{"file_status": "Sent"}]


async def test_a_line_not_shipped_stays_on_the_810_with_zero_as_zoho_sends_it(p6):
    await run_850(p6.edi.env, {"PurchaseOrder": [po("LBL", "PO-Z", [
        {"Line": 1, "BuyerPart": "L-555", "Quantity": 10, "UOM": "CA", "UnitPrice": "50"},
        {"Line": 2, "UPC": "062639300029", "Quantity": 2, "UOM": "CA", "UnitPrice": "70"}], ship_to_gln="0012345000011")]})
    o, _ = await p6.edi.env.order("PO-Z")
    async with p6.factory(SYSTEM_ACTOR) as u:
        (await u.session.get(Order, o.id)).fulfillment_status = F.ACCEPTED_940.value
        await u.commit()
    await store_945(p6, x945(f"{o.order_number:09d}", ["LX*1", "W12*CP*60*60*0*EA**VN*CF0092", "N9*LT*LOT-1"],
                             header=["DTM*011*20261102"], ctl="900000777"), "945-z.edi")
    await p6.ships.process_945s()
    await p6.inv.advance()
    out = await confirm(p6, o.id)
    await send(p6, out.id)
    await p6.worker.run_once()
    [data] = [d for p, d in p6.store.files.items() if "/810-" in p]
    import json
    inv = json.loads(data)["Invoice"][0]
    assert [(i["Line"], i["VendorPart"], i["QuantityShipped"], i["QuantityOrdered"], i["UnitPrice"]) for i in inv["Items"]] == [
        (1, "CF0092", 10, 10, 50.0)]  # CF0010 not shipped: left out (user 2026-11-23)
    assert inv["TotalCasesShipped"] == 10.0 and inv["PO"] == "PO-Z" and inv["ShipTo"]["ShipToCode"] == "0012345000011"


async def email_partner(t, cc="ar@crm.example"):
    async with t.factory(SYSTEM_ACTOR) as u:
        p = (await u.session.execute(sa.select(Partner).where(Partner.code == "SOB"))).scalar_one()
        p.invoice_method, p.invoice_email, p.invoice_cc, p.name = "EMAIL", "ap@sobeys.example", cc, "Sobeys <b>&</b>"
        await u.commit()


async def test_ac45_the_invoice_email_goes_to_the_retailer_with_the_internal_copy_and_three_pdfs(p6):
    await email_partner(p6)
    o = await shipped_850(p6, "<script>9", partner="SOB")
    async with p6.factory(SYSTEM_ACTOR) as u:
        (await u.session.execute(sa.select(Partner).where(Partner.code == "SOB"))).scalar_one().abbrev = "SBX"  # not its code
        order = await u.session.get(Order, o.id)
        order.ship_to = {**(order.ship_to or {}), "name": "皇家奶粉 DC"}
        await u.commit()
    await p6.inv.advance()
    out = await confirm(p6, o.id)
    p6.edi.settings.SALES_EXTERNAL_EMAIL_ENABLED = True
    await send(p6, out.id)
    assert (await p6.worker.run_once()).done == 1
    [m] = p6.mail.sent
    assert m.to == ("ap@sobeys.example",) and m.cc == ("ar@crm.example",)
    assert m.subject == f"Order Documents | Sobeys <b>&</b> | {o.order_number} | <script>9"   # A.12 (a plain-text header)
    assert "&lt;script&gt;9" in m.body_html and "<script>" not in m.body_html                 # escaped (FR-OB-32)
    names = [n for n, _, _ in m.attachments]
    assert names == [f"{d}-SBX-{o.order_number}-script_9.pdf" for d in ("Invoice", "PO", "PackingList")]  # user 2026-11-26
    assert all(d.startswith(b"%PDF") for _, d, _ in m.attachments)
    assert b"WenQuanYi" in m.attachments[0][1]  # the Chinese ship-to name: the embedded TrueType subset


async def test_with_the_email_switch_off_the_invoice_is_not_sent_and_the_would_have_sent_row_is_kept(p6):
    await email_partner(p6)
    o = await shipped_850(p6, "PO-9", partner="SOB")
    await p6.inv.advance()
    out = await confirm(p6, o.id)
    await send(p6, out.id)
    assert (await p6.worker.run_once()).suppressed == 1 and p6.mail.sent == []
    assert await inv_status(p6, o.id) == "Failed" and await tasks(p6, "invoice_failed") == []
    # the file says it never left (review 2026-11-10), as a refused 940 does
    assert await p6.q("SELECT file_status FROM sales_documents WHERE kind = 'INVOICE_EMAIL'") == [{"file_status": "Suppressed"}]
    r = p6.refused[-1].context
    assert r["recipients"] == ["ap@sobeys.example", "ar@crm.example"] and r["subject"].startswith("Order Documents |")
    assert r["body_sha256"] and "body" not in r


# ── the shadow run ───────────────────────────────────────────────────────────

async def test_nothing_is_invoiced_during_the_shadow_run_or_for_a_shadow_order(p6):
    o = await shipped_850(p6)
    await p6.inv.advance()
    out = await confirm(p6, o.id)
    await send(p6, out.id)                                     # queued before the switch-on
    async with p6.factory(SYSTEM_ACTOR) as u:
        await SETTINGS.set(u.session, SHADOW_MODE, True)
        await u.commit()
    assert (await p6.worker.run_once()).cancelled == 1 and p6.store.calls == []
    assert await inv_status(p6, o.id) == "Failed"
    assert (await p6.inv.advance()).skipped == "shadow run: nothing is invoiced"
    with pytest.raises(BusinessError) as e:
        await send(p6, out.id)
    assert e.value.code == "invoice.shadow"
    async with p6.factory(SYSTEM_ACTOR) as u:                  # after the switch-off a shadow order stays Zoho's
        await SETTINGS.set(u.session, SHADOW_MODE, False)
        (await u.session.get(Order, o.id)).shadow = True
        await u.commit()
    with pytest.raises(BusinessError) as e:
        await send(p6, out.id)
    assert e.value.code == "invoice.shadow_order"


# ── holds: lot exception, return after shipment (FR-OB-25, FR-OB-19) ──────────

async def test_a_lot_exception_holds_the_invoice_until_released(p6):
    await run_850(p6.edi.env, {"PurchaseOrder": [po("LBL", "PO-7", [{"Line": 1, "BuyerPart": "L-555", "Quantity": 1, "UOM": "CA"}])]})
    o, _ = await p6.edi.env.order("PO-7")
    async with p6.factory(SYSTEM_ACTOR) as u:
        (await u.session.get(Order, o.id)).fulfillment_status = F.ACCEPTED_940.value
        await u.commit()
    await store_945(p6, x945(f"{o.order_number:09d}", ["LX*1", "W12*CP*6*6*0*EA**VN*CF0092", "W12*CP*1*1*0*EA**VN*CF0010"],
                             header=["DTM*011*20261102"], ctl="900000077"))
    await p6.ships.process_945s()
    r = await p6.inv.advance()
    assert r.held == 1 and await inv_status(p6, o.id) == "Blocked"
    [t] = await tasks(p6, "invoice_hold")
    assert "CF0010" in t


async def test_fr19_a_return_after_shipment_holds_the_invoice_and_raises_a_task(p6):
    o = await shipped_850(p6)
    await p6.inv.advance()
    [line] = await p6.q("SELECT id FROM sales_order_lines WHERE order_id = :o", o=o.id)
    async with p6.factory(OP) as u:
        out = await InvoiceService(u).record_return(p6.inv, ReturnIn(order_id=o.id, version=await order_version(u, o.id), kind="Returned", reason="damaged",
                                                                     lines=[{"order_line_id": line["id"], "qty_ea": 6}]))
        await u.commit()
    assert out["invoice_status"] == "Blocked"
    [t] = await tasks(p6, "order_return")
    assert "returned — line 1: 6 EA" in t and "damaged" in t


# ── cancellation after the 940 (FR-OB-18, AC-OB-40; the email is P8) ─────────

async def test_ac40_cancelled_after_the_940_holds_with_one_task_stating_what_shipped(p6):
    from tests.test_orders import shopify_order
    from tests.test_outbound import sent_order
    o, _ = await sent_order(p6.edi)
    p6.edi.env.shop.orders = [shopify_order(1, 9301, updated=datetime(2026, 10, 30, tzinfo=timezone.utc),
                                            cancelled_at="2026-10-30T10:00:00Z")]
    await p6.edi.env.pull(datetime(2026, 10, 30, tzinfo=timezone.utc))
    assert (await p6.q("SELECT fulfillment_status FROM sales_orders WHERE id = :i", i=o.id))[0]["fulfillment_status"] == "On Hold"
    [t] = await tasks(p6, "cancel_after_940")
    assert "Nothing has shipped yet: tell the warehouse not to ship it." in t


async def internal(p6, *addresses):
    from app.services.config.settings import INVOICE_INTERNAL_EMAILS
    async with p6.factory(SYSTEM_ACTOR) as u:
        await SETTINGS.set(u.session, INVOICE_INTERNAL_EMAILS, list(addresses))
        await u.commit()
    p6.edi.settings.SALES_INTERNAL_EMAIL_ENABLED = True
    p6.edi.settings.internal_email_domains = frozenset({"crm.example"})
    from app.platform.outbox import Outbox, OutboxWorker
    from app.services.invoicing.invoicing import INTERNAL_COPY
    return OutboxWorker(Outbox(OutboxRecord), {SEND_INVOICE: p6.inv.outbox_kind(), INTERNAL_COPY: p6.inv.internal_kind()},
                        p6.factory)


async def test_the_company_gets_every_document_of_an_810_also_when_the_partner_send_is_refused(p6):  # FR-OB-32
    worker = await internal(p6, "ar@crm.example", "sales@crm.example")
    o = await shipped_850(p6)                        # an 810 partner; partner writes stay as the fixture has them
    await p6.inv.advance()
    await send(p6, (await confirm(p6, o.id)).id)
    await worker.run_once()
    await worker.run_once()
    [m] = p6.mail.sent                               # only the company's copy: external email is off
    assert m.to == ("ar@crm.example", "sales@crm.example") and m.subject.startswith("Invoice sent (copy)")
    assert [a[0].split("-")[0] for a in m.attachments] == ["Invoice", "PO", "PackingList", "810"]
    data = m.attachments[3][1]
    assert data.startswith(b"{") and b"PO-1" in data  # the 810 as built for TrueCommerce


async def test_the_company_copy_never_leaves_the_company(p6):
    worker = await internal(p6, "ar@crm.example", "someone@partner.example")
    o = await shipped_850(p6)
    await p6.inv.advance()
    await send(p6, (await confirm(p6, o.id)).id)
    await worker.run_once()
    await worker.run_once()
    assert p6.mail.sent == []
    assert any("SALES_INTERNAL_EMAIL_DOMAINS" in str(r.message) for r in p6.refused)


async def test_an_emailed_invoice_goes_to_the_partner_only_with_external_email_and_the_company_copy_apart(p6):
    worker = await internal(p6, "finance@crm.example")
    await email_partner(p6, cc="ar@crm.example")
    o = await shipped_850(p6, "PO-F", partner="SOB")
    await p6.inv.advance()
    out = await confirm(p6, o.id)
    await send(p6, out.id)
    await worker.run_once()
    await worker.run_once()
    assert [m.to for m in p6.mail.sent] == [("finance@crm.example",)]   # external off: the partner got nothing
    p6.mail.sent.clear()
    p6.edi.settings.SALES_EXTERNAL_EMAIL_ENABLED = True
    await send(p6, out.id)
    await worker.run_once()
    await worker.run_once()
    partner = [m for m in p6.mail.sent if not m.subject.startswith("Invoice sent (copy)")]
    assert len(partner) == 1 and partner[0].cc == ("ar@crm.example",)  # the partner's own cc, no company address
