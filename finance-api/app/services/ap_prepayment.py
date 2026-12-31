"""Prepayments and the AP invoices they already paid part of.

An AP row is the vendor invoice at its full amount. When the order was prepaid,
a settlement PA deducts the prepayment (`prepayment_applied`) and pays only the
rest, and until 2026-12-31 nothing told the AP row: INV-2026-1293 showed
15,790.00 outstanding while PA-20261210-0008 had 8,177.50 left to pay.

Two things live here:

* **The credit.** An open AP row's `paid_amount` is the part of its invoice a
  prepayment has already paid, per the approved settlement PA. It is always
  DERIVED from the PAs (`recompute`), never taken from a caller, so the event
  (EPMS on approval), the sweep (app/tasks/ap_prepayment_scheduler.py) and a
  payment reversal all land on the same figure and repeating them is harmless.
  Nothing else writes paid_amount on an open row: payment writes the total and
  closes it.

* **The alert.** Orders prepaid and then invoiced in full are where the same
  goods get paid or carried twice. `findings` names them and `refresh_tasks`
  keeps one AP task per order, closed as soon as the condition is gone.
"""
from __future__ import annotations

import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.models.ap_invoice import DRAFT, OPEN_STATUSES, PARTIALLY_PAID, POSTED, VOID, ApInvoice
from app.models.mirrors import InvoicePoAllocation, PurchaseOrder
from app.models.pa import PaymentApplication
from app.models.pa_po_link import PaPoLink

_ZERO = Decimal("0")
_CENT = Decimal("0.01")
_SETTLING = ("settlement", "balance")
_APPROVED = ("approved", "processed")
_DEAD = ("cancelled", "rejected")


# ── the credit ───────────────────────────────────────────────────────────────

def _lists_any(ids: list[str]):
    return PaymentApplication.invoice_ids.has_any(sa.cast(ids, ARRAY(sa.Text)))


def split_applied(applied: Decimal, invoice_ids: list[str],
                  totals: dict[str, Decimal]) -> dict[str, Decimal]:
    """Spread one settlement's prepayment over its invoices, in the PA's order,
    each up to its own total."""
    out: dict[str, Decimal] = {}
    left = applied
    for i in dict.fromkeys(str(x) for x in invoice_ids):
        take = min(left, totals.get(i, _ZERO))
        if take > _ZERO:
            out[i] = take
            left -= take
    return out


async def credits_for(db: AsyncSession, invoice_ids: list[str]) -> dict[str, Decimal]:
    """{source invoice id: amount a prepayment has already paid of it}.

    Counts settlement PAs that are approved or paid, and only when the
    prepayment they deduct was itself paid: a deduction for money that never
    left (or came back) pays nothing."""
    if not invoice_ids:
        return {}
    prepay = aliased(PaymentApplication)
    pas = (await db.execute(
        select(PaymentApplication.invoice_ids, PaymentApplication.prepayment_applied)
        .join(prepay, prepay.id == PaymentApplication.prepayment_pa_id)
        .where(PaymentApplication.pa_type.in_(_SETTLING),
               PaymentApplication.status.in_(_APPROVED),
               PaymentApplication.prepayment_applied > 0,
               prepay.status == "processed",
               _lists_any(invoice_ids))
        .order_by(PaymentApplication.created_at, PaymentApplication.id)
    )).all()
    if not pas:
        return {}
    every = {uuid.UUID(str(i)) for ids, _ in pas for i in ids}
    totals = {str(i): t for i, t in (await db.execute(
        select(ApInvoice.source_invoice_id, ApInvoice.total_amount)
        .where(ApInvoice.source_invoice_id.in_(every)))).all()}
    left = dict(totals)
    out: dict[str, Decimal] = defaultdict(lambda: _ZERO)
    for ids, applied in pas:
        for i, amt in split_applied(applied, ids, left).items():
            out[i] += amt
            left[i] -= amt
    wanted = set(invoice_ids)
    return {i: v for i, v in out.items() if i in wanted}


