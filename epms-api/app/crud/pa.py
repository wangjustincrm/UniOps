"""CRUD + workflow for Payment Application (PA)."""
import uuid
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.plant_time import plant_now
from app.core.display_dates import text_date
from app.crud._list_order import blank_as_null, lower_text, sort_clauses
from uniops_numbering import next_number
from app.models.document_counter import DocumentCounter
from app.crud.current_step import status_step_sort_keys
from app.models.agreement import PurchaseAgreement
from app.models.approval import ApprovalEvent
from app.models.config import CompanyConfig
from app.models.cost_center import CostCenter
from app.models.freight import PaCostAllocation
from app.models.invoice import Invoice
from app.models.pa import PaLineItem, PaymentApplication
from app.models.pa_po_link import PaPoLink
from app.crud.pa_links import pa_ids_for_po, pa_ids_for_pos, pa_is_live, po_ids_of_pa
from app.crud.pa_lines import derive_lines, invoice_lines
from app.models.po import PurchaseOrder
from app.models.pr import PurchaseRequest
from app.models.pa_attachment import PaAttachment
from app.models.task import Task
from app.models.user import User
from app.schemas.pa import PA_WORKFLOW, PaActionRequest, PaCreate, PaUpdate
from app.schemas.pr import ApprovalEventResponse
from app.services.pdf_pa import generate_pa_pdf
from app.services.task_titles import task_title


# ── Number generation ──────────────────────────────────────────────────────────

async def _next_number(db: AsyncSession) -> str:
    today = plant_now().strftime("%Y%m%d")
    prefix = f"PA-{today}-"
    return await next_number(db, PaymentApplication.pa_number, prefix, width=4, counter=DocumentCounter)


# ── Helpers ────────────────────────────────────────────────────────────────────

def _build_line_items(pa_id: uuid.UUID, items_in) -> list[PaLineItem]:
    return [
        PaLineItem(
            pa_id=pa_id,
            po_line_id=item.po_line_id,
            description=item.description,
            qty=item.qty,
            unit=item.unit,
            unit_price=item.unit_price,
            line_total=item.line_total,
            notes=item.notes,
            sort_order=i,
        )
        for i, item in enumerate(items_in)
    ]


def _build_derived_line_items(pa_id: uuid.UUID, lines: list[dict]) -> list[PaLineItem]:
    # line_total is taken as derived (the allocated amount), not re-multiplied:
    # qty × an OCR-rounded unit price would drift a cent off the invoice.
    return [PaLineItem(pa_id=pa_id, sort_order=i, **line) for i, line in enumerate(lines)]


async def set_po_links(
    db: AsyncSession, pa: PaymentApplication, pos: list[tuple[uuid.UUID, str]]
) -> None:
    """Make `pos` (ordered, primary first) the PA's complete PO set.

    Also re-points the PA header's po_id/po_number at the primary PO, so the
    header and the link table can never disagree about which one is primary.
    Deletes first, then inserts: the unique (pa_id, po_id) constraint would
    otherwise reject a re-order that keeps the same POs.
    """
    await db.execute(
        PaPoLink.__table__.delete().where(PaPoLink.pa_id == pa.id)
    )
    for i, (po_id, po_number) in enumerate(pos):
        db.add(PaPoLink(pa_id=pa.id, po_id=po_id, po_number=po_number, sort_order=i))
    pa.po_id = pos[0][0] if pos else None
    pa.po_number = pos[0][1] if pos else None
    await db.flush()


async def attach_po_links(db: AsyncSession, pas: list[PaymentApplication]) -> None:
    """Populate the transient `po_ids` / `po_numbers` PaResponse fields.

    One query for the whole page rather than one per row. A PO-route PA with no
    link rows (written outside this module) falls back to its header pair, so
    every renderer can read po_ids/po_numbers alone and never has to keep its
    own fallback. Agreement PAs and OA Direct PAs have no PO and get [].
    """
    pa_ids = [pa.id for pa in pas]
    if not pa_ids:
        return
    rows = (await db.execute(
        select(PaPoLink.pa_id, PaPoLink.po_id, PaPoLink.po_number)
        .where(PaPoLink.pa_id.in_(pa_ids))
        .order_by(PaPoLink.sort_order)
    )).all()
    by_pa: dict[uuid.UUID, list] = {}
    for r in rows:
        by_pa.setdefault(r.pa_id, []).append(r)
    for pa in pas:
        linked = by_pa.get(pa.id, [])
        if linked:
            pa.po_ids = [r.po_id for r in linked]
            pa.po_numbers = [r.po_number for r in linked]
        elif pa.po_id is not None:
            pa.po_ids = [pa.po_id]
            pa.po_numbers = [pa.po_number or ""]
        else:
            pa.po_ids = []
            pa.po_numbers = []


def _compute_payment(payload) -> Decimal:
    applied = getattr(payload, "prepayment_applied", None) or Decimal("0")
    net = (
        payload.subtotal
        + payload.tax_amount
        + payload.shipping_amount
        + payload.other_charges
        - applied
    )
    return net if net > Decimal("0") else Decimal("0")


# ── Reads ──────────────────────────────────────────────────────────────────────

