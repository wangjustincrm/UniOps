"""Payment Application endpoints."""
import uuid
from datetime import timedelta
from decimal import Decimal
from typing import Annotated, Literal
from pydantic import BaseModel, Field

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status

from sqlalchemy import func, select

from app.core.currency import same_currency
from app.core.plant_time import fmt_date
from app.core.authz import require_permission
from app.core.deps import BearerToken, CurrentUserPayload, SessionDep
from app.core.access_scope import (
    build_scope,
    scope_is_requester,
    is_agreement_visible,
    is_pr_in_departments,
    _effective_role_codes,
    _user_dept_id,
)
from app.services import approval_client as approval_client
from app.services.approval_client import delegate_action
from app.services import finance_client
from app.services.submit_rules import assert_creator_submits
from app.crud import agreement as agr_crud
from app.crud import pa as pa_crud
from app.crud._list_order import sort_clauses
from app.crud import po as po_crud
from app.crud.pa_links import pa_ids_for_po, pa_ids_for_pos, po_ids_of_pa
from app.crud.current_step import enrich_current_step
from app.models.agreement_schedule import AgreementPaymentSchedule
from app.models.config import CompanyConfig
from app.models.invoice import Invoice
from app.models.invoice_allocation import InvoicePoAllocation
from app.models.pa import PaymentApplication
from app.models.po import PurchaseOrder
from app.models.pr import PurchaseRequest
from app.models.vendor import Vendor
from app.schemas.config import PrepaymentConfig
from app.schemas.pa import (
    DirectPaCandidate, DirectPaCandidatesResponse, DirectPaCreate, PaActionRequest, PaCreate,
    PaLineItemIn, PaListResponse, PaResponse, PaUpdate,
)
from app.schemas.pr import ApprovalEventResponse

router = APIRouter(prefix="/pa", tags=["payment-applications"])

PaWriteDep = Annotated[dict, Depends(require_permission("epms.pa.write"))]

# Invoice statuses that may back an agreement PA. Invoice statuses are
# unmatched | matched | match_review | exception | approved | paid
# (app/models/invoice.py). "match_review" is deliberately EXCLUDED: the
# agreement route's review gate would otherwise be bypassable by raising the PA
# before the reviewer answers. "paid" is excluded because it is already settled.
_PAYABLE_INVOICE_STATUSES = ("matched", "approved")


async def _validate_agreement_pa_invoices(
    db: SessionDep, agr, invoice_ids: list[uuid.UUID],
) -> None:
    """The invoice-side gate for an agreement-backed PA: every listed invoice
    must be matched to THIS agreement, cleared for payment, and — for a
    recurring agreement — linked to a CONFIRMED billing period.

    Extracted from create_pa (whole-branch review finding, Phase 1B): PATCH
    /pa/{id} reassigns invoice_ids without ever re-running this. Create a PA
    with a confirmed invoice, then PATCH the invoice list to an unconfirmed
    one (or one with schedule_id NULL, or one matched to a different
    agreement) and every gate below was silently bypassed — update_pa now
    calls this too whenever pa.agreement_id is set and body.invoice_ids is
    given.
    """
    if not invoice_ids:
        raise HTTPException(
            status_code=422,
            detail="At least one invoice matched to this agreement is required "
                   "— there is no goods-receipt override on this route.",
        )
    rows = (await db.execute(
        select(Invoice.id, Invoice.internal_ref, Invoice.agreement_id, Invoice.status,
               Invoice.schedule_id, Invoice.receipt_ids, Invoice.legacy_settlement)
        .where(Invoice.id.in_(invoice_ids))
    )).all()
    if len(rows) != len(set(invoice_ids)):
        raise HTTPException(status_code=422, detail="One or more invoices not found")
    stray = [str(r.id) for r in rows if r.agreement_id != agr.id]
    if stray:
        raise HTTPException(
            status_code=422,
            detail=f"Invoice(s) not matched to agreement {agr.number}: {', '.join(stray)}")
    # …and each must have CLEARED matching. The link alone is not enough: an
    # invoice matched by a delegate sits at "match_review" with its
    # agreement_id already set, so without this check the AP review gate
    # (commit ebeb3f5) is bypassable simply by raising/editing the PA before
    # the review is answered. On the PO route the GR is independent evidence;
    # here the invoice IS the only evidence, so its review state is the
    # control. "exception"/"unmatched" are excluded for the same reason.
    not_ready = [
        f"{r.internal_ref} ({r.status})"
        for r in rows if r.status not in _PAYABLE_INVOICE_STATUSES
    ]
    if not_ready:
        raise HTTPException(
            status_code=422,
            detail="Invoice(s) not cleared for payment — a matched, reviewed "
                   f"invoice is required: {', '.join(not_ready)}")
    # recurring 免 GR,履约确认是它唯一的代偿 —— 未确认的期次不许付款。
    # milestone 本期没有验收闸门(设计 §5.3),house_account 走凭证路径(见下方
    # 紧邻的闸门),所以这里按 agreement_type 分支,不能一刀切。
    if agr.agreement_type == "recurring":
        # Code review finding (Task 7 fix round): an INNER JOIN on
        # Invoice.schedule_id == AgreementPaymentSchedule.id silently drops
        # any invoice with schedule_id IS NULL from the result set instead of
        # flagging it — and that state is reachable, not theoretical:
        # claim_next_period returns None when nothing is claimable (out of
        # tolerance, or the schedule is exhausted), routing the invoice to
        # match_review with schedule_id left NULL; an AP reviewer's plain
        # approve() there sets status="matched" unconditionally without ever
        # touching schedule_id. That invoice would then sail through every
        # check above (payable status, "matched to this agreement") with the
        # confirmation control never having applied to it at all. So the
        # unlinked case must be rejected on its own, checked directly against
        # `rows` rather than through a join that can only see invoices
        # already linked.
        unlinked = [r.internal_ref for r in rows if r.schedule_id is None]
        if unlinked:
            raise HTTPException(
                status_code=422,
                detail=(f"Invoice(s) not linked to a billing period: {', '.join(unlinked)}. "
                        "They were never claimed against a scheduled period (out of "
                        "tolerance or no candidate row when matched) — this needs to be "
                        "resolved before a payment can be raised against them."))
        schedule_ids = [r.schedule_id for r in rows]
        unconfirmed = (await db.execute(
            select(AgreementPaymentSchedule.period_label)
            .where(AgreementPaymentSchedule.id.in_(schedule_ids),
                   AgreementPaymentSchedule.accepted_at.is_(None))
        )).scalars().all()
        if unconfirmed:
            raise HTTPException(
                status_code=422,
                detail=(f"Service has not been confirmed for {', '.join(unconfirmed)}. "
                        "The department must confirm delivery before payment can be raised."))
    # house_account 免收货,凭证就是柜台小票/送货单/服务单(receipt_type)。1A 时
    # 没有凭证可挂,所以每张发票都被标成 legacy —— 那些存量数据必须继续放行,
    # 否则本期改动会卡死历史。pa.py:94 那句 "house_account 走凭证路径" 的注释
    # 从此才是真的。
    if agr.agreement_type == "house_account":
        unsupported = [
            r.internal_ref for r in rows
            if not (r.receipt_ids or r.legacy_settlement)
        ]
        if unsupported:
            raise HTTPException(
                status_code=422,
                detail=(f"No receipts are attached to {', '.join(unsupported)}. "
                        "Match the invoice to the receipts it covers, or settle it "
                        "explicitly without receipt evidence, before raising payment."))


# PA statuses that no longer hold a claim on their invoices. Same set the
# New PA form uses to hide an invoice (PaCreatePage claimedByPaNumber).
_RELEASED_PA_STATUSES = ("cancelled", "rejected")


def _settled_po_id(pa_type: str | None, po_id: uuid.UUID | None) -> uuid.UUID | None:
    """The PO whose prepayments this PA may share an invoice with: the one it
    settles. None for every other PA type."""
    return po_id if pa_type in ("settlement", "balance") else None


async def _assert_invoices_not_on_other_live_pa(
    db: SessionDep, invoice_ids: list, pa_id: uuid.UUID | None = None,
    settled_po_id: uuid.UUID | None = None,
) -> None:
    """No invoice may sit on two live PAs: that is one bill paid twice
    (ISS-0112, PA-012). The New PA form hides such invoices, but the Edit form
    of a returned PA listed them again and the server took the second claim.
    So the rule lives here, run on create, on every invoice-list PATCH and on
    submit, for the PO and the agreement route alike (Direct and Freight PAs
    have their own check in crud). The invoice rows are locked so two PAs
    saved at the same moment cannot both pass.

    One sharing is legitimate: a settlement or balance PA pays the rest of the
    invoice a prepayment on the same PO paid part of (the prepayment leaves it
    partially_paid), and netting prepayment_applied is what stops it being paid
    twice. `settled_po_id` (see _settled_po_id) lifts the check for those
    prepayments only; a second settlement or a regular PA still counts.
    """
    ids = [uuid.UUID(str(i)) for i in dict.fromkeys(str(i) for i in invoice_ids or [])]
    if not ids:
        return
    refs = dict((await db.execute(
        select(Invoice.id, Invoice.internal_ref).where(Invoice.id.in_(ids))
        .order_by(Invoice.id).with_for_update()
    )).all())
    held: list[str] = []
    for iid in ids:
        q = select(PaymentApplication.pa_number).where(
            PaymentApplication.invoice_ids.contains([str(iid)]),
            PaymentApplication.status.not_in(_RELEASED_PA_STATUSES),
        )
        if pa_id is not None:
            q = q.where(PaymentApplication.id != pa_id)
        if settled_po_id is not None:
            q = q.where(~(
                (PaymentApplication.pa_type == "prepayment")
                & PaymentApplication.id.in_(pa_ids_for_po(settled_po_id))
            ))
        numbers = (await db.execute(q.order_by(PaymentApplication.pa_number))).scalars().all()
        if numbers:
            held.append(f"{refs.get(iid, iid)} is already on {', '.join(numbers)}")
    if held:
        raise HTTPException(
            status_code=409,
            detail=f"Invoice {'; '.join(held)} and cannot be paid twice. Remove it "
                   "from this payment application, or cancel the other one first.")


