"""The invoicing endpoints' service: permissions (sales.order.operate to confirm
delivery and record a return, sales.invoice.manage to edit, send and release an
invoice, sales.read to look), the list and detail. The work is in
app/services/invoicing.py."""
from __future__ import annotations

from decimal import Decimal

from sqlalchemy import exists, select

from app.domain.status import Invoice as Inv
from app.models.config import ItemUnit
from app.models.invoices import DeliveryConfirmation, Invoice, InvoiceLine
from app.models.orders import Order, OrderLine
from app.services.invoicing import print_docs
from app.services.system.operations import CUSTOMER_READ
from app.services.system.record_files import TIMELINES, timeline_of
from app.platform.authorization import authorize, may, requires
from app.platform.commands import ANY_VERSION
from app.platform.query import FilterRule
from app.platform.record_types import Ref
from app.platform.repository import Repository
from app.platform.resource import RecordFile, Resource
from app.platform.services import ReadOnlyService
from app.platform.views import Preset
from app.schemas.invoices import InvoiceDetail, InvoiceLineRead, InvoiceRead

READ = "sales.read"
MANAGE = "sales.invoice.manage"
OPERATE = "sales.order.operate"  # delivery and returns are order work (FR-OB-61)


class InvoiceRepository(Repository[Invoice]):
    model = Invoice
    # Shown, never sorted or filtered by, and why (the list guard: tests/test_list_display_only.py).
    display_only = {"payment_terms": "the partner's terms, free text",
                    "subtotal": "read on the invoice; the list totals its Total",
                    "order_version": "a concurrency token of its order",
                    "partner_code": "the partner is listed, searched and sorted by name"}
    refs = {"order_id": Ref("sales.order"), "order_ref": Ref("sales.order", "order_id"), "order_number": Ref("sales.order", "order_id")}
    search_fields = ("invoice_number", "order_ref_sql", "partner_name_sql", "delivery_number", "po_sql")
    suggestable = ("invoice_number", "order_ref", "partner_name", "po")
    search_numbers = ("order_number_sql",)  # the Internal no., matched exactly
    list_fields = ("id", "invoice_number", "order_id", "delivery_number", "method",
                   "invoice_date", "currency", "total", "sent_at", "send_count", "error", "created_at")
    sortable = {"status": Invoice.status_sql, "order_ref": Invoice.order_ref_sql, "order_number": Invoice.order_number_sql, "partner_name": Invoice.partner_name_sql,
                "po": Invoice.po_sql}
    filterable = {"status": FilterRule(Invoice.status_sql, kind="text"),
                  "order_ref": FilterRule(Invoice.order_ref_sql, kind="text"),
                  "order_number": FilterRule(Invoice.order_number_sql, kind="number", cast=int),
                  "partner_name": FilterRule(Invoice.partner_name_sql, kind="text"),
                  "po": FilterRule(Invoice.po_sql, kind="text"),
                  # "Has a line with item X" (an item's Invoices).
                  "item_code": FilterRule(InvoiceLine.item_code, kind="text", ops=frozenset({"eq", "in"}),
                                          through=lambda c: exists().where(InvoiceLine.invoice_id == Invoice.id, c))}
    labels = {"item_code": "Has a line with item", "invoice_number": "Invoice", "order_ref": "Order ref", "order_number": "Internal no.", "partner_name": "Partner", "po": "PO",
              "delivery_number": "Delivery no.", "invoice_date": "Invoice date", "total": "Amount", "send_count": "Times sent"}
    enums = {"method": ("810_JSON", "EMAIL", "NONE"), "status": tuple(s.value for s in Inv)}
    default_sort = ("-invoice_date", "-id")
    groupable = ("partner_name", "method", "currency")
    summable = ("total",)
    sum_currency = "currency"
    money_fields = ("subtotal", "total")
    # Followed on screen while queued (platform/table_settings.py): the outbox sends them within about a minute.
    table_settings = {"schema": 1, "live": {"in_progress": [{"field": "status", "op": "in", "value": [Inv.QUEUED.value]}]}}
    presets = (Preset("all", "All"),
               # Ready to send (user 2026-11-26): what a bulk Send takes, oldest first.
               Preset("ready", "Ready to send", {"filters": [{"field": "status", "op": "eq", "value": "Ready"}],
                                                 "sort": [{"field": "invoice_date", "desc": False}]}),
               Preset("not_sent", "Not sent", {"filters": [{"field": "sent_at", "op": "null", "value": None}]}),
               Preset("failed", "Failed", {"filters": [{"field": "error", "op": "not_null", "value": None}]}))


async def po_prices(s, order_line_ids: list[int]) -> dict[int, Decimal]:
    """The PO price per invoice unit (CASE) of each order line — the price the
    invoice was built with (A.9): 850 price × CASE factor ÷ the order unit's factor."""
    if not order_line_ids:
        return {}
    lines = list((await s.execute(select(OrderLine).where(OrderLine.id.in_(order_line_ids)))).scalars())
    cases = {u.item_code: u.factor_ea for u in (await s.execute(select(ItemUnit).where(
        ItemUnit.item_code.in_([ln.item_code for ln in lines if ln.item_code]), ItemUnit.unit == "CASE"))).scalars()}
    out = {}
    for ln in lines:
        case, factor = cases.get(ln.item_code), ln.factor_ea
        if ln.unit_price is not None and case and factor:
            out[ln.id] = (Decimal(ln.unit_price) * Decimal(case) / Decimal(factor)).quantize(Decimal("0.00001"))
    return out