# The "Linked PO / Invoice" cell's first line: the PA's first linked PO by
# sort_order, else the header PO (attach_po_links' fallback); NULL for an
# agreement PA, which shows no PO.
_FIRST_LINKED_PO = (
    select(PaPoLink.po_number)
    .where(PaPoLink.pa_id == PaymentApplication.id)
    .order_by(PaPoLink.sort_order.asc(), PaPoLink.id.asc())
    .limit(1)
    .correlate_except(PaPoLink)
    .scalar_subquery()
)

# GET /pa ?sort= keys → what the PA list's column shows (whitelist = the
# SQL-injection boundary; unknown key → 422).
SORTABLE = {
    "pa_number": PaymentApplication.pa_number,
    "vendor_name": lower_text(PaymentApplication.vendor_name),
    # Labels Balance / Prepayment / Regular / Settlement sort the same as the codes.
    "pa_type": PaymentApplication.pa_type,
    "po_number": blank_as_null(func.coalesce(_FIRST_LINKED_PO, PaymentApplication.po_number)),
    # The Amount cell prints payment_amount in the PA's own currency.
    "payment_amount": PaymentApplication.payment_amount,
    "created_at": PaymentApplication.created_at,
    # status → current approval step in chain order → approver name.
    "status": status_step_sort_keys(PaymentApplication.status, PaymentApplication.id, "pa"),
}
SORT_TIEBREAK = (PaymentApplication.id.asc(),)


async def get_all(
    db: AsyncSession,
    *,
    status: str | None = None,
    po_id: uuid.UUID | None = None,
    vendor_id: uuid.UUID | None = None,
    department_id: uuid.UUID | None = None,
    created_by: uuid.UUID | None = None,
    search: str | None = None,
    po_ids_subq=None,
    agr_ids_subq=None,
    freight_all: bool = False,
    viewer_id: uuid.UUID | None = None,
    direct_subq=None,
    page: int = 1,
    page_size: int = 20,
    sort: str | None = None,
    dir: str = "asc",
) -> tuple[list[PaymentApplication], int]:
    order = sort_clauses(sort, dir, SORTABLE, SORT_TIEBREAK) or [PaymentApplication.created_at.desc()]
    # EPMS owns PO, agreement, Freight and Direct PAs; OA's retired Direct
    # PAs (source 'oa_direct') are kept out of this list. This is an
    # ownership filter (is this row EPMS's at all), not a visibility filter —
    # the po_ids_subq/agr_ids_subq block below is what scopes a restricted
    # caller down further.
    from app.core.ontology import epms_owned_pa, pa_scope_conditions
    q = select(PaymentApplication).where(epms_owned_pa())
    if po_ids_subq is not None or agr_ids_subq is not None:
        # A restricted (non-admin) caller: admit a PA if its PO falls inside
        # their PO scope, OR its agreement falls inside their agreement scope,
        # OR they created it themselves. po_ids_subq/agr_ids_subq come from the
        # same build_scope() call and are currently always None together (both
        # keyed off the same "any unrestricted role" check) or both set — but
        # each branch below is written to stand on its own rather than lean on
        # that coupling, in case the two ever diverge.
        q = q.where(or_(*pa_scope_conditions(po_ids_subq, agr_ids_subq, created_by,
                                             freight_all, viewer_id, direct_subq)))
    elif created_by:
        q = q.where(PaymentApplication.created_by == created_by)
    if status:
        q = q.where(PaymentApplication.status == status)
    if po_id:
        # "Payments on this PO" — a PA that pays this PO as its second or third
        # order belongs in the answer just as much as one where it is primary.
        q = q.where(PaymentApplication.id.in_(pa_ids_for_po(po_id)))
    if vendor_id:
        q = q.where(PaymentApplication.vendor_id == vendor_id)
    if search:
        # Match what the UI advertises: PA #, vendor name, PO #, agreement # (all
        # snapshot columns on the PA row — no join needed; NULL never matches).
        term = f"%{search}%"
        q = q.where(
            PaymentApplication.pa_number.ilike(term)
            | PaymentApplication.vendor_name.ilike(term)
            | PaymentApplication.po_number.ilike(term)
            | PaymentApplication.agreement_number.ilike(term)
            # Searching a PO number must find the PA that pays it even when it
            # is not that PA's primary PO — the header snapshot only carries
            # the primary one.
            | PaymentApplication.id.in_(
                select(PaPoLink.pa_id).where(PaPoLink.po_number.ilike(term))
            )
        )
    if department_id:
        # PA has no cost center of its own — resolve department either via
        # PA → PO → PR → cost center (PO route), or directly off
        # PaymentApplication.agreement_id → PurchaseAgreement.department_id
        # (agreement route, which carries department_id on the row itself).
        q = q.where(or_(
            PaymentApplication.id.in_(pa_ids_for_pos(
                select(PurchaseOrder.id).where(PurchaseOrder.pr_id.in_(
                    select(PurchaseRequest.id).where(PurchaseRequest.cost_center_id.in_(
                        select(CostCenter.id).where(CostCenter.department_id == department_id)
                    ))
                ))
            )),
            PaymentApplication.agreement_id.in_(
                select(PurchaseAgreement.id).where(PurchaseAgreement.department_id == department_id)
            ),
            # Freight PA: any of its cost-centre allocations in the department.
            PaymentApplication.id.in_(
                select(PaCostAllocation.pa_id).where(PaCostAllocation.department_id == department_id)
            ),
            # Direct PA: the department named on its own header.
            and_(PaymentApplication.source == "direct",
                 PaymentApplication.department_id == department_id),
        ))
    total: int = (await db.execute(select(func.count()).select_from(q.subquery()))).scalar_one()
    offset = (page - 1) * page_size
    items = list((await db.execute(
        q.order_by(*order).offset(offset).limit(page_size)
    )).scalars().all())
    return items, total


