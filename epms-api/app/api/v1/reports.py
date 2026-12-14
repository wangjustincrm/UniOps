"""Report export endpoints — all return CSV downloads.

ISS-0361: they used to check only that the caller was signed in. A document
export now needs the View permission of its list page and holds exactly the rows
that list gives the caller; Budget needs the Budget Dashboard's permission.
Vendors stay open to every EPMS user (EPMS.md §3.10)."""
from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse

from app.core.access_scope import build_scope
from app.core.authz import require_permission
from app.core.plant_time import plant_today
from app.core.deps import BearerToken, CurrentUserPayload, SessionDep
from app.crud import reports as rep

router = APIRouter(prefix="/reports", tags=["reports"])

BudgetViewDep = Annotated[dict, Depends(require_permission("view_budget_dashboard"))]


async def _scope_for(db, user: dict, view_key: str) -> dict:
    """The caller's document scope, refused when they lack the View permission
    (the list page is empty for them, so the export has nothing to give)."""
    scope = await build_scope(db, user)
    if not scope["perms"].get(view_key, False):
        raise HTTPException(
            status_code=403, detail="You do not have permission to export this report.")
    return scope


def _csv_response(content: str, filename: str) -> StreamingResponse:
    return StreamingResponse(
        iter([content]),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ── PR ────────────────────────────────────────────────────────────────────────

@router.get("/pr")
async def export_pr(
    db: SessionDep,
    user: CurrentUserPayload,
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    status: str | None = Query(default=None),
    pr_type: int | None = Query(default=None),
    cost_center_id: uuid.UUID | None = Query(default=None),
):
    """Export Purchase Requisitions as CSV."""
    csv = await rep.pr_report(
        db,
        scope=await _scope_for(db, user, "view_pr"),
        date_from=date_from, date_to=date_to,
        status=status, pr_type=pr_type,
        cost_center_id=str(cost_center_id) if cost_center_id else None,
    )
    return _csv_response(csv, f"pr-report-{plant_today()}.csv")


# ── PO ────────────────────────────────────────────────────────────────────────

@router.get("/po")
async def export_po(
    db: SessionDep,
    user: CurrentUserPayload,
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    status: str | None = Query(default=None),
    po_type: int | None = Query(default=None),
    vendor_id: uuid.UUID | None = Query(default=None),
):
    """Export Purchase Orders as CSV."""
    csv = await rep.po_report(
        db,
        scope=await _scope_for(db, user, "view_po"),
        date_from=date_from, date_to=date_to,
        status=status, po_type=po_type,
        vendor_id=str(vendor_id) if vendor_id else None,
    )
    return _csv_response(csv, f"po-report-{plant_today()}.csv")


# ── GR ────────────────────────────────────────────────────────────────────────

@router.get("/gr")
async def export_gr(
    db: SessionDep,
    user: CurrentUserPayload,
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    status: str | None = Query(default=None),
    gr_type: str | None = Query(default=None),
):
    """Export Goods Receipts as CSV."""
    csv = await rep.gr_report(
        db,
        scope=await _scope_for(db, user, "view_gr"),
        date_from=date_from, date_to=date_to,
        status=status, gr_type=gr_type,
    )
    return _csv_response(csv, f"gr-report-{plant_today()}.csv")


# ── Invoice ───────────────────────────────────────────────────────────────────

@router.get("/invoices")
async def export_invoices(
    db: SessionDep,
    user: CurrentUserPayload,
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    status: str | None = Query(default=None),
    vendor_id: uuid.UUID | None = Query(default=None),
):
    """Export Invoices as CSV."""
    csv = await rep.invoice_report(
        db,
        scope=await _scope_for(db, user, "view_invoice"),
        date_from=date_from, date_to=date_to,
        status=status,
        vendor_id=str(vendor_id) if vendor_id else None,
    )
    return _csv_response(csv, f"invoice-report-{plant_today()}.csv")


# ── PA ────────────────────────────────────────────────────────────────────────

@router.get("/pa")
async def export_pa(
    db: SessionDep,
    user: CurrentUserPayload,
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    status: str | None = Query(default=None),
    pa_type: str | None = Query(default=None),
    vendor_id: uuid.UUID | None = Query(default=None),
):
    """Export Payment Applications as CSV."""
    csv = await rep.pa_report(
        db,
        scope=await _scope_for(db, user, "view_pa"),
        date_from=date_from, date_to=date_to,
        status=status, pa_type=pa_type,
        vendor_id=str(vendor_id) if vendor_id else None,
    )
    return _csv_response(csv, f"pa-report-{plant_today()}.csv")


# ── Budget ────────────────────────────────────────────────────────────────────

@router.get("/budget")
async def export_budget(db: SessionDep, _: BudgetViewDep, token: BearerToken):
    """Export Budget accounts (all active L1/L2) as CSV, in the Budget
    Dashboard's cost-centre scope (the caller's token goes to budget-api)."""
    try:
        csv = await rep.budget_report(db, token)
    except rep.BudgetUnavailable:
        raise HTTPException(status_code=502, detail=(
            "The budget figures could not be loaded from the budget service. "
            "Please try again later."))
    return _csv_response(csv, f"budget-report-{plant_today()}.csv")


# ── Vendor ────────────────────────────────────────────────────────────────────

@router.get("/vendors")
async def export_vendors(
    db: SessionDep,
    _: CurrentUserPayload,
    category: str | None = Query(default=None),
    active_only: bool = Query(default=False),
):
    """Export Vendors as CSV."""
    csv = await rep.vendor_report(db, category=category, active_only=active_only)
    return _csv_response(csv, f"vendor-report-{plant_today()}.csv")
