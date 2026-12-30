"""An order sent wrong, corrected and sent again (user 2026-11-13, as a transfer's amend): until the warehouse
has shipped it (no applied 945), a person changes a line's item or quantity, or takes a line off, with why.
The EA follow the item's units (never rounded, never a guessed factor). Then the 940 goes again: a live 940
is Replaced by a new one (FR-OB-03c); a rejected, failed or timed-out one is resent; a Pending order goes on
the next pass as usual. Retailer and manual orders only: a Shopify order's items come from the store."""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import select

from app.domain.order_rules import to_ea
from app.domain.status import Fulfillment as F
from app.models.config import Item, ItemUnit
from app.models.orders import Order, OrderLine
from app.models.shipments import Shipment
from app.platform.commands import ANY_VERSION, VersionArg, check_version
from app.platform.errors import BusinessError, NotFound
from app.services.system import oplog
from app.services.outbound.generated import came_to

# The PO's own details may be filled in until its 940 went out (a failed one never did).
FILLABLE = (F.REVIEW, F.PENDING, F.FAILED_940)
AMENDABLE = (F.PENDING, F.SENT_940, F.ACCEPTED_940, F.REJECTED_940, F.TIMEOUT_940, F.FAILED_940)
SOURCES = ("EDI_850", "MANUAL")


async def amend_order(uow, outbound, order_id: int, lines: list[dict[str, Any]], reason: str, *, carrier: str | None = None,
                      version: VersionArg = None) -> dict:
    s = uow.session
    o = await s.get(Order, order_id, with_for_update=True)
    if o is None:
        raise NotFound("Order", order_id)
    check_version(o, version, "this order")
    if o.historical:
        raise BusinessError("order.amend", "a historical order is not changed")
    if o.source_type not in SOURCES:
        raise BusinessError("order.amend_source", "a Shopify order's items come from the store: fix the item mapping, not the order")
    if F(o.fulfillment_status) not in AMENDABLE:
        raise BusinessError("order.amend", f"an order in {o.fulfillment_status} cannot be amended: only before the warehouse ships it")
    if (await s.execute(select(Shipment.id).where(Shipment.order_id == o.id, Shipment.applied.is_(True)))).first():
        raise BusinessError("order.amend", "the warehouse has shipped this order (945): it can no longer be amended")
    current = {ln.id: ln for ln in (await s.execute(select(OrderLine).where(OrderLine.order_id == o.id)
                                                    .order_by(OrderLine.line_no).with_for_update())).scalars()}
    codes = {str(x["item_code"]) for x in lines if x.get("item_code") and not x.get("removed")}
    items = {i.item_code for i in (await s.execute(select(Item).where(Item.item_code.in_(codes), Item.active.is_(True)))).scalars()}
    units: dict[str, dict[str, Decimal]] = {}
    for code, unit, factor in (await s.execute(select(ItemUnit.item_code, ItemUnit.unit, ItemUnit.factor_ea).where(
            ItemUnit.item_code.in_(codes), ItemUnit.active.is_(True)))).all():
        units.setdefault(code, {})[unit] = Decimal(factor)
    before, after, problems = [], [], []
    for x in lines:
        ln = current.get(int(x["id"]))
        if ln is None or ln.removed:
            raise BusinessError("order.amend_line", f"line {x['id']} is not on this order")
        before.append({"line": ln.line_no, "item": ln.item_code, "qty": str(ln.ordered_qty), "unit": ln.order_unit, "ea": ln.qty_ea})
        if x.get("removed"):
            ln.removed = True
            after.append({"line": ln.line_no, "removed": True})
            continue
        code, qty = str(x["item_code"]), Decimal(str(x["ordered_qty"]))
        if code not in items:
            problems.append(f"line {ln.line_no}: {code} is not an active item")
            continue
        ea, why = to_ea(qty, ln.order_unit, units.get(code, {}))
        if ea is None:
            problems.append(f"line {ln.line_no}: {why}")
            continue
        ln.item_code, ln.ordered_qty, ln.qty_ea = code, qty, ea
        ln.factor_ea = units.get(code, {}).get(ln.order_unit or "", Decimal(1) if ln.order_unit == "EA" else None)
        ln.problem = None
        after.append({"line": ln.line_no, "item": code, "qty": str(qty), "unit": ln.order_unit, "ea": ea})
    if problems:
        raise BusinessError("order.amend_line", "; ".join(problems))
    if all(ln.removed for ln in current.values()):
        raise BusinessError("order.amend_line", "an order needs at least one line: cancel it instead")
    if carrier is not None:
        if o.source_type != "MANUAL":
            raise BusinessError("order.amend", "only a manual order's carrier is chosen here")
        from app.services.config.settings import MANUAL_EXPRESS_OFFERED, SETTINGS
        if carrier == "Purolator Express" and not await SETTINGS.get(s, MANUAL_EXPRESS_OFFERED):
            raise BusinessError("order.carrier_express", "Purolator Express is not offered (Orders → Manual order settings)")
        before.append({"carrier": o.shipping_method})
        o.shipping_method = carrier
        after.append({"carrier": carrier})
    uow.set_reason(f"order amended: {reason}")
    await s.flush()
    status = F(o.fulfillment_status)
    sent = None
    if status in (F.SENT_940, F.ACCEPTED_940):
        sent = await outbound.send_now(uow, o.id, replace=True, version=ANY_VERSION, reason=reason)  # checked above
    elif status in (F.REJECTED_940, F.TIMEOUT_940, F.FAILED_940):
        sent = await outbound.send_now(uow, o.id, version=ANY_VERSION)
    problem = came_to(sent)[1] if sent else None
    await oplog.write(s, "INFO", "order", f"order {o.label} amended" + (f", {problem}" if problem else ", a new 940 goes" if sent else "") + f": {reason}",
                      order_id=o.id, document_id=sent.id if sent else None, context={"before": before, "after": after})
    await s.flush()
    return {"document_id": sent.id if sent else None, "sent": sent is not None and problem is None, "problem": problem}