async def get_by_id(db: AsyncSession, pa_id: uuid.UUID) -> PaymentApplication | None:
    result = await db.execute(
        select(PaymentApplication, User.full_name)
        .outerjoin(User, User.id == PaymentApplication.created_by)
        .where(PaymentApplication.id == pa_id)
    )
    row = result.first()
    if row is None:
        return None
    pa, creator_name = row
    pa.created_by_name = creator_name  # transient attr consumed by PaResponse
    await attach_po_links(db, [pa])
    return pa


# ── Create ─────────────────────────────────────────────────────────────────────

async def create(
    db: AsyncSession,
    payload: PaCreate,
    po_number: str | None,
    vendor_id: uuid.UUID,
    vendor_name: str,
    created_by: uuid.UUID,
    # (po_id, po_number) for every PO this PA pays, primary first. The API layer
    # has already loaded and validated those POs, so it passes them down rather
    # than making this function re-fetch them. Empty on the agreement route.
    po_links: list[tuple[uuid.UUID, str]] | None = None,
    receipt_override: bool = False,
    receipt_override_reason: str | None = None,
    receipt_override_by: uuid.UUID | None = None,
    agreement_number: str | None = None,
) -> PaymentApplication:
    number = await _next_number(db)
    payment_amount = _compute_payment(payload)
    # Primary PO = the first of the set. Callers that still pass only po_id/
    # po_number resolve to a one-element set, so both shapes land here the same.
    links = list(po_links) if po_links else (
        [(payload.po_id, po_number or "")] if payload.po_id is not None else []
    )
    primary_po_id = links[0][0] if links else None
    primary_po_number = links[0][1] if links else None

    pa = PaymentApplication(
        pa_number=number,
        title=payload.title,
        po_id=primary_po_id,
        po_number=primary_po_number,
        agreement_id=payload.agreement_id,
        agreement_number=agreement_number,
        vendor_id=vendor_id,
        vendor_name=vendor_name,
        invoice_ids=[str(i) for i in payload.invoice_ids],
        gr_ids=[str(i) for i in payload.gr_ids],
        pa_type=payload.pa_type,
        prepayment_pa_id=getattr(payload, "prepayment_pa_id", None),
        prepayment_applied=getattr(payload, "prepayment_applied", None),
        subtotal=payload.subtotal,
        tax_amount=payload.tax_amount,
        tax_code=payload.tax_code,
        tax_rate=payload.tax_rate,
        shipping_amount=payload.shipping_amount,
        other_charges=payload.other_charges,
        other_charges_note=payload.other_charges_note,
        payment_amount=payment_amount,
        currency=payload.currency,
        notes=payload.notes,
        prepayment_pct=payload.prepayment_pct,
        expected_settlement_date=payload.expected_settlement_date,
        settlement_status="pending" if payload.pa_type == "prepayment" else None,
        created_by=created_by,
        receipt_override=receipt_override,
        receipt_override_reason=(receipt_override_reason or None) if receipt_override else None,
        receipt_override_by=receipt_override_by if receipt_override else None,
    )
    db.add(pa)
    await db.flush()

    # Invoices matched line by line decide the lines; the hand-picked ones the
    # client sent only stand when the invoices cannot (see crud.pa_lines).
    derived = await derive_lines(db, payload.invoice_ids, [po_id for po_id, _ in links])
    if derived is None and not payload.line_items:
        # Nothing to derive from PO lines and none picked: the invoices' own
        # lines (always the case on the agreement route — ISS-0109).
        derived = await invoice_lines(db, payload.invoice_ids)
    items = (_build_derived_line_items(pa.id, derived) if derived is not None
             else _build_line_items(pa.id, payload.line_items))
    for item in items:
        db.add(item)

    for i, (link_po_id, link_po_number) in enumerate(links):
        db.add(PaPoLink(pa_id=pa.id, po_id=link_po_id,
                        po_number=link_po_number, sort_order=i))

    # PO-only follow-up: agreement PAs have no PO, so there is no "Create Payment
    # Application" / "Create Prepayment PA" task anchored to a po_id to clear —
    # calling these with po_id=None would wrongly match tasks with a NULL
    # document_id. Every PO in the set is now paid, so every one of their
    # prompts clears — not just the primary's.
    for link_po_id, _ in links:
        # A PA now exists for this PO — clear any open "Create Payment Application"
        # prompts for it (the task previously lingered because this was never called).
        await _complete_create_pa_tasks(db, link_po_id)
        # A prepayment PA additionally satisfies the "Create Prepayment PA" prompt.
        if pa.pa_type == "prepayment":
            await _complete_create_prepayment_pa_tasks(db, link_po_id)

    await db.flush()
    await db.refresh(pa)
    await attach_po_links(db, [pa])
    return pa


