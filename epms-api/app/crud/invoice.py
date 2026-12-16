"""CRUD for Invoice with 3-way match logic."""
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import delete as sa_delete
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.core.currency import same_currency
from app.core.plant_time import fmt_date, plant_now
from app.crud._list_order import lower_text, sort_clauses
from app.crud import agreement as agreement_crud
from app.crud import agreement_receipt as agreement_receipt_crud
from app.crud import agreement_schedule as agreement_schedule_crud
from app.models.agreement import PurchaseAgreement
from app.models.agreement_receipt import AgreementReceipt
from app.models.agreement_schedule import AgreementPaymentSchedule
from app.models.gr import GoodsReceipt, GrLineItem
from app.models.invoice import Invoice
from app.models.invoice_allocation import InvoicePoAllocation
from app.models.invoice_tax_line import InvoiceTaxLine
from app.models.pa import PaymentApplication
from app.models.po import PoLineItem, PurchaseOrder
from app.models.task import Task
from app.models.user import User
from app.models.vendor import Vendor
from app.schemas.gr import DEAD_GR_STATUSES
from app.schemas.invoice import (
    AllocationInput,
    ClaimedReceipt,
    InvoiceCreate,
    InvoiceExceptionRequest,
    InvoiceMatchRequest,
    InvoiceUpdate,
)

logger = logging.getLogger(__name__)


# ── Claimed receipts (Task 5) ───────────────────────────────────────────────────

async def _cumulative_figures(
    db: AsyncSession, keys: list[tuple[uuid.UUID, uuid.UUID | None]],
) -> list[tuple[Decimal, Decimal]] | None:
    """(pre-tax invoiced by all invoices, PO pre-tax reference) per allocated
    (po_id, po_line_id) — the figures INV-3WM-001 measures variance on.

    A PO line is measured against what every invoice allocated to that line.
    A header-level allocation compares against the PO pre-tax subtotal, so it
    is measured against everything billed on the PO — line-level allocations
    of other invoices included (ISS-0229: a header match on a PO already
    billed in full line by line used to see only the header allocations and
    pass as "partially invoiced"). None when a reference no longer exists."""
    out: list[tuple[Decimal, Decimal]] = []
    for po_id, po_line_id in keys:
        if po_line_id is not None:
            reference = (await db.execute(
                select(PoLineItem.line_total).where(PoLineItem.id == po_line_id)
            )).scalar_one_or_none()
        else:
            reference = (await db.execute(
                select(PurchaseOrder.subtotal).where(PurchaseOrder.id == po_id)
            )).scalar_one_or_none()
        if reference is None:
            return None
        # Pre-tax on both sides: sum allocated_amount, not allocated_total.
        q = select(func.coalesce(func.sum(InvoicePoAllocation.allocated_amount), Decimal("0"))) \
            .where(InvoicePoAllocation.po_id == po_id)
        if po_line_id is not None:
            q = q.where(InvoicePoAllocation.po_line_id == po_line_id)
        invoiced = (await db.execute(q)).scalar_one() or Decimal("0")
        out.append((invoiced, reference))
    return out


def _out_of_tolerance_reason(prefix: str, figures: list[tuple[Decimal, Decimal]]) -> str:
    """Exception reason quoting the cumulative pre-tax figures that decided it
    (ISS-0129): the over-billed lines only when any is over, else all."""
    over = [(i, r) for i, r in figures if i > r] or figures
    invoiced = sum((i for i, _ in over), Decimal("0"))
    reference = sum((r for _, r in over), Decimal("0"))
    return (f"{prefix} (all invoices pre-tax {invoiced:.2f} "
            f"vs PO pre-tax {reference:.2f})")


async def attach_cumulative_variance(db: AsyncSession, invoice: Invoice) -> None:
    """Put the variance that decides Matched / Exception on the invoice for its
    detail page (ISS-0129). match() measures each allocated PO line against the
    pre-tax amount every invoice allocated to it (INV-3WM-001); the header
    `variance` is this invoice alone against the PO, which on a second bill for
    the same goods reads "+0%" while the invoice sits in Exception.

    Same query as match() step 4, run now, so it also reflects invoices matched
    to those lines after this one. When any line is over-billed, the figure is
    the over-billed lines only (what raises the Exception); otherwise the net.
    """
    rows = [a for a in (invoice.allocations or [])]
    if not rows:
        return
    keys = list(dict.fromkeys((a.po_id, a.po_line_id) for a in rows))
    figures = await _cumulative_figures(db, keys)
    if figures is None:
        return
    per_key = [(invoiced - reference, reference) for invoiced, reference in figures]
    over = [(v, r) for v, r in per_key if v > Decimal("0")]
    chosen = over or per_key
    variance = sum((v for v, _ in chosen), Decimal("0"))
    reference = sum((r for _, r in chosen), Decimal("0"))
    invoice.cumulative_variance = variance
    invoice.cumulative_variance_pct = (
        (variance / reference * 100).quantize(Decimal("0.0001"))
        if reference != Decimal("0") else Decimal("0"))

    # A header-level key is measured against everything billed on the PO
    # (ISS-0229), so its "other invoices" are every invoice on that PO.
    conds = [and_(InvoicePoAllocation.po_id == po_id,
                  InvoicePoAllocation.po_line_id == po_line_id) if po_line_id is not None
             else InvoicePoAllocation.po_id == po_id
             for po_id, po_line_id in keys]
    invoice.cumulative_other_invoices = list((await db.execute(
        select(Invoice.internal_ref).distinct()
        .join(InvoicePoAllocation, InvoicePoAllocation.invoice_id == Invoice.id)
        .where(or_(*conds), Invoice.id != invoice.id)
        .order_by(Invoice.internal_ref)
    )).scalars().all())


async def attach_gr_value_pre_tax(db: AsyncSession, invoice: Invoice) -> None:
    """Put the linked receipts' value on the invoice PRE-TAX, for the 3-Way
    Match tab, where the PO figure (po_total) and the variance are pre-tax.

    `gr_value` is the plain sum of GR line_total, and a GR line is priced from
    its PO line. On a PO mirrored from NC the line amount is NC's TAX-INCLUSIVE
    norigtaxmny (and the price norigtaxprice), while the PO header subtotal is
    the pre-tax norigmny — so a receipt against an NC PO reads "PO 492.80 /
    GR 556.86" for the same goods. Those lines are brought back to pre-tax
    with that PO's own pre-tax share, subtotal / (subtotal + tax_amount): NC
    keeps no per-line pre-tax amount on our side, and NC's subtotal and tax are
    the sums of its lines, so the PO-wide share is exact for a single-rate PO.
    A line a buyer added on this side (no nc_source_pk) is already pre-tax.

    Detail endpoint only. Leaves None when no receipt is linked.
    """
    gr_ids: list[uuid.UUID] = []
    for g in (invoice.gr_ids or ([str(invoice.gr_id)] if invoice.gr_id else [])):
        try:
            gr_ids.append(uuid.UUID(str(g)))
        except ValueError:
            continue
    if not gr_ids:
        invoice.gr_value_pre_tax = None
        return
    rows = (await db.execute(
        select(GrLineItem.line_total, GrLineItem.nc_source_pk,
               PoLineItem.nc_source_pk, PurchaseOrder.subtotal, PurchaseOrder.tax_amount)
        .join(GoodsReceipt, GoodsReceipt.id == GrLineItem.gr_id)
        .join(PurchaseOrder, PurchaseOrder.id == GoodsReceipt.po_id)
        .outerjoin(PoLineItem, PoLineItem.id == GrLineItem.po_line_id)
        .where(GrLineItem.gr_id.in_(gr_ids))
    )).all()
    total = Decimal("0")
    for line_total, gr_nc_pk, po_line_nc_pk, subtotal, tax_amount in rows:
        amount = line_total or Decimal("0")
        # A GR line whose PO line is gone (SET NULL) still tells by its own
        # nc_source_pk whether NC priced it.
        tax_inclusive = po_line_nc_pk is not None or gr_nc_pk is not None
        gross = (subtotal or Decimal("0")) + (tax_amount or Decimal("0"))
        if tax_inclusive and gross != Decimal("0"):
            amount = amount * (subtotal or Decimal("0")) / gross
        total += amount
    invoice.gr_value_pre_tax = total.quantize(Decimal("0.01"))


async def attach_claimed_receipts(db: AsyncSession, invoices: list) -> None:
    """Inject `claimed_receipts` onto ORM invoice instances, batched.

    Mirrors api/v1/invoices.py::_attach_match_assignees — same call-site
    pattern, same "decorate the ORM object in place" shape — except the
    source is `Invoice.receipt_ids` (a JSONB array of receipt id strings)
    instead of the Task table.

    Single `WHERE AgreementReceipt.id IN (...)` query across every invoice
    being serialised, never one query per invoice: the ids from ALL invoices
    in `invoices` are unioned first, fetched in one round trip, then handed
    back out per-invoice from an in-memory dict. This exists specifically to
    feed the invoice LIST endpoint (a page of invoices), so an O(n) query
    count here would reintroduce the exact N+1 this helper is meant to avoid.

    See schemas/invoice.py::ClaimedReceipt for why this data has to ride on
    the invoice's own read permission (view_invoice) rather than the
    dedicated, more narrowly gated receipts route.
    """
    all_ids: set[uuid.UUID] = set()
    for inv in invoices:
        for rid in (inv.receipt_ids or []):
            try:
                all_ids.add(rid if isinstance(rid, uuid.UUID) else uuid.UUID(str(rid)))
            except (ValueError, AttributeError, TypeError):
                continue

    receipts_by_id: dict[uuid.UUID, AgreementReceipt] = {}
    if all_ids:
        rows = (await db.execute(
            select(AgreementReceipt).where(AgreementReceipt.id.in_(all_ids))
        )).scalars().all()
        receipts_by_id = {r.id: r for r in rows}

    for inv in invoices:
        claimed: list[ClaimedReceipt] = []
        for rid in (inv.receipt_ids or []):
            try:
                key = rid if isinstance(rid, uuid.UUID) else uuid.UUID(str(rid))
            except (ValueError, AttributeError, TypeError):
                continue
            receipt = receipts_by_id.get(key)
            if receipt is None:
                continue
            # total_amount stays exactly what the receipt holds — None for a
            # delivery/service receipt that never had an amount, NOT coerced
            # to 0 (see ClaimedReceipt's docstring: a later task sums only
            # the priced receipts, and a coerced 0 would make an invoice
            # whose only evidence is a delivery note report a variance equal
            # to the whole invoice — a false alarm shown to a PA approver).
            claimed.append(ClaimedReceipt(
                id=receipt.id,
                receipt_ref=receipt.receipt_ref,
                receipt_date=receipt.receipt_date,
                receipt_type=receipt.receipt_type,
                total_amount=receipt.total_amount,
                vendor_name=receipt.vendor_name,
            ))
        # Mirrors receipt_ids' own convention (see Invoice.receipt_ids /
        # crud/invoice.py's release path): empty means None, not [].
        inv.claimed_receipts = claimed or None


async def attach_allocation_display_fields(db: AsyncSession, invoices: list) -> None:
    """Inject `po_number` + `po_line_description` + `po_reference` onto each
    invoice's allocation rows, batched — display-only fields resolved at read time,
    never stored on `InvoicePoAllocation` (see that model).

    Same batching shape as `attach_claimed_receipts` above: every `po_id`
    and every `po_line_id` across ALL allocations of ALL invoices being
    serialised is unioned first, each resolved with a single
    `WHERE id IN (...)` query, then handed back out per-allocation from an
    in-memory dict. Must be called from both the detail path (get_by_id)
    and the LIST path (get_all, a whole page of invoices) — an O(n) query
    count here is a hot-path N+1 that would run on every invoice list load.

    `inv.allocations` itself is loaded via `lazy="selectin"` on the Invoice
    model, so accessing it here across many invoices is already a single
    batched query, not the N+1 this function guards against.
    """
    all_allocs = [a for inv in invoices for a in (inv.allocations or [])]
    if not all_allocs:
        return

    po_ids = {a.po_id for a in all_allocs}
    line_ids = {a.po_line_id for a in all_allocs if a.po_line_id is not None}

    po_numbers: dict = {}
    po_subtotals: dict = {}
    if po_ids:
        for pid, number, subtotal in (await db.execute(
            select(PurchaseOrder.id, PurchaseOrder.number, PurchaseOrder.subtotal)
            .where(PurchaseOrder.id.in_(po_ids))
        )).all():
            po_numbers[pid] = number
            po_subtotals[pid] = subtotal

    line_descs: dict = {}
    line_totals: dict = {}
    if line_ids:
        for lid, desc, total in (await db.execute(
            select(PoLineItem.id, PoLineItem.description, PoLineItem.line_total)
            .where(PoLineItem.id.in_(line_ids))
        )).all():
            line_descs[lid] = desc
            line_totals[lid] = total

    for a in all_allocs:
        a.po_number = po_numbers.get(a.po_id)
        a.po_line_description = line_descs.get(a.po_line_id) if a.po_line_id else None
        a.po_reference = (line_totals.get(a.po_line_id) if a.po_line_id
                          else po_subtotals.get(a.po_id))


