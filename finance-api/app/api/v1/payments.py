import csv
import io
import uuid
from datetime import date
from decimal import Decimal

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.plant_time import plant_today
from app.core.deps import BearerToken, CurrentUser
from app.core.list_sort import SortDir, order_by
from app.core.read_authz import authorize_finance_read
from app.db.base import get_db
from app.crud import payment as payment_crud
from app.crud import payment_batch as batch_crud
from app.crud import payment_execute
from app.crud import payment_reverse
from app.crud.payment_execute import PaymentPermissionError
from app.crud.remittance import applied_credit_notes_by_payment
from app.models.bank import BankAccount
from app.models.mirrors import ExpenseClaim
from app.models.payment import PaymentRecord
from app.models.payment_batch import DRAFT, RAN, PaymentBatch, PaymentBatchLine
from app.models.remittance import SENT
from app.schemas.payment import PaymentListResponse, PaymentResponse, PaymentSummaryRow
from app.schemas.payment_execute import PaymentExecuteRequest, PaymentExecuteResponse
from app.schemas.vendor_credit import BatchCreditPlan

router = APIRouter(prefix="/payments", tags=["payments"])

# Mounted immediately, before any route in this module is declared (including
# the catch-all GET /{payment_id} at the very bottom) — so
# /{payment_id}/remittance/preview and /send are registered ahead of it. See
# app/api/v1/remittance.py's module docstring for why route order matters
# here.
from app.api.v1.remittance import router as remittance_router  # noqa: E402

router.include_router(remittance_router)


@router.post("/execute", response_model=PaymentExecuteResponse)
async def execute_payment(
    body: PaymentExecuteRequest,
    token: BearerToken,
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = ...,
):
    """Unified payment executor (Phase 0-B1.5) — THE single implementation of
    'money goes out' for PA / Direct PA / Expense Claim. Legacy entries in
    epms-api and expense-api forward here."""
    try:
        result = await payment_execute.execute(db, body, user, bearer_token=token)
        await db.commit()
        return result
    except PaymentPermissionError as e:
        raise HTTPException(status_code=403, detail=str(e))
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))


@router.post("", status_code=410)
async def record_payment_deprecated(_: CurrentUser = ...):
    """DEPRECATED (Phase a A0): manual payment_records entry was never wired to
    any frontend; /payments/execute writes the record as part of the unified
    payment flow. Returns 410 Gone."""
    raise HTTPException(
        status_code=410,
        detail="Deprecated — use POST /finance/v1/payments/execute",
    )


async def _authorize_read(db: AsyncSession, user: dict) -> None:
    """Thin alias kept for this module's call sites.

    The rule itself now lives in app/core/read_authz.py so
    app/api/v1/vendor_credits.py's /suggest can share it verbatim rather than
    grow a second copy that drifts. See that module for the rationale.
    """
    await authorize_finance_read(db, user)


class PaymentFilters(BaseModel):
    pa_id: uuid.UUID | None = None
    vendor_id: uuid.UUID | None = None
    date_from: date | None = None
    date_to: date | None = None
    doc_kind: str | None = None
    currency: str | None = None
    payment_method: str | None = None
    status: str | None = None
    bank_account_id: uuid.UUID | None = None
    batch_id: uuid.UUID | None = None
    source: str | None = None          # batch | single
    remittance: str | None = None      # sent | not_sent — page-independent filter only;
    # richer blocked states (see _remittance_status) are computed live per page.
    q: str | None = None


async def _remittance_status(db: AsyncSession, records: list) -> dict[uuid.UUID, str]:
    """'sent' / 'not_sent' for the CURRENT PAGE only — block reasons are live
    and too costly to evaluate across an unbounded result set."""
    if not records:
        return {}
    ids = [str(r.id) for r in records]
    sent = set((await db.execute(sa.text(
        "SELECT DISTINCT jsonb_array_elements_text(payment_record_ids) AS rid"
        " FROM payment_remittance_notifications"
        " WHERE status = :s AND payment_record_ids ?| :ids"
    ), {"s": SENT, "ids": ids})).scalars().all())
    return {r.id: ("sent" if str(r.id) in sent else "not_sent") for r in records}


