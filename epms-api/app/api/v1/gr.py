"""Goods Receipt endpoints."""
import uuid
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import Response

from uniops_authz import has_permission

from app.core.plant_time import plant_today
from app.core.authz import require_permission
from app.core.deps import BearerToken, CurrentUserPayload, SessionDep
from app.core.access_scope import build_scope
from app.crud import gr as gr_crud
from app.crud._list_order import sort_clauses
from app.crud import gr_report as gr_report_crud
from app.crud import po as po_crud
from app.crud.pr_owner import get_pr_owner_id
from app.schemas.gr import (
    GrActionRequest, GrCreate, GrListResponse, GrResponse, PoLineOpenQty, ReceivablePo,
    ReceivablePoDetail, is_service,
)
from app.schemas.gr_report import (
    ReceivingReportResponse,
    ReceivingReportRow,
    ReceivingReportSummary,
)
from app.services.receiving_report_xlsx import build_receiving_workbook

# The PO statuses a new receipt is accepted in. Constants so the Assistant's
# rule (knowledge/rules/gr.yaml gr_create_statuses) states this exact list —
# it answered "can a fully received PO take another GR?" without naming the
# other refused statuses (ISS-0017).
SERVICE_GR_PO_STATUSES = ("approved", "issued", "partially_received")
PHYSICAL_GR_PO_STATUSES = ("issued", "partially_received")

router = APIRouter(prefix="/gr", tags=["goods-receipts"])

WarehouseDep = Annotated[dict, Depends(require_permission("epms.gr.receive"))]


@router.get("", response_model=GrListResponse)
async def list_grs(
    db: SessionDep,
    user: CurrentUserPayload,
    status: str | None = Query(default=None),
    po_id: uuid.UUID | None = Query(default=None),
    vendor_id: uuid.UUID | None = Query(default=None),
    search: str | None = Query(default=None),
    gr_type: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, le=200),
    sort: str | None = Query(default=None),
    dir: Literal["asc", "desc"] = Query(default="asc"),
):
    sort_clauses(sort, dir, gr_crud.SORTABLE, ())   # unknown key → 422, before any work
    scope = await build_scope(db, user)
    # Access Control Matrix gate — return empty when view_gr is disabled.
    if not scope["perms"].get("view_gr", False):
        return GrListResponse(items=[], total=0)
    items, total = await gr_crud.get_all(
        db, status=status, po_id=po_id, vendor_id=vendor_id,
        search=search, gr_type=gr_type,
        po_ids_subq=scope["gr_po_subq"],
        page=page, page_size=page_size, sort=sort, dir=dir,
    )
    return GrListResponse(items=items, total=total)


async def _holds_receive(db, user: dict) -> bool:
    """Warehouse admission is the `epms.gr.receive` matrix permission — the same
    gate as every other warehouse GR action (acknowledge/collect/confirm), so
    it honors ADDITIONAL roles from identity's user_roles (a user whose JWT
    primary role is e.g. `requester` but carries warehouse_staff via Portal
    Admin must be admitted). system_admin short-circuits inside."""
    return await has_permission(
        db, uuid.UUID(user["sub"]), user.get("role", ""), "epms.gr.receive")


#: Why a PO mirrored from NC takes no receipt made here (user decision
#: 2026-12-21): its goods are received in NC and every GR on it is the mirror
#: of an NC arrival. A receipt recorded by hand would sit next to that arrival
#: when it comes over and count the same goods twice.
NC_PO_NO_MANUAL_GR = ("{number} is mirrored from NC: its goods are received in NC "
                      "and its goods receipts come over with the NC sync. "
                      "A receipt cannot be recorded for it here.")


def _refuse_nc_mirror(po) -> None:
    if getattr(po, "source", None) == "nc":
        raise HTTPException(status_code=409,
                            detail=NC_PO_NO_MANUAL_GR.format(number=po.number))


def _receivable_statuses(po) -> tuple[str, ...]:
    return SERVICE_GR_PO_STATUSES if is_service(po.type) else PHYSICAL_GR_PO_STATUSES