# ── Number generation ──────────────────────────────────────────────────────────

def within_tolerance(variance: Decimal, variance_pct: Decimal | None, tolerance_pct: Decimal) -> bool:
    """FIN-AP-001 rule: exact match always passes; non-zero variance passes only
    when a positive tolerance is configured and |variance_pct| stays within it."""
    if variance == Decimal("0"):
        return True
    if tolerance_pct <= Decimal("0") or variance_pct is None:
        return False
    return abs(variance_pct) <= tolerance_pct


async def _match_tolerance_pct(db: AsyncSession) -> Decimal:
    from app.models.config import CompanyConfig
    cfg = (await db.execute(select(CompanyConfig).limit(1))).scalar_one_or_none()
    value = getattr(cfg, "invoice_match_tolerance_pct", None) if cfg else None
    return value if value is not None else Decimal("0")


async def _next_ref(db: AsyncSession) -> str:
    """INV-YYYY-NNNN: the year it was entered, then the next number never used
    in that year — a deleted invoice's number is not handed out again (see
    app.models.document_counter). Shared with the Freight upload."""
    from uniops_numbering import next_number
    from app.models.document_counter import DocumentCounter
    year = plant_now().strftime("%Y")
    return await next_number(db, Invoice.internal_ref, f"INV-{year}-", width=4, counter=DocumentCounter)


# ── Reads ──────────────────────────────────────────────────────────────────────

# Sortable columns of the invoice list (sort=<key>&dir=asc|desc). Each key sorts
# what its column SHOWS: the "Invoice #" of the Unmatched/Exceptions tabs is the
# internal ref, "Upload Date" is created_at (uploaded_at is derived from it),
# "Status" is the badge label, not the code.
_INVOICE_STATUS_LABEL = case(
    (Invoice.status == "unmatched", "Unmatched"),
    (Invoice.status == "matched", "Matched"),
    (Invoice.status == "exception", "Exception"),
    (Invoice.status == "match_review", "Pending Review"),
    (Invoice.status == "approved", "Approved"),
    (Invoice.status == "partially_paid", "Partially Paid"),
    (Invoice.status == "paid", "Paid"),
    else_=Invoice.status,
)
def _cumulative_variance_exprs():
    """(variance, variance_pct) of attach_cumulative_variance as SQL, per row of
    a list query on Invoice: the Exceptions list shows and sorts by the figure
    the invoice page shows (ISS-0401, INV-3WM-001). NULL when the invoice has no
    allocation or a reference is gone — the caller then keeps the stored one."""
    a = InvoicePoAllocation.__table__.alias("own_alloc")
    keys = (select(a.c.po_id, a.c.po_line_id).distinct()
            .where(a.c.invoice_id == Invoice.id).correlate(Invoice).subquery("cum_keys"))
    b = InvoicePoAllocation.__table__.alias("all_alloc")
    invoiced = (select(func.coalesce(func.sum(b.c.allocated_amount), 0))
                .where(b.c.po_id == keys.c.po_id,
                       or_(keys.c.po_line_id.is_(None), b.c.po_line_id == keys.c.po_line_id))
                .scalar_subquery())
    reference = case(
        (keys.c.po_line_id.is_(None),
         select(PurchaseOrder.subtotal).where(PurchaseOrder.id == keys.c.po_id).scalar_subquery()),
        else_=select(PoLineItem.line_total).where(PoLineItem.id == keys.c.po_line_id).scalar_subquery())
    per_key = select((invoiced - reference).label("v"), reference.label("ref")).select_from(keys) \
        .subquery("cum_per_key")
    any_over = func.bool_or(per_key.c.v > 0)
    gone = func.bool_or(per_key.c.ref.is_(None))
    var = case((gone, None), (any_over, func.sum(per_key.c.v).filter(per_key.c.v > 0)),
               else_=func.sum(per_key.c.v))
    ref = case((any_over, func.sum(per_key.c.ref).filter(per_key.c.v > 0)),
               else_=func.sum(per_key.c.ref))
    pct = case((gone, None), (ref == 0, 0), else_=func.round(var / ref * 100, 4))
    return (select(var).select_from(per_key).scalar_subquery(),
            select(pct).select_from(per_key).scalar_subquery())


_CUM_VAR, _CUM_PCT = _cumulative_variance_exprs()
# An Exception row is listed with its cumulative figure (above); others keep theirs.
_LIST_VARIANCE = case((Invoice.status == "exception", func.coalesce(_CUM_VAR, Invoice.variance)),
                      else_=Invoice.variance)
_LIST_VARIANCE_PCT = case((Invoice.status == "exception", func.coalesce(_CUM_PCT, Invoice.variance_pct)),
                          else_=Invoice.variance_pct)


INVOICE_SORTABLE = {
    "internal_ref": lower_text(Invoice.internal_ref),
    "vendor_name": lower_text(Invoice.vendor_name),
    "vendor_invoice_number": lower_text(Invoice.vendor_invoice_number),
    "total_amount": Invoice.total_amount,
    "invoice_date": Invoice.invoice_date,
    "due_date": Invoice.due_date,
    "uploaded_at": Invoice.created_at,
    # SLA badge = days since upload, so "least elapsed first" is newest upload.
    "sla": func.now() - Invoice.created_at,
    "status": func.lower(_INVOICE_STATUS_LABEL),
    "po_number": lower_text(Invoice.po_number),
    "po_total": Invoice.po_total,
    "variance": _LIST_VARIANCE,
    "variance_pct": _LIST_VARIANCE_PCT,
}


async def get_all(
    db: AsyncSession,
    *,
    status: str | None = None,
    vendor_id: uuid.UUID | None = None,
    po_id: uuid.UUID | None = None,
    agreement_id: uuid.UUID | None = None,
    search: str | None = None,
    sort: str | None = None,
    dir: str = "asc",
    overdue: bool = False,
    po_ids_subq=None,
    own_uploads_user_id: uuid.UUID | None = None,
    task_user_id: uuid.UUID | None = None,
    freight_visible: bool = False,
    agreement_visible: bool = False,
    agr_ids_subq=None,
    direct_subq=None,
    route: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[Invoice], int]:
    from sqlalchemy import or_
    q = select(Invoice)

    if po_ids_subq is not None or own_uploads_user_id is not None or task_user_id is not None:
        # Conditions live in core/ontology.invoice_scope_conditions so this list
        # and the assistant's controlled query admit exactly the same rows.
        from app.core.ontology import invoice_scope_conditions
        scope_conds = await invoice_scope_conditions(
            db, po_ids_subq, own_uploads_user_id, task_user_id,
            freight_visible=freight_visible,
            agreement_visible=agreement_visible, agr_ids_subq=agr_ids_subq,
            direct_subq=direct_subq)
        q = q.where(or_(*scope_conds))

    if status:
        q = q.where(Invoice.status == status)
    if vendor_id:
        q = q.where(Invoice.vendor_id == vendor_id)
    if po_id:
        alloc_by_po = select(InvoicePoAllocation.invoice_id).where(
            InvoicePoAllocation.po_id == po_id
        )
        q = q.where(or_(Invoice.po_id == po_id, Invoice.id.in_(alloc_by_po)))
    if agreement_id:
        q = q.where(Invoice.agreement_id == agreement_id)
    if route in ("agreement", "freight", "direct"):
        q = q.where(Invoice.match_route == route)
    elif route == "po":
        # Legacy rows carry NULL; everything that is not one of the three
        # non-PO routes is a PO invoice.
        q = q.where(func.coalesce(Invoice.match_route, "po").notin_(
            ("agreement", "freight", "direct")))
    if search and search.strip():
        term = f"%{search.strip()}%"
        q = q.where(or_(
            Invoice.internal_ref.ilike(term),
            Invoice.vendor_name.ilike(term),
            Invoice.vendor_invoice_number.ilike(term),
            Invoice.po_number.ilike(term),
            # Every PO the invoice is split over, not just the header one (ISS-0401).
            Invoice.id.in_(
                select(InvoicePoAllocation.invoice_id)
                .join(PurchaseOrder, PurchaseOrder.id == InvoicePoAllocation.po_id)
                .where(PurchaseOrder.number.ilike(term))),
        ))
    if overdue:
        # "Overdue" has to mean the same thing here as in the list's Due Date
        # column, or the filter hides rows the column paints red and vice
        # versa. Two halves, both load-bearing:
        #   - today is the PLANT's calendar day, not the container's. The API
        #     runs in UTC, so a server-side CURRENT_DATE flips over at 20:00
        #     local and would report a full extra day of invoices as overdue
        #     every evening.
        #   - a paid invoice is never chased. Without this the filter is
        #     dominated by historic settled invoices, which is precisely the
        #     noise it exists to cut through.
        # The condition itself is Invoice.overdue, shared with the Assistant's
        # invoice.overdue field so the two count the same rows (ISS-0013).
        q = q.where(Invoice.overdue)
    total: int = (await db.execute(select(func.count()).select_from(q.subquery()))).scalar_one()
    offset = (page - 1) * page_size
    # created_at desc stays the default AND the tiebreaker: several invoices
    # routinely share a due date, and without a stable second key the same row
    # can appear on two pages or on none.
    # Legacy form `sort=-due_date` (descending) is still accepted.
    if sort is not None and sort.startswith("-"):
        sort, dir = sort[1:], "desc"
    ordering = sort_clauses(sort, dir, INVOICE_SORTABLE,
                            tiebreak=[Invoice.created_at.desc(), Invoice.id])
    if ordering is None:
        ordering = [Invoice.created_at.desc()]
    items = list((await db.execute(
        q.order_by(*ordering).offset(offset).limit(page_size)
    )).scalars().all())
    await attach_allocation_display_fields(db, items)
    exceptions = [i.id for i in items if i.status == "exception"]
    if exceptions:
        figures = {iid: (v, p) for iid, v, p in (await db.execute(
            select(Invoice.id, _CUM_VAR, _CUM_PCT).where(Invoice.id.in_(exceptions)))).all()}
        for inv in items:
            v, p = figures.get(inv.id, (None, None))
            if v is not None:
                inv.cumulative_variance = v
                inv.cumulative_variance_pct = p
    return items, total


async def get_by_id(db: AsyncSession, invoice_id: uuid.UUID) -> Invoice | None:
    result = await db.execute(select(Invoice).where(Invoice.id == invoice_id))
    inv = result.scalar_one_or_none()
    if inv is None:
        return None
    # Enrich allocations with human-readable PO number + PO line description
    # (display only — resolved at read time, not stored on the allocation row).
    await attach_allocation_display_fields(db, [inv])
    return inv


async def is_visible(db: AsyncSession, invoice: Invoice, scope: dict) -> bool:
    """Return True if this invoice falls within the user's access scope."""
    from sqlalchemy import or_
    from app.core.access_scope import scope_is_requester
    po_ids_subq = scope["po_subq"]
    user_id = scope["user_id"]
    role = scope["role"]

    conds = []
    if po_ids_subq is not None:
        alloc_scope = select(InvoicePoAllocation.invoice_id).where(
            InvoicePoAllocation.po_id.in_(po_ids_subq)
        )
        conds.append(Invoice.po_id.in_(po_ids_subq))
        conds.append(Invoice.id.in_(alloc_scope))
    if scope_is_requester(scope):  # primary or additional Requester (ISS-0282)
        conds.append(Invoice.uploaded_by == user_id)
    # Task-based visibility: if the user has an open match_invoice task for this
    # invoice, they can see it regardless of department/PO scope. Widened with
    # anyone currently delegating their approvals to this user (same rationale
    # as access_scope's _open_task_doc_ids callers).
    from app.core.access_scope import _open_task_doc_ids
    from app.core.delegation import active_delegator_ids
    task_user_ids = {user_id} | await active_delegator_ids(db, user_id)
    conds.append(Invoice.id.in_(await _open_task_doc_ids(db, user_id, task_user_ids, "invoice")))
    # Matcher retention: once a user has matched an invoice they retain visibility
    # even after their task is completed (you can see what you acted on).
    conds.append(Invoice.matched_by == user_id)
    # On a Direct PA the caller may open (ontology.invoice_scope_conditions).
    if scope.get("direct_subq") is not None:
        from app.core.ontology import direct_pa_invoice_cond
        conds.append(direct_pa_invoice_cond(scope["direct_subq"]))

    if not conds:
        return True  # unrestricted

    result = await db.execute(
        select(Invoice.id).where(Invoice.id == invoice.id).where(or_(*conds))
    )
    return result.scalar_one_or_none() is not None


# ── Create ─────────────────────────────────────────────────────────────────────

