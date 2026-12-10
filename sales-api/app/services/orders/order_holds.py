"""A person stopping or releasing an order (PRD 9.1, FR-OB-18, FR-OB-25, FR-OB-61).

- Cancel order: what the machine lets go to Cancelled, with a reason. A 940 not yet
  sent is cancelled with it; one at the warehouse only through On Hold. It is Sales' own
  record: nothing is written to Shopify, the warehouse or a partner.
- Release hold: Cancelled at Source → Cancelled, Shipped or the status held before;
  945 Conflict → keep the applied 945 (Shipped) or Cancelled. The second 945 stays stored
  and changes no quantity (AC-OB-73). Shipped sends the Shopify write a hold had stopped.
- A 945 row matching no line: linked to a line of the same item, or accepted with a
  reason (a different or substituted item: nothing on the line or the invoice). Once
  none is left the invoice it blocked follows.

Shadow orders are Zoho's: the actions show as in production and are refused here.
"""
from __future__ import annotations

from sqlalchemy import func, select

from app.domain.order_rules import can_cancel, hold_exits
from app.domain.row_matching import identifiers, line_identifiers
from app.domain.shadow import TEST_RUN_REFUSAL
from app.domain.status import FULFILLMENT, INVOICE, OUTBOUND_FILE, OutboundFile
from app.domain.status import Fulfillment as F
from app.domain.status import Invoice as Inv
from app.models.config import Item
from app.models.documents import Document, DocumentLink
from app.models.invoices import OrderReturn
from app.models.orders import Order, OrderLine
from app.models.shipments import Shipment, ShipmentRow
from app.platform.authorization import requires
from app.platform.services import Service
from app.platform.commands import (
    ANY_VERSION,
    VersionArg,
    check_version,
    load_for_command,
)
from app.platform.errors import BusinessError, NotFound
from app.services.system import oplog
from app.services.invoicing.invoicing import rows_to_review
from app.services.system.problems import (
    CANCELLED_AFTER_940,
    EDI_940_FAILED,
    EDI_940_REJECTED,
    EDI_940_TIMEOUT,
    EDI_945_LINE_UNMATCHED,
    INVOICE_HOLD,
    ORDER_ARCHIVED,
    ORDER_REVIEW,
    SECOND_945,
    problem,
)
from app.services.outbound.shipments import queue_stopped

OPERATE = "sales.order.operate"
STEP = "order"
ORDER_PROBLEMS = (ORDER_REVIEW, ORDER_ARCHIVED, EDI_940_FAILED, EDI_940_REJECTED, EDI_940_TIMEOUT, CANCELLED_AFTER_940, SECOND_945)
RELEASED_BY_THE_ROW = (Inv.PENDING.value, Inv.AWAITING_REQUESTED_DATE.value)  # blocked by advance(), before any confirmation


def shadow_refusal(o: Order) -> BusinessError | None:
    return BusinessError("order.shadow", TEST_RUN_REFUSAL) if o.shadow else None


def cancel_refusal(o: Order) -> BusinessError | None:
    """Why this order cannot be cancelled here; None: it can."""
    if can_cancel(o.fulfillment_status):
        return None
    return BusinessError("order.not_cancellable", f"an order in {o.fulfillment_status} cannot be cancelled here"
                         + (": a 940 at the warehouse is cancelled through On Hold" if o.fulfillment_status in (F.SENT_940, F.ACCEPTED_940) else ""),
                         {"status": o.fulfillment_status})


def reopen_refusal(o: Order) -> BusinessError | None:
    """Why this cancelled order cannot be opened again; None: it can, unless a 940 was ever made (asked in the check)."""
    if o.fulfillment_status != F.CANCELLED:
        return BusinessError("order.not_cancelled", f"not cancelled (it is {o.fulfillment_status})")
    if o.source_type != "EDI_850" or o.historical:
        return BusinessError("order.not_reopenable", "only a retailer's current PO is reopened here: make a new order instead")
    if o.source_cancelled_at is not None:
        return BusinessError("order.cancelled_at_source", "the customer cancelled it: it is not reopened")
    return None