async def recompute(db: AsyncSession, invoice_ids: list) -> int:
    """Bring the open EPMS AP rows of these invoices in step with their
    settlement PAs. Returns how many rows changed. Paid, void and draft rows
    are left alone. The caller commits."""
    ids = list(dict.fromkeys(str(i) for i in invoice_ids))
    if not ids:
        return 0
    await db.flush()
    credit = await credits_for(db, ids)
    rows = (await db.execute(select(ApInvoice).where(
        ApInvoice.source == "epms",
        ApInvoice.source_invoice_id.in_([uuid.UUID(i) for i in ids]),
        ApInvoice.status.in_(OPEN_STATUSES)).with_for_update())).scalars().all()
    changed = 0
    for ap in rows:
        want = credit.get(str(ap.source_invoice_id), _ZERO)
        if want > _ZERO:
            status = PARTIALLY_PAID
        elif ap.paid_amount > _ZERO:
            # The deduction is gone. A paid prepayment that lists the invoice
            # itself still leaves it partially paid (payment_execute's rule).
            held = (await db.execute(select(PaymentApplication.id).where(
                PaymentApplication.pa_type == "prepayment",
                PaymentApplication.status == "processed",
                _lists_any([str(ap.source_invoice_id)])).limit(1))).first()
            status = PARTIALLY_PAID if held else POSTED
        else:
            continue
        if ap.paid_amount != want or ap.status != status:
            ap.paid_amount, ap.status = want, status
            changed += 1
    await db.flush()
    return changed


async def recompute_all(db: AsyncSession) -> int:
    """The sweep: every invoice a settlement deducts a prepayment from, plus
    every open row still carrying a credit (its settlement may be gone)."""
    ids: set[str] = set()
    for (lst,) in (await db.execute(select(PaymentApplication.invoice_ids).where(
            PaymentApplication.pa_type.in_(_SETTLING),
            PaymentApplication.status == "approved",
            PaymentApplication.prepayment_applied > 0))).all():
        ids.update(str(i) for i in lst or [])
    ids.update(str(i) for i in (await db.execute(select(ApInvoice.source_invoice_id).where(
        ApInvoice.source == "epms", ApInvoice.status.in_(OPEN_STATUSES),
        ApInvoice.paid_amount > 0))).scalars())
    return await recompute(db, sorted(ids))


async def deduction_on(db: AsyncSession, invoice_id: uuid.UUID) -> tuple[str, Decimal] | None:
    """(settlement PA number, net payable) when a live settlement PA — approved
    or still on its way — deducts a prepayment from this invoice."""
    row = (await db.execute(
        select(PaymentApplication.pa_number, PaymentApplication.payment_amount).where(
            PaymentApplication.pa_type.in_(_SETTLING),
            PaymentApplication.status.not_in(_DEAD),
            PaymentApplication.prepayment_applied > 0,
            _lists_any([str(invoice_id)])).limit(1))).first()
    return (row[0], row[1]) if row else None


# ── the alert ────────────────────────────────────────────────────────────────

OVER_INVOICED = "over_invoiced"
REGULAR_PA = "regular_pa"
UNSETTLED = "unsettled"
#: Worst first: the title and the row badge show the first that applies.
KINDS = (REGULAR_PA, OVER_INVOICED, UNSETTLED)
URGENT = (REGULAR_PA, OVER_INVOICED)
#: Invoices may exceed the order by this much (rounding, a small extra) before
#: two of them on a prepaid order count as the same goods billed twice.
OVER_TOLERANCE = Decimal("0.01")

DOC_TYPE = "ap_prepayment"
TASK_TYPE = "resolve_ap_prepayment"
ROLE = "ap_clerk"
_LOCK_KEY = 2026123101


@dataclass
class Finding:
    kind: str
    po_id: uuid.UUID
    po_number: str
    vendor_name: str
    message: str
    #: AP rows the message is about — the ones badged on the list.
    ap_ids: list[uuid.UUID] = field(default_factory=list)


def _m(v: Decimal, ccy: str) -> str:
    return f"{v.quantize(_CENT):,.2f} {ccy}"


def _names(aps: list[ApInvoice]) -> str:
    return ", ".join(f"{a.vendor_invoice_number or a.source_ref} ({a.ap_invoice_number}, "
                     f"{_m(a.total_amount, a.currency)})" for a in aps)