async def create(
    db: AsyncSession,
    payload: InvoiceCreate,
    vendor_name: str,
    uploaded_by: uuid.UUID,
) -> Invoice:
    ref = await _next_ref(db)
    total_amount = payload.amount + payload.tax_amount

    # Pre-link PO number if po_id given
    po_number: str | None = None
    if payload.po_id:
        result = await db.execute(
            select(PurchaseOrder.number).where(PurchaseOrder.id == payload.po_id)
        )
        po_number = result.scalar_one_or_none()

    uploader_result = await db.execute(select(User.full_name).where(User.id == uploaded_by))
    uploaded_by_name = uploader_result.scalar_one_or_none()

    invoice = Invoice(
        internal_ref=ref,
        vendor_invoice_number=payload.vendor_invoice_number,
        vendor_id=payload.vendor_id,
        vendor_name=vendor_name,
        amount=payload.amount,
        tax_amount=payload.tax_amount,
        total_amount=total_amount,
        currency=payload.currency,
        invoice_date=payload.invoice_date,
        due_date=payload.due_date,
        line_items=[item.model_dump(mode="json") for item in payload.line_items],
        file_name=payload.file_name,
        file_size=payload.file_size,
        notes=payload.notes,
        uploaded_by=uploaded_by,
        uploaded_by_name=uploaded_by_name,
        po_id=payload.po_id,
        po_number=po_number,
    )
    db.add(invoice)
    await db.flush()
    await db.refresh(invoice)
    return invoice


# ── 3-way match ────────────────────────────────────────────────────────────────

class AllocationImbalance(ValueError):
    """Raised when allocations don't sum to the invoice total (→ HTTP 422)."""


class LegacyMatchUnsupported(ValueError):
    """Raised when a legacy match request can't be expressed as one header-level
    allocation (→ HTTP 422)."""


class FeeOnlyLinkRequired(ValueError):
    """Raised when a fee-only invoice (no PO allocations) is confirmed without a
    reference PO to link it to (→ HTTP 422)."""


class AgreementMatchInvalid(Exception):
    """The invoice cannot be matched to the requested agreement (→ HTTP 422)."""


async def _normalize_allocations(invoice: Invoice, req: InvoiceMatchRequest) -> list[AllocationInput]:
    """Return the effective allocation list. Legacy single-PO requests become one
    PO-header-level allocation covering the full invoice total."""
    if req.allocations is not None:
        return req.allocations
    if req.po_id is None:
        raise ValueError("Either allocations or po_id is required")
    if req.po_line_ids and len(req.po_line_ids) > 1:
        # The legacy shim can only reference ONE PO line — earlier versions silently
        # dropped the rest and compared the full invoice against the first line.
        raise LegacyMatchUnsupported(
            "Multiple PO lines require line-level allocations — send the 'allocations' field instead of po_line_ids"
        )
    line_id = None
    if invoice.line_items:
        line_id = invoice.line_items[0].get("id")
    if line_id is None:
        line_id = str(uuid.uuid4())
    po_line_id = req.po_line_ids[0] if req.po_line_ids else None
    return [AllocationInput(
        invoice_line_id=uuid.UUID(str(line_id)),
        po_id=req.po_id,
        po_line_id=po_line_id,
        allocated_amount=invoice.amount,
        allocated_tax=Decimal("0"),
    )]


async def _apply_gr_selection(
    db: AsyncSession, invoice: Invoice, gr_ids: list[uuid.UUID] | None,
) -> None:
    """Derive the scalar gr_id / gr_number / gr_value (and the normalized gr_ids)
    on the invoice from a GR selection. Shared by match() and update() so a GR
    selection lands consistently even for fee-only / reference-only invoices,
    which carry no InvoicePoAllocation rows and therefore never flow through
    rematch_from_existing → match() (which returns early when there are no
    allocations, leaving gr_id NULL and breaking the 3-Way Match view + the PA
    receipt gate). An empty list clears the selection. Idempotent — sets absolute
    values, never appends, so a later match() recomputing the same GRs is a no-op."""
    effective = list(gr_ids or [])
    if not effective:
        invoice.gr_id = None
        invoice.gr_number = None
        invoice.gr_value = None
        invoice.gr_ids = None
        return
    gr_value_total = Decimal("0")
    gr_numbers: list[str] = []
    first_gr_id: uuid.UUID | None = None
    for gid in effective:
        gr_obj = (await db.execute(select(GoodsReceipt).where(GoodsReceipt.id == gid))).scalar_one_or_none()
        if gr_obj:
            if first_gr_id is None:
                first_gr_id = gr_obj.id
            gr_numbers.append(gr_obj.number)
            gr_value_total += sum((it.line_total for it in gr_obj.line_items), Decimal("0"))
    invoice.gr_id = first_gr_id
    invoice.gr_number = ", ".join(gr_numbers) if gr_numbers else None
    invoice.gr_value = gr_value_total
    invoice.gr_ids = [str(gid) for gid in effective]


# GRs in these states never represent received goods, so they must never be
# auto-attached to an invoice (a user can still pick one by hand). Defined in
# schemas.gr so crud.po.po_has_receipt_evidence reads the same set — one
# definition, not two that can drift.
_DEAD_GR_STATUSES = DEAD_GR_STATUSES


async def _discover_grs_for_allocations(
    db: AsyncSession, allocs: list[AllocationInput],
) -> list[uuid.UUID]:
    """GRs that already received what these allocations bill — the mirror image of
    gr.crud._autofill_gr_to_matched_invoices, for the "received first, invoiced
    later" order that the GR-create hook cannot cover.

    Line-level allocations route by po_line_id; header-level ones (total-value
    match / legacy shim) carry no line, so they fall back to every live GR on the
    PO. Oldest first, so gr_id (the scalar) lands on the earliest receipt.
    """
    line_ids = [a.po_line_id for a in allocs if a.po_line_id is not None]
    header_po_ids = [a.po_id for a in allocs if a.po_line_id is None]
    found: list[uuid.UUID] = []
    if line_ids:
        receiving_grs = select(GrLineItem.gr_id).where(GrLineItem.po_line_id.in_(line_ids))
        found += (await db.execute(
            select(GoodsReceipt.id)
            .where(GoodsReceipt.id.in_(receiving_grs),
                   GoodsReceipt.status.not_in(_DEAD_GR_STATUSES))
            .order_by(GoodsReceipt.created_at)
        )).scalars().all()
    if header_po_ids:
        found += (await db.execute(
            select(GoodsReceipt.id)
            .where(GoodsReceipt.po_id.in_(header_po_ids),
                   GoodsReceipt.status.not_in(_DEAD_GR_STATUSES))
            .order_by(GoodsReceipt.created_at)
        )).scalars().all()
    seen: set[uuid.UUID] = set()
    return [g for g in found if not (g in seen or seen.add(g))]


async def _recompute_consumed(db: AsyncSession, agreement_id: uuid.UUID) -> None:
    """consumed_amount is derived, never incremented.

    Deriving it from the invoice set makes re-match idempotent: incrementing
    would double-count every correction, and the number drives the NTE warning
    banner AP looks at.

    Pre-tax (Invoice.amount), like the Not-to-Exceed and the stage / period
    amounts it is compared with (ISS-0128): summing the tax-inclusive total put
    an agreement invoiced exactly to its stages over its ceiling by the tax.
    """
    total = (await db.execute(
        select(func.coalesce(func.sum(Invoice.amount), Decimal("0")))
        .where(Invoice.agreement_id == agreement_id)
    )).scalar_one()
    agr = (await db.execute(
        select(PurchaseAgreement).where(PurchaseAgreement.id == agreement_id)
    )).scalar_one()
    agr.consumed_amount = total


def _set_agreement_link(invoice: Invoice, agr: PurchaseAgreement | None) -> None:
    """The ONE place that writes agreement_id/agreement_number/agreement_type —
    three denormalized fields on Invoice that must always move together
    (fix-round 2, guardrail 1). Before this, three call sites each set (or
    cleared) all three by hand; nothing in the schema enforces that they stay
    in sync, and this codebase has already been burned once by exactly this
    failure shape — invoices.receipt_ids drifting out of sync with
    agreement_receipts.invoice_id because a release path forgot to touch one
    side (see the docstring history on _release_agreement_evidence). Routing
    every write through one function makes "set two of the three" a
    compile-time impossibility rather than a code-review hope.

    `agr=None` clears all three (route switch to PO, or a rejected match
    detaching the agreement link entirely) — the two ARE the only shapes any
    caller needs; nothing ever wants to change one field of the triple in
    isolation.
    """
    if agr is None:
        invoice.agreement_id = None
        invoice.agreement_number = None
        invoice.agreement_type = None
    else:
        invoice.agreement_id = agr.id
        invoice.agreement_number = agr.number
        invoice.agreement_type = agr.agreement_type