def _credit_notes_out(notes: list) -> list[dict]:
    """AppliedCreditNote dataclasses -> plain dicts, so they slot straight
    into a PaymentResponse.model_dump()-shaped dict without relying on
    pydantic's attribute-introspection for a nested list."""
    return [{"vendor_credit_number": n.vendor_credit_number,
             "applied_amount": n.applied_amount} for n in notes]


async def _payee_names(db: AsyncSession, records: list) -> dict[uuid.UUID, str]:
    """Vendor name for vendor payments (already on the record); the claimant's
    name for claim payments, which carry no vendor columns at all."""
    out = {r.id: (r.vendor_name or "") for r in records}
    claim_ids = [r.doc_id for r in records
                 if r.doc_kind == "expense_claim" and r.doc_id]
    if claim_ids:
        rows = (await db.execute(
            select(ExpenseClaim.id, ExpenseClaim.employee_name)
            .where(ExpenseClaim.id.in_(claim_ids))
        )).all()
        name_by_claim = dict(rows)
        for r in records:
            if r.doc_kind == "expense_claim":
                out[r.id] = name_by_claim.get(r.doc_id, "")
    return out


def _bank_label(acct: BankAccount) -> str:
    """The list column's label — "Operating CAD · …0128": the account's own
    name plus its masked number, the same label the Payment Batches funding
    picker already shows (`bankLabel` in
    finance/src/pages/finance/PaymentBatchPage.tsx). The masked
    suffix is not decoration: two accounts can legitimately carry the same
    name, and the name alone would make them indistinguishable in the list.

    `bank_accounts` also holds credit cards (kind='credit_card', migration
    0016) - a real payment source here, not a stray row - so those get a
    trailing "· Card". Without it the live data's "RBC USD" bank account and
    "RBC USD" credit card read as the same source with two numbers.
    """
    label = f"{acct.name} · …{acct.account_masked}" if acct.account_masked else acct.name
    return f"{label} · Card" if acct.kind == "credit_card" else label


async def _bank_labels(db: AsyncSession, records: list) -> dict[uuid.UUID, str]:
    """payment id -> funding account label, batch-loaded once per page (the
    same shape as _payee_names). Payments with no bank_account_id, and ids
    whose account row no longer exists, are simply absent from the map."""
    ids = {r.bank_account_id for r in records if r.bank_account_id}
    if not ids:
        return {}
    accounts = (await db.execute(
        select(BankAccount).where(BankAccount.id.in_(ids))
    )).scalars().all()
    label_by_account = {a.id: _bank_label(a) for a in accounts}
    return {r.id: label_by_account[r.bank_account_id] for r in records
            if r.bank_account_id in label_by_account}


@router.get("", response_model=PaymentListResponse)
async def list_payments(
    filters: PaymentFilters = Depends(),
    db: AsyncSession = Depends(get_db),
    user: CurrentUser = ...,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    sort: str | None = Query(default=None),
    dir: SortDir = Query(default="asc"),
):
    await _authorize_read(db, user)
    order = order_by(sort, dir, payment_crud.PAYMENT_SORT, tiebreak=(PaymentRecord.id,))
    items, total = await payment_crud.get_all(
        db, page=page, page_size=page_size, order=order, **filters.model_dump())
    status_by_id = await _remittance_status(db, items)
    payee_by_id = await _payee_names(db, items)
    bank_by_id = await _bank_labels(db, items)
    # Batch-loaded once for the whole page, not per row — the payments
    # drawer is fed straight from this list response (never GET
    # /payments/{id}), so this is the only place a page read populates
    # credit_notes.
    notes_by_payment = await applied_credit_notes_by_payment(db, [r.id for r in items])
    out = []
    for r in items:
        d = PaymentResponse.model_validate(r).model_dump()
        d["payee_name"] = payee_by_id.get(r.id) or None
        d["bank_account_name"] = bank_by_id.get(r.id)
        d["remittance_status"] = status_by_id.get(r.id)
        d["credit_notes"] = _credit_notes_out(notes_by_payment.get(r.id, []))
        out.append(d)
    return PaymentListResponse(items=out, total=total)