async def _may_confirm_service(db, user: dict, po) -> bool:
    """The linked PR's requester or Service/Project Owner, on a service or
    project PO (see create_gr for why both)."""
    if not is_service(po.type):
        return False
    pr_requester_id = await gr_crud.get_pr_requester_id(db, po.pr_id)
    pr_owner_id = await get_pr_owner_id(db, po.pr_id)
    return uuid.UUID(user["sub"]) in {i for i in (pr_requester_id, pr_owner_id) if i}


@router.post("", response_model=GrResponse, status_code=201)
async def create_gr(body: GrCreate, db: SessionDep, user: CurrentUserPayload, token: BearerToken):
    po = await po_crud.get_by_id(db, body.po_id)
    if po is None:
        raise HTTPException(status_code=404, detail="Purchase order not found")

    _refuse_nc_mirror(po)
    is_service_po = is_service(po.type)   # Service (4) and Project (6) follow service GR flow
    can_receive = await _holds_receive(db, user)

    # Service/Project POs (type 4, 6): the linked PR's OWNER *or* its requester
    # can confirm delivery; PO must be approved+.
    # Physical POs: warehouse permission only; PO must be issued/partially_received
    #
    # Neither identity is a generic 'requester' JWT role, and neither is the PO
    # creator (POs are raised by procurement staff). The OWNER arm is what makes
    # the completion-date nudge actionable: that task is routed to the owner
    # (crud.pr_owner — the one definition both sides read) and its deep link
    # goes straight to /gr/new?poId=, so an owner this gate refused would be
    # emailed into a 403.
    #
    # The requester arm is kept as a UNION, not replaced: naming an owner adds a
    # second person who can confirm, it does not strip the ability from whoever
    # raised the requisition — an admin who raised a service PR for an absent
    # engineer still has to be able to receive it. The two ids are identical
    # whenever no owner was named.
    #
    # A service/project PO with no linked PR has neither, so only the warehouse
    # permission admits its GR.
    if is_service_po:
        if not can_receive and not await _may_confirm_service(db, user, po):
            raise HTTPException(status_code=403, detail="Insufficient permissions")
        if po.status not in SERVICE_GR_PO_STATUSES:
            raise HTTPException(
                status_code=409,
                detail=f"Cannot create GR for PO in status '{po.status}'"
            )
    else:
        if not can_receive:
            raise HTTPException(status_code=403, detail="Insufficient permissions")
        if po.status not in PHYSICAL_GR_PO_STATUSES:
            raise HTTPException(
                status_code=409,
                detail=f"Cannot create GR for PO in status '{po.status}' (must be issued or partially_received)"
            )

    # The New GR form's own rule, held here too: a request with no lines (or
    # lines sent under a misspelt key, which Pydantic drops) was saved as an
    # empty GR — and with no PR on the PO went straight to Collected (ISS-0181).
    if not any(li.qty_received > 0 for li in body.line_items):
        raise HTTPException(
            status_code=422,
            detail="At least one line must have a received quantity greater than 0.",
        )

    try:
        gr = await gr_crud.create(db, body, po=po, created_by=uuid.UUID(user["sub"]), token=token)
    except gr_crud.OverReceiptReasonRequired as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    # New tasks need no notify call: app/tasks/task_notifier.py picks up every
    # un-notified task and applies the admin's per-type policy.
    return gr


# ── Warehouse receiving report ────────────────────────────────────────────────
#
# Registered above /{gr_id}: that route's path parameter is a UUID, so a request
# for /gr/receiving-report would be rejected as a malformed id rather than
# falling through to these.


async def _receiving_rows(db, user, *, date_from, date_to, department_id, vendor_id,
                          search, page=None, page_size=None, sort=None, dir="asc"):
    """Shared body of the JSON and xlsx endpoints — same rows, same gate.

    Visibility is the GR list's, not a looser one: a report is a different
    rendering of records the caller can already open, never a way around the
    Access Control Matrix.
    """
    scope = await build_scope(db, user)
    if not scope["perms"].get("view_gr", False):
        return [], 0, gr_report_crud.ReceivingSummary(0, 0, 0, None), False
    return await gr_report_crud.receiving_rows(
        db,
        date_from=date_from, date_to=date_to,
        department_id=department_id, vendor_id=vendor_id, search=search,
        po_ids_subq=scope["gr_po_subq"],
        page=page, page_size=page_size, sort=sort, dir=dir,
    )