async def _match_to_agreement(
    db: AsyncSession, invoice: Invoice, req: InvoiceMatchRequest, matched_by: uuid.UUID,
    require_review: bool = False,
) -> Invoice:
    agr = (await db.execute(
        select(PurchaseAgreement).where(PurchaseAgreement.id == req.agreement_id)
    )).scalar_one_or_none()
    if agr is None:
        raise ValueError(f"Agreement {req.agreement_id} not found")
    if agr.vendor_id != invoice.vendor_id:
        raise AgreementMatchInvalid(
            "Agreement must belong to the same vendor as the invoice")

    # One rule, one implementation. This used to be a Python rewrite of
    # crud/agreement.py::_admissible_predicate ("same predicate as an interval
    # comparison instead of an integer day difference"). The two agreed only
    # because the rule was inert — status "active" short-circuited before any
    # date was read. Now that the validity window is load-bearing (see
    # _admissible_predicate) their date sources genuinely differ: SQL
    # `literal(today)` evaluated server-side vs a process-local date.today().
    # Call the predicate instead of restating it.
    if agr.agreement_type == "deposit":
        raise AgreementMatchInvalid(
            f"Agreement {agr.number} is a deposit agreement — it takes no invoices. "
            "Its deposit is paid from the agreement's attachments.")
    if not await agreement_crud.is_admissible(db, agr):
        raise AgreementMatchInvalid(
            f"Agreement {agr.number} is not open for new spend "
            f"(status={agr.status}, valid to {fmt_date(agr.valid_to)} + {agr.grace_days or 0}d grace); "
            "renew it before matching invoices to it.")

    # Review fix (Important #1, Task 5 round 1): release any evidence this
    # invoice is CURRENTLY holding — a claimed schedule row and/or claimed
    # agreement receipts — before the type branch below claims new evidence
    # (or falls back to the no-evidence reason). Without this, a rematch
    # through this function (e.g. Data Maintenance resets invoice.status back
    # to "unmatched" with no release hook, then the invoice is POSTed to
    # /match again) silently overwrites invoice.receipt_ids /
    # invoice.schedule_id — the previously-claimed rows stay
    # "reconciled"/"received" with invoice_id still pointing at this invoice
    # forever, and since _release_agreement_evidence only ever discovers rows
    # via invoice.receipt_ids/.schedule_id, they become permanently
    # unreachable (update()/void() both refuse a reconciled receipt; there is
    # no UI path back to open). This also covers switching agreement TYPE
    # (house_account holding receipts → recurring/milestone claiming a
    # schedule row): the old code never touched receipt_ids in that branch at
    # all, leaving a stale pointer at a receipt that now belongs to nobody's
    # current match.
    # No-op when the invoice holds neither (the normal first-time-match case).
    if invoice.receipt_ids or invoice.schedule_id:
        await _release_agreement_evidence(db, invoice)

    # 1A 曾把**所有**协议匹配都当成"无凭证付款":那时协议匹配确实没有任何凭证。
    # 1B 之后 recurring 有排期行 + 履约确认、milestone 有阶段行,都是真凭证 ——
    # 再统一标 legacy 会把每一张正常的周期账单算进协议详情页的
    # "settled without receipt" 计数里,那个健康度指标就废了。
    claimed_row = None
    if agr.agreement_type == "house_account":
        # Task 6: 匹配 = 只做关联。凭证挂载是发票详情页上的另一件事,无凭证结算的
        # 声明也在那里(Task 7/8) —— 两者都不该卡住"这张票属于这份协议"这个独立
        # 事实。唯一的硬约束在 PA 闸门(api/v1/pa.py):起付款时才要求要么有凭证、
        # 要么有显式声明。这里既不设 legacy_settlement 也不清它 —— 一张已经声明
        # 过无凭证的发票改挂到另一份协议时,那个声明依然成立,与挂在哪份协议
        # 无关(receipt_ids/schedule_id 已在函数开头的释放调用里清空,不在这重复)。
        pass
    else:
        invoice.legacy_settlement = False
        invoice.legacy_settlement_reason = None
        if agr.agreement_type == "recurring":
            # Whole-branch review finding: spec §4.3 step 5's manual-assignment
            # escape hatch was never built — an invoice that FIFO can't claim
            # (out of tolerance / schedule exhausted) used to be permanently
            # stuck: it lands in match_review with schedule_id NULL, approving
            # it there never sets schedule_id (PA then 422s "not linked to a
            # billing period" with no way to resolve), and rejecting it just
            # re-runs the SAME FIFO row against the SAME tolerance. An explicit
            # req.schedule_id here is a human overriding that FIFO/tolerance
            # decision on purpose, so it claims the row directly and skips the
            # amount check entirely.
            if req.schedule_id is not None:
                try:
                    claimed_row = await agreement_schedule_crud.claim_specific_period(
                        db, agr, invoice, req.schedule_id)
                except ValueError as exc:
                    raise AgreementMatchInvalid(str(exc)) from exc
                await agreement_schedule_crud.create_confirm_task(db, agr, claimed_row)
            else:
                claimed_row = await agreement_schedule_crud.claim_next_period(db, agr, invoice)
                if claimed_row is None:
                    # 认不到期次(超容差 / 无候选行)就不猜,停在复核队列由人工指定。
                    require_review = True
                else:
                    # recurring 免 GR —— 履约确认是它唯一的代偿,认领成功就派任务。
                    await agreement_schedule_crud.create_confirm_task(db, agr, claimed_row)
        else:   # milestone
            if req.schedule_id is None:
                raise AgreementMatchInvalid(
                    "Pick the milestone stage this invoice pays for")
            try:
                claimed_row = await agreement_schedule_crud.claim_milestone(
                    db, agr, invoice, req.schedule_id)
            except ValueError as exc:
                raise AgreementMatchInvalid(str(exc)) from exc

    previous_agreement_id = invoice.agreement_id

    # Clear any PO-route state so a re-routed invoice doesn't carry stale links.
    await db.execute(sa_delete(InvoicePoAllocation).where(
        InvoicePoAllocation.invoice_id == invoice.id))
    invoice.po_id = None
    invoice.po_number = None
    invoice.matched_po_line_ids = None
    invoice.matched_reference_total = None
    invoice.gr_ids = None
    invoice.gr_id = None
    invoice.gr_number = None

    _set_agreement_link(invoice, agr)
    invoice.match_route = "agreement"
    invoice.schedule_id = claimed_row.id if claimed_row else None
    # An explicit req.schedule_id (the manual-assignment escape hatch above)
    # is a human overriding FIFO/tolerance on purpose — it must not read as
    # "automatic" just because a row got claimed. Milestone is never "auto"
    # either (schedule_id is always caller-picked there), which this
    # expression already captured via the agreement_type=="recurring" guard.
    invoice.match_route_auto = (
        agr.agreement_type == "recurring" and claimed_row is not None
        and req.schedule_id is None
    )
    invoice.po_total = Decimal("0")
    invoice.gr_value = None
    invoice.variance = Decimal("0")
    invoice.variance_pct = Decimal("0")
    invoice.exception_reason = None
    invoice.matched_at = datetime.now(timezone.utc)
    invoice.matched_by = matched_by
    invoice.matched_by_name = (await db.execute(
        select(User.full_name).where(User.id == matched_by)
    )).scalar_one_or_none()
    # Mirrors the PO branch's require_review gate (code review finding,
    # 2026-08-07): the PO branch only enters "match_review" when a delegated
    # (non-AP, non-uploader) caller matched AND the numbers show a non-zero
    # variance — a zero-variance PO match is objectively confirmed against a
    # PO line, so a delegate can complete it terminally without a second set
    # of eyes. The agreement route has no such objective reference at all
    # (no PO line, no GR — that is the entire point of legacy_settlement), so
    # there is never a "this is independently verified" case to exempt: if
    # require_review is set, every agreement match by a delegate goes to
    # review, full stop. Skipping this would leave the LEAST-evidenced route
    # with the WEAKEST control, backwards from what require_review exists to
    # guard against.
    invoice.status = "match_review" if require_review else "matched"

    await db.flush()
    # consumed_amount must reflect BOTH sides of a route change: the newly-linked
    # agreement gains this invoice, and — if the invoice previously pointed at a
    # different agreement — that agreement must shed it, or its consumed_amount
    # stays permanently inflated by an invoice it no longer backs.
    await _recompute_consumed(db, agr.id)
    if previous_agreement_id and previous_agreement_id != agr.id:
        await _recompute_consumed(db, previous_agreement_id)
    await db.commit()
    await db.refresh(invoice)
    return invoice


async def _release_agreement_evidence(db: AsyncSession, invoice: Invoice) -> None:
    """Release every piece of agreement-side evidence an invoice holds — the
    claimed AgreementPaymentSchedule row (single) and any claimed
    AgreementReceipt rows (potentially several) — back to unclaimed, when
    the invoice that claimed them is being detached from its agreement
    (route switch, or a match_review rejection).

    Renamed from _release_schedule_row (Task 4): it now covers both kinds of
    evidence a purchase agreement can substitute for a goods receipt —
    schedule rows for recurring agreements, agreement receipts for house
    accounts — because Phase 1B already learned the hard way (twice) what
    happens when a release path is duplicated instead of shared: one call
    site drifts and silently skips the release. Same helper, same three call
    sites, now wider scope.

    Extracted (code review finding, Task 7 fix round) so the release logic
    lives in exactly one place: originally only match()'s agreement→PO
    cleanup called this, but review_match()'s reject path detaches the same
    agreement link without ever touching schedule_id — leaving the period
    permanently marked "received" against an invoice that no longer backs
    it, so it can never be claimed by a later invoice and silently
    under-reports what's still owed. Both call sites now share this.

    Whole-branch review finding (4a/4b), two more gaps in the same release:

    4a — a release used to leave accepted_by/accepted_at standing on the row.
    A delegate's match claims a period and a manager confirms it; AP then
    rejects the match → the row released back to "pending" but STILL stamped
    confirmed. A later invoice re-claims that same period and sails straight
    past the PA gate (`accepted_at IS NULL`) — paid with nobody having
    confirmed service for ITS billing cycle. The stamp describes the invoice
    being detached, not the period in the abstract, so it must go with it.

    4b — release never completed the open confirm_period task either, so a
    later re-claim's create_confirm_task adds a SECOND task with the same
    document_number. agreements.py's confirm endpoint used to look that task
    up with `.scalar_one_or_none()`, which raises MultipleResultsFound (a 500)
    the instant that happens — and the period becomes permanently
    unconfirmable. (crud.confirm_period already tolerates duplicates via
    `.scalars().all()`; the two layers now agree.)
    """
    if invoice.schedule_id is not None:
        claimed_row = (await db.execute(
            select(AgreementPaymentSchedule).where(
                AgreementPaymentSchedule.id == invoice.schedule_id)
        )).scalar_one_or_none()
        if claimed_row is not None:
            # 一期多票(2026-10-03):成员关系以 invoice.schedule_id 为准,
            # row.invoice_id 只是"第一张"。这一期还剩别的发票时,行保持
            # received、确认与任务原样不动(剩下的票确认人都看过),只把
            # row.invoice_id 挪到剩下的某一张上。
            remaining = (
                await agreement_schedule_crud.period_invoices(db, claimed_row.id, exclude_id=invoice.id)
                if claimed_row.schedule_type == "period" else []
            )
            if remaining:
                if claimed_row.invoice_id == invoice.id:
                    claimed_row.invoice_id = remaining[0].id
            # Deferred minor from Task 6, folded in here: only release a row this
            # SAME invoice actually holds. invoice.schedule_id should always point
            # back at a row whose invoice_id mirrors it (both are only ever set
            # together, by claim_next_period / claim_specific_period /
            # claim_milestone) — but if that invariant were ever broken by a bug
            # elsewhere, blindly releasing here would silently steal a period a
            # DIFFERENT invoice is legitimately holding.
            elif claimed_row.invoice_id not in (invoice.id, None):
                logger.error(
                    "_release_agreement_evidence: schedule row %s is claimed by "
                    "invoice %s, not %s (invoice.schedule_id pointed at it "
                    "anyway) — leaving the row untouched, only clearing "
                    "invoice.schedule_id",
                    claimed_row.id, claimed_row.invoice_id, invoice.id,
                )
            else:
                claimed_row.status = "pending"
                claimed_row.invoice_id = None
                claimed_row.accepted_by = None
                claimed_row.accepted_at = None
                if claimed_row.period_label is not None:
                    agr_number = (await db.execute(
                        select(PurchaseAgreement.number).where(
                            PurchaseAgreement.id == claimed_row.agreement_id)
                    )).scalar_one_or_none()
                    if agr_number is not None:
                        open_tasks = (await db.execute(
                            select(Task).where(
                                Task.document_type == "agr",
                                Task.document_id == claimed_row.agreement_id,
                                Task.type == "confirm_period",
                                Task.document_number == f"{agr_number} · {claimed_row.period_label}",
                                Task.is_completed.is_(False),
                            )
                        )).scalars().all()
                        now = datetime.now(timezone.utc)
                        for t in open_tasks:
                            t.is_completed = True
                            t.completed_at = now
        invoice.schedule_id = None

    # 凭证释放 —— 与排期行同理,但凭证是**多张**:invoice.receipt_ids 是数组。
    # 逐张放回 open 并清 invoice_id;只动确实由这张发票持有的行(防止把别的
    # 发票刚认领的同一张凭证抢回来 —— 当前不可达,但 Task 6 的匹配分支会写
    # 这个字段,不变量要自己成立,不能依赖调用方)。
    receipt_ids = invoice.receipt_ids or []
    if receipt_ids:
        rows = (await db.execute(
            select(AgreementReceipt).where(AgreementReceipt.id.in_(receipt_ids))
        )).scalars().all()
        for row in rows:
            if row.invoice_id != invoice.id:
                logger.warning(
                    "_release_agreement_evidence: receipt %s is claimed by invoice %s, "
                    "not %s — leaving it alone", row.id, row.invoice_id, invoice.id)
                continue
            row.status = "open"
            row.invoice_id = None
    invoice.receipt_ids = None
    invoice.receipt_variance_reason = None
    await db.flush()


async def _invoice_referenced_by_active_pa(
    db: AsyncSession, invoice_id: uuid.UUID,
) -> PaymentApplication | None:
    """The non-cancelled Payment Application that already lists this invoice
    in its invoice_ids JSONB array, or None if there isn't one.

    Fix-round 3 review finding (N4): used to return a plain bool. Callers
    need more than yes/no to write a useful 422 — a blanket "cancel that
    payment application first" is actionable only when the blocking PA is
    still in draft/returned (approval-api's valid_cancel for pa/pa_dir is
    exactly `("draft", "returned")`, crud/engine.py:114-129); telling a
    caller to cancel a submitted/in_review/approved/processed PA is an
    instruction the approval engine will simply refuse. Returning the PA
    itself lets the 422 name it (pa_number + status) and leave the "can I
    cancel this" judgment to whoever reads that — this function still only
    ever asserts WHETHER a blocking PA exists; the WHERE clause below,
    and therefore what counts as "referenced", is unchanged from fix-round 1.

    Fix-round 1 review finding (Important #1): set_receipts /
    settle_without_receipt had NO status gate at all — an invoice's uploader
    (always passes _require_invoice_match_access, see is_uploader there)
    could PUT an empty receipt list onto an invoice a PA has already been
    raised — even PAID — against. That would release its claimed receipts
    back to `open` for a DIFFERENT invoice to claim (the same paper receipt
    backing two payments) or plant an irreversible legacy_settlement=True
    flag on an invoice that already cleared payment. Nothing else in the
    request path catches this: an invoice's own `status` is not a reliable
    substitute for checking the PA reference directly, because it only ever
    flips away from "matched"/"approved" once a payment actually EXECUTES —
    via finance-api's payment executor for a normal, real-money PA
    (finance-api/app/crud/payment_execute.py, which writes `inv.status =
    "paid"`/`"partially_paid"` straight into this same shared `invoices`
    table through its own mirrored model — see finance-api/app/models/
    mirrors.py's "status-write mirror" of Invoice), or via
    `_mark_invoices_paid` (crud/pa.py:378) for the zero-cash settlement path
    only (called from exactly one place, `finalize_settlement_reconciliation`,
    crud/pa.py:355, where the prepayment already covers the invoice so no
    payment executor runs at all). Either way, that flip happens LATE — only
    once money has actually moved. For the entire stretch a PA sits in
    draft/submitted/in_review/approved with this invoice already in its
    `invoice_ids`, the invoice's status looks IDENTICAL to one no PA has
    ever touched. A status check would miss that whole window; checking
    `invoice_ids` directly does not. And the house_account evidence gate in
    api/v1/pa.py's
    `_validate_agreement_pa_invoices` only runs when a PA is CREATED or its
    invoice_ids are PATCHed — never continuously, so it cannot itself catch
    evidence being pulled out from under a PA that already exists.

    "Referenced" is checked via JSONB containment (`invoice_ids @>
    [str(invoice_id)]`) rather than joining through Invoice, because
    PaymentApplication.invoice_ids has no FK back to invoices (shared table,
    OA/finance also write it) — the JSONB array is the only link there is.
    `status != "cancelled"` matches this codebase's convention for "PA is
    still live" (a cancelled PA no longer holds a real claim on the invoice's
    evidence).
    """
    return (await db.execute(
        select(PaymentApplication)
        .where(PaymentApplication.invoice_ids.contains([str(invoice_id)]),
               PaymentApplication.status != "cancelled")
        .limit(1)
    )).scalars().first()


