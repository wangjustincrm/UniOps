"""A PO against its invoices and receipts, worked out by code.

"Is the invoice for PO-535-2609-02 over the PO, and by how much?" was answered
"difference 0.00, fully matched" (ISS-0016): the stored variance covers only
the PO lines an invoice was allocated to, so a line nobody invoiced — the
transport fee — never shows in it. "What is the three-way match result?" was
answered "not matched" for the same PO, because of the 22.60 that line leaves
and because the PO is partially received (ISS-0036) — neither of which the
rule looks at.

Both answers are arithmetic and a rule, so both are done here, from the rows
matching wrote (INV-3WM-001/002/006), and the chat layer says the result under
the reply whatever the narrator made of it.

Read-only. The PO must be visible to the caller and the caller must hold View
Invoices; an invoice reaches anyone who can see its PO (access_scope invoice),
so every invoice counted here is one they could open.
"""
from __future__ import annotations

from decimal import Decimal

from sqlalchemy import or_, select

from app.core.access_scope import is_gr_visible, is_po_visible
from app.core.po_facts import three_way_match_passed
from app.models.gr import GoodsReceipt
from app.models.invoice import Invoice
from app.models.invoice_allocation import InvoicePoAllocation
from app.models.po import PoLineItem, PurchaseOrder

# A GR in one of these is not evidence of anything (receipt_evidence).
_DEAD_GR = ("cancelled", "rejected")
_STATUS_NAMES = {"unmatched": "Unmatched", "match_review": "Pending Review",
                 "matched": "Matched", "exception": "Exception", "paid": "Paid",
                 "partially_paid": "Partially Paid", "cancelled": "Cancelled"}
def _date(value) -> str | None:
    if value is None:
        return None
    from app.core.display_dates import text_date
    return text_date(value)


async def compare(db, scope: dict, po_number: str) -> dict | None:
    """The PO's lines against everything invoiced on them, and its match facts.
    None when the PO is not there or not this caller's to see."""
    perms = scope.get("perms") or {}
    if perms and not perms.get("view_invoice", False):
        return None
    po = (await db.execute(select(PurchaseOrder).where(
        PurchaseOrder.number == po_number))).scalar_one_or_none()
    if po is None or not await is_po_visible(db, po.id, scope):
        return None

    lines = (await db.execute(select(PoLineItem).where(PoLineItem.po_id == po.id)
                              .order_by(PoLineItem.sort_order))).scalars().all()
    allocated_ids = select(InvoicePoAllocation.invoice_id).where(
        InvoicePoAllocation.po_id == po.id)
    invoices = (await db.execute(select(Invoice).where(
        or_(Invoice.po_id == po.id, Invoice.id.in_(allocated_ids)),
        Invoice.status != "cancelled").order_by(Invoice.internal_ref))).scalars().all()
    allocations = (await db.execute(select(InvoicePoAllocation).where(
        InvoicePoAllocation.po_id == po.id,
        InvoicePoAllocation.invoice_id.in_([i.id for i in invoices] or [None])))).scalars().all()
    receipts = (await db.execute(select(GoodsReceipt).where(
        GoodsReceipt.po_id == po.id, GoodsReceipt.status.notin_(_DEAD_GR))
        .order_by(GoodsReceipt.number))).scalars().all()

    on_line: dict = {}
    on_header = Decimal(0)
    allocated_invoices = set()
    for a in allocations:
        allocated_invoices.add(a.invoice_id)
        if a.po_line_id is None:
            on_header += Decimal(a.allocated_amount or 0)
        else:
            on_line[a.po_line_id] = on_line.get(a.po_line_id, Decimal(0)) + Decimal(a.allocated_amount or 0)
    # An invoice matched on the header with no allocation rows bills the PO as
    # a whole (INV-3WM-001: header allocations compare against the subtotal).
    for inv in invoices:
        if inv.id not in allocated_invoices and inv.po_id == po.id:
            on_header += Decimal(inv.amount or 0)

    line_rows = []
    for n, line in enumerate(lines, start=1):
        value = Decimal(line.line_total or 0)
        invoiced = on_line.get(line.id, Decimal(0))
        line_rows.append({"line": n, "description": line.description,
                          "value": str(value), "invoiced": str(invoiced),
                          "difference": str(invoiced - value)})
    po_pre_tax = Decimal(po.subtotal or 0)
    invoiced_pre_tax = sum((Decimal(r["invoiced"]) for r in line_rows), Decimal(0)) + on_header
    # Tax compared on the invoices' own figures, not re-computed.
    invoiced_total = sum((Decimal(i.total_amount or 0) for i in invoices), Decimal(0))

    # Their numbers only to a caller who may see this PO's goods receipts, as on the
    # GR pages (View GR and the GR scope; ISS-0289). Whether something was received
    # still decides the three-way match below.
    receipts_seen = bool(receipts) and await is_gr_visible(db, receipts[0], scope)
    linked_gr = [r.number for r in receipts] if receipts_seen else []
    # INV-3WM-006, by the one definition of it: matched to the PO (header or
    # allocation) and something received; no quantity is compared and
    # under-invoicing passes (INV-3WM-002).
    three_way = bool((await db.execute(select(three_way_match_passed(po.id)))).scalar())
    return {
        "po_number": po.number, "currency": po.currency,
        "po_pre_tax": str(po_pre_tax), "po_total": str(Decimal(po.total or 0)),
        "invoiced_pre_tax": str(invoiced_pre_tax), "invoiced_total": str(invoiced_total),
        "difference_pre_tax": str(invoiced_pre_tax - po_pre_tax),
        "difference_total": str(invoiced_total - Decimal(po.total or 0)),
        "over_the_po": invoiced_pre_tax > po_pre_tax,
        "lines": line_rows,
        "lines_not_invoiced": [r for r in line_rows if Decimal(r["invoiced"]) == 0
                               and Decimal(r["value"]) != 0],
        "invoices": [{"number": i.internal_ref, "status": i.status,
                      "status_name": _STATUS_NAMES.get(i.status, i.status),
                      "matched_on": _date(i.matched_at),
                      "pre_tax": str(Decimal(i.amount or 0)),
                      "total": str(Decimal(i.total_amount or 0))} for i in invoices],
        "goods_receipts": linked_gr,
        "goods_receipts_hidden": bool(receipts) and not receipts_seen,
        "three_way_matched": three_way,
    }