# ── Update (draft only) ───────────────────────────────────────────────────────

async def update(
    db: AsyncSession,
    pa: PaymentApplication,
    payload: PaUpdate,
    # Same contract as create(): the API layer validated the new PO set and
    # passes it down. None = the caller is not changing the POs.
    po_links: list[tuple[uuid.UUID, str]] | None = None,
) -> PaymentApplication:
    if po_links is not None:
        await set_po_links(db, pa, po_links)
        # POs may have been ADDED — their "Create Payment Application" prompts
        # are now satisfied and must clear, exactly as on create. Removed POs
        # are handled by the caller (it reopens their prompts).
        for link_po_id, _ in po_links:
            await _complete_create_pa_tasks(db, link_po_id)
            if pa.pa_type == "prepayment":
                await _complete_create_prepayment_pa_tasks(db, link_po_id)

    # "Clear this field" and "leave this field alone" are different requests, and
    # both arrive as null. Which one a null means depends on the column: a NOT
    # NULL column has no cleared state to ask for, so there a null can only mean
    # "unchanged"; a nullable column does, so there a SENT null is an explicit
    # clear and `is not None` silently discarded it.
    #
    # That discard is how PA-20260917-0001 ended up holding tax_rate=0.1300 and
    # tax_code=HST_ON next to tax_amount=0.00: the edit screen sent all three
    # together (0 / null / null) when the operator zeroed the tax, and only the
    # amount survived. The PA then advertised a 13% rate while paying no tax —
    # and the Data Maintenance recompute, which derives tax from that stale
    # rate, is the only thing that can still write tax_amount.
    sent = payload.model_fields_set

    # NOT NULL columns — null still means "unchanged".
    for field in ("title", "subtotal", "tax_amount", "shipping_amount", "other_charges"):
        val = getattr(payload, field)
        if val is not None:
            setattr(pa, field, val)

    # Nullable columns — a sent null clears the field.
    for field in ("notes", "other_charges_note", "prepayment_pct",
                  "expected_settlement_date", "tax_code", "tax_rate",
                  "prepayment_applied"):
        if field in sent:
            setattr(pa, field, getattr(payload, field))

    # Direct PA dimensions (the API refuses them on any other PA, and refuses
    # a null — a Direct PA must always say what it is charged to).
    for field in ("department_id", "cost_center_id", "budget_account_code"):
        if field in sent and getattr(payload, field) is not None:
            setattr(pa, field, getattr(payload, field))

    if payload.invoice_ids is not None:
        pa.invoice_ids = [str(i) for i in payload.invoice_ids]
    if payload.gr_ids is not None:
        pa.gr_ids = [str(i) for i in payload.gr_ids]

    applied = pa.prepayment_applied or Decimal("0")
    net = pa.subtotal + pa.tax_amount + pa.shipping_amount + pa.other_charges - applied
    pa.payment_amount = net if net > Decimal("0") else Decimal("0")

    derived = None
    if pa.po_id is not None and (payload.invoice_ids is not None
                                 or payload.line_items is not None
                                 or po_links is not None):
        po_ids = list((await db.execute(po_ids_of_pa(pa.id))).scalars().all())
        derived = await derive_lines(db, pa.invoice_ids or [], po_ids)
        if derived is None and payload.line_items is not None and not payload.line_items:
            derived = await invoice_lines(db, pa.invoice_ids or [])
    elif pa.agreement_id is not None and payload.invoice_ids is not None:
        derived = await invoice_lines(db, pa.invoice_ids or [])
    if derived is not None or payload.line_items is not None:
        for old in list(pa.line_items):
            await db.delete(old)
        await db.flush()
        items = (_build_derived_line_items(pa.id, derived) if derived is not None
                 else _build_line_items(pa.id, payload.line_items))
        for item in items:
            db.add(item)

    await db.flush()
    await db.refresh(pa)
    await attach_po_links(db, [pa])
    return pa


# ── Workflow ───────────────────────────────────────────────────────────────────

async def _get_config(db: AsyncSession) -> CompanyConfig | None:
    result = await db.execute(select(CompanyConfig).limit(1))
    return result.scalar_one_or_none()


async def _get_pa_workflow(db: AsyncSession) -> list[dict]:
    """Load PA workflow from company config; falls back to hardcoded PA_WORKFLOW."""
    cfg = await _get_config(db)
    if cfg and cfg.workflow_defs:
        nodes = cfg.workflow_defs.get("pa", [])
        if nodes:
            return nodes
    return PA_WORKFLOW


# NOTE (Phase a A0): the legacy action() workflow function was removed —
# approval actions delegate to approval-api and payment (process) goes to
# finance-api's unified executor. Its private task helpers below are kept
# until a follow-up cleanup confirms no other callers.


def _settlement_gross(pa: PaymentApplication) -> Decimal:
    """Full charge (final invoice total) of a settlement PA, before the
    prepayment deduction."""
    return pa.subtotal + pa.tax_amount + pa.shipping_amount + pa.other_charges


