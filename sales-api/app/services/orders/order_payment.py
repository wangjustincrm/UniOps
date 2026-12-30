"""Payment: a finance user marks an order Settled, or undoes the mark (user 2026-11-19 / 2026-11-23).

"For now it is manual with a finance user", for every source (retailer, manual, Shopify): the date the money came and
a reference (bank / cheque / remittance no.) are required, an amount and a note are not. Who marked it and when are
kept on the order; the mark and its undo (with a reason) are in the order's Activity (the audit, per order also in
bulk). Nothing is sent to anyone and the order's state does not change (Completed does not wait for Settled: the
user has not decided).

sales.settle only — a finance key, not on sales.read or sales.order.operate. The rules (`settle_check`,
`unsettle_check`) and the work (`settle_run`, `unsettle_run`) are one each, the record actions
(ORDER_ACTIONS, platform/bulk_actions.py), on one order or many: a draft, a shadow order, one already settled, or one whose
Payment is Not needed (cancelled with nothing invoiced, or historical and not settled by its gateway)
is not settled. A later derived source (Shopify from the gateway settlements) goes beside the manual columns; the
manual mark wins (app/domain/order_payment.py). An order the gateway settled (derived, user 2026-11-23) is not marked
again ("already settled by PayPal settlement …"), and Undo applies only to a manual mark.
"""
from __future__ import annotations


from sqlalchemy import select

from app.domain.order_payment import NOT_NEEDED
from app.domain.shadow import TEST_RUN_REFUSAL
from app.domain.status import Fulfillment as F
from app.models.orders import Order
from app.platform.bulk_actions import Action, ActionRegistry
from app.platform.clock import clock
from app.platform.errors import BusinessError, InvalidInput
from app.schemas.orders import SettleIn, UnsettleIn
from app.services.system import oplog

SETTLE = "sales.settle"
STEP = "payment"


async def _payment(uow, o: Order) -> tuple[str | None, str | None]:
    """Its Payment and, when the gateway settled it, that settlement's name."""
    row = (await uow.session.execute(select(Order.payment_status_sql, Order.auto_settlement_label_sql)
                                     .where(Order.id == o.id))).one()
    return row[0], row[1]


async def settle_check(uow, o: Order) -> BusinessError | None:
    """Why this order is not settled; None: it can be."""
    if o.shadow:
        return BusinessError("order.shadow", TEST_RUN_REFUSAL)
    if o.fulfillment_status == F.DRAFT.value:
        return BusinessError("order.not_settleable", "a draft is not an order yet: submit it first")
    if o.settled_on is not None:
        return BusinessError("order.settled", f"already settled on {o.settled_on:%Y-%m-%d} ({o.settled_reference})")
    status, auto = await _payment(uow, o)
    if auto:
        return BusinessError("order.settled", f"already settled by {auto}")
    if status == NOT_NEEDED:
        return BusinessError("order.not_settleable", "no payment is expected (Not needed: cancelled with nothing invoiced, nothing left to receive, or historical)")
    return None


async def unsettle_check(uow, o: Order) -> BusinessError | None:
    """Only a manual mark is undone (it then falls back to what the gateway says)."""
    if o.shadow:
        return BusinessError("order.shadow", TEST_RUN_REFUSAL)
    if o.settled_on is not None:
        return None
    _, auto = await _payment(uow, o)
    return BusinessError("order.not_settled", f"settled by {auto}, not by hand: nothing to undo" if auto else "not settled")


def settle_validate(body: SettleIn) -> None:
    """The input alone: once, before any order (a 422), and shown by the form."""
    if body.settled_on > clock().today():
        raise InvalidInput("order.settled_future", "the settled date cannot be in the future", {"field": "settled_on"})


async def settle_run(uow, o: Order, body: SettleIn) -> None:
    actor = uow.actor
    o.settled_on, o.settled_reference, o.settled_amount = body.settled_on, body.reference, body.amount
    o.settled_note = body.note or None
    o.settled_at, o.settled_by, o.settled_by_name = clock().now(), actor.user_id, actor.name
    what = f"settled on {body.settled_on:%Y-%m-%d}, {body.reference}" + (f", {body.amount:.2f}" if body.amount is not None else "")
    uow.set_reason(what + (f": {body.note}" if body.note else ""))
    await oplog.write(uow.session, "INFO", STEP, f"order {o.label} {what}", order_id=o.id)
    await uow.session.flush()


async def unsettle_run(uow, o: Order, body: UnsettleIn) -> None:
    was = f"{o.settled_on:%Y-%m-%d}, {o.settled_reference}"
    o.settled_on = o.settled_reference = o.settled_amount = o.settled_note = None
    o.settled_at = o.settled_by = o.settled_by_name = None
    uow.set_reason(f"settlement undone (was {was}): {body.reason}")
    await oplog.write(uow.session, "INFO", STEP, f"order {o.label}: settlement undone (was {was}): {body.reason}", order_id=o.id)
    await uow.session.flush()


def _order_actions() -> ActionRegistry:
    from app.services.orders.order_views import OrderRepository  # order_views imports this module's neighbours
    return ActionRegistry(OrderRepository, [
        Action("settle", label="Mark settled", permission=SETTLE, input=SettleIn, validate=settle_validate, check=settle_check, run=settle_run),
        Action("unsettle", label="Undo settled", permission=SETTLE, input=UnsettleIn, check=unsettle_check, run=unsettle_run),
    ])


ORDER_ACTIONS = _order_actions()