async def _assert_invoices_belong_to_pos(
    db: SessionDep, pos: list[PurchaseOrder], invoice_ids: list[uuid.UUID],
) -> None:
    """Every listed invoice must belong to one of the PA's purchase orders.

    An invoice "belongs to" the PA if it is header-linked (Invoice.po_id) OR
    allocated via the multi-PO allocation table — to ANY of the POs the PA
    covers. The invoice list the user picks from uses the same OR rule
    (crud.invoice.get_all), so a header-only check would wrongly 422 an invoice
    whose primary PO differs from this one but is allocated here.

    Shared by create_pa and update_pa's PO-set replacement: dropping a PO from a
    draft leaves any invoice that belonged only to it stranded on the payment,
    and nothing else would notice — the payment would go out settling an
    invoice for an order it no longer covers.
    """
    if not invoice_ids:
        return
    po_ids = [p.id for p in pos]
    rows = (await db.execute(
        select(Invoice.id, Invoice.po_id, Invoice.internal_ref, Invoice.vendor_invoice_number)
        .where(Invoice.id.in_(invoice_ids))
    )).all()
    found_ids = {r.id for r in rows}
    not_found = len(set(invoice_ids)) - len(found_ids)
    if not_found:
        raise HTTPException(status_code=422, detail=f"{not_found} invoice(s) not found")

    direct_ids = {r.id for r in rows if r.po_id in set(po_ids)}
    need_alloc_check = found_ids - direct_ids
    if need_alloc_check:
        alloc_rows = await db.execute(
            select(InvoicePoAllocation.invoice_id).where(
                InvoicePoAllocation.invoice_id.in_(need_alloc_check),
                InvoicePoAllocation.po_id.in_(po_ids),
            ).distinct()
        )
        need_alloc_check -= set(alloc_rows.scalars().all())
    if need_alloc_check:
        # Named as the invoice list shows them, never by UUID (ISS-0115).
        refs = sorted(f"{r.internal_ref} ({r.vendor_invoice_number})"
                      for r in rows if r.id in need_alloc_check)
        raise HTTPException(
            status_code=422,
            detail=f"Invoice(s) do not belong to {', '.join(p.number for p in pos)}: "
                   f"{', '.join(refs)}",
        )


async def _invoices_in_other_currency(
    db: SessionDep, invoice_ids: list, currency: str | None,
) -> str | None:
    """A PO-based PA pays in one currency, so every invoice on it must be in
    that currency (PA-002, ISS-0376). Matching checks it too; this also catches
    invoices matched before it did. Run on create, on edit and on submit."""
    if not invoice_ids:
        return None
    rows = (await db.execute(
        select(Invoice.internal_ref, Invoice.vendor_invoice_number, Invoice.currency)
        .where(Invoice.id.in_([uuid.UUID(str(i)) for i in invoice_ids]))
        .order_by(Invoice.internal_ref)
    )).all()
    other = [f"{r.internal_ref} ({r.vendor_invoice_number}) is in {r.currency or 'CAD'}"
             for r in rows if not same_currency(r.currency, currency)]
    if not other:
        return None
    return (f"This payment application pays in {currency or 'CAD'}, but {', '.join(other)}. "
            "Take the invoice off this payment application. If its currency was entered "
            "wrongly, correct it on the invoice first.")


async def _assert_invoice_currency(db: SessionDep, invoice_ids: list, currency: str | None) -> None:
    if reason := await _invoices_in_other_currency(db, invoice_ids, currency):
        raise HTTPException(status_code=422, detail=reason)


# The latest due date on one PO-based PA may be at most this many days after the
# earliest. One PA is one transfer on one payment date, so bundling invoices
# that fall due weeks apart either pays the late ones early or the early ones
# late. Stated to the assistant in knowledge/pa_types.yaml (pinned by
# tests/test_pa_invoice_due_window.py); mirrored for the form in
# epms/src/pages/pa/invoiceDueWindow.ts (pinned by its vitest).
PA_INVOICE_DUE_WINDOW_DAYS = 7


# Statuses in which a prepayment PA no longer blocks a regular PA on its PO
# (PP-008). One function for create_pa and the Assistant's PO check, so the
# two cannot disagree about what "still open" means.
PREPAYMENT_CLOSED_STATUSES = ("cancelled", "rejected", "processed")


async def open_prepayment_pa_number(db, po_ids: list[uuid.UUID]) -> str | None:
    """The number of a prepayment PA still open on any of these POs, else None."""
    return (await db.execute(
        select(PaymentApplication.pa_number).where(
            PaymentApplication.id.in_(pa_ids_for_pos(po_ids)),
            PaymentApplication.pa_type == "prepayment",
            PaymentApplication.status.notin_(list(PREPAYMENT_CLOSED_STATUSES)),
        )
    )).scalars().first()


async def prior_prepayment_pct(db, po_id: uuid.UUID, exclude_id: uuid.UUID | None = None) -> Decimal:
    """Sum of prepayment_pct over the live (not cancelled/rejected) prepayment
    PAs on this PO — the part of the cap already used by earlier stages."""
    q = select(func.coalesce(func.sum(PaymentApplication.prepayment_pct), 0)).where(
        PaymentApplication.id.in_(pa_ids_for_po(po_id)),
        PaymentApplication.pa_type == "prepayment",
        PaymentApplication.status.notin_(["cancelled", "rejected"]),
    )
    if exclude_id is not None:
        q = q.where(PaymentApplication.id != exclude_id)
    return Decimal(str((await db.execute(q)).scalar_one()))


async def live_settlement_pa_number(db, po_id: uuid.UUID) -> str | None:
    """A settlement/balance PA on this PO that is not cancelled/rejected."""
    return (await db.execute(
        select(PaymentApplication.pa_number).where(
            PaymentApplication.id.in_(pa_ids_for_po(po_id)),
            PaymentApplication.pa_type.in_(["settlement", "balance"]),
            PaymentApplication.status.notin_(["cancelled", "rejected"]),
        )
    )).scalars().first()


async def in_flight_sibling_prepayment_number(
    db, po_id: uuid.UUID, orig_id: uuid.UUID,
) -> str | None:
    """Another prepayment on this PO that is neither paid nor dead."""
    return (await db.execute(
        select(PaymentApplication.pa_number).where(
            PaymentApplication.id.in_(pa_ids_for_po(po_id)),
            PaymentApplication.id != orig_id,
            PaymentApplication.pa_type == "prepayment",
            PaymentApplication.status.notin_(list(PREPAYMENT_CLOSED_STATUSES)),
        )
    )).scalars().first()


async def _assert_invoice_due_dates_within_window(
    db: SessionDep, invoice_ids: list[uuid.UUID],
) -> None:
    """Several invoices may share one PO-based PA only if they fall due within
    a week.

    PO route only — agreement PAs are exempt by decision (2026-10-06): paying
    an agreement's accumulated statements in one run is the normal case there.
    Shared by create_pa and update_pa, so a PATCH of the invoice list cannot
    assemble what creation would have refused. Unknown ids are left
    to the route-specific checks, which already 422 them with a better message.
    """
    if len(set(invoice_ids)) < 2:
        return
    rows = (await db.execute(
        select(Invoice.internal_ref, Invoice.due_date).where(Invoice.id.in_(invoice_ids))
    )).all()
    if len(rows) < 2:
        return
    earliest = min(rows, key=lambda r: r.due_date)
    latest = max(rows, key=lambda r: r.due_date)
    span = (latest.due_date - earliest.due_date).days
    if span > PA_INVOICE_DUE_WINDOW_DAYS:
        raise HTTPException(
            status_code=422,
            detail=(f"Invoices on one payment application must fall due within "
                    f"{PA_INVOICE_DUE_WINDOW_DAYS} days of each other. "
                    f"{earliest.internal_ref} is due {fmt_date(earliest.due_date)} and "
                    f"{latest.internal_ref} is due {fmt_date(latest.due_date)} "
                    f"({span} days apart) — raise a separate payment for them."),
        )


async def _assert_pos_coherent(pos: list[PurchaseOrder], pa_type: str) -> None:
    """The cross-PO rules for one payment application.

    Shared by create_pa and update_pa's PO-set replacement so a PA can never be
    edited into a state creation would have refused.

    The PA header carries ONE vendor and ONE currency and authorises ONE
    transfer, so mixing either is refused outright rather than resolved by
    quietly taking the primary PO's value — that would pay the wrong party, or
    add up amounts that are not commensurable.
    """
    if len({p.vendor_id for p in pos}) > 1:
        raise HTTPException(
            status_code=422,
            detail="All purchase orders on one payment application must belong to the "
                   "same vendor. Raise a separate payment per vendor.",
        )
    if len({(p.currency or "CAD") for p in pos}) > 1:
        raise HTTPException(
            status_code=422,
            detail="All purchase orders on one payment application must share the same "
                   "currency. Raise a separate payment per currency.",
        )
    # Prepayment / settlement / balance are defined against ONE order: the cap
    # comes from that PO's vendor and is cumulative over that PO's prepayments,
    # and a settlement reconciles that PO's prepayments against it. None of
    # them has a coherent multi-PO reading, so multi-PO is regular-only.
    if len(pos) > 1 and pa_type != "regular":
        raise HTTPException(
            status_code=422,
            detail="Only a regular payment can cover several purchase orders. "
                   "Prepayment, settlement and balance payments are raised against a "
                   "single purchase order.",
        )
    # Departments are deliberately NOT constrained. They were, briefly, for a
    # good reason — approval-api resolves a PA's department-scoped approvers
    # from its PRIMARY PO alone, so combining departments used to route one
    # department's spend past its own reviewer. But the constraint could not
    # survive contact with how vendors actually invoice: one invoice routinely
    # covers purchase orders from several departments, the vendor has no idea
    # where those boundaries are, and forcing a payment per department split
    # exactly the document finance needs to review as a whole.
    #
    # The routing problem is now solved where it lives, in approval-api: a PA
    # spanning departments auto-skips the Department Manager and Director steps
    # (visibly, with a reason on the timeline) and its GM/OPM step resolves from
    # an engine-wide setting rather than from a department that cannot be
    # picked. See engine.py::_should_skip_step / _resolve_gm_or_opm.