def _settlement_variance(pa: PaymentApplication, prepaid: Decimal) -> Decimal:
    """final invoice − original prepaid amount. >0 = balance was owed (paid by
    this settlement); <0 = overpaid (credit note expected); 0 = exact match."""
    return _settlement_gross(pa) - prepaid


async def settlement_prepayment_pool(
    db: AsyncSession, orig: PaymentApplication,
) -> list[PaymentApplication]:
    """The prepayments one settlement reconciles: the one it references plus
    every other PAID, still-pending prepayment on the same PO.

    A PO may be prepaid in stages (e.g. 30% on order, 70% before shipment) and
    then settled once; the settlement's prepayment_pa_id names just one of them.
    The referenced one is always included, whatever its status, so a settlement
    raised the old way (against a single prepayment) behaves as before.
    """
    pool = [orig]
    if orig.po_id is None:
        return pool
    siblings = (await db.execute(
        select(PaymentApplication).where(
            PaymentApplication.id.in_(pa_ids_for_po(orig.po_id)),
            PaymentApplication.id != orig.id,
            PaymentApplication.pa_type == "prepayment",
            PaymentApplication.status == "processed",
            PaymentApplication.settlement_status == "pending",
        ).order_by(PaymentApplication.created_at)
    )).scalars().all()
    return pool + list(siblings)


async def mark_prepayment_settled(
    db: AsyncSession,
    settlement_pa: PaymentApplication,
    actor_id: uuid.UUID,
) -> None:
    """Reconcile every prepayment a settlement PA covers (see
    settlement_prepayment_pool).

    Variance = final invoice − total prepaid (the true over/under, which may be
    negative when overpaid — distinct from payment_amount that is clamped at 0).
    It is recorded once, on the referenced prepayment; the others in the group
    carry 0 so summing variances never counts it twice.
    Idempotent: skips if the source prepayment is missing or already settled.
    """
    if settlement_pa.prepayment_pa_id is None:
        return
    orig = await get_by_id(db, settlement_pa.prepayment_pa_id)
    if orig is None or orig.pa_type != "prepayment":
        return
    if orig.settlement_status == "settled":
        return
    pool = await settlement_prepayment_pool(db, orig)
    settler = (await db.execute(
        select(User.full_name).where(User.id == actor_id))).scalar_one_or_none()
    prepaid = sum((p.payment_amount for p in pool), Decimal("0"))
    variance = _settlement_variance(settlement_pa, prepaid)
    if settlement_pa.deposit_refund_amount is not None:
        # Deposit refund: the money comes BACK. variance = refunded − deposit,
        # so 0 = refunded in full and < 0 = the part the vendor retained.
        variance = settlement_pa.deposit_refund_amount - prepaid
    now = datetime.now(timezone.utc)
    for p in pool:
        p.settlement_status = "settled"
        p.settled_at = now
        p.settled_by = actor_id
        p.settled_by_name = settler
        p.settlement_variance = variance if p is orig else Decimal("0")
        note = f"Settled via {settlement_pa.pa_number}"
        others = [o.pa_number for o in pool if o is not p]
        if others:
            note += f" together with {', '.join(others)}"
        if settlement_pa.deposit_refund_amount is not None:
            note = (f"Deposit refund of {settlement_pa.deposit_refund_amount} "
                    f"{settlement_pa.currency} confirmed via {settlement_pa.pa_number}")
            if variance < 0:
                note += f" — {abs(variance)} retained by the vendor"
                if settlement_pa.deposit_retained_reason:
                    note += f": {settlement_pa.deposit_retained_reason}"
        elif p is orig and variance < 0:
            note += f" — overpaid by {abs(variance)}, credit note expected"
        elif p is not orig:
            note += f" (variance recorded on {orig.pa_number})"
        p.settlement_note = note
    await db.flush()


async def finalize_settlement_reconciliation(
    db: AsyncSession,
    settlement_pa: PaymentApplication,
    actor_id: uuid.UUID,
) -> None:
    """Close a zero-cash (net payable == 0) settlement PA: no payment is made —
    the prepayment already covered the invoice. Marks the settlement processed,
    the linked invoices paid, reconciles the prepayment, and clears open tasks.
    Finance-owned ap_invoices are flipped separately by the API layer (fail-open).
    """
    settlement_pa.status = "processed"
    # Zero-cash settlement: no payment executor runs, so stamp paid_at here so it
    # shows in "Processed This Month" (dashboards key on paid_at, not updated_at).
    settlement_pa.paid_at = datetime.now(timezone.utc)
    await _mark_invoices_paid(db, settlement_pa)
    await mark_prepayment_settled(db, settlement_pa, actor_id)
    await _complete_tasks(db, "pa", settlement_pa.id)
    await db.flush()
    await db.refresh(settlement_pa)


# ── Helpers ────────────────────────────────────────────────────────────────────

async def _attach_pa_pdf(db: AsyncSession, pa: PaymentApplication, company_name: str) -> None:
    """Generate an approved-PA PDF and store it as an attachment."""
    import asyncio
    # The PDF lists every PO on the payment; make sure the transient list is
    # there even when the caller loaded the PA without it.
    await attach_po_links(db, [pa])
    if getattr(pa, "source", None) == "freight":
        from app.crud.freight import cost_allocations as _cost_allocations
        pa.cost_allocations = await _cost_allocations(db, pa.id)
    await attach_direct_labels(db, [pa])
    loop = asyncio.get_running_loop()
    pdf_bytes = await loop.run_in_executor(None, generate_pa_pdf, pa, company_name)
    db.add(PaAttachment(
        pa_id=pa.id,
        filename=f"{pa.pa_number}.pdf",
        content_type="application/pdf",
        file_size=len(pdf_bytes),
        file_data=pdf_bytes,
    ))


