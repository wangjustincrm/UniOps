"""The order's record actions (platform/bulk_actions.py; stage 3): one declaration each — the permission, the rule, the
work, one or many, a reason.

Most send nothing. Confirm delivery sends the invoice too when asked (as the bulk confirmation always could); Release hold
may queue the Shopify write its hold had stopped (order_holds); Fulfil in Shopify now queues it (stage 3 g). What sends is
queued in the outbox, once (app/services/queued.py), one order at a time."""
from __future__ import annotations

from typing import Any

from datetime import date

from pydantic import BaseModel, ConfigDict, Field

from app.domain.later_part import MORE, PART, above_words
from app.domain.order_rules import hold_exits
from app.domain.status import Fulfillment as F
from app.domain.status import Invoice as Inv
from app.models.orders import Order
from app.platform.bulk_actions import Action, ActionRegistry, refusal
from app.platform.commands import ANY_VERSION
from app.platform.errors import BusinessError
from app.services.orders import later_part
from app.services.outbound.generated import came_to
from app.services.invoicing.invoice_views import MANAGE as INVOICE_MANAGE
from app.services.invoicing.invoice_views import InvoiceService
from app.services.orders.order_holds import OPERATE, OrderActions, cancel_refusal, reopen_refusal, shadow_refusal
from app.services.orders.order_payment import ORDER_ACTIONS as PAYMENT_ACTIONS
from app.services.orders.order_views import ManualOrderService, OrderRepository, OrderService
from app.services.orders.own_orders import CREATE, own_order_refusal
from app.services.orders.orders import BarcodeLookup, OrderSync


async def cancel_check(uow, o: Order) -> BusinessError | None:
    # sales.order.create alone: only a manual order the person created, before any 940 of it reached the warehouse.
    return shadow_refusal(o) or cancel_refusal(o) or await own_order_refusal(uow, o, cancel=True)


async def cancel_run(uow, o: Order, data, ctx) -> None:  # noqa: ARG001
    await OrderActions(uow, ctx.runtime.tasks)._run_cancel(o, ctx.reason)


async def reopen_check(uow, o: Order, ctx) -> BusinessError | None:
    if no := shadow_refusal(o) or reopen_refusal(o):
        return no
    if await OrderActions(uow, ctx.runtime.tasks)._made_a_940(o.id):
        return BusinessError("order.had_940", "a 940 was made for it: the warehouse may know it, so it stays cancelled")
    return None


async def reopen_run(uow, o: Order, data, ctx) -> None:  # noqa: ARG001
    await OrderActions(uow, ctx.runtime.tasks)._run_reopen(o, ctx.reason)


LATER_SENDS = "the Shopify write of the first 945, if its hold stopped it"


class Later945In(BaseModel):
    model_config = ConfigDict(extra="forbid")
    shipment_id: int  # the 945 the person compared


def _later_945(kind: str):
    """Compare the 945s: the 945 that waits on a held order is added (app/services/later_part.py), as the rule says it is."""
    async def check(uow, o: Order) -> BusinessError | None:
        if no := shadow_refusal(o):
            return no
        found = await later_part.waiting_for_press(uow.session, o)
        if found is None:
            return BusinessError("order.later_945", "no 945 of this order waits for a decision")
        a = found[2].answer
        if a.kind == kind:
            return None
        return BusinessError("order.later_945", f"this 945 cannot be added: {a.refused}" if a.kind is None else
                             "this 945 is not more than ordered" if a.kind == PART else "this 945 is more than ordered: " + above_words(a.over))

    async def run(uow, o: Order, data: Later945In, ctx) -> None:
        await later_part.press(uow, ctx.runtime.tasks, o, data.shipment_id, kind, ctx.reason)
    return check, run


part_check, part_run = _later_945(PART)
more_check, more_run = _later_945(MORE)


class ReleaseTo(BaseModel):
    model_config = ConfigDict(extra="forbid")
    to: str = Field(min_length=1, max_length=30)


