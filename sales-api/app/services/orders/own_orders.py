"""Whose manual order a person may change (user 2026-12-14): the one rule behind Submit, Edit draft, Cancel draft and
Cancel order for whom holds sales.order.create without sales.order.operate (the role Sales Clerk).

- sales.order.operate: every order, as before.
- sales.order.create alone: a manual order the person created (`created_by`, written by the audit trail from the unit of
  work's actor when the row is inserted, never by hand: platform/audit.py) — its draft to edit, submit or cancel; and,
  once submitted, Cancel order only while no 940 of it has reached the warehouse. Everything else stays the operator's.

The action's own permission (sales.order.create, which the operator's key includes: app/core/permissions.py) is checked
first, once for the request; this rule is the record's, in its `check`, so the person is told why for this order.
"""
from __future__ import annotations

from sqlalchemy import select

from app.domain.status import OutboundFile
from app.models.documents import Document, DocumentLink
from app.models.orders import Order
from app.platform.authorization import PermissionDenied, may
from app.platform.errors import BusinessError

OPERATE = "sales.order.operate"
CREATE = "sales.order.create"

# A 940 in these states may be at the warehouse: sent (and rejected or timed out there: still sent), being sent, or
# sent and then replaced. Ready to send, Suppressed, Failed and Cancelled ones never left.
AT_THE_WAREHOUSE = (OutboundFile.SENT.value, OutboundFile.SENDING.value, OutboundFile.REPLACED.value)


def made_by(o: Order, actor) -> bool:
    """A manual order this person created."""
    return o.source_type == "MANUAL" and o.created_by is not None and o.created_by == actor.user_id


async def a_940_reached_the_warehouse(s, order_id: int) -> bool:
    return (await s.execute(select(Document.id).join(DocumentLink, DocumentLink.document_id == Document.id).where(
        DocumentLink.entity_type == "order", DocumentLink.entity_id == order_id, Document.kind == "940_EDI",
        Document.direction == "OUT", Document.file_status.in_(AT_THE_WAREHOUSE)).limit(1))).first() is not None


async def own_order_refusal(uow, o: Order, *, cancel: bool = False) -> BusinessError | None:
    """Why this person may not change this order with sales.order.create alone; None: they may (or they operate).
    `cancel`: Cancel order of a submitted order, refused too once a 940 of it has reached the warehouse."""
    if await may(uow, OPERATE):
        return None
    if not made_by(o, uow.actor):
        return PermissionDenied(OPERATE, uow.actor)  # someone else's order, or not a manual one: the operator's
    if cancel and await a_940_reached_the_warehouse(uow.session, o.id):
        return BusinessError("order.940_at_warehouse", "its 940 has reached the warehouse: a Sales Operator cancels it now")
    return None


async def own_cancel_open(uow, o: Order) -> bool:
    """What the order's page says for Cancel order to this person (with sales.order.create alone): a manual order they
    created, with no 940 at the warehouse. The status rule (cancel_refusal) is said apart, as before."""
    return made_by(o, uow.actor) and not await a_940_reached_the_warehouse(uow.session, o.id)