async def _mark_invoices_paid(db: AsyncSession, pa: PaymentApplication) -> None:
    for inv_id_str in pa.invoice_ids:
        try:
            inv_id = uuid.UUID(inv_id_str)
        except ValueError:
            continue
        result = await db.execute(select(Invoice).where(Invoice.id == inv_id))
        inv = result.scalar_one_or_none()
        if inv and inv.status in ("matched", "approved"):
            inv.status = "paid"


async def _create_task(db: AsyncSession, pa: PaymentApplication, step: int, workflow: list[dict]) -> None:
    wf = workflow[step]
    db.add(Task(
        type="approve_pa",
        priority="normal",
        document_type="pa",
        document_id=pa.id,
        document_number=pa.pa_number,
        assigned_role=wf["role"],
        title=f"Approve PA: {pa.pa_number} — {pa.title}",
        description=f"Step {step + 1}/{len(workflow)}: {wf['label']} review required.",
        amount=pa.payment_amount,
        vendor=pa.vendor_name,
    ))


async def _create_revise_task(db: AsyncSession, pa: PaymentApplication) -> None:
    db.add(Task(
        type="revise_pa",
        priority="normal",
        document_type="pa",
        document_id=pa.id,
        document_number=pa.pa_number,
        assigned_role="finance_bp",
        assigned_user_id=pa.created_by,
        title=f"Revise PA: {pa.pa_number} — {pa.title}",
        description="Your PA has been returned for revision.",
        amount=pa.payment_amount,
        vendor=pa.vendor_name,
    ))


# ── Direct PA (source='direct') ───────────────────────────────────────────────