def _actions():
    from app.services.invoicing.invoice_actions import INVOICE_ACTIONS  # it imports this module
    return INVOICE_ACTIONS


class InvoiceService(ReadOnlyService[Invoice, InvoiceRead]):
    repo_cls = InvoiceRepository
    read_schema = InvoiceRead
    read_permission = READ
    record_type = "sales.invoice"  # a page of its own (platform/record_types.py; the client declares it once)
    resource = Resource(path="/invoices", detail=InvoiceDetail, timeline=TIMELINES["invoice"], actions=lambda: _actions(),
                        files=(RecordFile("invoice.pdf", "pdf"),), export_headers="labels",
                        export_fields=(*InvoiceRepository.list_fields, "order_ref", "order_number", "partner_name", "po", "status"))

    @requires(READ)
    async def pdf(self, invoice_id: int) -> tuple[str, bytes]:
        inv = await self.repo.get(invoice_id)
        order = await self.uow.session.get(Order, inv.order_id)
        return await print_docs.file_name(self.uow.session, print_docs.INVOICE, order), await print_docs.invoice_pdf(self.uow.session, inv, order, whole=await may(self.uow, CUSTOMER_READ))

    async def enrich(self, items: list[InvoiceRead], entities) -> None:
        """The order's number, partner, PO and invoice status."""
        ids = {i.order_id for i in items}
        orders = {o.id: o for o in (await self.uow.session.execute(select(Order).where(Order.id.in_(ids)))).scalars()} if ids else {}
        for i in items:
            o = orders.get(i.order_id)
            if o is not None:
                i.order_version = o.version
                i.order_number, i.partner_code, i.po, i.status = o.order_number, o.partner_code, o.source_order_number, o.invoice_status

    async def _detail(self, id: int) -> InvoiceDetail:
        s = self.uow.session
        inv = await self.repo.get(id)
        base = await self._read_one(inv)
        lines = (await s.execute(select(InvoiceLine).where(InvoiceLine.invoice_id == id).order_by(InvoiceLine.line_no))).scalars()
        confirmed = (await s.execute(select(DeliveryConfirmation.confirmed_date).where(
            DeliveryConfirmation.order_id == inv.order_id))).scalar_one_or_none()
        lines = list(lines)
        po = await po_prices(s, [x.order_line_id for x in lines if x.order_line_id])
        return InvoiceDetail(**base.model_dump(), confirmed_date=confirmed, timeline=await timeline_of(s, "invoice", id), lines=[
            InvoiceLineRead.model_validate(x).model_copy(update={"po_price": po.get(x.order_line_id)}) for x in lines])

    @requires(OPERATE)
    async def confirm(self, invoicing, body) -> InvoiceDetail:
        if body.send:
            await authorize(self.uow, MANAGE)  # sending is invoice work: both permissions, before anything changes
        inv = await invoicing.confirm(self.uow, body.order_id, version=body.version, confirmed_date=body.confirmed_date,
                                      delivered={x.order_line_id: x.delivered_qty for x in body.lines}, note=body.note)
        if body.send:
            await self._send_if_ready(invoicing, inv)
        return await self._detail_after(inv.id)

    async def _send_if_ready(self, invoicing, inv) -> bool:
        """A Blocked invoice waits for a person, as after a plain confirmation."""
        order = await self.uow.session.get(Order, inv.order_id)
        if order.invoice_status != Inv.READY.value or inv.method == "NONE":
            return False
        await invoicing.send(self.uow, inv.id, version=ANY_VERSION)  # built (or found Ready) in this unit
        return True

    @requires(MANAGE)
    async def edit(self, invoicing, id: int, body, version: int | None) -> InvoiceDetail:
        extra = {"delivery_number": body.delivery_number} if "delivery_number" in body.model_fields_set else {}
        await invoicing.edit(self.uow, id, version=version, invoice_date=body.invoice_date, reason=body.reason,
                             lines=[x.model_dump(exclude_none=True) for x in body.lines], **extra)
        return await self._detail_after(id)

    @requires(MANAGE)
    async def release(self, invoicing, body) -> dict:
        o = await invoicing.release(self.uow, body.order_id, body.reason, version=body.version)
        return {"order_id": o.id, "invoice_status": o.invoice_status}

    @requires(OPERATE)
    async def record_return(self, invoicing, body) -> dict:
        r = await invoicing.record_return(self.uow, body.order_id, version=body.version, kind=body.kind, reason=body.reason,
                                          lines=[x.model_dump() for x in body.lines])
        o = await self.uow.session.get(Order, body.order_id)
        return {"return_id": r.id, "invoice_status": o.invoice_status}