def _not_epms_pa(pa) -> bool:
    """Missing, or OA's retired Direct PA (no PO, no agreement, source
    'oa_direct') — a row of the shared table that is not EPMS's. Agreement PAs
    (agreement_id set), Freight PAs and EPMS Direct PAs (source 'freight' /
    'direct') have no PO and ARE EPMS's."""
    from app.models.pa import EPMS_PO_LESS_SOURCES
    return pa is None or (pa.po_id is None and pa.agreement_id is None
                          and pa.source not in EPMS_PO_LESS_SOURCES)


async def _require_pa_in_scope(db, user: dict, pa) -> None:
    """The row scope GET /pa/{id} applies, on an edit of the PA (ISS-0295).

    EPMS.md §1.3: a document outside the caller's scope answers 404, never 403,
    so its existence cannot be inferred. Without this a holder of the write
    permission could change a PA that the detail endpoint hides from them.
    Same check as get_pa (is_pa_visible over build_scope) — nobody who can
    open the PA loses anything. Who INSIDE the scope may change someone
    else's draft is a separate rule and is not decided here."""
    from app.core.access_scope import is_pa_visible
    if not await is_pa_visible(db, pa, await build_scope(db, user)):
        raise HTTPException(status_code=404, detail="PA not found")


async def _assert_settlement_applied(
    db, orig: PaymentApplication, applied: Decimal, gross: Decimal,
) -> None:
    """PP-012 for a settlement / balance PA (create, and an edit of a draft):
    "Prepayment applied may not exceed the total actually prepaid on the PO —
    the referenced prepayment plus every other processed, settlement-pending
    prepayment on the PO — and the net payable may not be negative (a credit
    note is required instead)." `gross` is the PA's total before the deduction."""
    pool = await pa_crud.settlement_prepayment_pool(db, orig)
    prepaid_total = sum((p.payment_amount for p in pool), Decimal("0"))
    if applied > prepaid_total:
        numbers = ", ".join(p.pa_number for p in pool)
        raise HTTPException(
            status_code=422,
            detail=f"prepayment_applied ({applied}) exceeds the amount actually "
                   f"prepaid on {numbers} ({prepaid_total}). "
                   "You cannot apply more prepayment than was paid.",
        )
    if gross - applied < Decimal("0"):
        raise HTTPException(
            status_code=422,
            detail="Net payable is negative — prepayment exceeds the final amount. "
                   "A credit note is required; settle with prepayment_applied ≤ total.",
        )


async def _assert_prepayment_cap(
    db, po: PurchaseOrder, pct: Decimal | None, exclude_id: uuid.UUID | None = None,
) -> None:
    """PP-001..003 for a prepayment of `pct`% on `po` (create, and a PATCH of
    the % on a draft — exclude_id is then the PA being edited)."""
    vendor = await db.get(Vendor, po.vendor_id)
    pp_cfg = await _get_prepayment_config(db)

    # Effective cap: vendor override takes priority over system-wide cap
    effective_cap = (
        float(vendor.max_prepayment_pct)
        if vendor and vendor.max_prepayment_pct is not None
        else pp_cfg.max_prepayment_pct
    )

    # PP-001: vendor must allow prepayment (effective_cap > 0)
    if not effective_cap or effective_cap <= 0:
        raise HTTPException(
            status_code=422,
            detail="This vendor does not allow prepayment. Set Max Prepayment % on the vendor record.",
        )

    # PP-002/003: the prepayment % is CUMULATIVE per PO. A PO may be prepaid
    # in stages (30% on order, 70% before shipment, then one settlement), so
    # the cap bounds the sum of every live prepayment on the PO, not each
    # one alone — otherwise two 60% prepayments would pass a 100% cap.
    if pct is None:
        raise HTTPException(status_code=422, detail="prepayment_pct is required for prepayment PAs.")
    prior_pct = float(await prior_prepayment_pct(db, po.id, exclude_id))
    total_pct = prior_pct + float(pct)
    prior_note = f" (already prepaid {prior_pct:g}% on this PO)" if prior_pct else ""
    if total_pct > effective_cap:
        raise HTTPException(
            status_code=422,
            detail=f"Prepayment % ({pct}%){prior_note} exceeds the allowed cap of {effective_cap}% for this vendor.",
        )
    # PP-003: also enforce system-wide cap independently
    if total_pct > pp_cfg.max_prepayment_pct:
        raise HTTPException(
            status_code=422,
            detail=f"Prepayment % ({pct}%){prior_note} exceeds the system-wide cap of {pp_cfg.max_prepayment_pct}%.",
        )


@router.get("", response_model=PaListResponse)
async def list_pas(
    db: SessionDep,
    user: CurrentUserPayload,
    token: BearerToken,
    status: str | None = Query(default=None),
    po_id: uuid.UUID | None = Query(default=None),
    vendor_id: uuid.UUID | None = Query(default=None),
    department_id: uuid.UUID | None = Query(default=None),
    search: str | None = Query(default=None),
    mine: bool = False,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, le=200),
    sort: str | None = Query(default=None),
    dir: Literal["asc", "desc"] = Query(default="asc"),
):
    sort_clauses(sort, dir, pa_crud.SORTABLE, ())   # unknown key → 422, before any work
    scope = await build_scope(db, user)
    # Access Control Matrix gate — return empty when view_pa is disabled.
    if not scope["perms"].get("view_pa", False):
        return {"items": [], "total": 0}
    created_by = scope["user_id"] if scope["restrict"] and scope_is_requester(scope) else (  # ISS-0282: primary or additional Requester
        uuid.UUID(user["sub"]) if mine else None
    )
    from app.core.access_scope import sees_all_freight_pas
    items, total = await pa_crud.get_all(
        db, status=status, po_id=po_id, vendor_id=vendor_id,
        department_id=department_id, search=search,
        created_by=created_by,
        po_ids_subq=scope["po_subq"],
        agr_ids_subq=scope["agr_subq"],
        freight_all=await sees_all_freight_pas(db, scope),
        viewer_id=scope["user_id"],
        direct_subq=scope.get("direct_subq"),
        page=page, page_size=page_size, sort=sort, dir=dir,
    )
    await enrich_current_step(db, "pa", items, token)
    await pa_crud.attach_po_links(db, items)
    await pa_crud.attach_direct_labels(db, items)
    return {"items": [PaResponse.model_validate(pa) for pa in items], "total": total}


def _prepayment_amounts(po: PurchaseOrder, pct, tax_given: bool) -> dict:
    """ISS-0133 (rule question 8, the administrator's answer B: the amount is
    calculated from the %). Base = the whole PO — the question put it as
    "% × PO amount". The pre-tax amount is computed, never typed. One line,
    "Prepayment N% of PO-…", unless linked invoices decide the lines
    (PA-018); invoices stay optional on a prepayment (PA-010, INV-009).

    Tax, shipping and other charges stay as entered, as on any PA: 3 of the
    25 prepayments on record (all 100%) also prepaid the freight, one with tax
    on it. Only when no tax is sent is it filled — the same share of the PO's
    tax, so 30% of a 100 + 13 PO is 30.00 + 3.90."""
    from decimal import ROUND_HALF_UP

    cent = Decimal("0.01")
    pct = Decimal(str(pct))
    base = po.subtotal or Decimal("0")
    pretax = (base * pct / 100).quantize(cent, ROUND_HALF_UP)
    out = {
        "subtotal": pretax,
        "line_items": [PaLineItemIn(
            description=f"Prepayment {pct.normalize():f}% of {po.number}",
            qty=Decimal("1"), unit="lot", unit_price=pretax)],
    }
    if not tax_given:
        if base > 0:
            out["tax_amount"] = (pretax * (po.tax_amount or Decimal("0")) / base).quantize(cent, ROUND_HALF_UP)
        else:
            out["tax_amount"] = (pretax * (po.tax_rate or Decimal("0"))).quantize(cent, ROUND_HALF_UP)
    return out


async def _get_prepayment_config(db: SessionDep) -> PrepaymentConfig:
    cfg_row = await db.execute(select(CompanyConfig).limit(1))
    cfg = cfg_row.scalar_one_or_none()
    raw = cfg.prepayment_config if cfg and cfg.prepayment_config else {}
    return PrepaymentConfig.model_validate(raw)


async def _may_create_pa_on_behalf(
    db: SessionDep,
    roles: set[str],
    po: PurchaseOrder,
    user_id: uuid.UUID,
) -> bool:
    """Whether these role codes let the caller raise a PA against `po` that is
    not linked to their own requisition.

    This only bypasses the requester-ownership rule — the epms.pa.write matrix
    gate still applies to every caller.
    """
    # Procurement Officer pays on anyone's behalf, on any PO. Approval routing is
    # unaffected: approval-api resolves a PA's approvers from the linked PR's
    # requester/department, never from PA.created_by.
    if "procurement_officer" in roles:
        return True
    # erp_pa_officer covers only PR-less NC-imported POs — those have no
    # requisitioner for ownership to apply to in the first place.
    if "erp_pa_officer" in roles and po.pr_id is None and po.source == "nc":
        return True
    # A Department Administrator raises payments for the department they
    # administer — their own department's requisitions, and no further. Unlike
    # the two roles above this is a SCOPED exemption, because dept_admin is a
    # RESTRICTED role (access_scope._RESTRICTED_ROLES): the department boundary
    # is the whole of its authority, so the same two conditions that decide
    # whether she may SEE the requisition decide whether she may pay it.
    #
    # Without this the matrix and the code disagree: ticking "Create / Edit PAs"
    # for dept_admin in the Access Control Matrix grants nothing at all to the
    # normal shape of that role (dept_admin layered on a `requester` login), as
    # every colleague's PO is rejected right here. The same boundary holds when
    # dept_admin is the PRIMARY role (ISS-0292, _assert_may_pay_pos below).
    if "dept_admin" in roles and po.pr_id is not None:
        own_dept = await _user_dept_id(db, user_id)
        return await is_pr_in_departments(db, po.pr_id, {own_dept} if own_dept else set())
    return False