class OrderActions(Service):
    def __init__(self, uow, tasks) -> None:
        super().__init__(uow)
        self.tasks = tasks

    async def _order(self, id: int, version: VersionArg) -> Order:
        o = await load_for_command(self.s, Order, id, version=ANY_VERSION, what="this order")
        if o.shadow:
            raise BusinessError("order.shadow", TEST_RUN_REFUSAL)
        check_version(o, version, "this order")
        return o

    async def _resolve(self, order: Order) -> None:
        for event in ORDER_PROBLEMS:
            await self.tasks.resolve_problem(self.s, event, order.id, by=self.uow.actor.user_id)

    async def _cancel(self, o: Order, reason: str) -> None:
        docs = list((await self.s.execute(select(Document).join(DocumentLink, DocumentLink.document_id == Document.id).where(
            DocumentLink.entity_type == "order", DocumentLink.entity_id == o.id, Document.kind == "940_EDI",
            Document.direction == "OUT", Document.file_status.in_((OutboundFile.READY_TO_SEND.value, OutboundFile.SUPPRESSED.value,
                                                                   OutboundFile.SENDING.value))).with_for_update())).scalars())
        if any(d.file_status == OutboundFile.SENDING for d in docs):
            raise BusinessError("order.sending", "its 940 is being sent right now: try again in a moment")
        for d in docs:  # never sent: cancelled with the order (the outbox row then stops at its pre_check)
            OUTBOUND_FILE.transition(d, OutboundFile.CANCELLED, actor=self.uow.actor, events=self.uow.events, reason=f"order cancelled: {reason}")
        FULFILLMENT.transition(o, F.CANCELLED, actor=self.uow.actor, events=self.uow.events, reason=reason)
        o.hold_reason = None
        await self._resolve(o)
        await oplog.write(self.s, "INFO", STEP, f"order {o.label} cancelled: {reason}", order_id=o.id)

    async def _run_cancel(self, o: Order, reason: str) -> None:
        self.uow.set_reason(f"order cancelled: {reason}")
        await self._cancel(o, reason)
        await self.s.flush()

    async def _made_a_940(self, order_id: int) -> bool:
        return (await self.s.execute(select(Document.id).join(DocumentLink, DocumentLink.document_id == Document.id).where(
            DocumentLink.entity_type == "order", DocumentLink.entity_id == order_id, Document.kind == "940_EDI").limit(1))).first() is not None

    async def _run_reopen(self, o: Order, reason: str) -> None:
        """User 2026-12-10: back to Review, and it waits there whatever it lacks: a person looks, then re-checks. Never
        straight to Pending, where an automatic partner's 940 (its delay long over) would go at once."""
        self.uow.set_reason(f"order reopened: {reason}")
        FULFILLMENT.transition(o, F.REVIEW, actor=self.uow.actor, events=self.uow.events, reason=reason)
        o.review_reason = f"reopened: {reason}. Check the order, then re-check"
        await self.tasks.raise_problem(self.s, ORDER_REVIEW, o.id, problem(
            ORDER_REVIEW, f"Order {o.label} needs review", f"Order {o.label}:\n{o.review_reason}"))
        await oplog.write(self.s, "INFO", STEP, f"order {o.label} reopened: {reason}", order_id=o.id)
        await self.s.flush()

    async def _applied(self, order_id: int) -> list[Shipment]:
        return list((await self.s.execute(select(Shipment).where(Shipment.order_id == order_id, Shipment.applied.is_(True))
                                          .order_by(Shipment.id).with_for_update())).scalars())

    async def _run_release(self, o: Order, to: str, reason: str) -> None:
        applied = await self._applied(o.id)
        exits = hold_exits(o.fulfillment_status, o.fulfillment_status_before_hold,
                           cancelled_at_source=o.source_cancelled_at is not None, applied_945=bool(applied))
        if to not in exits:
            raise BusinessError("order.hold_exit", f"this order cannot go to {to} from {o.fulfillment_status}", {"exits": exits})
        self.uow.set_reason(f"hold released to {to}: {reason}")
        if to == F.CANCELLED:
            await self._cancel(o, reason)
        else:
            FULFILLMENT.transition(o, F(to), actor=self.uow.actor, events=self.uow.events, reason=reason)
            await self._resolve(o)
            await oplog.write(self.s, "INFO", STEP, f"order {o.label} released to {to}: {reason}", order_id=o.id)
            if to == F.SHIPPED:
                queue_stopped(self.s, o, applied)
        await self.s.flush()

    @requires(OPERATE)
    async def resolve_row(self, shipment_id: int, row_id: int, order_line_id: int | None, reason: str | None) -> Order:
        # The order, then its shipment, then the row (Shipments._lock): the shipment's order is read without a lock first.
        order_id = (await self.s.execute(select(Shipment.order_id).where(Shipment.id == shipment_id))).scalar_one_or_none()
        if order_id is None:
            raise NotFound("ShipmentRow", row_id, "no such 945 row")
        o = await self._order(order_id, ANY_VERSION)  # the row's decision acts on the order as it is
        sh = await self.s.get(Shipment, shipment_id, with_for_update=True)
        row = await self.s.get(ShipmentRow, row_id, with_for_update=True)
        if row is None or sh is None or row.shipment_id != sh.id or sh.order_id != o.id:
            raise NotFound("ShipmentRow", row_id, "no such 945 row")
        if not row.needs_review:
            raise BusinessError("shipment.row_resolved", "this 945 row needs no decision")
        why = (reason or "").strip()
        if order_line_id is None and len(why) < 3:
            raise BusinessError("shipment.reason_required", "say why this row is accepted without an order line (a few words)",
                                {"field": "reason"}, status_code=422)
        what = f"accepted: {why}"
        if order_line_id is not None:
            line = await self.s.get(OrderLine, order_line_id, with_for_update=True)
            if line is None or line.order_id != o.id or line.removed:
                raise BusinessError("order.line", f"line {order_line_id} is not an open line of this order")
            item = (await self.s.execute(select(Item).where(Item.item_code == line.item_code))).scalar_one_or_none()
            if not identifiers(row.item_code, row.upc) & line_identifiers(
                    line.item_code, line.source, item.upc if item else None, item.gtin if item else None):
                raise BusinessError("shipment.row_other_item", "this row is another item than that line: accept it with a reason instead")
            row.order_line_id = line.id
            line.shipped_ea = (line.shipped_ea or 0) + row.qty_shipped_ea  # the invoice's quantity comes from here
            what = f"linked to line {line.line_no}" + (f": {why}" if why else "")
        row.needs_review = False
        self.uow.set_reason(f"945 row {row.item_code or row.upc}: {what}")
        # The row has no audit of its own: the shipment carries the decision.
        sh.checks = [*(sh.checks or []), {"check": "row resolved", "message": f"{row.item_code or row.upc}, {row.qty_shipped_ea} EA: {what}"}]
        await oplog.write(self.s, "INFO", STEP, f"order {o.label}: 945 row {row.item_code or row.upc} {what}", order_id=o.id,
                          document_id=sh.document_id)
        await self.s.flush()
        if not await rows_to_review(self.s, o.id):
            await self.tasks.resolve_problem(self.s, EDI_945_LINE_UNMATCHED, sh.id, by=self.uow.actor.user_id)
            returned = (await self.s.execute(select(func.count(OrderReturn.id)).where(OrderReturn.order_id == o.id))).scalar_one()
            if o.invoice_status == Inv.BLOCKED and o.invoice_status_before_hold in RELEASED_BY_THE_ROW and not returned:
                INVOICE.transition(o, Inv(o.invoice_status_before_hold), actor=self.uow.actor, events=self.uow.events,
                                   reason="the 945 row is resolved")
                await self.tasks.resolve_problem(self.s, INVOICE_HOLD, o.id, by=self.uow.actor.user_id)
        await self.s.flush()
        return o