async def release_check(uow, o: Order) -> BusinessError | None:  # noqa: ARG001
    # What it may be released to depends on its 945s: the run decides. Here only whether it is held at all.
    held = hold_exits(o.fulfillment_status, o.fulfillment_status_before_hold, cancelled_at_source=o.source_cancelled_at is not None, applied_945=True)
    return shadow_refusal(o) or (None if held else BusinessError("order.hold_exit", f"not on hold (it is {o.fulfillment_status})"))


async def release_run(uow, o: Order, data: ReleaseTo, ctx) -> None:
    await OrderActions(uow, ctx.runtime.tasks)._run_release(o, data.to, ctx.reason)


async def recheck_check(uow, o: Order) -> BusinessError | None:  # noqa: ARG001
    return None if o.fulfillment_status == F.REVIEW.value else BusinessError("order.not_in_review", "not in review")


async def recheck_prepare(uow, ids: list[int], ctx) -> dict[int, BarcodeLookup | None]:
    """The store's barcodes of every order in review, read before any order is locked: a slow store holds no row."""
    svc, out, stores = OrderService(uow), {}, {}
    for id in ids:
        o = await uow.session.get(Order, id)
        if o is None or o.fulfillment_status != F.REVIEW.value:
            continue
        key = (o.source_type, o.partner_code)
        if key not in stores:  # one lookup (and its cache) per store
            stores[key] = await svc._barcodes(o, ctx.runtime.container.shopify)
        await svc._read_barcodes(id, stores[key])
        out[id] = stores[key]
    return out


async def recheck_run(uow, o: Order, data, ctx) -> None:  # noqa: ARG001
    uow.set_reason("re-check review")
    remaining = await OrderSync(uow, ctx.runtime.intake.tasks).recheck(o, (ctx.prepared or {}).get(o.id))
    if remaining:
        ctx.note = "still in review: " + "; ".join(remaining)


def _draft(o: Order) -> BusinessError | None:
    if o.source_type != "MANUAL":
        return BusinessError("order.not_manual", "not a manual order")
    return None if o.fulfillment_status == F.DRAFT.value else BusinessError("order.not_draft", f"not a draft (it is {o.fulfillment_status})")


async def draft_check(uow, o: Order) -> BusinessError | None:
    return _draft(o) or await own_order_refusal(uow, o)  # sales.order.create alone: the person's own draft


async def submit_run(uow, o: Order, data: Any) -> None:  # noqa: ARG001
    await ManualOrderService(uow)._run_submit(o)


async def cancel_draft_run(uow, o: Order, data: Any) -> None:  # noqa: ARG001
    await ManualOrderService(uow)._run_cancel(o)