class DirectPaInvalid(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status, self.detail = status, detail


async def validate_direct_dims(
    db: AsyncSession, department_id: uuid.UUID, cost_center_id: uuid.UUID,
) -> None:
    """The department must exist and be active; the cost centre must be an
    active one OF that department — the picker filters it so, and a PA charged
    to another department's cost centre would book its actual to the wrong
    budget in NC."""
    from app.models.department import Department
    dept = await db.get(Department, department_id)
    if dept is None or not dept.is_active:
        raise DirectPaInvalid(422, "Department not found or inactive")
    cc = await db.get(CostCenter, cost_center_id)
    if cc is None or not cc.is_active:
        raise DirectPaInvalid(422, "Cost center not found or inactive")
    if cc.department_id != department_id:
        raise DirectPaInvalid(422, f"Cost center {cc.code} does not belong to department {dept.name}")


async def create_direct(db: AsyncSession, payload, user_id: uuid.UUID) -> PaymentApplication:
    """Draft Direct PA over one or more `direct`-route invoices of one vendor
    and one currency. Amounts are the invoices' own (pre-tax + tax); one line
    per invoice. Invoices are row-locked: two people raising a PA on the same
    invoice at once must not both succeed (one bill, paid twice)."""
    ids = list(dict.fromkeys(payload.invoice_ids))
    invs = list((await db.execute(
        select(Invoice).where(Invoice.id.in_(ids)).order_by(Invoice.id).with_for_update()
    )).scalars().all())
    if len(invs) != len(ids):
        raise DirectPaInvalid(404, "Invoice not found")
    not_direct = [i.vendor_invoice_number for i in invs if i.match_route != "direct"]
    if not_direct:
        raise DirectPaInvalid(
            422, f"Not matched for a Direct PA: {', '.join(not_direct)}. On the invoice, "
                 "use Match → Direct PA first.")
    not_ready = [i.vendor_invoice_number for i in invs if i.status != "matched"]
    if not_ready:
        raise DirectPaInvalid(422, f"Not ready to pay: {', '.join(not_ready)}")
    # Re-checked under the lock: a Direct invoice must carry no PO / agreement
    # link or allocation, or a PO PA could pay it too.
    from app.models.invoice_allocation import InvoicePoAllocation
    linked = [i.vendor_invoice_number for i in invs
              if i.po_id is not None or i.agreement_id is not None]
    allocated = set((await db.execute(select(InvoicePoAllocation.invoice_id).where(
        InvoicePoAllocation.invoice_id.in_(ids)))).scalars().all())
    linked += [i.vendor_invoice_number for i in invs if i.id in allocated and
               i.vendor_invoice_number not in linked]
    if linked:
        raise DirectPaInvalid(409, f"Linked to a PO or agreement: {', '.join(linked)}")
    if len({i.vendor_id for i in invs}) != 1:
        raise DirectPaInvalid(422, "All invoices on one PA must be from the same vendor")
    if len({i.currency for i in invs}) != 1:
        raise DirectPaInvalid(422, "All invoices on one PA must be in the same currency")
    for i in invs:
        held = (await db.execute(select(PaymentApplication.pa_number).where(
            PaymentApplication.invoice_ids.contains([str(i.id)]),
            PaymentApplication.status != "cancelled").limit(1))).scalar_one_or_none()
        if held is not None:
            raise DirectPaInvalid(409, f"Invoice {i.vendor_invoice_number} is already on {held}")
    await validate_direct_dims(db, payload.department_id, payload.cost_center_id)

    invs.sort(key=lambda i: (i.invoice_date, i.vendor_invoice_number))
    subtotal = sum((i.amount for i in invs), Decimal("0"))
    tax = sum((i.tax_amount for i in invs), Decimal("0"))
    title = (payload.title or "").strip() or (
        f"Direct Payment — {invs[0].vendor_name} "
        + ", ".join(i.vendor_invoice_number for i in invs))
    pa = PaymentApplication(
        pa_number=await _next_number(db), title=title[:255], source="direct",
        vendor_id=invs[0].vendor_id, vendor_name=invs[0].vendor_name,
        invoice_ids=[str(i.id) for i in invs], gr_ids=[], pa_type="regular",
        subtotal=subtotal, tax_amount=tax, shipping_amount=Decimal("0"),
        other_charges=Decimal("0"), payment_amount=subtotal + tax,
        currency=invs[0].currency, notes=payload.notes.strip(), status="draft",
        department_id=payload.department_id, cost_center_id=payload.cost_center_id,
        budget_account_code=payload.budget_account_code.strip(),
        created_by=user_id,
    )
    db.add(pa)
    await db.flush()
    for n, inv in enumerate(invs):
        db.add(PaLineItem(
            pa_id=pa.id, sort_order=n, qty=Decimal("1"), unit="invoice",
            # Screen date format, as the freight PA's lines (UI-DATE-002, ISS-0401).
            description=f"Invoice {inv.vendor_invoice_number} ({text_date(inv.invoice_date)})"[:500],
            unit_price=inv.amount, line_total=inv.amount))
    await db.flush()
    await db.refresh(pa)
    return pa


async def attach_direct_labels(db: AsyncSession, pas: list) -> None:
    """department_name / cost_center_code / cost_center_name onto Direct PAs
    (display only, resolved at read time)."""
    from app.models.department import Department
    direct = [p for p in pas if getattr(p, "source", None) == "direct"]
    if not direct:
        return
    dept_ids = {p.department_id for p in direct if p.department_id}
    cc_ids = {p.cost_center_id for p in direct if p.cost_center_id}
    depts: dict = {}
    if dept_ids:
        depts = dict((await db.execute(select(Department.id, Department.name)
                                       .where(Department.id.in_(dept_ids)))).all())
    ccs: dict = {}
    if cc_ids:
        ccs = {r.id: r for r in (await db.execute(
            select(CostCenter).where(CostCenter.id.in_(cc_ids)))).scalars()}
    for p in direct:
        p.department_name = depts.get(p.department_id)
        cc = ccs.get(p.cost_center_id)
        p.cost_center_code = cc.code if cc else None
        p.cost_center_name = cc.name if cc else None


async def create_settlement_confirm_task(
    db: AsyncSession, pa: PaymentApplication, variance: Decimal
) -> None:
    """Zero-cash settlement with a non-zero variance (overpaid) needs a finance
    sign-off before it reconciles — no payment, just confirm the variance / credit
    note. (Exact-match net-0 settlements auto-reconcile without a task.)"""
    db.add(Task(
        type="confirm_settlement",
        priority="normal",
        document_type="pa",
        document_id=pa.id,
        document_number=pa.pa_number,
        assigned_role="finance_bp",
        title=task_title("Confirm Settlement", pa.pa_number, pa.title),
        description=(
            f"Prepayment reconciliation with a variance of {variance} "
            f"(overpaid — credit note expected). Confirm to settle; no payment will be made."
        ),
        amount=pa.payment_amount,
        vendor=pa.vendor_name,
    ))
    await db.flush()


async def create_deposit_refund_confirm_task(
    db: AsyncSession, pa: PaymentApplication, deposit_pa: PaymentApplication,
) -> None:
    """A recorded deposit refund waits for Finance to confirm the money has come
    back (user decision 2026-11-17: even a full refund is confirmed). Same task
    type as the overpaid-settlement sign-off — closed by the same endpoint."""
    refund = pa.deposit_refund_amount or Decimal("0")
    retained = deposit_pa.payment_amount - refund
    desc = (f"Deposit {deposit_pa.pa_number} ({deposit_pa.payment_amount} {pa.currency}) on "
            f"agreement {pa.agreement_number}: refund recorded {refund} {pa.currency}")
    if retained > 0:
        desc += f", {retained} retained by the vendor — {pa.deposit_retained_reason}"
    desc += (". Check the refund evidence and that the money has been received, then "
             "confirm (no payment will be made) or return it.")
    db.add(Task(
        type="confirm_settlement",
        priority="normal",
        document_type="pa",
        document_id=pa.id,
        document_number=pa.pa_number,
        assigned_role="finance_bp",
        title=task_title("Confirm Deposit Refund", pa.pa_number, pa.title),
        description=desc,
        amount=refund,
        vendor=pa.vendor_name,
    ))
    await db.flush()


async def _complete_tasks(db: AsyncSession, doc_type: str, doc_id: uuid.UUID) -> None:
    result = await db.execute(
        select(Task).where(
            Task.document_type == doc_type,
            Task.document_id == doc_id,
            Task.is_completed.is_(False),
        )
    )
    now = datetime.now(timezone.utc)
    for task in result.scalars().all():
        task.is_completed = True
        task.completed_at = now


async def _complete_create_pa_tasks(db: AsyncSession, po_id: uuid.UUID) -> None:
    """Complete pending create_pa tasks once a PA exists for the given PO.

    create_pa tasks come from two sources with different document anchors:
      - invoice match  → document_type="po",  document_id=<po_id>
      - GR completion  → document_type="gr",  document_id=<gr_id of a GR on this PO>
    Both are just a prompt to "create a PA for this PO", so creating any PA for the
    PO satisfies them — clear both anchors.
    """
    from app.models.gr import GoodsReceipt

    gr_ids_subq = select(GoodsReceipt.id).where(GoodsReceipt.po_id == po_id)
    result = await db.execute(
        select(Task).where(
            Task.type == "create_pa",
            Task.is_completed.is_(False),
            or_(
                and_(Task.document_type == "po", Task.document_id == po_id),
                and_(Task.document_type == "gr", Task.document_id.in_(gr_ids_subq)),
            ),
        )
    )
    now = datetime.now(timezone.utc)
    for task in result.scalars().all():
        task.is_completed = True
        task.completed_at = now


async def reopen_create_pa_tasks_if_unpaid(
    db: AsyncSession, po_id: uuid.UUID, exclude_pa_id: uuid.UUID | None = None
) -> int:
    """Undo _complete_create_pa_tasks for a PO that no PA covers any more.

    Creating a PA COMPLETES the PO's create_pa prompt, so a PO that later drops
    out of every PA (removed from a draft's PO set, its only PA deleted in
    Data Maintenance, or its only live PA rejected / cancelled) is left with a
    done prompt and no payment — and a requester, whose only entry point is
    that prompt, can no longer raise one.

    Returns the number of tasks reopened; 0 when another live PA still covers
    the PO (a cancelled / rejected PA covers nothing — ISS-0172). Shared by
    Data Maintenance's PA delete, the PATCH PO-set edit and the PA action that
    cancels, so all self-heal identically.
    """
    from app.models.gr import GoodsReceipt

    remaining = (
        select(func.count()).select_from(PaymentApplication)
        .where(PaymentApplication.id.in_(pa_ids_for_po(po_id)), pa_is_live())
    )
    if exclude_pa_id is not None:
        remaining = remaining.where(PaymentApplication.id != exclude_pa_id)
    if (await db.execute(remaining)).scalar_one() > 0:
        return 0

    gr_ids_subq = select(GoodsReceipt.id).where(GoodsReceipt.po_id == po_id)
    on_po = or_(
        and_(Task.document_type == "po", Task.document_id == po_id),
        and_(Task.document_type == "gr", Task.document_id.in_(gr_ids_subq)),
    )
    # One open create_pa per PO (INV-011, §3.14.2 Deduplication rule). Every
    # earlier cycle of "invoice matched → task → PA" left a completed task on
    # the PO, and reopening all of them put one open task per past invoice back
    # in the requester's inbox (ISS-0172 follow-up: PO-400-2611-15 had four).
    # Bring back only the most recent one, and none when one is already open.
    already_open = (await db.execute(
        select(Task.id).where(Task.type == "create_pa", Task.is_completed.is_(False), on_po)
        .limit(1)
    )).scalar_one_or_none()
    if already_open is not None:
        return 0
    task = (await db.execute(
        select(Task).where(Task.type == "create_pa", Task.is_completed.is_(True), on_po)
        .order_by(Task.created_at.desc()).limit(1)
    )).scalar_one_or_none()
    if task is None:
        return 0
    task.is_completed = False
    task.completed_at = None
    await db.flush()
    return 1


async def _complete_create_prepayment_pa_tasks(db: AsyncSession, po_id: uuid.UUID) -> None:
    """Complete pending create_prepayment_pa tasks for the PO (document_type='po').

    Called only when the PA being created is itself a prepayment, so a regular PA
    never clears the advance-payment prompt.
    """
    result = await db.execute(
        select(Task).where(
            Task.type == "create_prepayment_pa",
            Task.document_type == "po",
            Task.document_id == po_id,
            Task.is_completed.is_(False),
        )
    )
    now = datetime.now(timezone.utc)
    for task in result.scalars().all():
        task.is_completed = True
        task.completed_at = now


async def get_approval_events(
    db: AsyncSession, pa_id: uuid.UUID
) -> list[ApprovalEventResponse]:
    result = await db.execute(
        select(ApprovalEvent, User.full_name)
        .outerjoin(User, User.id == ApprovalEvent.actor_id)
        .where(ApprovalEvent.document_type == "pa", ApprovalEvent.document_id == pa_id)
        .order_by(ApprovalEvent.created_at)
    )
    return [
        ApprovalEventResponse(
            **{c: getattr(ev, c) for c in ApprovalEventResponse.model_fields if c != "actor_name"},
            actor_name=full_name,
        )
        for ev, full_name in result.all()
    ]