async def fill_po_details(uow, tasks, order_id: int, *, requested: date | None, prices: dict[int, Decimal], reason: str,
                          version: VersionArg = None) -> list[str]:
    """User 2026-12-10: what the retailer's 850 left out, filled in by a person with where it came from (the retailer's
    email, its portal): the requested delivery date, and the price of a line that has none. A price the 850 gave is the
    PO's: what is billed instead is an invoice price (set_invoice_prices). Then the order is re-checked; what is still
    missing is the answer. A later 850 that says them wins; one that still does not leaves them (complete_850)."""
    from app.services.orders.orders import OrderSync  # it imports the outbound services
    s = uow.session
    o = await s.get(Order, order_id, with_for_update=True)
    if o is None:
        raise NotFound("Order", order_id)
    check_version(o, version, "this order")
    if o.historical or o.shadow:
        raise BusinessError("order.po_details", "a historical or test order is not changed")
    if o.source_type != "EDI_850":
        raise BusinessError("order.po_details_source", "only a retailer 850's details are filled in here")
    if F(o.fulfillment_status) not in FILLABLE:
        raise BusinessError("order.po_details", f"an order in {o.fulfillment_status} is not changed: only before its 940 goes")
    mine = {ln.id: ln for ln in (await s.execute(select(OrderLine).where(
        OrderLine.order_id == o.id, OrderLine.removed.is_(False)).with_for_update())).scalars()}
    said = []
    if requested is not None and requested != o.requested_delivery_date:
        said.append(f"requested delivery {o.requested_delivery_date or '—'} → {requested}")
        o.requested_delivery_date = requested
    for line_id, price in prices.items():
        ln = mine.get(line_id)
        if ln is None:
            raise BusinessError("order.line", f"line {line_id} is not an open line of this order", {"line_id": line_id})
        if ln.unit_price is not None:
            if ln.unit_price == price:
                continue
            raise BusinessError("order.po_price", f"line {ln.line_no} has the PO's price: bill another one with Edit invoice prices",
                                {"line_id": line_id})
        said.append(f"line {ln.line_no} {ln.item_code or ''} price {price}")
        ln.unit_price = price
    uow.set_reason(f"PO details: {reason}")
    if said:
        await oplog.write(s, "INFO", "order", f"order {o.label}: PO details filled in: {'; '.join(said)} — {reason}", order_id=o.id)
    await s.flush()
    return await OrderSync(uow, tasks).recheck(o)