@dataclass(frozen=True)
class UnlinkBlocker:
    """Why an invoice's receipt link must not be torn down right now.

    `code` is stable and machine-readable so callers can phrase their own
    message: the AP-facing unmatch endpoints answer with a 422 aimed at the
    person who clicked Unmatch, while Data Maintenance has to explain the same
    three facts to an admin who was trying to delete the GOODS RECEIPT and may
    not even know this invoice exists.
    """
    code: str                                   # agreement | in_payment | claimed_by_pa
    invoice_ref: str
    invoice_status: str
    pa_number: str | None = None
    pa_status: str | None = None


async def gr_unlink_blocker(db: AsyncSession, invoice: Invoice) -> UnlinkBlocker | None:
    """The three conditions that make withdrawing an invoice's GR link unsafe,
    in ONE place so the AP route and the admin route can never drift apart.

    Order matters: an agreement invoice has po_id NULL, so the agreement check
    has to come before anything that reasons about the PO match.
    """
    if invoice.match_route == "agreement" or invoice.agreement_id is not None:
        return UnlinkBlocker("agreement", invoice.internal_ref, invoice.status)
    return await payment_blocker(db, invoice)


async def payment_blocker(db: AsyncSession, invoice: Invoice) -> UnlinkBlocker | None:
    """The two payment-side conditions of gr_unlink_blocker, on their own: the
    invoice has entered payment, or a live PA lists it. Unmatch Agreement needs
    exactly these (the agreement check is what it exists to get past)."""
    if invoice.status in ("approved", "paid"):
        return UnlinkBlocker("in_payment", invoice.internal_ref, invoice.status)
    # The invoice's own status is NOT a substitute: it only flips to
    # approved/paid once money moves, so for the whole stretch a PA sits in
    # draft/submitted/in_review/approved holding this invoice, the invoice
    # looks untouched. See _invoice_referenced_by_active_pa.
    pa = await _invoice_referenced_by_active_pa(db, invoice.id)
    if pa is not None:
        return UnlinkBlocker("claimed_by_pa", invoice.internal_ref, invoice.status,
                             pa.pa_number, pa.status)
    return None


async def set_receipts(
    db: AsyncSession, invoice: Invoice, receipt_ids: list[uuid.UUID],
    variance_reason: str | None,
) -> Invoice:
    """全量覆盖一张发票持有的凭证集合(Task 7:挂凭证是发票详情页上独立于
    /match 的一个动作 —— 见 InvoiceMatchRequest 上那段关于 Task 6 拆分的注释)。

    先无条件释放当前持有的全部凭证,再认领入参里的 —— 而不是做增量 diff。
    理由:diff 要同时维护"新增"和"移除"两条路径,而本项目在释放这件事上
    已经被咬过多次(每次都是某一条路径漏了释放,参见 _release_agreement_evidence
    的开发历史)。释放-再认领只有一条路径,多余的写入换来一个不可能漏的
    不变式:调用后 invoice.receipt_ids 永远等于且只等于 receipt_ids 里能通过
    claim() 校验的那些 id(空列表 → 什么都不认领,等价于清空)。

    Fix-round 1 (Important #1): refuses to touch an invoice a non-cancelled
    PA already references — see _invoice_referenced_by_active_pa. Checked
    BEFORE the release call runs, so a rejected request leaves every
    currently-claimed receipt untouched.

    Fix-round 1 (Minor #6): unlike `claim()` (crud/agreement_receipt.py),
    which is deliberately written to make NO assumption about its caller's
    session behavior, THIS function's atomicity is not self-contained — it
    releases first and claims second, two separate flushes with no
    savepoint between them, so "the release happened but the reclaim
    failed" is a real intermediate state this function can pass through.
    Whether that intermediate state ever reaches the database (vs. being
    rolled back as if it never happened) depends entirely on the CALLER's
    session. The only caller today is `PUT /invoices/{id}/receipts`
    (api/v1/invoices.py), whose session is a request-scoped one from
    app/db/session.py's get_session dependency — it rolls back on any raised
    exception, which is what makes a rejected PUT observably a no-op end to
    end. A caller with a session that does NOT roll back on ValueError would
    not get that guarantee for free from this function alone.
    """
    blocking_pa = await _invoice_referenced_by_active_pa(db, invoice.id)
    if blocking_pa is not None:
        raise ValueError(
            f"This invoice is still referenced by payment application "
            f"{blocking_pa.pa_number} ({blocking_pa.status}); resolve that "
            f"payment application before this invoice's receipt evidence "
            f"can be changed.")

    agr = (await db.execute(
        select(PurchaseAgreement).where(PurchaseAgreement.id == invoice.agreement_id)
    )).scalar_one_or_none()
    if agr is None:
        raise ValueError("Invoice is not matched to an agreement")

    await _release_agreement_evidence(db, invoice)

    if receipt_ids:
        claimed = await agreement_receipt_crud.claim(db, agr, receipt_ids, invoice)
        reason = (variance_reason or "").strip() or None
        # PRD AGR-032 "with a reason if amounts differ" (ISS-0116). Same
        # comparison InvoiceReceiptsPanel shows and the PA's "Receipts differ
        # from invoice by …" line reads (matchVariance.ts receiptSummary):
        # tax-inclusive totals, only receipts that carry an amount, to the cent.
        # Nothing priced selected = nothing to compare. Raised after the claim
        # on purpose: the request session rolls the release + claim back.
        priced = [r.total_amount for r in claimed if r.total_amount is not None]
        if priced and reason is None:
            selected = sum(priced, Decimal("0")).quantize(Decimal("0.01"))
            billed = Decimal(invoice.total_amount).quantize(Decimal("0.01"))
            if selected != billed:
                raise ValueError(
                    f"The selected receipts total {invoice.currency} {selected} but the "
                    f"invoice is {invoice.currency} {billed} (difference "
                    f"{selected - billed:+}). Explain the difference before saving "
                    f"the receipt evidence.")
        invoice.receipt_ids = [str(r.id) for r in claimed]
        invoice.receipt_variance_reason = reason
        # 挂上了凭证就不再是无凭证结算 —— 这两个状态互斥,协议详情页那个
        # 健康度计数依赖它们互斥才有意义。
        invoice.legacy_settlement = False
        invoice.legacy_settlement_reason = None
    await db.flush()
    return invoice


async def settle_without_receipt(
    db: AsyncSession, invoice: Invoice, reason: str,
) -> Invoice:
    """显式声明这张发票没有任何签收凭证(Task 7:PA 闸门在起付款时要求要么
    有凭证、要么有这个声明——见 api/v1/pa.py)。

    先释放它可能还持有的凭证:一张自称无凭证的发票不该继续锁着几份真凭证,
    那些凭证会永久卡在 reconciled 且没有任何界面能放它们回来(update()/void()
    都拒绝该状态)。

    Fix-round 1 (Important #1): refuses an invoice a non-cancelled PA already
    references, same as set_receipts — otherwise this could plant an
    irreversible "settled without receipt" flag on an invoice that has
    already cleared payment.

    Fix-round 1 (Minor #5): mirrors set_receipts' agreement_id check
    (Important #1's sibling gap) — without it, a plain PO-matched invoice
    (agreement_id NULL, already 3-way matched with a real GR) could be
    stamped legacy_settlement=True too. That flag doesn't bypass anything
    (api/v1/pa.py only reads it inside the house_account branch), but
    InvoiceDetailPage.tsx renders "settled without receipt evidence" on it
    regardless of route — a false, confusing claim on an invoice that has
    perfectly good GR evidence.
    """
    blocking_pa = await _invoice_referenced_by_active_pa(db, invoice.id)
    if blocking_pa is not None:
        raise ValueError(
            f"This invoice is still referenced by payment application "
            f"{blocking_pa.pa_number} ({blocking_pa.status}); resolve that "
            f"payment application before this invoice's settlement status "
            f"can be changed.")
    agr = (await db.execute(
        select(PurchaseAgreement).where(PurchaseAgreement.id == invoice.agreement_id)
    )).scalar_one_or_none()
    if agr is None:
        raise ValueError("Invoice is not matched to an agreement")

    await _release_agreement_evidence(db, invoice)
    invoice.legacy_settlement = True
    invoice.legacy_settlement_reason = reason.strip()
    await db.flush()
    return invoice


def other_currency_reason(invoice: Invoice, po: PurchaseOrder) -> str | None:
    """Why this invoice cannot go on this PO: their currencies differ (PA-002,
    ISS-0376). The PA takes the PO's currency, so a USD invoice on a CAD PO
    would be paid as the same number in CAD."""
    if same_currency(invoice.currency, po.currency):
        return None
    return (f"{po.number} is in {po.currency or 'CAD'}, but this invoice is in "
            f"{invoice.currency or 'CAD'}. An invoice can only be matched to purchase orders in "
            "its own currency. If the invoice's currency was entered wrongly, correct it first.")


async def matched_po_in_other_currency(db: AsyncSession, invoice: Invoice) -> PurchaseOrder | None:
    """The same test for an invoice that is already matched, after an edit."""
    po_ids = set((await db.execute(select(InvoicePoAllocation.po_id).where(
        InvoicePoAllocation.invoice_id == invoice.id))).scalars().all())
    if invoice.po_id is not None:
        po_ids.add(invoice.po_id)
    for po in (await db.execute(select(PurchaseOrder).where(PurchaseOrder.id.in_(po_ids))
                                .order_by(PurchaseOrder.number))).scalars().all():
        if not same_currency(invoice.currency, po.currency):
            return po
    return None