@router.get("/summary", response_model=list[PaymentSummaryRow])
async def payments_summary(filters: PaymentFilters = Depends(),
                           db: AsyncSession = Depends(get_db),
                           user: CurrentUser = ...):
    """Totals over the WHOLE filtered set, not the current page — a separate
    endpoint rather than something derived from the page for exactly that
    reason."""
    await _authorize_read(db, user)
    return await payment_crud.summary(db, **filters.model_dump())


@router.get("/methods", response_model=list[str])
async def payment_methods(db: AsyncSession = Depends(get_db), user: CurrentUser = ...):
    """Method filter options: the values payments are stored with (ISS-0388)."""
    await _authorize_read(db, user)
    return await payment_crud.payment_methods(db)


@router.get("/export")
async def export_payments(filters: PaymentFilters = Depends(),
                          db: AsyncSession = Depends(get_db),
                          user: CurrentUser = ...):
    """CSV of the whole filtered set — pagination deliberately ignored."""
    await _authorize_read(db, user)
    rows = await payment_crud.export_rows(db, **filters.model_dump())
    payee_by_id = await _payee_names(db, rows)
    bank_by_id = await _bank_labels(db, rows)

    def _iter():
        buf = io.StringIO()
        w = csv.writer(buf)
        # `amount` stays the NET cash that left the bank (column position and
        # meaning unchanged for anyone with an existing import). `gross` and
        # `credit_applied` are appended so a short payment is explicable from
        # the export alone: gross = amount + credit_applied. `bank_account` is
        # likewise APPENDED, never swapped in over `payment_method` the way
        # the on-screen column was - the export's existing columns are
        # positional for whoever already imports this file.
        w.writerow(["payment_date", "doc_kind", "doc_number", "payee", "amount",
                    "currency", "payment_method", "source", "status",
                    "gross", "credit_applied", "bank_account"])
        yield buf.getvalue()
        for r in rows:
            buf.seek(0), buf.truncate(0)
            credit = r.credit_applied or Decimal("0.00")
            w.writerow([r.payment_date, r.doc_kind or "", r.doc_number or "",
                        payee_by_id.get(r.id) or "", r.amount, r.currency,
                        r.payment_method, "batch" if r.batch_id else "single",
                        r.status, r.amount + credit, credit,
                        bank_by_id.get(r.id) or ""])
            yield buf.getvalue()

    return StreamingResponse(_iter(), media_type="text/csv", headers={
        "Content-Disposition": 'attachment; filename="payments.csv"'})


# NOTE: GET /{payment_id} is defined at the END of this file so literal routes
# like /due and /batches are matched first (route order matters in Starlette).


# ── Payment batches / runs (A4) ──────────────────────────────────────────────────

class BatchLineOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    doc_kind: str
    doc_id: uuid.UUID
    doc_number: str | None
    vendor_inv_no: str = ""
    amount: str
    invoice_ids: list[str] | None = None  # set when the line pays part of a PA
    status: str
    error: str | None

    @field_validator("amount", mode="before")
    @classmethod
    def _amt(cls, v): return str(v)


async def _lines_out(db: AsyncSession, lines: list[PaymentBatchLine]) -> list[dict]:
    """Serialize batch lines with each PA line's vendor invoice number(s)
    resolved at read time (see crud.vendor_inv_no_for_lines)."""
    inv_no = await batch_crud.vendor_inv_no_for_lines(db, lines)
    out = []
    for ln in lines:
        d = BatchLineOut.model_validate(ln).model_dump()
        d["vendor_inv_no"] = inv_no.get(ln.doc_id, "")
        out.append(d)
    return out


class BatchOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    batch_number: str
    batch_date: date
    status: str
    currency: str
    total: str
    payment_method: str
    bank_account_id: uuid.UUID | None = None
    # A batch that has run (executed / partly paid / failed): the sum of its
    # paid lines, what it actually paid (ISS-0415). None before it runs.
    paid_total: str | None = None

    @field_validator("total", mode="before")
    @classmethod
    def _tot(cls, v): return str(v)

    @field_validator("paid_total", mode="before")
    @classmethod
    def _paid(cls, v): return None if v is None else str(v)


async def _batches_out(db: AsyncSession, batches: list[PaymentBatch]) -> list[dict]:
    """BatchOut rows, paid_total filled in for every batch that has run."""
    paid = await batch_crud.paid_totals(db, [b.id for b in batches if b.status in RAN])
    out = []
    for b in batches:
        d = BatchOut.model_validate(b).model_dump()
        if b.status in RAN:
            d["paid_total"] = str(paid.get(b.id, Decimal("0.00")))
        out.append(d)
    return out


class DocRef(BaseModel):
    doc_kind: str
    doc_id: uuid.UUID
    # Some of a PA's invoices; omitted = everything still unpaid on the document.
    invoice_ids: list[uuid.UUID] | None = None


class CreateBatchRequest(BaseModel):
    docs: list[DocRef]
    payment_method: str = "bank_transfer"
    batch_date: date | None = None


class ExecuteBatchRequest(BaseModel):
    bank_account_id: uuid.UUID | None = None
    # doc_id -> credit ids to apply. A document absent from the map uses the
    # automatic FIFO default; an explicit empty list pays that line in full.
    credit_ids_by_doc: dict[uuid.UUID, list[uuid.UUID]] | None = None


class CreditPlanRequest(BaseModel):
    # doc_id -> credits the operator unticked on that line
    unticked: dict[uuid.UUID, list[uuid.UUID]] = {}


class ReverseBatchRequest(BaseModel):
    reason: str


@router.get("/can-pay")
async def can_pay(user: CurrentUser, db: AsyncSession = Depends(get_db),
                  doc_kind: str | None = Query(default=None, pattern="^(pa|pa_dir|expense)$"),
                  doc_id: uuid.UUID | None = Query(default=None)):
    """Whether the current user may execute payments — primary (JWT) role in
    _PAY_ROLES, or an ADDITIONAL role (identity's user_roles) in
    _PAY_ROLES_ASSIGNED (_PAY_ROLES minus system_admin): payment_officer /
    finance_manager / finance_bp, or system_admin as a primary role only.
    ap_clerk is deliberately NOT in this set (2026-08-13: payment execution
    moved to payment_officer; ap_clerk keeps read access, see _FINANCE_ROLES
    in app/core/deps.py). Used by the Payment Batches UI to show the
    Create/Execute controls — same gate the create_batch / execute_batch
    endpoints enforce server-side.

    With doc_kind + doc_id it also answers for that one document, with the
    executor's own self_payment rule: the creator / claimant is told why they
    cannot pay it instead of being offered a button the executor refuses
    (ISS-0451)."""
    try:
        await payment_execute._check_can_pay(db, user)
    except PaymentPermissionError:
        return {"can_pay": False}
    if doc_kind and doc_id:
        reason = await payment_execute.self_payment_reason(
            db, uuid.UUID(user["sub"]), doc_kind, doc_id)
        if reason:
            return {"can_pay": False, "reason": reason}
    return {"can_pay": True}


@router.get("/due")
async def list_due(user: CurrentUser, db: AsyncSession = Depends(get_db),
                   currency: str | None = Query(default=None)):
    """Approved PAs awaiting payment — pickable rows for a payment run.

    Every approved PA and expense claim awaiting payment, employee names and
    amounts included — the same read authority as list/summary/export below
    (see `_authorize_read`), not just a valid token. An OA-only employee with
    no finance role could otherwise enumerate this the same way `/export`
    was fixed to prevent."""
    await _authorize_read(db, user)
    return await batch_crud.list_due(db, currency=currency)