@router.get("/receiving-report", response_model=ReceivingReportResponse)
async def receiving_report(
    db: SessionDep,
    user: CurrentUserPayload,
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    department_id: uuid.UUID | None = Query(default=None),
    vendor_id: uuid.UUID | None = Query(default=None),
    search: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=500),
    sort: str | None = Query(default=None),
    dir: Literal["asc", "desc"] = Query(default="asc"),
):
    """One page of the window's received lines, with the window's own totals."""
    sort_clauses(sort, dir, gr_report_crud.SORTABLE, ())   # unknown key → 422
    rows, total, summary, truncated = await _receiving_rows(
        db, user, date_from=date_from, date_to=date_to,
        department_id=department_id, vendor_id=vendor_id, search=search,
        page=page, page_size=page_size, sort=sort, dir=dir,
    )
    return ReceivingReportResponse(
        items=[ReceivingReportRow.model_validate(r) for r in rows],
        total=total,
        summary=ReceivingReportSummary.model_validate(summary),
        truncated=truncated,
    )


@router.get("/receiving-report/export")
async def export_receiving_report(
    db: SessionDep,
    user: CurrentUserPayload,
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    department_id: uuid.UUID | None = Query(default=None),
    vendor_id: uuid.UUID | None = Query(default=None),
    search: str | None = Query(default=None),
    sort: str | None = Query(default=None),
    dir: Literal["asc", "desc"] = Query(default="asc"),
):
    """The whole window as an xlsx download — never just the page on screen,
    in the order the screen is sorted by."""
    sort_clauses(sort, dir, gr_report_crud.SORTABLE, ())   # unknown key → 422
    rows, _total, _summary, _truncated = await _receiving_rows(
        db, user, date_from=date_from, date_to=date_to,
        department_id=department_id, vendor_id=vendor_id, search=search,
        sort=sort, dir=dir,
    )
    content = build_receiving_workbook(rows, date_from=date_from, date_to=date_to)
    filename = f"receiving-report-{plant_today()}.xlsx"
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            # Without this a cross-origin browser download cannot read the name
            # above and falls back to whatever the caller guessed.
            "Access-Control-Expose-Headers": "Content-Disposition",
        },
    )


# ── New GR's own PO source (ISS-0358) ─────────────────────────────────────────
#
# GR-P-001 / GR-P-002: whoever may record a receipt can search the eligible POs.
# The form used GET /po, which is empty without View PO — and Warehouse Staff
# has View GR only (RM-019). These two answer "for which POs may THIS person
# record a receipt", with the fields the form needs and no others, so View PO
# does not have to be widened.


async def _receiver_may_see(db, po_id: uuid.UUID, scope: dict) -> bool:
    """A receiver's PO, View PO or not: any for a company-wide role such as
    Warehouse Staff; for a restricted role (a Requester given Receive Goods)
    only those in its own PO scope — the key lets them receive, not browse."""
    from app.core.access_scope import is_po_visible
    return await is_po_visible(
        db, po_id, {**scope, "perms": {**scope["perms"], "view_po": True}})


@router.get("/receivable-pos", response_model=list[ReceivablePo])
async def list_receivable_pos(db: SessionDep, user: CurrentUserPayload):
    """Every PO a receipt can be created for, for a holder of `epms.gr.receive`,
    within the PO scope of their role (_receiver_may_see).

    Anyone else: the service / project POs they may confirm (POST /gr's rule),
    and only those inside their own PO visibility — no PO is gained here."""
    statuses = dict(service_statuses=SERVICE_GR_PO_STATUSES,
                    physical_statuses=PHYSICAL_GR_PO_STATUSES)
    scope = await build_scope(db, user)
    if await _holds_receive(db, user):
        return await gr_crud.receivable_pos(db, **statuses, po_ids_subq=scope["po_subq"])
    if not scope["perms"].get("view_po", False):
        return []
    return await gr_crud.receivable_pos(
        db, **statuses, confirmer_id=scope["user_id"], po_ids_subq=scope["po_subq"])


