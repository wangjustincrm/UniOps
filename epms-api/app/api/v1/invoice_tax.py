"""Invoice tax lines — line-level GST/HST/PST/QST split (Phase 0-B2).

PUT replaces the full set and derives the header: invoice.tax_amount = Σ lines,
total_amount = amount + tax_amount. An empty set leaves the invoice uncoded and
keeps its header tax (INV-EDIT-003, INV-006; ISS-0440).

Permissions follow the EPMS Access Control Matrix (same gate as invoice
editing: `invoice_upload`), NOT hardcoded roles — matrix toggles are the
EPMS convention and what the UI's editable flag is based on.
"""
import uuid
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select

from app.api.v1 import invoices as invoices_api
from app.core.deps import BearerToken, CurrentUserPayload, SessionDep, require_permission
from app.models.invoice import Invoice
from app.models.invoice_tax_line import InvoiceTaxLine
from app.crud import invoice as invoice_crud
from app.services import finance_sync

router = APIRouter(prefix="/invoices", tags=["invoice-tax"])

InvoiceEditDep = Annotated[dict, Depends(require_permission("invoice_upload"))]


class TaxLineIn(BaseModel):
    tax_code: str = Field(min_length=1, max_length=20)
    tax_amount: Decimal
    taxable_amount: Decimal | None = None
    recoverable: bool = True


class TaxLineOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    line_no: int
    tax_code: str
    taxable_amount: Decimal | None
    tax_amount: Decimal
    recoverable: bool


class TaxLinesResponse(BaseModel):
    invoice_id: uuid.UUID
    tax_amount: Decimal       # derived header value
    total_amount: Decimal
    lines: list[TaxLineOut]


async def _get_invoice(db, invoice_id: uuid.UUID) -> Invoice:
    inv = (await db.execute(select(Invoice).where(Invoice.id == invoice_id))).scalar_one_or_none()
    if inv is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    return inv


async def _lines_of(db, invoice_id: uuid.UUID) -> list[InvoiceTaxLine]:
    return list((await db.execute(
        select(InvoiceTaxLine)
        .where(InvoiceTaxLine.invoice_id == invoice_id)
        .order_by(InvoiceTaxLine.line_no)
    )).scalars().all())


@router.get("/{invoice_id}/tax-lines", response_model=TaxLinesResponse)
async def get_tax_lines(invoice_id: uuid.UUID, db: SessionDep, _: CurrentUserPayload):
    inv = await _get_invoice(db, invoice_id)
    lines = await _lines_of(db, invoice_id)
    return TaxLinesResponse(
        invoice_id=inv.id, tax_amount=inv.tax_amount, total_amount=inv.total_amount,
        lines=[TaxLineOut.model_validate(ln) for ln in lines],
    )


def _as_rows(lines) -> list[tuple]:
    """Tax lines as comparable rows: code, taxable, tax, recoverable."""
    def dec(v):
        return None if v is None else Decimal(str(v)).quantize(Decimal("0.01"))
    return [(ln.tax_code, dec(ln.taxable_amount), dec(ln.tax_amount), bool(ln.recoverable))
            for ln in lines]


@router.put("/{invoice_id}/tax-lines", response_model=TaxLinesResponse)
async def replace_tax_lines(
    invoice_id: uuid.UUID,
    body: list[TaxLineIn],
    db: SessionDep,
    user: InvoiceEditDep,
    token: BearerToken,
):
    # Locked first, as Edit does: a PA being raised on this invoice holds the
    # same row lock while it copies the figures (ISS-0435).
    if await invoices_api._lock_invoice(db, invoice_id) is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    inv = await _get_invoice(db, invoice_id)
    if inv.status == "paid":
        raise HTTPException(status_code=409, detail="Cannot edit tax lines on a paid invoice")
    for ln in body:
        if ln.tax_amount < 0:
            raise HTTPException(status_code=422, detail="tax_amount cannot be negative")

    # ISS-0440 / INV-EDIT-003, INV-006: the header tax is the sum of the lines
    # only while the invoice has lines. Saving no lines leaves the invoice
    # uncoded and keeps its header tax (the panel says so before the save); it
    # used to become 0.00 and Finance AP followed.
    new_tax = (sum((ln.tax_amount for ln in body), Decimal("0")) if body
               else inv.tax_amount)

    # ISS-0435 / INV-EDIT-012: while a live PA lists the invoice its tax cannot
    # change, the same rule Edit applies (ISS-0125). Re-sending the saved lines
    # unchanged is not a change — but a header tax that would move is, also
    # on an uncoded invoice that has no lines before or after (ISS-0440).
    held_by = await invoice_crud._invoice_referenced_by_active_pa(db, inv.id)
    if held_by is not None and (
            _as_rows(body) != _as_rows(await _lines_of(db, invoice_id))
            or Decimal(str(new_tax)) != Decimal(str(inv.tax_amount))):
        raise HTTPException(
            status_code=409,
            detail=(f"Payment Application {held_by.pa_number} ({held_by.status}) pays this "
                    "invoice, so its tax lines cannot be changed. Remove the invoice from that "
                    "payment application, or cancel it, first."))

    # Taken before the header is rewritten below (same row) — see
    # invoice_crud.rematch_from_existing.
    prev_status = inv.status
    total_before = inv.total_amount
    accepted_numbers = invoices_api.accepted_numbers_of(inv)

    await db.execute(delete(InvoiceTaxLine).where(InvoiceTaxLine.invoice_id == invoice_id))
    db.add_all([
        InvoiceTaxLine(
            invoice_id=invoice_id, line_no=i + 1,
            tax_code=ln.tax_code, taxable_amount=ln.taxable_amount,
            tax_amount=ln.tax_amount, recoverable=ln.recoverable,
        )
        for i, ln in enumerate(body)
    ])
    # tax lines are the source of truth — derive the header (kept when none)
    inv.tax_amount = new_tax
    inv.total_amount = inv.amount + inv.tax_amount
    await db.flush()

    # ISS-0425 / INV-3WM-005: a new total is an edit of the figures like one
    # made through Edit, and goes through the same re-match: an accepted
    # exception whose total or variance moved is revoked and the invoice
    # returns to exception (with its resolve_exception task). Same conditions
    # as Edit: an invoice linked to a PO / goods receipt, in a status Edit may
    # change. Courier invoices are matched against shipments (freight panel),
    # never here.
    if (inv.total_amount != total_before
            and inv.match_route != "freight"
            and prev_status in ("unmatched", "exception", "matched")
            and (inv.po_id is not None or inv.gr_ids)):
        result = await invoices_api.rematch_after_edit(
            db, inv, user, prev_status=prev_status, accepted_numbers=accepted_numbers)
        await invoices_api.after_edit_outcome(
            db, result, prev_status=prev_status, actor_id=uuid.UUID(user["sub"]))
        inv = result

    # ISS-0435 / DM-008: Finance's AP copy follows the new tax and total, as
    # after Edit (fail-open, the same call).
    await finance_sync.sync_ap_invoice(db, inv, token)

    lines = await _lines_of(db, invoice_id)
    return TaxLinesResponse(
        invoice_id=inv.id, tax_amount=inv.tax_amount, total_amount=inv.total_amount,
        lines=[TaxLineOut.model_validate(ln) for ln in lines],
    )