# Primary (JWT base) roles whose PA right is bounded by the requisition behind
# each PO. EPMS PRD §1.3 / §3.15.2: a Requester pays only POs from PRs they
# raised; a Department Admin only POs whose PR is in their own department —
# whether dept_admin is the primary role or an additional one (ISS-0292: as the
# primary role it used to skip the check and could raise a PA on any PO, which
# it then could not open). Every other primary role is unchanged.
_PA_OWNERSHIP_REFUSAL = {
    "requester": "You can only create payments for purchase orders linked to your own requisitions.",
    "dept_admin": "You can only create payments for purchase orders linked to your own "
                  "department's requisitions.",
}


async def _assert_may_pay_pos(db: SessionDep, user: dict, pos: list[PurchaseOrder]) -> None:
    """403 unless the caller may raise a PA on every PO in `pos` (create and
    PATCH of the PO set run the same check, EPMS §3.15.2)."""
    base_role = user.get("role")
    detail = _PA_OWNERSHIP_REFUSAL.get(base_role)
    if detail is None:
        return
    uid = uuid.UUID(user["sub"])
    roles = await _effective_role_codes(db, base_role, uid)
    # Checked for EVERY PO on the payment: passing on the primary alone would
    # let anyone staple someone else's order onto their own PA and pay it.
    for p in pos:
        pr_requester_id = None
        if p.pr_id is not None:
            pr_requester_id = (await db.execute(
                select(PurchaseRequest.created_by).where(PurchaseRequest.id == p.pr_id)
            )).scalar_one_or_none()
        if pr_requester_id != uid:
            if not await _may_create_pa_on_behalf(db, roles, p, uid):
                raise HTTPException(status_code=403, detail=detail)


@router.get("/direct/candidates", response_model=DirectPaCandidatesResponse)
async def direct_pa_candidates(db: SessionDep, user: PaWriteDep,
                               vendor_id: uuid.UUID | None = Query(default=None)):
    """Invoices the caller may put on a Direct PA: matched to the Direct route,
    visible to them on the Invoices page (same scope), and not already listed
    by a live PA. Oldest due first."""
    from app.api.v1.invoices import list_invoices
    items: list = []
    page = 1
    while True:   # all of them, not the first 200 (held ones are dropped below)
        out = await list_invoices(
            db=db, user=user, status="matched", vendor_id=vendor_id, po_id=None,
            agreement_id=None, search=None, sort="due_date", dir="asc", overdue=False,
            route="direct", page=page, page_size=200)
        items.extend(out.items)
        if len(out.items) < 200:
            break
        page += 1
    if items:
        held = set((await db.execute(
            select(func.jsonb_array_elements_text(PaymentApplication.invoice_ids))
            .where(PaymentApplication.status != "cancelled"))).scalars().all())
        items = [i for i in items if str(i.id) not in held]
    # An invoice linked to a PO (Link to PO) defaults the form to that PO's
    # department, cost centre and budget code (user, 2026-10-30).
    from app.crud.po_fee import linked_po_defaults
    defaults = await linked_po_defaults(db, [i.id for i in items])
    out = [DirectPaCandidate(**i.model_dump(), linked_po=defaults.get(i.id)) for i in items]
    return {"items": out, "total": len(out)}


@router.post("/direct", response_model=PaResponse, status_code=201)
async def create_direct_pa(body: DirectPaCreate, db: SessionDep, user: PaWriteDep,
                           token: BearerToken):
    """Draft Direct PA: invoices matched to no PO and no agreement (Match →
    Direct PA on the invoice), charged to the department / cost centre /
    budget account chosen here, approved on the `pa_dir` chain.

    Who may raise one is the ordinary PA right (epms.pa.write) plus being able
    to open every invoice on it — the same read gate as the invoice page, so a
    requester can pay what they uploaded and AP can pay anything."""
    from app.api.v1.invoices import _can_read_invoice
    from app.services.budget_client import ensure_known_budget_code
    scope = await build_scope(db, user)
    for iid in dict.fromkeys(body.invoice_ids):
        inv = await db.get(Invoice, iid)
        if inv is None or not await _can_read_invoice(db, user, inv, scope):
            raise HTTPException(status_code=404, detail="Invoice not found")
    await _assert_invoice_due_dates_within_window(db, body.invoice_ids)
    await ensure_known_budget_code(token, body.budget_account_code)
    try:
        pa = await pa_crud.create_direct(db, body, uuid.UUID(user["sub"]))
    except pa_crud.DirectPaInvalid as exc:
        raise HTTPException(status_code=exc.status, detail=exc.detail)
    await pa_crud.attach_direct_labels(db, [pa])
    return pa


# PA statuses that no longer hold an agreement's one deposit: a deposit PA that
# was cancelled or rejected frees the agreement for a fresh one.
_DEAD_PA_STATUSES = ("cancelled", "rejected")


async def _agreement_has_attachment(db, agreement_id: uuid.UUID) -> bool:
    from app.models.agreement_attachment import AgreementAttachment
    return (await db.execute(
        select(AgreementAttachment.id)
        .where(AgreementAttachment.agreement_id == agreement_id).limit(1)
    )).scalar_one_or_none() is not None


def _not_admissible_detail(agr) -> str:
    """The refusal for a PA on an agreement that agr_crud.is_admissible turned
    down, naming the condition that actually failed (AGR-012: approved —
    `active` or `expired` — AND today ≤ valid-to + grace days).

    It used to read "is not active (status=active) or is past its grace
    window" for an agreement whose status was fine and whose dates were not:
    the status stays `active` until the daily sweep (AGR-011), so the date is
    the reason there, and it is the date that is named (ISS-0275)."""
    if agr.status not in ("active", "expired"):
        return (f"Agreement {agr.number} is {agr.status}, not approved — a PA can be "
                "raised only against an approved (active) agreement.")
    grace = agr.grace_days or 0
    last_day = agr.valid_to + timedelta(days=grace)
    return (f"Agreement {agr.number} ended on {fmt_date(agr.valid_to)} (grace "
            f"{grace} {'day' if grace == 1 else 'days'}, last day {fmt_date(last_day)}) "
            "— a PA can no longer be raised against it.")


async def live_deposit_pa_number(
    db, agreement_id: uuid.UUID, exclude_id: uuid.UUID | None = None,
) -> str | None:
    """The agreement's deposit PA, if one is alive (anything but cancelled /
    rejected). A deposit agreement pays its deposit exactly once."""
    q = select(PaymentApplication.pa_number).where(
        PaymentApplication.agreement_id == agreement_id,
        PaymentApplication.pa_type == "prepayment",
        PaymentApplication.status.not_in(_DEAD_PA_STATUSES),
    )
    if exclude_id is not None:
        q = q.where(PaymentApplication.id != exclude_id)
    return (await db.execute(q.limit(1))).scalar_one_or_none()


async def _apply_deposit_pa_rules(db, agr, body: PaCreate) -> None:
    """Gates and amounts for the deposit PA of a OneTime (Deposit) agreement
    (user decisions 2026-11-17):

    * only a prepayment — the refund is recorded through
      POST /pa/{deposit}/deposit-refund, never as a hand-made settlement;
    * no invoice: the agreement's attachments are the evidence, so at least one
      must exist;
    * the agreement must be admissible (approved, inside its window + grace);
    * one deposit per agreement;
    * the amount is the agreement's deposit_amount, whatever the client sent —
      no tax, freight or other charges, in the agreement's currency.
    """
    if body.pa_type != "prepayment":
        raise HTTPException(
            status_code=422,
            detail=f"Agreement {agr.number} is a deposit agreement — only its deposit "
                   "(pa_type='prepayment') can be raised against it. Record the refund "
                   "from the deposit PA.")
    if body.invoice_ids:
        raise HTTPException(
            status_code=422,
            detail="A deposit PA takes no invoices — the agreement's attachments are its evidence.")
    if not await agr_crud.is_admissible(db, agr):
        raise HTTPException(status_code=422, detail=_not_admissible_detail(agr))
    if not await _agreement_has_attachment(db, agr.id):
        raise HTTPException(
            status_code=422,
            detail=f"Agreement {agr.number} has no attachment. Upload the signed "
                   "agreement (or the deposit request) on the agreement first — it is "
                   "the deposit PA's only evidence.")
    existing = await live_deposit_pa_number(db, agr.id)
    if existing:
        raise HTTPException(
            status_code=409,
            detail=f"Deposit PA {existing} already exists for agreement {agr.number}. "
                   "A deposit agreement pays its deposit once.")
    if agr.deposit_amount is None or agr.deposit_amount <= 0:
        raise HTTPException(
            status_code=409,
            detail=f"Agreement {agr.number} has no deposit amount.")
    body.subtotal = agr.deposit_amount
    body.tax_amount = Decimal("0")
    body.tax_code = None
    body.tax_rate = None
    body.shipping_amount = Decimal("0")
    body.other_charges = Decimal("0")
    body.other_charges_note = None
    body.currency = agr.currency
    body.prepayment_pct = None
    body.prepayment_pa_id = None
    body.prepayment_applied = None
    body.line_items = []
    body.gr_ids = []