async def findings(db: AsyncSession) -> list[Finding]:
    """Prepaid orders with an open AP invoice that needs AP to look at it."""
    prepaid: dict[uuid.UUID, list[PaymentApplication]] = defaultdict(list)
    pas = (await db.execute(select(PaymentApplication).where(
        PaymentApplication.pa_type == "prepayment",
        PaymentApplication.status == "processed",
        PaymentApplication.po_id.is_not(None)).order_by(PaymentApplication.created_at))).scalars().all()
    if not pas:
        return []
    links: dict[uuid.UUID, set[uuid.UUID]] = defaultdict(set)
    for pa_id, po_id in (await db.execute(select(PaPoLink.pa_id, PaPoLink.po_id).where(
            PaPoLink.pa_id.in_([p.id for p in pas])))).all():
        links[pa_id].add(po_id)
    for p in pas:
        for po_id in links[p.id] | {p.po_id}:
            prepaid[po_id].append(p)
    po_ids = list(prepaid)

    alloc: dict[tuple[uuid.UUID, uuid.UUID], Decimal] = {
        (i, p): amt for i, p, amt in (await db.execute(
            select(InvoicePoAllocation.invoice_id, InvoicePoAllocation.po_id,
                   sa.func.sum(InvoicePoAllocation.allocated_amount))
            .where(InvoicePoAllocation.po_id.in_(po_ids))
            .group_by(InvoicePoAllocation.invoice_id, InvoicePoAllocation.po_id))).all()}
    aps = (await db.execute(select(ApInvoice).where(
        ApInvoice.source == "epms", ApInvoice.status.not_in((DRAFT, VOID)),
        sa.or_(ApInvoice.po_id.in_(po_ids),
               ApInvoice.source_invoice_id.in_({i for i, _ in alloc})))
        .order_by(ApInvoice.ap_invoice_number))).scalars().all()
    by_po: dict[uuid.UUID, list[ApInvoice]] = defaultdict(list)
    for a in aps:
        on = {p for i, p in alloc if i == a.source_invoice_id} or {a.po_id}
        for po_id in on & set(po_ids):
            by_po[po_id].append(a)
    by_po = {k: v for k, v in by_po.items() if any(a.status in OPEN_STATUSES for a in v)}
    if not by_po:
        return []

    pos = {p.id: p for p in (await db.execute(select(PurchaseOrder).where(
        PurchaseOrder.id.in_(list(by_po))))).scalars()}
    inv_ids = [str(a.source_invoice_id) for v in by_po.values() for a in v]
    claims: dict[str, list[PaymentApplication]] = defaultdict(list)
    for pa in (await db.execute(select(PaymentApplication).where(
            PaymentApplication.status.not_in(_DEAD), _lists_any(inv_ids)))).scalars():
        for i in pa.invoice_ids:
            claims[str(i)].append(pa)
    settled_pos = set((await db.execute(
        select(PaymentApplication.po_id).where(
            PaymentApplication.pa_type.in_(_SETTLING), PaymentApplication.status.not_in(_DEAD),
            PaymentApplication.po_id.in_(list(by_po)))
        .union(select(PaPoLink.po_id).join(PaymentApplication, PaymentApplication.id == PaPoLink.pa_id)
               .where(PaymentApplication.pa_type.in_(_SETTLING),
                      PaymentApplication.status.not_in(_DEAD),
                      PaPoLink.po_id.in_(list(by_po)))))).scalars())

    out: list[Finding] = []
    for po_id, rows in by_po.items():
        po, pps = pos.get(po_id), prepaid[po_id]
        number = po.number if po else (pps[0].po_number or "")
        paid = _m(sum((p.payment_amount for p in pps), _ZERO), pps[0].currency)
        pp_names = ", ".join(p.pa_number for p in pps)
        open_rows = [a for a in rows if a.status in OPEN_STATUSES]

        def add(kind, msg, on):
            out.append(Finding(kind, po_id, number, pps[0].vendor_name, msg, [a.id for a in on]))

        if len(rows) > 1 and po is not None and po.subtotal and all(
                a.currency == po.currency for a in rows):
            billed = sum((alloc.get((a.source_invoice_id, po_id), a.amount) for a in rows), _ZERO)
            if billed > po.subtotal * (1 + OVER_TOLERANCE):
                loose = [a for a in open_rows if not claims[str(a.source_invoice_id)]] or open_rows
                add(OVER_INVOICED,
                    f"{len(rows)} invoices on prepaid order {number} add up to "
                    f"{_m(billed, po.currency)} before tax; the order is {_m(po.subtotal, po.currency)}. "
                    f"One may replace another. Check {_names(loose)}, and delete the invoice "
                    f"that was replaced.", loose)
        if po_id not in settled_pos:
            full = [a for a in open_rows if any(
                p.pa_type == "regular" for p in claims[str(a.source_invoice_id)])]
            if full:
                nos = ", ".join(sorted({p.pa_number for a in full
                                        for p in claims[str(a.source_invoice_id)]
                                        if p.pa_type == "regular"}))
                add(REGULAR_PA,
                    f"{nos} pays {_names(full)} without deducting the {paid} already prepaid on "
                    f"{number} ({pp_names}). Cancel it and raise a Settlement PA.", full)
            rest = [a for a in open_rows if a not in full]
            if rest:
                add(UNSETTLED,
                    f"{paid} is already prepaid on {number} ({pp_names}), but {_names(rest)} is "
                    f"open at its full amount. Raise a Settlement PA to deduct the prepayment.", rest)
    out.sort(key=lambda f: (KINDS.index(f.kind), f.po_number))
    return out