# GET /payments/batches click-to-sort whitelist (PaymentBatchPage "Batches").
_BATCH_SORT = {
    "batch_number": PaymentBatch.batch_number,
    "batch_date": PaymentBatch.batch_date,
    "status": PaymentBatch.status,
    "payment_method": PaymentBatch.payment_method,
    "total": PaymentBatch.total,
}


class BatchListOut(BaseModel):
    total: int
    items: list[BatchOut]


@router.get("/batches", response_model=BatchListOut)
async def list_batches(user: CurrentUser, db: AsyncSession = Depends(get_db),
                       limit: int = Query(default=50, ge=1, le=200),
                       offset: int = Query(default=0, ge=0),
                       sort: str | None = Query(default=None),
                       dir: SortDir = Query(default="asc")):
    """Paged {total, items}. It used to return only the newest 200 batches."""
    await _authorize_read(db, user)
    order = order_by(sort, dir, _BATCH_SORT, tiebreak=(PaymentBatch.id,)) or \
        [PaymentBatch.created_at.desc(), PaymentBatch.id]
    total = (await db.execute(select(sa.func.count()).select_from(PaymentBatch))).scalar_one()
    rows = (await db.execute(
        select(PaymentBatch).order_by(*order).offset(offset).limit(limit)
    )).scalars().all()
    return {"total": total, "items": await _batches_out(db, list(rows))}


@router.get("/batches/{batch_id}")
async def get_batch(batch_id: uuid.UUID, user: CurrentUser, db: AsyncSession = Depends(get_db)):
    """Full line breakdown for one batch, vendor invoice numbers included —
    same read authority as the list above, for the same reason."""
    await _authorize_read(db, user)
    batch = (await db.execute(
        select(PaymentBatch).where(PaymentBatch.id == batch_id)
    )).scalar_one_or_none()
    if batch is None:
        raise HTTPException(status_code=404, detail="Batch not found")
    lines = await batch_crud.batch_lines(db, batch_id)
    return {
        "batch": (await _batches_out(db, [batch]))[0],
        "lines": await _lines_out(db, lines),
    }


@router.post("/batches", response_model=BatchOut, status_code=201)
async def create_batch(body: CreateBatchRequest, user: CurrentUser,
                       db: AsyncSession = Depends(get_db)):
    # payment authority: primary role in _PAY_ROLES or an additional role in
    # _PAY_ROLES_ASSIGNED (payment_officer / finance_manager / finance_bp —
    # ap_clerk removed 2026-08-13), not COA-manage
    try:
        await payment_execute._check_can_pay(db, user)
    except PaymentPermissionError as e:
        raise HTTPException(status_code=403, detail=str(e))
    try:
        batch = await batch_crud.create_batch(
            db, docs=[(d.doc_kind, d.doc_id, d.invoice_ids) for d in body.docs],
            payment_method=body.payment_method,
            batch_date=body.batch_date or plant_today(),
            created_by=uuid.UUID(user["sub"]),
        )
        await db.commit()
        return batch
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))


@router.post("/batches/{batch_id}/credit-plan", response_model=BatchCreditPlan)
async def batch_credit_plan(batch_id: uuid.UUID, body: CreditPlanRequest, user: CurrentUser,
                            db: AsyncSession = Depends(get_db)):
    """Preview: the vendor credits executing this draft would net off, shared out
    over its lines (ISS-0161). Read only — POST because the unticked credits are
    part of the question."""
    await _authorize_read(db, user)
    batch = (await db.execute(
        select(PaymentBatch).where(PaymentBatch.id == batch_id)
    )).scalar_one_or_none()
    if batch is None:
        raise HTTPException(status_code=404, detail="Batch not found")
    if batch.status != DRAFT:
        raise HTTPException(status_code=409, detail=f"Batch is already {batch.status}")
    return await batch_crud.credit_plan(db, batch, body.unticked)