@router.post("", response_model=PaResponse, status_code=201)
async def create_pa(body: PaCreate, db: SessionDep, user: PaWriteDep, token: BearerToken):
    # ── Agreement route: no PO, no GR, no receipt gate ─────────────────────────
    if body.agreement_id is not None:
        agr = await agr_crud.get_by_id(db, body.agreement_id)
        if agr is None:
            raise HTTPException(status_code=404, detail="Agreement not found")
        # Holding epms.pa.write says you raise payments; it does not say you
        # raise them against THIS agreement. `requester` holds that key in the
        # default matrix, so without this an employee with no connection to a
        # house account — not its creator, not its owner, not in its department
        # — could raise a payment application against it. The agreement is the
        # authorisation for its own payments, so the same row scope that decides
        # whether you can see it decides whether you can spend it.
        if not await is_agreement_visible(db, agr.id, await build_scope(db, user)):
            raise HTTPException(status_code=404, detail="Agreement not found")
        # ── OneTime (Deposit) agreement: one deposit PA, no invoice ──────────
        if agr.agreement_type == "deposit":
            await _apply_deposit_pa_rules(db, agr, body)
            created = await pa_crud.create(
                db, body,
                po_number=None,
                agreement_number=agr.number,
                vendor_id=agr.vendor_id,
                vendor_name=agr.vendor_name,
                created_by=uuid.UUID(user["sub"]),
            )
            # The agreement's Audit History names the deposit PA raised on it
            # (ISS-0276).
            await agr_crud.record_deposit_event(
                db, agr, agr_crud.DEPOSIT_EVENT_PA_CREATED, user,
                f"{created.pa_number} — {created.payment_amount} {created.currency}")
            await db.flush()
            return created

        # No PO on this route means none of the PO-scoped prepayment/settlement/
        # balance guards below (vendor cap, ownership-of-prepayment-PA, applied ≤
        # prepaid) ever run — allowing pa_type through here would let a caller
        # skip them entirely (e.g. settle someone else's PO-based prepayment PA
        # by routing through an unrelated agreement). Only the plain-pay type is
        # meaningful without a PO to prepay against or settle.
        if body.pa_type != "regular":
            raise HTTPException(
                status_code=422,
                detail="Only pa_type='regular' can be raised against an agreement "
                       "(prepayment/settlement/balance require a PO; a deposit "
                       "agreement takes a prepayment).",
            )
        # The agreement itself is the PA's authorisation — it must actually be
        # approved (or still inside its post-expiry grace window) before it can
        # back a payment. Same admission rule invoices are matched under.
        if not await agr_crud.is_admissible(db, agr):
            raise HTTPException(status_code=422, detail=_not_admissible_detail(agr))
        # There is no receipt gate on this route (never any GR) — the linked
        # invoice(s) are the ONLY evidence this PA pays real, already-billed
        # spend rather than an arbitrary amount against an approved ceiling.
        # Every listed invoice must actually be matched to THIS agreement,
        # cleared for payment, and (recurring) linked to a confirmed period —
        # see _validate_agreement_pa_invoices, shared with update_pa's PATCH
        # path so the same rules apply there too.
        await _validate_agreement_pa_invoices(db, agr, body.invoice_ids)
        await _assert_invoices_not_on_other_live_pa(db, body.invoice_ids)
        # No due-date window here: an agreement PA routinely pays a run of
        # statements together (decided 2026-10-06) — see
        # _assert_invoice_due_dates_within_window.
        # 收货闸门不适用:协议路线定义上就没有 GR(1A 无凭证,1B 才有)。
        created = await pa_crud.create(
            db, body,
            po_number=None,
            agreement_number=agr.number,
            vendor_id=agr.vendor_id,
            vendor_name=agr.vendor_name,
            created_by=uuid.UUID(user["sub"]),
        )
        return created

    # ── PO route below ─────────────────────────────────────────────────────────
    # One PA may settle several POs of the same vendor in a single payment.
    # `pos` is the whole set, primary first; `po` stays bound to the primary so
    # the single-PO guards further down read exactly as they always did.
    po_ids = body.resolved_po_ids
    pos: list[PurchaseOrder] = []
    for pid in po_ids:
        loaded = await po_crud.get_by_id(db, pid)
        if loaded is None:
            raise HTTPException(status_code=404, detail="Purchase order not found")
        pos.append(loaded)
    po = pos[0]

    await _assert_pos_coherent(pos, body.pa_type)

    # A plain requester may only pay against POs linked to a PR they raised. The
    # PA write role list includes 'requester', and a requester carrying a special
    # role assignment (e.g. finance_bp) would otherwise have unrestricted PO scope,
    # so enforce ownership here on the JWT base role regardless of that widening.
    # A primary Department Admin is held to their own department (ISS-0292).
    # Runs before the type-specific guards, so regular, prepayment and
    # settlement PAs and a receipt override are all covered.
    await _assert_may_pay_pos(db, user, pos)

    # ── Prepayment-specific guards ─────────────────────────────────────────────
    if body.pa_type == "prepayment":
        await _assert_prepayment_cap(db, po, body.prepayment_pct)
        # ISS-0133: the pre-tax amount follows the %, whatever the client sent.
        tax_given = "tax_amount" in body.model_fields_set
        for field, value in _prepayment_amounts(po, body.prepayment_pct, tax_given).items():
            setattr(body, field, value)

        # PP-004: a PO may carry several prepayments, but none once it has a
        # settlement — the settlement reconciles every prepayment on the PO, so
        # one raised after it would never be reconciled.
        settled_by = await live_settlement_pa_number(db, po.id)
        if settled_by:
            raise HTTPException(
                status_code=409,
                detail=f"Settlement PA {settled_by} already exists for this PO. "
                       "No further prepayment can be raised against it.",
            )

    elif body.pa_type in ("settlement", "balance"):
        # PP-009: settlement/balance must reference the original prepayment PA
        if not body.prepayment_pa_id:
            raise HTTPException(
                status_code=422,
                detail=f"prepayment_pa_id is required for {body.pa_type} PAs.",
            )
        orig = (await db.execute(
            select(PaymentApplication).where(
                PaymentApplication.id == body.prepayment_pa_id,
                PaymentApplication.id.in_(pa_ids_for_po(po.id)),
                PaymentApplication.pa_type == "prepayment",
            )
        )).scalar_one_or_none()
        if orig is None:
            raise HTTPException(
                status_code=422,
                detail="Referenced prepayment PA not found or does not belong to this PO.",
            )

        # One settlement reconciles EVERY prepayment on the PO (staged
        # prepayments are settled together). A sibling prepayment still in
        # draft/approval would be paid after the settlement and never be
        # reconciled — finish or cancel it first.
        in_flight = await in_flight_sibling_prepayment_number(db, po.id, orig.id)
        if in_flight:
            raise HTTPException(
                status_code=409,
                detail=f"Prepayment PA {in_flight} on this PO is not paid yet. "
                       "Wait until it is paid, or cancel it, before settling.",
            )
        # Net payable = full charge − prepayment applied. Must be ≥ 0:
        # an overpaid prepayment is a credit-note situation, not a negative
        # payment; and no more than was actually prepaid may be applied (PP-012).
        await _assert_settlement_applied(
            db, orig, body.prepayment_applied or Decimal("0"),
            body.subtotal + body.tax_amount + body.shipping_amount + body.other_charges)

    else:
        # PP-008: for regular PAs, block if any open prepayment PA exists on this PO
        # An open prepayment on ANY of the POs blocks this regular payment —
        # checking only the primary would let an unsettled advance ride along on
        # a second PO and be paid for twice.
        blocking = await open_prepayment_pa_number(db, [p.id for p in pos])
        if blocking:
            raise HTTPException(
                status_code=409,
                detail=f"Prepayment PA {blocking} is still open. Settle or cancel it before creating a regular PA.",
            )

    # ── Invoice validation ─────────────────────────────────────────────────────
    await _assert_invoices_belong_to_pos(db, pos, body.invoice_ids)
    await _assert_invoice_currency(db, body.invoice_ids, po.currency)
    await _assert_invoice_due_dates_within_window(db, body.invoice_ids)
    await _assert_invoices_not_on_other_live_pa(
        db, body.invoice_ids, settled_po_id=_settled_po_id(body.pa_type, po.id))

    # ── 收货闸门 —— 预付款先付后收豁免;其余类型须有 3-way matched 发票 ──
    # 每一张 PO 都要过闸:只查主 PO 会让「搭车」的第二张 PO 在完全没收货的情况下
    # 被付掉,而这正是闸门要拦的事。override 是整张 PA 一次性的决定,理由里报出
    # 具体是哪几张 PO 没有凭证。
    scope = await build_scope(db, user)
    if body.pa_type != "prepayment":
        # A settlement or balance PA pays the rest of an invoice its prepayment
        # already paid part of (PA-012), so that invoice's receipt counts (ISS-0383).
        statuses = (("matched", "partially_paid") if body.pa_type in ("settlement", "balance")
                    else ("matched",))
        ungated = [
            p for p in pos
            if not await po_crud.po_has_three_way_matched_invoice(db, p.id, statuses)
        ]
        # Admin → Collection Config "Collection Confirmation Required" (ISS-0146):
        # a physical PO's goods must also have been collected. Same override.
        uncollected = [
            p for p in pos
            if p not in ungated and not await po_crud.po_collection_cleared(db, p)
        ]
        if ungated or uncollected:
            if not body.receipt_override:
                if ungated:
                    numbers = ", ".join(p.number for p in ungated)
                    detail = (f"No 3-way matched invoice for {numbers} (a matched invoice "
                              "with a linked goods receipt). Create a goods receipt "
                              "first, or override with a reason.")
                else:
                    numbers = ", ".join(p.number for p in uncollected)
                    detail = (f"The goods for {numbers} have not been collected yet — "
                              "Collection Confirmation is required before a PA. The "
                              "requester records it on the goods receipt, or override "
                              "with a reason.")
                raise HTTPException(status_code=422, detail=detail)
            if not scope["perms"].get("pa_override_receipt", False):
                raise HTTPException(
                    status_code=403,
                    detail="You are not authorized to create a payment without goods receipt.",
                )
            if not (body.receipt_override_reason or "").strip():
                raise HTTPException(
                    status_code=422,
                    detail="A reason is required to override the goods-receipt requirement.",
                )

    created = await pa_crud.create(
        db, body,
        po_number=po.number,
        po_links=[(p.id, p.number) for p in pos],
        vendor_id=po.vendor_id,
        vendor_name=po.vendor_name,
        created_by=uuid.UUID(user["sub"]),
        receipt_override=body.receipt_override,
        receipt_override_reason=body.receipt_override_reason,
        receipt_override_by=uuid.UUID(user["sub"]) if body.receipt_override else None,
    )

    # Settlement is net-aware. Net payable (created.payment_amount) is the cash to
    # move = max(final − prepaid, 0):
    #   • net  > 0 → real balance payment: leave as draft; the normal submit →
    #                approval → process(bank) flow pays it (marks prepayment settled
    #                on approval).
    #   • net == 0 → pure reconciliation, NO cash / NO bank:
    #       – variance == 0 → auto-reconcile now (no approval, no task)
    #       – variance != 0 (overpaid) → finance confirmation task gates it
    if created.pa_type == "settlement" and created.payment_amount == 0:
        actor = uuid.UUID(user["sub"])
        prepaid = (sum((p.payment_amount for p in await pa_crud.settlement_prepayment_pool(db, orig)),
                       Decimal("0")) if orig is not None else Decimal("0"))
        variance = pa_crud._settlement_variance(created, prepaid)
        if variance == 0:
            # exact match → reconcile now, no approval, no task, no cash
            await pa_crud.finalize_settlement_reconciliation(db, created, actor)
            inv_ids = [uuid.UUID(i) for i in created.invoice_ids]
            await finance_client.mark_ap_settled(invoice_ids=inv_ids, bearer_token=token)
        else:
            # overpaid → finance must confirm the credit note before reconciling
            await pa_crud.create_settlement_confirm_task(db, created, variance)
            created.status = "submitted"
            await db.flush()
            await db.refresh(created)

    return created