_TITLES = {
    REGULAR_PA: "Prepayment not deducted: {po} is about to be paid in full",
    OVER_INVOICED: "Prepaid order {po} is invoiced for more than its amount",
    UNSETTLED: "Prepaid order {po} has a full invoice and no settlement",
}


async def refresh_tasks(db: AsyncSession) -> dict[str, int]:
    """One open AP task per order with a finding; closed when it has none. The
    text follows the findings; a new title (a different problem) is emailed
    again, because notified_at NULL is what the EPMS task notifier picks up."""
    by_po: dict[uuid.UUID, list[Finding]] = defaultdict(list)
    for f in await findings(db):
        by_po[f.po_id].append(f)
    existing = {r.document_id: r for r in (await db.execute(text(
        "select id, document_id, title, description, priority from tasks "
        "where document_type = :d and is_completed is false"), {"d": DOC_TYPE})).all()}
    now = datetime.now(timezone.utc)
    done = {"raised": 0, "updated": 0, "closed": 0}
    for po_id, fs in by_po.items():
        title = _TITLES[fs[0].kind].format(po=fs[0].po_number)[:255]
        vals = {"t": title, "b": "\n\n".join(f.message for f in fs), "n": now,
                "p": "urgent" if any(f.kind in URGENT for f in fs) else "normal"}
        old = existing.pop(po_id, None)
        if old is None:
            await db.execute(text(
                "insert into tasks (id, type, priority, document_type, document_id, document_number, "
                "assigned_role, title, description, vendor, is_completed, created_at, updated_at) "
                "values (:id, :ty, :p, :d, :po, :no, :r, :t, :b, :v, false, :n, :n)"),
                {**vals, "id": uuid.uuid4(), "ty": TASK_TYPE, "d": DOC_TYPE, "po": po_id,
                 "no": fs[0].po_number, "r": ROLE, "v": fs[0].vendor_name})
            done["raised"] += 1
        elif (old.title, old.description, old.priority) != (vals["t"], vals["b"], vals["p"]):
            again = ", notified_at = null" if old.title != title else ""
            await db.execute(text(
                f"update tasks set title = :t, description = :b, priority = :p, updated_at = :n{again} "
                "where id = :id"), {**vals, "id": old.id})
            done["updated"] += 1
    for old in existing.values():
        await db.execute(text("update tasks set is_completed = true, completed_at = :n, "
                              "updated_at = :n where id = :id"), {"n": now, "id": old.id})
        done["closed"] += 1
    return done


async def run(db: AsyncSession) -> dict[str, int] | None:
    """One sweep: credits first, then the tasks. None when another replica
    holds the lock. The caller commits (which releases it)."""
    if not (await db.execute(text("select pg_try_advisory_xact_lock(:k)"), {"k": _LOCK_KEY})).scalar():
        return None
    credited = await recompute_all(db)
    return {"credited": credited, **await refresh_tasks(db)}