class ConfirmDelivery(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirmed_date: date | None = None  # none: each order on the date its delivery was due
    send: bool = False                  # and send each invoice that is then Ready, as the bulk confirmation always could


async def confirm_check(uow, o: Order) -> BusinessError | None:  # noqa: ARG001
    return shadow_refusal(o) or (None if o.invoice_status == Inv.WAITING_FOR_DELIVERY_CONFIRMATION.value else
        BusinessError("delivery.not_waiting", f"the order's invoice is {o.invoice_status}, not waiting for delivery confirmation"))


async def confirm_run(uow, o: Order, data: ConfirmDelivery, ctx) -> None:
    """FR-OB-31: in bulk, delivered = shipped less what is recorded as returned."""
    inv = await ctx.runtime.invoicing.confirm(uow, o.id, version=ANY_VERSION, confirmed_date=data.confirmed_date)  # run_action checked it
    if data.send and await InvoiceService(uow)._send_if_ready(ctx.runtime.invoicing, inv):
        ctx.note = "sent"


async def fulfil_check(uow, o: Order, ctx) -> BusinessError | None:
    return await refusal(ctx.runtime.shipments.refuse_fulfil(uow.session, o))


async def fulfil_run(uow, o: Order, data, ctx) -> None:  # noqa: ARG001
    uow.set_reason("Shopify: fulfil at the 997")
    await ctx.runtime.shipments.fulfil_at_997(uow, o.id, version=ANY_VERSION)  # run_action checked it


async def send_940_check(uow, o: Order, ctx) -> BusinessError | None:
    return await refusal(ctx.runtime.outbound.refuse_send(uow.session, o))


async def replace_940_check(uow, o: Order, ctx) -> BusinessError | None:
    return await refusal(ctx.runtime.outbound.refuse_send(uow.session, o, replace=True))


async def _send_940(uow, o: Order, ctx, *, replace: bool) -> None:
    doc = await OrderService(uow)._run_send_940(o.id, ctx.runtime.outbound, replace=replace, version=ANY_VERSION, reason=ctx.reason)  # run_action checked the version
    came_to(doc, ctx)


async def send_940_run(uow, o: Order, data, ctx) -> None:  # noqa: ARG001
    await _send_940(uow, o, ctx, replace=False)


async def replace_940_run(uow, o: Order, data, ctx) -> None:  # noqa: ARG001
    await _send_940(uow, o, ctx, replace=True)


ORDER_ACTIONS = ActionRegistry(OrderRepository, [
    *PAYMENT_ACTIONS.actions.values(),
    Action("recheck", label="Re-check", permission=OPERATE, check=recheck_check, run=recheck_run, prepare=recheck_prepare, context=True),
    Action("confirm_delivery", label="Confirm delivery", permission=OPERATE, input=ConfirmDelivery, check=confirm_check, run=confirm_run,
           context=True, also=lambda d: [INVOICE_MANAGE] if d.send else [], sends="each invoice that is then Ready, when asked"),
    # One at a time (user 2026-11-24): each is a decision about one order.
    # Cancel, Submit and Cancel draft: sales.order.create (an operator holds it through sales.order.operate); the check
    # keeps a person without sales.order.operate to their own manual orders (own_orders.py, user 2026-12-14).
    Action("cancel", label="Cancel order", permission=CREATE, check=cancel_check, run=cancel_run, context=True, bulk=False, reason="required",
           confirm="It is Sales' own record: nothing is written to Shopify, the warehouse or a partner."),
    Action("reopen", label="Reopen order", permission=OPERATE, check=reopen_check, check_context=True, run=reopen_run, context=True, bulk=False,
           reason="required", confirm="It goes back to Review and waits there: nothing is sent until it is re-checked."),
    Action("release_hold", label="Release hold", permission=OPERATE, input=ReleaseTo, check=release_check, run=release_run, context=True, bulk=False,
           reason="required", sends="the Shopify write its hold stopped, when released to Shipped"),
    # A second 945 (user 2026-11-25): nothing goes to Shopify for it and nobody is emailed. Two actions: the words differ.
    Action("apply_part_945", label="Apply the missing part", permission=OPERATE, input=Later945In, check=part_check, run=part_run, context=True,
           bulk=False, reason="required", sends=LATER_SENDS, confirm="Its quantities are added to what the first 945 shipped, and the order goes back to Shipped. "
           "Nothing is written to Shopify for it and nobody is emailed about it."),
    Action("apply_more_945", label="Apply, more than ordered", permission=OPERATE, input=Later945In, check=more_check, run=more_run, context=True,
           bulk=False, reason="required", sends=LATER_SENDS, confirm="Only for goods that left beside the first 945. A corrected 945 of the same goods must not be "
           "applied: the stock would be taken twice. Nothing is written to Shopify for it and nobody is emailed about it."),
    Action("fulfil_in_shopify", label="Fulfil in Shopify now", permission=OPERATE, check=fulfil_check, check_context=True, run=fulfil_run, context=True, bulk=False,
           sends="the fulfilment (or the archiving) of the order in Shopify"),
    Action("send_940", label="Send 940 now", permission=OPERATE, check=send_940_check, check_context=True, run=send_940_run, context=True, bulk=False,
           sends="a 940 to the warehouse"),
    Action("replace_940", label="Replace 940", permission=OPERATE, check=replace_940_check, check_context=True, run=replace_940_run, context=True,
           bulk=False, reason="required", sends="a new 940 to the warehouse, in place of the live one",
           confirm="The live 940 is marked Replaced and a new 940 with a new control number is sent. The warehouse then holds two 940s for "
                   "this order: make sure they cancel the first."),
    Action("submit_draft", label="Submit", permission=CREATE, check=draft_check, run=submit_run, bulk=False),
    Action("cancel_draft", label="Cancel draft", permission=CREATE, check=draft_check, run=cancel_draft_run, bulk=False),
])