@router.get("/{pa_id}", response_model=PaResponse)
async def get_pa(pa_id: uuid.UUID, db: SessionDep, user: CurrentUserPayload, token: BearerToken):
    from app.core.access_scope import is_pa_visible
    pa = await pa_crud.get_by_id(db, pa_id)
    if _not_epms_pa(pa):
        raise HTTPException(status_code=404, detail="PA not found")
    scope = await build_scope(db, user)
    if not await is_pa_visible(db, pa, scope):
        raise HTTPException(status_code=404, detail="PA not found")
    if pa.source == "freight":
        from app.crud.freight import cost_allocations
        pa.cost_allocations = await cost_allocations(db, pa.id)
    await pa_crud.attach_direct_labels(db, [pa])
    # Who the current approval step is waiting on — see get_pr (ISS-0085).
    await enrich_current_step(db, "pa", [pa], token)
    # A submitted settlement / deposit refund waits on Finance BP Confirmation
    # (an open confirm_settlement task): name its holders as the approval
    # steps do (ISS-0273).
    pa.settlement_waiting_on = None
    if pa.status == "submitted":
        from app.crud.current_step import task_waiting_on
        from app.models.task import Task
        task = (await db.execute(select(Task).where(
            Task.document_type == "pa", Task.document_id == pa.id,
            Task.type == "confirm_settlement", Task.is_completed.is_(False),
        ).order_by(Task.created_at.asc()).limit(1))).scalar_one_or_none()
        pa.settlement_waiting_on = await task_waiting_on(db, task)
    return pa


@router.patch("/{pa_id}", response_model=PaResponse)
async def update_pa(pa_id: uuid.UUID, body: PaUpdate, db: SessionDep, user: CurrentUserPayload,
                    token: BearerToken):
    pa = await pa_crud.get_by_id(db, pa_id)
    if _not_epms_pa(pa):
        raise HTTPException(status_code=404, detail="PA not found")
    if pa.source != "freight":
        # A Freight PA is left as it was: its title may be edited by a freight
        # manager who holds epms.freight.manage without the PA keys (and so
        # possibly without View PAs, which GET requires) —
        # test_freight_manager_without_pa_write_can_edit_title.
        await _require_pa_in_scope(db, user, pa)
    # epms.pa.write, or — for a Freight PA — the freight manager who raised it
    # from the Freight page and may not hold the general PA key.
    from uniops_authz import has_permission
    uid, role = uuid.UUID(user["sub"]), user.get("role") or ""
    if not (await has_permission(db, uid, role, "epms.pa.write") or (
            pa.source == "freight"
            and await has_permission(db, uid, role, "epms.freight.manage"))):
        raise HTTPException(status_code=403, detail="Insufficient permissions")
    if pa.status not in ("draft", "returned"):
        raise HTTPException(status_code=409, detail=f"Cannot edit PA in status '{pa.status}'")
    if (pa.pa_type == "prepayment" and pa.po_id is not None
            and "prepayment_pct" in body.model_fields_set):
        # The cap is cumulative over the PO's prepayments — editing one stage's
        # % must not slip past what create_pa would refuse.
        await _assert_prepayment_cap(db, await db.get(PurchaseOrder, pa.po_id),
                                     body.prepayment_pct, exclude_id=pa.id)
    _DIRECT_DIMS = {"department_id", "cost_center_id", "budget_account_code"}
    if pa.source != "direct" and body.model_fields_set & _DIRECT_DIMS:
        raise HTTPException(
            status_code=422,
            detail="Department, cost center and budget account are set on a Direct PA only; "
                   "other PAs take them from their PR or agreement.")
    if pa.source == "freight":
        # Amounts, invoices and the cost split all come from the matched
        # carrier invoices (crud.freight.create_pa); editing them here would
        # break the tie to pa_cost_allocations. Only the wording may change.
        changed = body.model_fields_set - {"title", "notes"}
        if changed:
            raise HTTPException(
                status_code=422,
                detail="A Freight PA takes its amounts and invoices from the Freight page; "
                       "only the title and notes can be edited here.")
    if pa.agreement_id is not None and pa.pa_type in ("prepayment", "settlement"):
        # Deposit agreement: the deposit PA's amount is the agreement's deposit,
        # and a refund settlement's figures are fixed when it is recorded (and
        # it is never a draft). Only the wording may change.
        changed = body.model_fields_set - {"title", "notes", "expected_settlement_date"}
        if changed:
            raise HTTPException(
                status_code=422,
                detail="A deposit PA takes its amount from the agreement's deposit; "
                       "only the title, notes and expected refund date can be edited.")
    if pa.source == "direct":
        # Amounts and invoices come from the invoices it pays (crud.pa.
        # create_direct) — to change them, cancel and raise a new one. What it
        # is charged to, and the reason, stay editable until it is submitted.
        changed = body.model_fields_set - {"title", "notes"} - _DIRECT_DIMS
        if changed:
            raise HTTPException(
                status_code=422,
                detail="A Direct PA takes its amounts and invoices from the invoices it pays; "
                       "only the title, reason, department, cost center and budget account "
                       "can be edited.")
        for f in _DIRECT_DIMS & body.model_fields_set:
            if getattr(body, f) is None:
                raise HTTPException(status_code=422, detail=f"A Direct PA needs a {f.replace('_id', '').replace('_', ' ')}")
        if "notes" in body.model_fields_set and not (body.notes or "").strip():
            raise HTTPException(status_code=422, detail="A Direct PA needs a reason for the payment")
        if body.model_fields_set & {"department_id", "cost_center_id"}:
            try:
                await pa_crud.validate_direct_dims(
                    db, body.department_id or pa.department_id,
                    body.cost_center_id or pa.cost_center_id)
            except pa_crud.DirectPaInvalid as exc:
                raise HTTPException(status_code=exc.status, detail=exc.detail)
        if body.budget_account_code is not None:
            from app.services.budget_client import ensure_known_budget_code
            await ensure_known_budget_code(token, body.budget_account_code)
    # Whole-branch review finding: pa_crud.update() assigns invoice_ids
    # unconditionally, with none of create_pa's agreement gates re-run — a
    # PATCH could swap in an invoice that is unconfirmed, unlinked to a
    # billing period, or matched to a different agreement entirely, and every
    # check below would be bypassed. agreement_id itself is immutable here
    # (PaUpdate has no such field), so only invoice_ids needs re-validating.
    if pa.agreement_id is not None and body.invoice_ids is not None:
        agr = await agr_crud.get_by_id(db, pa.agreement_id)
        if agr is None:
            raise HTTPException(status_code=404, detail="Agreement not found")
        await _validate_agreement_pa_invoices(db, agr, body.invoice_ids)
    if pa.agreement_id is None and body.invoice_ids is not None:
        await _assert_invoice_due_dates_within_window(db, body.invoice_ids)
        if pa.po_id is not None:
            await _assert_invoice_currency(db, body.invoice_ids, pa.currency)
    if body.invoice_ids is not None and pa.source not in ("direct", "freight"):
        await _assert_invoices_not_on_other_live_pa(
            db, body.invoice_ids, pa.id, _settled_po_id(pa.pa_type, pa.po_id))

    # ── Settlement / balance: the same PP-012 limits as on create (ISS-0430) ──
    # Before, an edit could apply more than was prepaid, or leave a negative
    # net that crud.update quietly saved as 0. Checked when a figure actually
    # changes, so re-saving an old PA unchanged (e.g. a new title) still works.
    if (pa.pa_type in ("settlement", "balance") and pa.prepayment_pa_id is not None
            and pa.agreement_id is None):
        def _new(field: str) -> Decimal:
            if field == "prepayment_applied":
                if field in body.model_fields_set:
                    return body.prepayment_applied or Decimal("0")
                return pa.prepayment_applied or Decimal("0")
            val = getattr(body, field)
            return val if val is not None else getattr(pa, field)

        money = ("subtotal", "tax_amount", "shipping_amount", "other_charges", "prepayment_applied")
        old_vals = {f: (getattr(pa, f) or Decimal("0")) for f in money}
        new_vals = {f: _new(f) for f in money}
        if new_vals != old_vals:
            orig = await db.get(PaymentApplication, pa.prepayment_pa_id)
            if orig is not None:
                await _assert_settlement_applied(
                    db, orig, new_vals["prepayment_applied"],
                    sum((new_vals[f] for f in money[:4]), Decimal("0")))

    # ── Prepayment: the pre-tax amount follows the % (ISS-0133) ───────────────
    # The pre-tax amount and the single line are recomputed from the % and the
    # PO — whatever the client sent. (The cumulative cap on an edited % is
    # checked above, PP-002/003.)
    if pa.pa_type == "prepayment" and pa.po_id is not None:
        pp_po_id = (body.po_ids[0] if body.po_ids else pa.po_id)
        pp_po = await po_crud.get_by_id(db, pp_po_id)
        if pp_po is None:
            raise HTTPException(status_code=404, detail="Purchase order not found")
        pct = body.prepayment_pct if "prepayment_pct" in body.model_fields_set else pa.prepayment_pct
        if pct is None:
            raise HTTPException(status_code=422, detail="prepayment_pct is required for prepayment PAs.")
        # Tax is refilled only when the % changes and no tax comes with it —
        # an edit of, say, the title keeps a tax that was typed.
        tax_given = body.tax_amount is not None or "prepayment_pct" not in body.model_fields_set
        for field, value in _prepayment_amounts(pp_po, pct, tax_given).items():
            setattr(body, field, value)

    # ── PO-set replacement ─────────────────────────────────────────────────────
    # Editing which POs a draft covers runs the same gates creation does. Doing
    # it here rather than in crud keeps one statement of the rules: a PA must
    # never be reachable by PATCH in a shape POST would have refused.
    po_links: list[tuple[uuid.UUID, str]] | None = None
    if body.po_ids is not None:
        if pa.agreement_id is not None:
            raise HTTPException(
                status_code=422,
                detail="An agreement-backed payment application has no purchase orders.",
            )
        # De-dup, order preserved: the first entry becomes the primary PO.
        new_ids: list[uuid.UUID] = []
        for pid in body.po_ids:
            if pid not in new_ids:
                new_ids.append(pid)
        if not new_ids:
            raise HTTPException(
                status_code=422,
                detail="A payment application must cover at least one purchase order.",
            )
        pos: list[PurchaseOrder] = []
        for pid in new_ids:
            loaded = await po_crud.get_by_id(db, pid)
            if loaded is None:
                raise HTTPException(status_code=404, detail="Purchase order not found")
            pos.append(loaded)
        await _assert_pos_coherent(pos, pa.pa_type)
        # The invoice list to check against the NEW PO set is the one being
        # saved, or the PA's existing one when the caller only changed the POs.
        # Dropping a PO without this leaves that PO's invoice on the payment.
        invoice_ids_after = (
            body.invoice_ids if body.invoice_ids is not None
            else [uuid.UUID(i) for i in (pa.invoice_ids or [])]
        )
        await _assert_invoices_belong_to_pos(db, pos, invoice_ids_after)
        await _assert_may_pay_pos(db, user, pos)
        # A PO dropped from the PA is no longer being paid by it. If nothing
        # else pays it, its "Create Payment Application" prompt has to come
        # back — otherwise removing a PO here strands it exactly the way a
        # Data Maintenance delete used to (admin/registry.py does the same).
        removed = [pid for pid in (pa.po_ids or []) if pid not in set(new_ids)]
        po_links = [(p.id, p.number) for p in pos]
        updated = await pa_crud.update(db, pa, body, po_links=po_links)
        for pid in removed:
            await pa_crud.reopen_create_pa_tasks_if_unpaid(db, pid)
        return updated

    updated = await pa_crud.update(db, pa, body)
    await pa_crud.attach_direct_labels(db, [updated])
    return updated