async def match(
    db: AsyncSession,
    invoice: Invoice,
    req: InvoiceMatchRequest,
    matched_by: uuid.UUID,
    require_review: bool = False,
    auto_link_grs: bool = False,
    check_currency: bool = True,
) -> Invoice:
    # Agreement route short-circuits: it shares none of the PO allocation
    # machinery (no lines, no GRs, no balance check), and running that first
    # would reject a valid monthly statement.
    if req.agreement_id is not None:
        return await _match_to_agreement(db, invoice, req, matched_by, require_review)

    # Symmetric cleanup for the agreement→PO direction (code review finding,
    # 2026-08-07): _match_to_agreement above clears every PO field on a route
    # switch; this is the mirror image. Without it an invoice moved back to
    # the PO route would keep pointing at a stale agreement — inflating that
    # agreement's NTE/consumed_amount with an invoice it no longer backs,
    # while ALSO carrying PO fields. Currently unreachable through the API
    # (POST /match 409s on an already-"matched" invoice — which every
    # agreement match produces — and PATCH's rematch path only fires when
    # po_id/gr_ids are already set, neither true for an agreement invoice),
    # but crud.match() must hold this invariant regardless of which future
    # caller reaches it.
    #
    # 1B addendum (code review finding): schedule_id is the same kind of
    # stale link — a claimed AgreementPaymentSchedule row must be released
    # back to "pending"/invoice_id=None, not left permanently marked
    # "received" against an invoice that no longer backs it. Left alone, the
    # schedule would silently under-report what is still owed and no later
    # invoice could ever claim that period/milestone again.
    previous_agreement_id = invoice.agreement_id
    if previous_agreement_id is not None:
        _set_agreement_link(invoice, None)
        invoice.legacy_settlement = False
        invoice.legacy_settlement_reason = None
        await _release_agreement_evidence(db, invoice)
    invoice.match_route = "po"
    invoice.match_route_auto = False

    now = datetime.now(timezone.utc)
    allocs = await _normalize_allocations(invoice, req)

    # 0. 非PO费用行:排除出 PO 匹配,但其税前 line_total 计入平账(照付,随发票头
    # 走 AP)。每次 match 以入参为准重写标记 —— 未列出的行清除标记(支持 unmark)。
    non_po_map: dict[str, str | None] = {
        str(n.line_id): n.note for n in (req.non_po_lines or [])
    }
    excluded_total = Decimal("0")
    if invoice.line_items:
        for li in invoice.line_items:
            lid = str(li.get("id"))
            if lid in non_po_map:
                li["non_po_fee"] = True
                li["non_po_note"] = non_po_map[lid]
                excluded_total += Decimal(str(li.get("line_total") or "0"))
            else:
                li["non_po_fee"] = False
                li["non_po_note"] = None
        flag_modified(invoice, "line_items")

    # 0b. mutual exclusion: a line cannot be both allocated to a PO and marked
    # non-PO fee — that would double-count its amount in the balance check
    # below (real allocation + excluded_total) and could mask an imbalance.
    overlap = {str(a.invoice_line_id) for a in allocs} & set(non_po_map)
    if overlap:
        raise AllocationImbalance(
            f"Line(s) {sorted(overlap)} cannot be both allocated to a PO and marked as non-PO fee"
        )

    # 1. integrity: allocations carry PRE-TAX amounts (invoice/PO lines are
    # pre-tax; tax reconciles at the invoice header), so pre-tax allocations
    # PLUS non-PO fee lines must equal the invoice's pre-tax amount.
    alloc_total = sum((a.allocated_amount for a in allocs), Decimal("0"))
    if abs(alloc_total + excluded_total - invoice.amount) > Decimal("0.01"):
        raise AllocationImbalance(
            f"Allocations {alloc_total} + non-PO fees {excluded_total} must equal "
            f"invoice pre-tax amount {invoice.amount}"
        )

    # 2. validate referenced POs/lines, cache PO objects
    po_cache: dict[uuid.UUID, PurchaseOrder] = {}
    for a in allocs:
        if a.po_id not in po_cache:
            po = (await db.execute(
                select(PurchaseOrder).where(PurchaseOrder.id == a.po_id)
            )).scalar_one_or_none()
            if po is None:
                raise ValueError(f"Purchase order {a.po_id} not found")
            # ISS-0120: the candidate list offers only this vendor's POs, but
            # the endpoint took any PO id it was sent. Same rule as the
            # fee-only link and the agreement route below.
            if invoice.vendor_id is not None and po.vendor_id != invoice.vendor_id:
                raise AllocationImbalance(
                    f"{po.number} is a purchase order of {po.vendor_name}, not of "
                    f"{invoice.vendor_name}. An invoice can only be matched to its own "
                    "vendor's purchase orders.")
            if check_currency and (reason := other_currency_reason(invoice, po)):
                raise AllocationImbalance(reason)
            po_cache[a.po_id] = po
        if a.po_line_id is not None:
            exists = (await db.execute(
                select(PoLineItem.id)
                .where(PoLineItem.id == a.po_line_id, PoLineItem.po_id == a.po_id)
            )).scalar_one_or_none()
            if exists is None:
                raise ValueError(f"PO line {a.po_line_id} not on PO {a.po_id}")

    # 3. rebuild allocations (idempotent)
    await db.execute(sa_delete(InvoicePoAllocation).where(InvoicePoAllocation.invoice_id == invoice.id))

    tolerance = await _match_tolerance_pct(db)
    any_exception = False
    new_rows: list[InvoicePoAllocation] = []
    for a in allocs:
        allocated_total = a.allocated_amount + a.allocated_tax
        row = InvoicePoAllocation(
            invoice_id=invoice.id,
            invoice_line_id=a.invoice_line_id,
            po_id=a.po_id,
            po_line_id=a.po_line_id,
            allocated_amount=a.allocated_amount,
            allocated_tax=a.allocated_tax,
            allocated_total=allocated_total,
            note=a.note,
        )
        db.add(row)
        new_rows.append(row)
    await db.flush()

    # 4. per (po_id, po_line_id) variance vs reference, across ALL invoices
    # (references validated in step 2, so the figures are never None here)
    row_figures = await _cumulative_figures(
        db, [(row.po_id, row.po_line_id) for row in new_rows]) or []
    for row, (invoiced, reference) in zip(new_rows, row_figures):
        variance = invoiced - reference
        variance_pct = (
            (variance / reference * 100).quantize(Decimal("0.0001"))
            if reference != Decimal("0") else Decimal("0")
        )
        row.variance = variance
        row.variance_pct = variance_pct
        # 部分开票规则(2026-07-10):少开(variance<0)放行 —— PO line 可由多张
        # 发票分次开票;只有累计【超开】超容差才算 exception。
        if variance > Decimal("0") and not within_tolerance(variance, variance_pct, tolerance):
            any_exception = True

    # 5. roll up to invoice header (summary + backward-compat single values)
    invoice.matched_at = now
    invoice.matched_by = matched_by
    invoice.matched_by_name = (await db.execute(
        select(User.full_name).where(User.id == matched_by)
    )).scalar_one_or_none()

    if allocs:
        first = allocs[0]
        primary_po = po_cache[first.po_id]
        invoice.po_id = primary_po.id
        invoice.po_number = primary_po.number

        seen: set[tuple] = set()
        summary_reference = Decimal("0")
        for row in new_rows:
            key = (row.po_id, row.po_line_id)
            if key in seen:
                continue
            seen.add(key)
            if row.po_line_id is not None:
                summary_reference += (await db.execute(
                    select(PoLineItem.line_total).where(PoLineItem.id == row.po_line_id)
                )).scalar_one()
            else:
                summary_reference += po_cache[row.po_id].subtotal
        invoice.po_total = summary_reference
        # Header variance measures only the PO-matched portion of the invoice: a
        # non-PO fee line's pre-tax amount is not part of the PO reference, so it
        # must be subtracted from the invoice side here or a perfectly-balanced
        # mixed invoice (PO alloc + non-PO fee) would show a spurious variance.
        invoice.variance = (invoice.amount - excluded_total) - summary_reference
        invoice.variance_pct = (
            (invoice.variance / summary_reference * 100).quantize(Decimal("0.0001"))
            if summary_reference != Decimal("0") else Decimal("0")
        )
    else:
        # Fee-only invoice: no PO allocations. Link it to a reference PO for
        # traceability; the fees are paid in full via the AP header. There is no
        # PO line reference to measure variance against, so variance is zero.
        if req.reference_po_id is None:
            raise FeeOnlyLinkRequired("Link a PO to confirm a fee-only invoice")
        ref_po = (await db.execute(
            select(PurchaseOrder).where(PurchaseOrder.id == req.reference_po_id)
        )).scalar_one_or_none()
        if ref_po is None:
            raise ValueError(f"Purchase order {req.reference_po_id} not found")
        if ref_po.vendor_id != invoice.vendor_id:
            raise FeeOnlyLinkRequired("Linked PO must belong to the same vendor as the invoice")
        if check_currency and (reason := other_currency_reason(invoice, ref_po)):
            raise FeeOnlyLinkRequired(reason)
        invoice.po_id = ref_po.id
        invoice.po_number = ref_po.number
        invoice.po_total = Decimal("0")
        invoice.variance = Decimal("0")
        invoice.variance_pct = Decimal("0")
        # Clear any stale reason from a previous (e.g. exception) match state —
        # re-matching a previously-flagged invoice as fee-only shouldn't carry it
        # forward now that variance is definitionally zero.
        invoice.exception_reason = None

    invoice.matched_po_line_ids = None
    invoice.matched_reference_total = None

    # GR handling (whole-invoice level). An explicit selection always wins — that
    # includes an explicit empty one, which is why auto-discovery is opt-in per
    # call site: rematch_from_existing replays the invoice's stored gr_ids, so a
    # user who cleared the link in the edit form must not have it grow back.
    effective_gr_ids: list[uuid.UUID] = []
    if req.gr_ids:
        effective_gr_ids = list(req.gr_ids)
    elif req.gr_id:
        effective_gr_ids = [req.gr_id]
    elif auto_link_grs:
        effective_gr_ids = await _discover_grs_for_allocations(db, allocs)
    await _apply_gr_selection(db, invoice, effective_gr_ids)

    all_zero = all((row.variance or Decimal("0")) == Decimal("0") for row in new_rows)
    if require_review and not all_zero:
        invoice.status = "match_review"
        invoice.exception_reason = None
    elif any_exception:
        invoice.status = "exception"
        # Pre-tax on both sides, the figures the variance is measured on
        # (INV-3WM-001) — total_amount includes tax, the PO reference does not.
        # The cumulative figures that decided it (ISS-0129), one per PO line.
        invoice.exception_reason = _out_of_tolerance_reason(
            "One or more PO lines are outside tolerance",
            list(dict(zip([(r.po_id, r.po_line_id) for r in new_rows],
                          row_figures)).values()))
    else:
        invoice.status = "matched"
        if invoice.variance is not None and invoice.variance < Decimal("0"):
            invoice.exception_reason = (
                f"Partially invoiced against PO reference (variance: {invoice.variance:+.2f}) — "
                "remaining amount may be billed by later invoices"
            )
        elif invoice.variance != Decimal("0"):
            invoice.exception_reason = (
                f"Auto-matched within tolerance {tolerance}% (variance: {invoice.variance:+.2f})"
            )

    await db.flush()
    await db.refresh(invoice)
    if previous_agreement_id is not None:
        # This invoice no longer counts against the agreement it used to
        # settle against — release it, same as the agreement branch does when
        # moving between two agreements.
        await _recompute_consumed(db, previous_agreement_id)
    return invoice


async def unmatch_po(db: AsyncSession, invoice: Invoice) -> tuple[list[uuid.UUID], dict]:
    """Reverse a PO-route match completely, returning the invoice to
    `unmatched`. Returns (po_ids_that_were_paid_by_this_invoice, before) —
    the caller needs the first to re-decide those POs' tasks and the second
    for the audit row.

    There is no "unmatch just the header PO": allocations must sum to the
    invoice's pre-tax amount, so removing one PO from a multi-PO invoice would
    leave the remainder permanently out of balance and unmatchable. Reversal is
    all-or-nothing, back to the state the Unmatched Queue expects.

    The GR link goes with it. A goods receipt belongs to a purchase order, so
    an invoice with no PO cannot meaningfully still point at one, and leaving
    it would make the invoice look 3-way matched to
    po_has_three_way_matched_invoice's header branch.
    """
    alloc_rows = (await db.execute(
        select(InvoicePoAllocation).where(InvoicePoAllocation.invoice_id == invoice.id)
    )).scalars().all()

    po_ids: list[uuid.UUID] = []
    if invoice.po_id is not None:
        po_ids.append(invoice.po_id)
    for row in alloc_rows:
        if row.po_id not in po_ids:
            po_ids.append(row.po_id)

    before = {
        "status": invoice.status,
        "po_id": str(invoice.po_id) if invoice.po_id else None,
        "po_number": invoice.po_number,
        "po_total": str(invoice.po_total) if invoice.po_total is not None else None,
        "gr_ids": [str(g) for g in (invoice.gr_ids or ([invoice.gr_id] if invoice.gr_id else []))],
        "gr_number": invoice.gr_number,
        "matched_at": invoice.matched_at.isoformat() if invoice.matched_at else None,
        "matched_by_name": invoice.matched_by_name,
        "allocations": [
            {
                "po_id": str(r.po_id),
                "po_line_id": str(r.po_line_id) if r.po_line_id else None,
                "invoice_line_id": str(r.invoice_line_id) if r.invoice_line_id else None,
                "allocated_amount": str(r.allocated_amount),
                "allocated_tax": str(r.allocated_tax),
            }
            for r in alloc_rows
        ],
    }

    await db.execute(sa_delete(InvoicePoAllocation).where(
        InvoicePoAllocation.invoice_id == invoice.id))
    await _apply_gr_selection(db, invoice, [])

    invoice.po_id = None
    invoice.po_number = None
    invoice.po_total = None
    invoice.variance = None
    invoice.variance_pct = None
    invoice.matched_at = None
    invoice.matched_by = None
    invoice.matched_by_name = None
    invoice.matched_po_line_ids = None
    invoice.matched_reference_total = None
    invoice.exception_reason = None
    invoice.match_route = None
    invoice.match_route_auto = False

    # Non-PO fee marks are part of the match input (match() rewrites them from
    # the request every time), so they are part of what is being undone.
    if invoice.line_items:
        for li in invoice.line_items:
            li["non_po_fee"] = False
            li["non_po_note"] = None
        flag_modified(invoice, "line_items")

    invoice.status = "unmatched"
    await db.flush()
    await db.refresh(invoice)
    return po_ids, before