@router.get("/receivable-pos/{po_id}", response_model=ReceivablePoDetail)
async def get_receivable_po(po_id: uuid.UUID, db: SessionDep, user: CurrentUserPayload):
    """One of them with its lines: the PO picked, or the one a link names
    (/gr/new?poId=…). 403 / 409 say why a known PO cannot be received."""
    from app.core.access_scope import is_po_visible
    po = await po_crud.get_by_id(db, po_id)
    if po is None:
        raise HTTPException(status_code=404, detail="Purchase order not found")
    scope = await build_scope(db, user)
    if await _holds_receive(db, user):
        if not await _receiver_may_see(db, po_id, scope):
            raise HTTPException(status_code=404, detail="Purchase order not found")
    else:
        if not await is_po_visible(db, po_id, scope):
            raise HTTPException(status_code=404, detail="Purchase order not found")
        if not await _may_confirm_service(db, user, po):
            raise HTTPException(
                status_code=403,
                detail=f"You cannot record a goods receipt for {po.number}.")
    _refuse_nc_mirror(po)
    if po.status not in _receivable_statuses(po):
        raise HTTPException(
            status_code=409,
            detail=f"{po.number} cannot take a goods receipt right now. "
                   f"Its status is {po.status.replace('_', ' ')}.")
    return po


@router.get("/open-quantities", response_model=list[PoLineOpenQty])
async def po_open_quantities(
    db: SessionDep, user: CurrentUserPayload, po_id: uuid.UUID = Query(...),
):
    """Per PO line: ordered, received, pending in GRs not yet collected, and
    what is still open — the New GR form shows these and warns past ``open``."""
    from app.core.access_scope import is_po_visible
    scope = await build_scope(db, user)
    if not await is_po_visible(db, po_id, scope):
        # A receiver without View PO still needs these figures for a PO they
        # may receive (ISS-0358) — only while it can take a receipt.
        po = await po_crud.get_by_id(db, po_id)
        if (po is None or po.status not in _receivable_statuses(po)
                or not await _holds_receive(db, user)
                or not await _receiver_may_see(db, po_id, scope)):
            raise HTTPException(status_code=404, detail="Purchase order not found")
    rows = await gr_crud.open_qty_by_po_line(db, po_id)
    return [
        PoLineOpenQty(po_line_id=pl_id, ordered=r["ordered"], received=r["received"],
                      pending=r["pending"], open=max(r["open"], 0))
        for pl_id, r in rows.items()
    ]


@router.get("/{gr_id}", response_model=GrResponse)
async def get_gr(gr_id: uuid.UUID, db: SessionDep, user: CurrentUserPayload):
    from app.core.access_scope import is_gr_visible
    gr = await gr_crud.get_by_id(db, gr_id)
    if gr is None:
        raise HTTPException(status_code=404, detail="GR not found")
    scope = await build_scope(db, user)
    if not await is_gr_visible(db, gr, scope):
        raise HTTPException(status_code=404, detail="GR not found")
    return gr


@router.post("/{gr_id}/action", response_model=GrResponse)
async def gr_action(
    gr_id: uuid.UUID,
    body: GrActionRequest,
    db: SessionDep,
    user: CurrentUserPayload,
    token: BearerToken,
):
    gr = await gr_crud.get_by_id(db, gr_id)
    if gr is None:
        raise HTTPException(status_code=404, detail="GR not found")
    # Recording the return / credit is Procurement's job (the gr_damage_report
    # task goes to the Procurement Officer pool) — the same matrix key that
    # lets them write POs.
    if body.action.lower() == "resolve_damage" and not await has_permission(
            db, uuid.UUID(user["sub"]), user.get("role", ""), "epms.po.write"):
        raise HTTPException(status_code=403, detail="Insufficient permissions")
    # Cancel was open to any signed-in user. Same people the GR page offers it
    # to (documentActions.ts canCancelGr): whoever recorded the receipt, a
    # warehouse receiver (epms.gr.receive, the key that records one) or a
    # System Admin.
    if body.action.lower() == "cancel" and not (
            user.get("role") == "system_admin"
            or gr.created_by == uuid.UUID(user["sub"])
            or await has_permission(db, uuid.UUID(user["sub"]), user.get("role", ""),
                                    "epms.gr.receive")):
        raise HTTPException(
            status_code=403,
            detail="Only the person who recorded this goods receipt, warehouse receiving staff "
                   "or a System Admin can cancel it.")
    try:
        result = await gr_crud.action(db, gr, body, actor_id=uuid.UUID(user["sub"]), token=token)
        return result
    except gr_crud.OverReceiptReasonRequired as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