def _assert_invoice_link_on_submit(pa) -> None:
    """A PO-based PA must name the invoice it settles before it enters approval.

    pa.invoice_ids is the only place that link exists, and four things read it:
    finance-api's payment executor closes the invoice and its ap_invoices row
    from it, the remittance advice takes the vendor invoice numbers from it,
    and the create-PA screen locks an invoice against a second PA by it. An
    empty array no-ops all of them at once — the cash leaves, the invoice stays
    open in AP, the advice is blocked 'missing_invoice_no', and nothing stops
    the same invoice being paid again by another PA.

    None of that is repairable afterwards: update_pa above accepts only
    draft/returned, so the omission becomes permanent the moment the PA is
    approved. That is why this refuses entry to approval rather than warning.

    On the action, not in PaCreate: a draft must still be savable
    half-finished. (Same placement, and same reason, as the PR budget-code
    gate — putting it in the schema would block the draft that shares it.)

    Exemptions, both structural rather than discretionary:
      * prepayment PAs — paid before the vendor has invoiced anything;
      * agreement PAs (po_id NULL) — gated by _validate_agreement_pa_invoices.
    """
    if pa.source == "freight":
        if pa.invoice_ids:
            return
        raise HTTPException(status_code=409, detail="This Freight PA links no invoice.")
    if pa.source == "direct":
        missing = [label for label, v in (
            ("invoice", pa.invoice_ids), ("department", pa.department_id),
            ("cost center", pa.cost_center_id), ("budget account", pa.budget_account_code),
            ("reason", (pa.notes or "").strip())) if not v]
        if missing:
            raise HTTPException(status_code=409,
                                detail=f"This Direct PA has no {', '.join(missing)}. Edit it and submit again.")
        return
    if pa.po_id is None or pa.pa_type == "prepayment" or pa.invoice_ids:
        return
    raise HTTPException(
        status_code=409,
        detail=(
            "This payment application links no invoice. Open it, tick the "
            f"invoice(s) on {pa.po_number} that it settles, and submit again. "
            "Only prepayments may be submitted without one."
        ),
    )


async def on_pa_approved(db, pa, actor_id: uuid.UUID, token: str) -> None:
    """What EPMS does once a PA is fully approved: tell the requester, close the
    prepayment a settlement PA settles, file the PA PDF. Called by the approve
    action, and by an Approval Workflows save that left a PA with every step of
    its new chain already given (approval-api approves it in the realignment)."""
    # ISS-0137: email the requester, if Notification Settings say so.
    from app.services import notification as notification_service
    notification_service.fire_and_forget_pa_approved(pa.id)
    # 统一 settlement：settlement PA 一旦 approved，回填来源预付为 settled
    if pa.pa_type == "settlement":
        await pa_crud.mark_prepayment_settled(
            db, pa, actor_id=actor_id
        )
        # Approval is already committed by approval-api, so finance reads it.
        await finance_client.apply_ap_prepayment(pa_id=pa.id, bearer_token=token)
    from app.services.pdf_pa import generate_pa_pdf
    from app.models.pa_attachment import PaAttachment
    from app.models.config import CompanyConfig
    from app.services.attachment_helper import upload_to_file_server
    from sqlalchemy import select as sa_select
    import asyncio
    cfg_r = await db.execute(sa_select(CompanyConfig).limit(1))
    cfg = cfg_r.scalar_one_or_none()
    company_name = cfg.name if cfg else "EPMS"
    from app.crud.signatories import approval_signatories
    requester_name, approvals = await approval_signatories(
        db, "pa", pa.id, pa.created_by, token=token
    )
    if getattr(pa, "source", None) == "freight":
        from app.crud.freight import cost_allocations as _cost_allocations
        pa.cost_allocations = await _cost_allocations(db, pa.id)
    await pa_crud.attach_direct_labels(db, [pa])
    loop = asyncio.get_event_loop()
    pdf_bytes = await loop.run_in_executor(
        None, generate_pa_pdf, pa, company_name,
        cfg.pdf_templates if cfg else None,
        cfg.logo_data_url if cfg else None,
        requester_name, approvals,
    )
    existing = await db.execute(
        sa_select(PaAttachment).where(
            PaAttachment.pa_id == pa.id,
            PaAttachment.filename == f"{pa.pa_number}.pdf",
        )
    )
    if not existing.scalar_one_or_none():
        filename = f"{pa.pa_number}.pdf"
        storage_key = await upload_to_file_server(
            pdf_bytes, filename, "application/pdf", "pa", pa.id, token,
        )
        db.add(PaAttachment(
            pa_id=pa.id, filename=filename,
            content_type="application/pdf",
            file_size=len(pdf_bytes), storage_key=storage_key,
        ))
        await db.flush()


@router.post("/{pa_id}/action", response_model=PaResponse)
async def pa_action(
    pa_id: uuid.UUID,
    body: PaActionRequest,
    db: SessionDep,
    user: CurrentUserPayload,
    token: BearerToken,
):
    pa = await pa_crud.get_by_id(db, pa_id)
    if _not_epms_pa(pa):
        raise HTTPException(status_code=404, detail="PA not found")
    if body.action == "submit":
        # Only the creator or a System Admin (§3.3.3; ISS-0245).
        assert_creator_submits(pa.created_by, user, "payment application")
        _assert_invoice_link_on_submit(pa)
        # Also catches a draft saved before this check existed.
        await _assert_invoices_not_on_other_live_pa(
            db, pa.invoice_ids, pa.id, _settled_po_id(pa.pa_type, pa.po_id))
        # ISS-0125: invoice_ids has no FK, so a deleted invoice leaves its id
        # behind and the PA would go on to pay a bill that no longer exists.
        if pa.invoice_ids:
            found = set((await db.execute(select(Invoice.id).where(
                Invoice.id.in_([uuid.UUID(i) for i in pa.invoice_ids])))).scalars().all())
            if len(found) < len(set(pa.invoice_ids)):
                raise HTTPException(
                    status_code=409,
                    detail="An invoice on this payment application has been deleted. Edit "
                           "the payment application, link the invoice(s) it really pays, "
                           "and submit again.")
        if pa.po_id is not None and (
                reason := await _invoices_in_other_currency(db, pa.invoice_ids, pa.currency)):
            raise HTTPException(status_code=409, detail=reason)
    try:
        if body.action == "process":
            # Payment is not a workflow action (Phase 0-B1.5): forward to
            # finance-api's unified executor — it owns can_pay, the status
            # flip, payment_records, invoice marking and the posting event.
            # body.credit_ids is three-valued and passed through untouched:
            # None (the Process dialog was left alone) keeps finance-api's
            # automatic FIFO default; a list is the operator's explicit choice
            # after deselecting credits in that dialog.
            result = await finance_client.execute_payment(
                doc_kind="pa", doc_id=pa_id, bearer_token=token,
                notes=body.comment, bank_account_id=body.bank_account_id,
                credit_ids=body.credit_ids,
            )
        else:
            result = await delegate_action("pa", str(pa_id), body.action, body.comment, token,
                                           expected_step=body.expected_step)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc))

    await db.refresh(pa)
    # Rejected / cancelled: the PA no longer covers its PO(s). Where no other
    # live PA does, the create_pa prompt comes back (§3.14.2, INV-013;
    # ISS-0172) — the same reopen as a PO dropped from a draft.
    if pa.status in _RELEASED_PA_STATUSES:
        for pid in (await db.execute(po_ids_of_pa(pa.id))).scalars().all():
            if pid is not None:
                await pa_crud.reopen_create_pa_tasks_if_unpaid(db, pid)
    # Generate PDF when PA transitions to approved
    if result.get("new_status") == "approved":
        await on_pa_approved(db, pa, uuid.UUID(user["sub"]), token)

    return pa