async def unmatch_agreement(db: AsyncSession, invoice: Invoice) -> dict:
    """Reverse an agreement-route match completely, returning the invoice to
    `unmatched`. The caller has already checked the invoice is not in payment
    and no live PA lists it (payment_blocker). Returns the `before` snapshot
    for the audit row.

    Same teardown review_match()'s reject path performs on an agreement match
    — the claimed billing period / milestone stage and any claimed house-account
    receipts go back to the agreement through _release_agreement_evidence (the
    one release path; it also clears the period's confirmation and closes its
    confirm_period task), the agreement triple is cleared through
    _set_agreement_link, and the agreement sheds this invoice from its
    consumed_amount. A "settled without receipt" declaration was made about
    this invoice ON this agreement, so it goes too.
    """
    if invoice.match_route != "agreement" and invoice.agreement_id is None:
        raise ValueError("This invoice is not matched to an agreement")
    if invoice.status == "match_review":
        raise ValueError(
            "This agreement match is still waiting for AP review — reject it in the "
            "review instead, which returns the invoice to Unmatched the same way.")

    schedule_row = None
    if invoice.schedule_id is not None:
        schedule_row = (await db.execute(
            select(AgreementPaymentSchedule).where(
                AgreementPaymentSchedule.id == invoice.schedule_id)
        )).scalar_one_or_none()
    before = {
        "status": invoice.status,
        "match_route": invoice.match_route,
        "agreement_id": str(invoice.agreement_id) if invoice.agreement_id else None,
        "agreement_number": invoice.agreement_number,
        "agreement_type": invoice.agreement_type,
        "schedule_id": str(invoice.schedule_id) if invoice.schedule_id else None,
        "schedule_label": (schedule_row.period_label or schedule_row.milestone_name)
                          if schedule_row is not None else None,
        "receipt_ids": [str(r) for r in (invoice.receipt_ids or [])],
        "legacy_settlement": bool(invoice.legacy_settlement),
        "legacy_settlement_reason": invoice.legacy_settlement_reason,
        "matched_at": invoice.matched_at.isoformat() if invoice.matched_at else None,
        "matched_by_name": invoice.matched_by_name,
    }
    agreement_id = invoice.agreement_id

    await _release_agreement_evidence(db, invoice)
    _set_agreement_link(invoice, None)
    invoice.match_route = None
    invoice.match_route_auto = False
    invoice.legacy_settlement = False
    invoice.legacy_settlement_reason = None
    # _match_to_agreement zeroes these (there is no PO to compare against);
    # an unmatched invoice carries none of them.
    invoice.po_total = None
    invoice.variance = None
    invoice.variance_pct = None
    invoice.exception_reason = None
    invoice.matched_at = None
    invoice.matched_by = None
    invoice.matched_by_name = None
    invoice.status = "unmatched"
    await db.flush()
    if agreement_id is not None:
        await _recompute_consumed(db, agreement_id)
        await db.flush()
    await db.refresh(invoice)
    return before


class DirectRouteInvalid(ValueError):
    """The invoice cannot go to / come back from the Direct PA route."""


async def mark_direct(db: AsyncSession, invoice: Invoice, *, matched_by: uuid.UUID) -> Invoice:
    """Route an unmatched invoice to a Direct PA: no PO, no agreement.

    The invoice becomes `matched` with match_route='direct' — "ready to pay",
    exactly what a PO / agreement match means to everything downstream (the AP
    mirror posts it, the Create Direct PA picker offers it). There is nothing to
    compare it against, so there is no variance, no tolerance and no review.
    The department / cost centre / budget account it is charged to are chosen
    on the Direct PA (crud.pa.create_direct), not here.
    """
    if invoice.match_route == "freight":
        raise DirectRouteInvalid("A courier invoice is matched to shipments, not paid by a Direct PA.")
    if invoice.status != "unmatched":
        raise DirectRouteInvalid(
            f"Only an unmatched invoice can be sent to a Direct PA (this one is '{invoice.status}'). "
            "Unmatch it first.")
    if invoice.po_id is not None or invoice.agreement_id is not None:
        raise DirectRouteInvalid("This invoice is still linked to a PO or agreement. Unmatch it first.")
    has_alloc = (await db.execute(select(InvoicePoAllocation.id).where(
        InvoicePoAllocation.invoice_id == invoice.id).limit(1))).first() is not None
    if has_alloc:
        raise DirectRouteInvalid("This invoice still has PO allocations. Unmatch it first.")
    name = (await db.execute(select(User.full_name).where(User.id == matched_by))).scalar_one_or_none()
    invoice.match_route = "direct"
    invoice.match_route_auto = False
    invoice.status = "matched"
    invoice.matched_at = datetime.now(timezone.utc)
    invoice.matched_by = matched_by
    invoice.matched_by_name = name
    invoice.variance = None
    invoice.variance_pct = None
    invoice.exception_reason = None
    await db.flush()
    return invoice


async def unmatch_direct(db: AsyncSession, invoice: Invoice) -> dict:
    """Take an invoice back off the Direct PA route, to `unmatched`. The caller
    has already checked no live PA holds it (gr_unlink_blocker). Returns the
    `before` snapshot for the audit row."""
    if invoice.match_route != "direct":
        raise DirectRouteInvalid("This invoice is not on the Direct PA route.")
    before = {
        "status": invoice.status, "match_route": invoice.match_route,
        "matched_at": invoice.matched_at.isoformat() if invoice.matched_at else None,
        "matched_by_name": invoice.matched_by_name,
    }
    invoice.match_route = None
    invoice.status = "unmatched"
    invoice.matched_at = None
    invoice.matched_by = None
    invoice.matched_by_name = None
    await db.flush()
    return before


async def unmatch_gr(db: AsyncSession, invoice: Invoice) -> tuple[list[uuid.UUID], dict]:
    """Withdraw only the receipt evidence. The invoice stays matched to its
    PO(s) — `matched` describes the PO match, not the receipt — so the
    allocations, the variance and the header links are all left alone.

    Returns the same (po_ids, before) shape as unmatch_po so the caller can
    re-decide the same set of POs' tasks either way.
    """
    po_ids: list[uuid.UUID] = []
    if invoice.po_id is not None:
        po_ids.append(invoice.po_id)
    for pid in (await db.execute(
        select(InvoicePoAllocation.po_id)
        .where(InvoicePoAllocation.invoice_id == invoice.id).distinct()
    )).scalars().all():
        if pid not in po_ids:
            po_ids.append(pid)

    before = {
        "status": invoice.status,
        "po_number": invoice.po_number,
        "gr_ids": [str(g) for g in (invoice.gr_ids or ([invoice.gr_id] if invoice.gr_id else []))],
        "gr_number": invoice.gr_number,
        "gr_value": str(invoice.gr_value) if invoice.gr_value is not None else None,
    }

    await _apply_gr_selection(db, invoice, [])
    await db.flush()
    await db.refresh(invoice)
    return po_ids, before


async def review_match(
    db: AsyncSession,
    invoice: Invoice,
    action: str,
    note: str | None,
    reviewer_id: uuid.UUID,
) -> Invoice:
    """复核被指派人的 match:approve 按容差落定,reject 回 unmatched。"""
    if invoice.status != "match_review":
        raise ValueError(f"Invoice is not pending review (status '{invoice.status}')")
    released_agreement_id: uuid.UUID | None = None
    if action == "approve":
        rows = (await db.execute(
            select(InvoicePoAllocation).where(InvoicePoAllocation.invoice_id == invoice.id)
        )).scalars().all()
        tolerance = await _match_tolerance_pct(db)
        any_exception = any(
            (r.variance or Decimal("0")) > Decimal("0")
            and not within_tolerance(r.variance or Decimal("0"), r.variance_pct or Decimal("0"), tolerance)
            for r in rows
        )
        if any_exception:
            invoice.status = "exception"
            # Pre-tax cumulative figures, as in match() (INV-3WM-001, ISS-0129).
            figures = await _cumulative_figures(
                db, list(dict.fromkeys((r.po_id, r.po_line_id) for r in rows)))
            if figures:
                invoice.exception_reason = _out_of_tolerance_reason(
                    "Reviewed: variance outside tolerance", figures)
            else:
                po_pre_tax = invoice.po_total or Decimal("0")
                invoice.exception_reason = (
                    "Reviewed: variance outside tolerance "
                    f"(invoice pre-tax {po_pre_tax + (invoice.variance or Decimal('0')):.2f} "
                    f"vs PO pre-tax {po_pre_tax:.2f})"
                )
        else:
            invoice.status = "matched"
            invoice.exception_reason = (
                f"Reviewed and approved (variance: {invoice.variance:+.2f})"
                if invoice.variance else None
            )
        # 复核期间货可能才到。match() 只在**提交那一刻**跑过一次 GR 自动发现,
        # 那时可能一件都还没收(生产 INV-2026-0108:07-30 提交复核,
        # GR-20260805-0042 是 08-05 才收的),而 approve 原本只翻状态、不重跑
        # 发现 —— gr_id 就一直是空的,下游三方判定读不到早就进了库的货,于是
        # 08-06 复核通过时给一张已经收完货的 PO 建了条催收货任务。
        # 只在调用方从没选过 GR 时补挂:手工清空过的选择不能被自动长回来
        # (与 match() 的 auto_link_grs 同一约定)。
        if not invoice.gr_ids and rows:
            discovered = await _discover_grs_for_allocations(db, rows)
            if discovered:
                await _apply_gr_selection(db, invoice, discovered)
    else:  # reject
        invoice.status = "unmatched"
        invoice.matched_at = None
        invoice.matched_by = None
        invoice.matched_by_name = None
        invoice.exception_reason = None   # defensive: stale reason must not survive back to unmatched
        # 分摊行保留供参考;下次 match 会整体重建(match() 幂等删除)
        #
        # The agreement route cannot keep the same "leave it for reference"
        # convention: consumed_amount is derived from every invoice whose
        # agreement_id is still set, with no status filter (a rejected match
        # was never a real spend event and must not count toward the NTE
        # ceiling). This branch only becomes reachable now that
        # require_review can route an agreement match through match_review —
        # before that, an agreement-linked invoice was always "matched", so a
        # reject was never possible while agreement_id stayed set. Detaching
        # the invoice fully (rather than filtering consumed_amount by status)
        # mirrors the same cleanup match()'s PO branch already performs on a
        # route switch, and keeps _recompute_consumed's "every linked invoice
        # counts" contract simple and honest.
        released_agreement_id = invoice.agreement_id
        if released_agreement_id is not None:
            _set_agreement_link(invoice, None)
            invoice.match_route = None
            invoice.legacy_settlement = False
            invoice.legacy_settlement_reason = None
            # Code review finding (Task 7 fix round): a delegate can claim a
            # REAL period (schedule_id set, row status="received") and still
            # land in match_review (require_review is delegate-driven, not
            # only "no claimable row") — rejecting that match must release
            # the row the same way match()'s agreement→PO switch already
            # does, or the period stays permanently "received" against an
            # invoice that no longer backs it and can never be claimed again.
            await _release_agreement_evidence(db, invoice)
    await db.flush()
    await db.refresh(invoice)
    if released_agreement_id is not None:
        await _recompute_consumed(db, released_agreement_id)
        await db.flush()
    return invoice


async def rematch_from_existing(
    db: AsyncSession, invoice: Invoice, matched_by: uuid.UUID,
    *, accepted_numbers: tuple[Decimal, Decimal | None] | None = None,
) -> Invoice:
    """Re-run match using the invoice's CURRENT allocations. If they no longer sum
    to the (possibly edited) total, clear them and reset to unmatched.

    accepted_numbers — (total_amount, variance) as they stood BEFORE the caller
    applied its edit, and only when the invoice was a "matched" invoice whose
    exception had been ACCEPTED. The caller has to capture it, because by the
    time this runs crud.update() has already written the new figures onto the
    same row: read from here, "before" and "after" are the same object and the
    comparison can only ever say "unchanged". None means there is no acceptance
    to preserve.
    """
    rows = (await db.execute(
        select(InvoicePoAllocation).where(InvoicePoAllocation.invoice_id == invoice.id)
    )).scalars().all()
    if not rows:
        return invoice

    # An accepted exception is a HUMAN decision about a specific set of numbers
    # (POST /invoices/{id}/exception, resolution="accepted"). Re-matching derives
    # the status from scratch, so it can undo that decision — and nothing has
    # ever cleared exception_resolution / exception_resolved_by, leaving the row
    # claiming "resolved by <name>" while it sits in exception or unmatched. The
    # edit that triggers it need not touch a single figure: a typo fix in `notes`
    # was enough, silently, with no task raised because this route never called
    # _sync_exception_task either.
    #
    # The rule: the acceptance covers THESE numbers. Unchanged, it still stands.
    # Changed, it no longer describes what the invoice now says — revoke it, and
    # let the caller raise the exception task so somebody is actually told.
    accepted_before = accepted_numbers is not None
    total_before, variance_before = accepted_numbers or (None, None)

    def _revoke_acceptance(inv: Invoice) -> None:
        inv.exception_resolution = None
        inv.exception_resolved_at = None
        inv.exception_resolved_by = None
        inv.exception_resolved_by_name = None
        inv.exception_resolution_note = None

    # Allocations are PRE-TAX (tax stays at the invoice header), so balance them
    # against the pre-tax amount — mirroring match()'s integrity check. Comparing
    # against total_amount here wrongly reset taxed invoices to unmatched on edit.
    alloc_total = sum((r.allocated_amount for r in rows), Decimal("0"))
    if abs(alloc_total - invoice.amount) > Decimal("0.01"):
        former_po_id = invoice.po_id
        await db.execute(sa_delete(InvoicePoAllocation).where(InvoicePoAllocation.invoice_id == invoice.id))
        # ISS-0190 pt 4 (Cassie, 07/12/2026): the GR link goes with the PO, as
        # on Unmatch PO — a goods receipt belongs to a PO, and an unmatched
        # invoice still pointing at one showed "Not yet matched" next to a GR.
        await _apply_gr_selection(db, invoice, [])
        invoice.status = "unmatched"
        invoice.po_id = None
        invoice.po_number = None
        invoice.po_total = None
        invoice.variance = None
        invoice.variance_pct = None
        invoice.matched_at = None
        await db.flush()
        # This invoice no longer backs a payment; clear the PO's create_pa task
        # if nothing else matched to it (else it lingers as an orphan forever).
        if former_po_id is not None:
            from app.crud.task import _complete_orphan_create_pa_tasks
            await _complete_orphan_create_pa_tasks(db, former_po_id)
        # Fell all the way back to unmatched — there is certainly no standing
        # acceptance of a variance against a PO this invoice no longer has.
        if accepted_before:
            _revoke_acceptance(invoice)
            await db.flush()
        await db.refresh(invoice, ["allocations"])
        return invoice
    req = InvoiceMatchRequest(allocations=[
        AllocationInput(
            invoice_line_id=r.invoice_line_id, po_id=r.po_id, po_line_id=r.po_line_id,
            allocated_amount=r.allocated_amount, allocated_tax=r.allocated_tax, note=r.note,
        ) for r in rows
    ], gr_ids=[uuid.UUID(g) for g in invoice.gr_ids] if invoice.gr_ids else None)

    # An invoice matched before currencies were checked must stay editable; the
    # caller refuses an edit that itself changes the currency (ISS-0376).
    result = await match(db, invoice, req, matched_by, check_currency=False)

    if accepted_before and result.status == "matched" and (
            result.total_amount != total_before or result.variance != variance_before):
        # INV-3WM-005, read as written (ISS-0425, Cassie 15/12/2026): "If a
        # later edit changes the total or variance of an accepted invoice, the
        # acceptance is revoked (note included) and the invoice returns to
        # exception." Also when the re-match now comes out within tolerance:
        # the acceptance was given for other numbers, so AP looks again.
        _revoke_acceptance(result)
        result.status = "exception"
        result.exception_reason = (
            f"The total changed from {total_before:.2f} to {result.total_amount:.2f} "
            "after the exception was accepted; the acceptance was revoked."
        )
        await db.flush()
        await db.refresh(result)
    elif accepted_before and result.status != "matched":
        unchanged = (result.status == "exception"
                     and result.total_amount == total_before
                     and result.variance == variance_before)
        if unchanged:
            result.status = "matched"
            result.exception_reason = (
                f"Variance accepted by {result.exception_resolved_by_name or 'AP'} "
                f"(variance: {result.variance:+.2f})"
                if result.variance is not None else None
            )
        else:
            _revoke_acceptance(result)
        await db.flush()
        await db.refresh(result)
    return result