@router.post("/batches/{batch_id}/cancel", response_model=BatchOut)
async def cancel_batch(batch_id: uuid.UUID, user: CurrentUser, db: AsyncSession = Depends(get_db)):
    """Cancel a draft batch (ISS-0163) — same payment authority as create /
    execute. The row is locked so a cancel cannot race an execute."""
    try:
        await payment_execute._check_can_pay(db, user)
    except PaymentPermissionError as e:
        raise HTTPException(status_code=403, detail=str(e))
    batch = (await db.execute(
        select(PaymentBatch).where(PaymentBatch.id == batch_id).with_for_update()
    )).scalar_one_or_none()
    if batch is None:
        raise HTTPException(status_code=404, detail="Batch not found")
    try:
        await batch_crud.cancel_batch(db, batch)
        await db.commit()
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))
    return batch


@router.post("/batches/{batch_id}/execute")
async def execute_batch(batch_id: uuid.UUID, token: BearerToken, user: CurrentUser,
                        body: ExecuteBatchRequest = ExecuteBatchRequest(),
                        db: AsyncSession = Depends(get_db)):
    try:
        await payment_execute._check_can_pay(db, user)
    except PaymentPermissionError as e:
        raise HTTPException(status_code=403, detail=str(e))
    # Locked: a second Execute (double click) or a Cancel waits, then sees the
    # batch is no longer a draft.
    batch = (await db.execute(
        select(PaymentBatch).where(PaymentBatch.id == batch_id).with_for_update()
    )).scalar_one_or_none()
    if batch is None:
        raise HTTPException(status_code=404, detail="Batch not found")
    try:
        await batch_crud.execute_batch(db, batch, user, bearer_token=token,
                                       bank_account_id=body.bank_account_id,
                                       credit_ids_by_doc=body.credit_ids_by_doc)
        await db.commit()
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))
    lines = await batch_crud.batch_lines(db, batch_id)
    return {
        "batch": (await _batches_out(db, [batch]))[0],
        "paid": sum(1 for l in lines if l.status == "paid"),
        "failed": sum(1 for l in lines if l.status == "failed"),
        "lines": await _lines_out(db, lines),
    }


@router.post("/batches/{batch_id}/reverse", response_model=BatchOut)
async def reverse_batch(batch_id: uuid.UUID, body: ReverseBatchRequest, user: CurrentUser,
                        db: AsyncSession = Depends(get_db)):
    """Undo an executed batch whose money never went out (payment_reverse.py):
    every paid line's payment is cancelled and its PA is payable again. All or
    nothing — one line that cannot be reversed refuses the whole batch."""
    batch = (await db.execute(
        select(PaymentBatch).where(PaymentBatch.id == batch_id).with_for_update()
    )).scalar_one_or_none()
    if batch is None:
        raise HTTPException(status_code=404, detail="Batch not found")
    try:
        await payment_reverse.reverse_batch(db, batch, user, body.reason)
        await db.commit()
    except PaymentPermissionError as e:
        await db.rollback()
        raise HTTPException(status_code=403, detail=str(e))
    except ValueError as e:
        await db.rollback()
        raise HTTPException(status_code=409, detail=str(e))
    return batch


# defined last so /due, /batches, /batches/{id} are matched before the catch-all
@router.get("/{payment_id}", response_model=PaymentResponse)
async def get_payment(payment_id: uuid.UUID, db: AsyncSession = Depends(get_db), _: CurrentUser = ...):
    p = await payment_crud.get_by_id(db, payment_id)
    if not p:
        raise HTTPException(status_code=404, detail="Payment record not found")
    notes_by_payment = await applied_credit_notes_by_payment(db, [p.id])
    d = PaymentResponse.model_validate(p).model_dump()
    d["credit_notes"] = _credit_notes_out(notes_by_payment.get(p.id, []))
    return d