@router.post("/{pa_id}/confirm-settlement", response_model=PaResponse)
async def confirm_settlement(
    pa_id: uuid.UUID,
    db: SessionDep,
    user: PaWriteDep,
    token: BearerToken,
):
    """Finance sign-off for a zero-cash settlement that has a variance (overpaid).
    No payment is made — it reconciles the prepayment and closes the invoice."""
    pa = await pa_crud.get_by_id(db, pa_id)
    if _not_epms_pa(pa):
        raise HTTPException(status_code=404, detail="PA not found")
    if pa.pa_type != "settlement" or pa.payment_amount != 0:
        raise HTTPException(
            status_code=409,
            detail="Only zero-cash (net-0) settlement PAs are confirmed here.",
        )
    if pa.status == "processed":
        return pa  # idempotent
    if pa.deposit_refund_amount is not None:
        # Deposit refund: Finance confirms the money is back (2026-11-17).
        await _require_finance_role(db, user)
        if pa.status != "submitted":
            raise HTTPException(
                status_code=409,
                detail=f"This deposit refund is {pa.status} — only a submitted one can be confirmed.")
    await pa_crud.finalize_settlement_reconciliation(db, pa, uuid.UUID(user["sub"]))
    if pa.deposit_refund_amount is not None:
        # Who confirmed it and when — the refund PA's own Finance step
        # (ISS-0270).
        await _record_refund_event(
            db, pa, DEPOSIT_REFUND_CONFIRMED, user,
            f"Refund of {pa.deposit_refund_amount} {pa.currency} confirmed as received.")
        await db.flush()
    inv_ids = [uuid.UUID(i) for i in pa.invoice_ids]
    await finance_client.mark_ap_settled(invoice_ids=inv_ids, bearer_token=token)
    return pa


# ── OneTime (Deposit) agreement: recording and confirming the refund ─────────
# Who signs off a deposit refund. The confirm task goes to finance_bp; any
# finance role (or an admin) may act on it, nobody else — the confirmation is
# the statement that the money has actually come back.
_DEPOSIT_REFUND_CONFIRMERS = {"finance_bp", "finance_manager", "finance_director", "system_admin"}
_MAX_REFUND_FILE = 25 * 1024 * 1024


async def _require_finance_role(db, user: dict) -> None:
    roles = await _effective_role_codes(db, user.get("role") or "", uuid.UUID(user["sub"]))
    if not roles & _DEPOSIT_REFUND_CONFIRMERS:
        raise HTTPException(
            status_code=403,
            detail="Only Finance can confirm or return a deposit refund.")


# Finance's decision on a deposit refund, kept in the PA's approval trail so
# its Approval Progress and History show who acted, when and why (ISS-0270).
# Deliberately not "approve" / "return" / "reject": a refund PA never enters the
# approval engine, and those actions carry engine meaning (resume step, run
# end) and are drawn against the configured PA chain.
DEPOSIT_REFUND_CONFIRMED = "refund_confirmed"
DEPOSIT_REFUND_RETURNED = "refund_returned"


async def _record_refund_event(db, pa, action: str, user: dict, comment: str | None) -> None:
    from app.models.approval import ApprovalEvent

    db.add(ApprovalEvent(
        document_type="pa",
        document_id=pa.id,
        document_number=pa.pa_number,
        step_idx=0,
        action=action,
        actor_id=uuid.UUID(user["sub"]),
        actor_role=user.get("role") or "",
        comment=comment,
    ))


@router.post("/{pa_id}/deposit-refund", response_model=PaResponse, status_code=201)
async def record_deposit_refund(
    pa_id: uuid.UUID,
    db: SessionDep,
    user: PaWriteDep,
    token: BearerToken,
    refund_amount: Annotated[Decimal, Form(ge=0)],
    files: Annotated[list[UploadFile], File()],
    retained_reason: Annotated[str | None, Form()] = None,
    notes: Annotated[str | None, Form()] = None,
):
    """Record the refund of a paid deposit (OneTime (Deposit) agreement).

    `pa_id` is the DEPOSIT PA. Creates its settlement PA in one step —
    amount refunded (0 .. deposit), the reason when less than the deposit came
    back, and the refund evidence (at least one file) — and hands it to Finance
    to confirm. No payment is made (payment_amount 0); on confirmation the
    deposit PA is marked settled with variance = refunded − deposit.

    Deliberately NOT gated on the agreement being admissible: a deposit is
    refunded after the agreement has ended, usually well past its grace window.
    """
    from app.core.access_scope import is_pa_visible
    from app.models.pa_attachment import PaAttachment
    from app.services.attachment_helper import upload_to_file_server

    deposit = await pa_crud.get_by_id(db, pa_id)
    if _not_epms_pa(deposit) or not await is_pa_visible(db, deposit, await build_scope(db, user)):
        raise HTTPException(status_code=404, detail="PA not found")
    agr = (await agr_crud.get_by_id(db, deposit.agreement_id)
           if deposit.agreement_id is not None else None)
    if agr is None or agr.agreement_type != "deposit" or deposit.pa_type != "prepayment":
        raise HTTPException(
            status_code=409, detail="Only the deposit PA of a deposit agreement takes a refund.")
    if deposit.status != "processed":
        raise HTTPException(
            status_code=409,
            detail=f"Deposit PA {deposit.pa_number} has not been paid yet (status={deposit.status}) "
                   "— there is nothing to refund.")
    if deposit.settlement_status == "settled":
        raise HTTPException(
            status_code=409, detail=f"The refund of {deposit.pa_number} has already been confirmed.")
    live = (await db.execute(
        select(PaymentApplication.pa_number).where(
            PaymentApplication.prepayment_pa_id == deposit.id,
            PaymentApplication.status.not_in(_RELEASED_PA_STATUSES),
        ).limit(1)
    )).scalar_one_or_none()
    if live:
        raise HTTPException(
            status_code=409,
            detail=f"A refund is already recorded for {deposit.pa_number} ({live}).")

    refund = refund_amount.quantize(Decimal("0.01"))
    if refund > deposit.payment_amount:
        raise HTTPException(
            status_code=422,
            detail=f"The refund ({refund}) cannot exceed the deposit paid "
                   f"({deposit.payment_amount} {deposit.currency}).")
    reason = (retained_reason or "").strip() or None
    if refund < deposit.payment_amount and not reason:
        raise HTTPException(
            status_code=422,
            detail=f"{deposit.payment_amount - refund} {deposit.currency} of the deposit was "
                   "not refunded — give the reason it was retained.")
    blobs: list[tuple[UploadFile, bytes]] = []
    for f in files:
        data = await f.read()
        if not data:
            continue
        if len(data) > _MAX_REFUND_FILE:
            raise HTTPException(status_code=413, detail=f"{f.filename} exceeds 25 MB")
        blobs.append((f, data))
    if not blobs:
        raise HTTPException(
            status_code=422,
            detail="Attach the refund evidence (bank receipt, vendor's refund letter, …).")

    payload = PaCreate(
        agreement_id=agr.id,
        title=f"Deposit refund — {agr.number} {agr.title}"[:255],
        pa_type="settlement",
        prepayment_pa_id=deposit.id,
        subtotal=Decimal("0"),
        currency=deposit.currency,
        notes=notes,
    )
    created = await pa_crud.create(
        db, payload,
        po_number=None,
        agreement_number=agr.number,
        vendor_id=deposit.vendor_id,
        vendor_name=deposit.vendor_name,
        created_by=uuid.UUID(user["sub"]),
    )
    created.deposit_refund_amount = refund
    created.deposit_retained_reason = reason
    created.status = "submitted"
    for f, data in blobs:
        name = f.filename or "refund-evidence"
        ctype = f.content_type or "application/octet-stream"
        key = await upload_to_file_server(data, name, ctype, "pa", created.id, token)
        db.add(PaAttachment(pa_id=created.id, filename=name, content_type=ctype,
                            file_size=len(data), storage_key=key))
    await db.flush()
    await pa_crud.create_deposit_refund_confirm_task(db, created, deposit)
    await db.refresh(created)
    return created


class _ReturnDepositRefund(BaseModel):
    comment: str = Field(min_length=1, max_length=1000)


@router.post("/{pa_id}/return-deposit-refund", response_model=PaResponse)
async def return_deposit_refund(
    pa_id: uuid.UUID, body: _ReturnDepositRefund, db: SessionDep, user: PaWriteDep,
):
    """Finance sends a recorded deposit refund back — the money has not
    arrived, or the amount / evidence is wrong. The refund PA is closed as
    rejected (with the reason in its notes); the deposit stays pending and the
    refund can be recorded again from the deposit PA."""
    pa = await pa_crud.get_by_id(db, pa_id)
    if _not_epms_pa(pa) or pa.deposit_refund_amount is None:
        raise HTTPException(status_code=404, detail="Deposit refund not found")
    await _require_finance_role(db, user)
    if pa.status != "submitted":
        raise HTTPException(
            status_code=409,
            detail=f"This deposit refund is {pa.status} — only a submitted one can be returned.")
    pa.status = "rejected"
    stamp = f"Returned by Finance: {body.comment.strip()}"
    pa.notes = f"{pa.notes}\n{stamp}" if pa.notes else stamp
    await _record_refund_event(db, pa, DEPOSIT_REFUND_RETURNED, user, body.comment.strip())
    await pa_crud._complete_tasks(db, "pa", pa.id)
    await db.flush()
    await db.refresh(pa)
    return pa


@router.get("/{pa_id}/events", response_model=list[ApprovalEventResponse])
async def pa_approval_events(pa_id: uuid.UUID, db: SessionDep, user: CurrentUserPayload):
    pa = await pa_crud.get_by_id(db, pa_id)
    if _not_epms_pa(pa):
        raise HTTPException(status_code=404, detail="PA not found")
    # The approval history belongs to the PA: same scope as GET /pa/{id}
    # (ISS-0309, EPMS.md §1.3 — outside it 404, never 403).
    await _require_pa_in_scope(db, user, pa)
    return await pa_crud.get_approval_events(db, pa_id)


@router.get("/{pa_id}/workflow-steps")
async def pa_workflow_steps(pa_id: uuid.UUID, db: SessionDep, user: CurrentUserPayload,
                            token: BearerToken):
    # Same two checks as GET /pa/{id} before asking the approval engine
    # (ISS-0309): a PA the caller cannot open answers 404 here too.
    pa = await pa_crud.get_by_id(db, pa_id)
    if _not_epms_pa(pa):
        raise HTTPException(status_code=404, detail="PA not found")
    await _require_pa_in_scope(db, user, pa)
    try:
        return await approval_client.get_workflow_steps("pa", str(pa_id), token)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