# ── Update ─────────────────────────────────────────────────────────────────────

async def update(db: AsyncSession, invoice: Invoice, payload: InvoiceUpdate) -> Invoice:
    if payload.vendor_invoice_number is not None:
        invoice.vendor_invoice_number = payload.vendor_invoice_number
    if payload.invoice_date is not None:
        invoice.invoice_date = payload.invoice_date
    if payload.due_date is not None:
        invoice.due_date = payload.due_date
    if payload.currency is not None:
        invoice.currency = payload.currency
    if payload.amount is not None:
        invoice.amount = payload.amount
    # Tax header source of truth: when the invoice carries invoice_tax_lines, the
    # header tax_amount MUST equal their sum (mirrors invoice_tax.py:100-102), so
    # an edited payload.tax_amount is ignored to avoid desyncing header ↔ lines.
    # Only when there are NO tax lines does payload.tax_amount apply.
    tax_rows = (await db.execute(
        select(InvoiceTaxLine.tax_amount).where(InvoiceTaxLine.invoice_id == invoice.id)
    )).scalars().all()
    if tax_rows:
        invoice.tax_amount = sum(tax_rows, Decimal("0"))
    elif payload.tax_amount is not None:
        invoice.tax_amount = payload.tax_amount
    if payload.notes is not None:
        invoice.notes = payload.notes
    if payload.line_items is not None:
        invoice.line_items = [item.model_dump(mode="json") for item in payload.line_items]
    # GR selection from the edit form (only sent when a PO is linked). Derive the
    # scalar gr_id / gr_number / gr_value here rather than relying solely on the
    # later rematch_from_existing → match() to re-derive them: that path returns
    # early for fee-only / reference-only invoices (no allocation rows), which
    # would leave gr_id NULL and break the 3-Way Match view + PA receipt gate.
    # match() recomputes the same values idempotently for allocated invoices.
    # [] means "clear all GRs".
    if payload.gr_ids is not None:
        await _apply_gr_selection(db, invoice, list(payload.gr_ids))
    invoice.total_amount = invoice.amount + invoice.tax_amount
    await db.flush()
    # Agreement route: total_amount can change here (amount/tax edit) on an
    # already-"matched" agreement invoice without ever going back through
    # match() — rematch_from_existing below only fires when po_id or gr_ids
    # are already set, neither of which an agreement invoice carries. Without
    # this, consumed_amount silently drifts from the edited total and both the
    # NTE warning and the progress bar under-report (code review finding,
    # 2026-08-07).
    if invoice.agreement_id is not None:
        await _recompute_consumed(db, invoice.agreement_id)
    await db.refresh(invoice)
    return invoice


# ── Exception resolution ───────────────────────────────────────────────────────

async def resolve_exception(
    db: AsyncSession,
    invoice: Invoice,
    req: InvoiceExceptionRequest,
    resolved_by: uuid.UUID,
) -> Invoice:
    if invoice.status != "exception":
        raise ValueError(f"Invoice is not in exception status (current: {invoice.status})")
    now = datetime.now(timezone.utc)
    resolver_result = await db.execute(select(User.full_name).where(User.id == resolved_by))
    invoice.exception_resolved_at = now
    invoice.exception_resolved_by = resolved_by
    invoice.exception_resolved_by_name = resolver_result.scalar_one_or_none()
    invoice.exception_resolution = req.resolution
    # Not exception_reason: that is match()'s system-written variance
    # description, and re-matching rewrites it — the justification stored there
    # disappeared from every page once the invoice left "exception".
    invoice.exception_resolution_note = req.note
    # After resolution, move to matched (accepted) or stay as-is
    if req.resolution == "accepted":
        invoice.status = "matched"
    await db.flush()
    await db.refresh(invoice)
    return invoice


# ── Delete ─────────────────────────────────────────────────────────────────────

async def delete(db: AsyncSession, invoice: Invoice) -> None:
    if invoice.status not in ("unmatched", "exception"):
        raise ValueError(
            f"Cannot delete invoice in '{invoice.status}' status. "
            "Only unmatched or exception invoices may be deleted."
        )
    # ISS-0125: the PA would stay payable for a bill that no longer exists.
    held_by = await _invoice_referenced_by_active_pa(db, invoice.id)
    if held_by is not None:
        raise ValueError(
            f"Payment Application {held_by.pa_number} ({held_by.status}) still pays this "
            "invoice. Remove the invoice from that payment application, or cancel it, "
            "before deleting the invoice."
        )
    po_id = invoice.po_id
    agreement_id = invoice.agreement_id
    # Whole-branch review (I4): release the agreement-side evidence BEFORE the
    # row goes away — same helper, same order as the Data Maintenance delete
    # path (app/admin/registry.py::_invoice_delete). It was only ever wired up
    # over there, so the two delete paths disagreed.
    #
    # Reachable despite the status guard above: neither
    # agreement_payment_schedule.invoice_id nor agreement_receipts
    # .invoice_id has an FK back to invoices (shared table, three other
    # services touch it), and Data Maintenance declares invoice.status an
    # editable enum including "unmatched" (registry.py) applied by a bare
    # setattr with no hooks (admin/service.py) — resetting a matched invoice
    # to "unmatched" for a re-match is the documented way to do that, and it
    # is exactly the path the comment in match() above already admits exists.
    # Delete it in that state and the receipts are stranded "reconciled"
    # pointing at a row that no longer exists: update() and void() both
    # refuse a reconciled receipt, and _release_agreement_evidence can only
    # ever discover them through invoice.receipt_ids — which just got
    # deleted. No invoice can ever claim those receipts again.
    await _release_agreement_evidence(db, invoice)
    await db.delete(invoice)
    await db.flush()
    # If this was the last invoice keeping a create_pa task alive for its PO,
    # complete that task so it doesn't linger in the requester's inbox.
    if po_id is not None:
        from app.crud.task import _complete_orphan_create_pa_tasks
        await _complete_orphan_create_pa_tasks(db, po_id)
    # Agreement route: the FK (purchase_agreements.id ← invoices.agreement_id)
    # is ondelete="RESTRICT" on the AGREEMENT side only — it blocks deleting
    # the agreement while invoices reference it, it does NOT block deleting
    # the invoice. A hard-deleted invoice must not leave the agreement's
    # consumed_amount permanently inflated by a row that no longer exists
    # (code review finding, 2026-08-07).
    if agreement_id is not None:
        await _recompute_consumed(db, agreement_id)


# ── Status update ──────────────────────────────────────────────────────────────

async def update_status(db: AsyncSession, invoice: Invoice, status: str) -> Invoice:
    invoice.status = status
    await db.flush()
    await db.refresh(invoice)
    return invoice


async def assign_billing_period(
    db: AsyncSession, invoice: Invoice, schedule_id: uuid.UUID
) -> Invoice:
    """Link an ALREADY-MATCHED recurring invoice to a billing period.

    The escape hatch existed only at match time (InvoiceMatchRequest.schedule_id
    → claim_specific_period). Everything downstream of that moment was a dead
    end: an invoice that FIFO could not claim lands in match_review with
    schedule_id NULL, approving it there never sets one, /match refuses to run
    again on a matched invoice, and PA creation then 422s "not linked to a
    billing period" — forever. The agreement is active by then, so its
    tolerance cannot be edited either. Reported by the user on an invoice whose
    agreement had NO tolerance set at all (blank = exact match required), where
    a tax-bearing invoice can never equal a net expected amount.

    Deliberately narrow, because this bypasses the amount check the schedule
    exists to enforce:
      • recurring agreements only — milestone picks its stage at match time and
        house_account has no schedule at all;
      • the period must belong to this agreement and not be waived
        (claim_specific_period's own guards, reused rather than re-implemented).
        It MAY already hold other invoices — one period, several invoices
        (2026-10-03: a vendor billing two annual fees in the same month).

    Moving an invoice that is ALREADY linked to a period is allowed only while
    no live PA references it. That used to be refused outright ("would release
    a period that may already have been paid against"), which was the right
    worry but the wrong test: before one-period-many-invoices existed, the
    second invoice of a month was auto-claimed into a FUTURE period and there
    was no way to pull it back. The real hazard is a payment already raised
    against the old period, so that is what blocks the move. The old period is
    released through _release_agreement_evidence — the same path a rejection
    takes — so it drops back to pending (and its open confirmation task closes)
    only if no other invoice is left in it.

    Raises ValueError; the endpoint maps it to 422.
    """
    if invoice.agreement_id is None:
        raise ValueError("This invoice is not matched to an agreement")
    agr = (await db.execute(
        select(PurchaseAgreement).where(PurchaseAgreement.id == invoice.agreement_id)
    )).scalar_one_or_none()
    if agr is None:
        raise ValueError("Agreement not found")
    if agr.agreement_type != "recurring":
        raise ValueError("Only a recurring agreement bills from scheduled periods")

    if invoice.schedule_id is not None:
        if invoice.schedule_id == schedule_id:
            raise ValueError("This invoice is already linked to that billing period")
        pa = await _invoice_referenced_by_active_pa(db, invoice.id)
        if pa is not None:
            raise ValueError(
                f"This invoice is already on payment application {pa.pa_number} "
                f"({pa.status}), so its billing period can no longer be changed. "
                "Cancel or remove it from that PA first.")
        # Validate the target BEFORE releasing the old period, so a bad pick
        # never leaves the invoice stranded with no period at all.
        target = (await db.execute(
            select(AgreementPaymentSchedule).where(AgreementPaymentSchedule.id == schedule_id)
        )).scalar_one_or_none()
        if (target is None or target.agreement_id != agr.id
                or target.schedule_type != "period"):
            raise ValueError("That billing period does not belong to this agreement")
        if target.status == "waived":
            raise ValueError(
                f"{target.period_label} has been waived and cannot take an invoice")
        await _release_agreement_evidence(db, invoice)
        await db.flush()

    claimed = await agreement_schedule_crud.claim_specific_period(
        db, agr, invoice, schedule_id)
    invoice.schedule_id = claimed.id
    # The confirmation task is the recurring route's only compensating control
    # for having no goods receipt — a period claimed here needs it exactly as
    # much as one claimed at match time.
    await agreement_schedule_crud.create_confirm_task(db, agr, claimed)
    await db.flush()
    await db.refresh(invoice)
    return invoice