# ── PO progress: received, invoiced, paid (PRD draft AST-063, 2026-12-02) ─────
#
# "这张 PO 收了多少、开票多少、付了多少？" Each part only as far as the asker may
# see it, as on its own pages: the received quantities are on the PO's lines (the
# PO page shows them); invoices need View Invoices; payments are the PAs the asker
# may see. A PA that also pays other POs is listed but not added in: nothing
# records which part of it is for this PO.

_PAID_PA = ("processed", "paid")


async def progress(db, scope: dict, po_number: str) -> dict | None:
    """None when the PO is not there or not this caller's to see."""
    from app.core.access_scope import is_pa_visible
    from app.core.ontology import epms_owned_pa
    from app.crud.pa_links import pa_ids_for_po, po_ids_of_pa
    from app.models.pa import PaymentApplication

    po = (await db.execute(select(PurchaseOrder).where(
        PurchaseOrder.number == po_number))).scalar_one_or_none()
    if po is None or not await is_po_visible(db, po.id, scope):
        return None
    lines = (await db.execute(select(PoLineItem).where(PoLineItem.po_id == po.id))).scalars().all()
    ordered = sum((Decimal(l.line_total or 0) for l in lines), Decimal(0))
    received = sum((min(Decimal(l.received_qty or 0), Decimal(l.qty or 0)) * Decimal(l.unit_price or 0)
                    for l in lines), Decimal(0)).quantize(Decimal("0.01"))
    out = {"po_number": po.number, "currency": po.currency, "status": po.status,
           "po_pre_tax": str(Decimal(po.subtotal or 0)), "po_total": str(Decimal(po.total or 0)),
           "lines_value": str(ordered), "received_value": str(received),
           "invoiced": None, "payments": None}

    matched = await compare(db, scope, po_number)
    if matched is not None:
        out["invoiced"] = {"pre_tax": matched["invoiced_pre_tax"], "total": matched["invoiced_total"],
                           "invoices": len(matched["invoices"])}

    perms = scope.get("perms") or {}
    if not perms or perms.get("view_pa", False):
        pas = (await db.execute(select(PaymentApplication).where(
            PaymentApplication.id.in_(pa_ids_for_po(po.id)), epms_owned_pa())
            .order_by(PaymentApplication.pa_number))).scalars().all()
        own, shared = [], []
        for pa in pas:
            if pa.status not in _PAID_PA or not await is_pa_visible(db, pa, scope):
                continue
            others = (await db.execute(po_ids_of_pa(pa.id))).scalars().all()
            row = {"pa_number": pa.pa_number, "amount": str(Decimal(pa.payment_amount or 0)),
                   "currency": pa.currency}
            (shared if len(set(others) - {po.id}) else own).append(row)
        out["payments"] = {"paid_for_this_po": own, "paid_with_other_pos": shared,
                           "paid_total": str(sum((Decimal(p["amount"]) for p in own), Decimal(0)))}
    return out
