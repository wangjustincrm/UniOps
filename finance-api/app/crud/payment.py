import uuid

import sqlalchemy as sa
from sqlalchemy import Select, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.list_sort import lower
from app.models.bank import BankAccount
from app.models.mirrors import ExpenseClaim
from app.models.payment import PaymentRecord
from app.models.pa import PaymentApplication
from app.models.remittance import SENT, RemittanceNotification
from app.schemas.payment import PaymentCreate


async def create(db: AsyncSession, payload: PaymentCreate, recorded_by: uuid.UUID) -> PaymentRecord:
    pa = (await db.execute(select(PaymentApplication).where(PaymentApplication.id == payload.pa_id))).scalar_one_or_none()
    if not pa:
        raise ValueError(f"Payment application '{payload.pa_id}' not found")

    record = PaymentRecord(
        pa_id=payload.pa_id,
        pa_number=pa.pa_number,
        vendor_id=pa.vendor_id,
        vendor_name=pa.vendor_name,
        payment_date=payload.payment_date,
        payment_method=payload.payment_method,
        reference=payload.reference,
        amount=payload.amount,
        currency=payload.currency,
        recorded_by=recorded_by,
        notes=payload.notes,
        status="completed",
    )
    db.add(record)
    await db.flush()
    await db.refresh(record)
    return record


def _filtered(*, pa_id=None, vendor_id=None, date_from=None, date_to=None,
              doc_kind=None, currency=None, payment_method=None, status=None,
              bank_account_id=None, batch_id=None, source=None, remittance=None,
              q=None) -> Select:
    stmt = select(PaymentRecord)
    if pa_id:
        stmt = stmt.where(PaymentRecord.pa_id == pa_id)
    if vendor_id:
        stmt = stmt.where(PaymentRecord.vendor_id == vendor_id)
    if date_from:
        stmt = stmt.where(PaymentRecord.payment_date >= date_from)
    if date_to:
        stmt = stmt.where(PaymentRecord.payment_date <= date_to)
    if doc_kind:
        stmt = stmt.where(PaymentRecord.doc_kind == doc_kind)
    if currency:
        stmt = stmt.where(PaymentRecord.currency == currency)
    if payment_method:
        stmt = stmt.where(PaymentRecord.payment_method == payment_method)
    if status:
        stmt = stmt.where(PaymentRecord.status == status)
    if bank_account_id:
        stmt = stmt.where(PaymentRecord.bank_account_id == bank_account_id)
    if batch_id:
        stmt = stmt.where(PaymentRecord.batch_id == batch_id)
    if source == "batch":
        stmt = stmt.where(PaymentRecord.batch_id.isnot(None))
    elif source == "single":
        stmt = stmt.where(PaymentRecord.batch_id.is_(None))
    if q:
        like = f"%{q}%"
        # Claim payments carry no vendor_name at all — the Payee column the
        # hub actually shows for them is expense_claims.employee_name (see
        # app/api/v1/payments.py's _payee_names), so without this correlated
        # match `q` silently returned nothing for the very name the operator
        # is looking at on screen. Correlated EXISTS rather than a JOIN: `q`
        # must still match non-claim rows that have no expense_claims row at
        # all, so this only needs to ADD a match, never narrow the base set.
        claim_name_match = select(ExpenseClaim.id).where(
            ExpenseClaim.id == PaymentRecord.doc_id,
            PaymentRecord.doc_kind == "expense_claim",
            ExpenseClaim.employee_name.ilike(like),
        ).exists()
        stmt = stmt.where(or_(
            PaymentRecord.doc_number.ilike(like),
            PaymentRecord.pa_number.ilike(like),
            PaymentRecord.vendor_name.ilike(like),
            PaymentRecord.reference.ilike(like),
            claim_name_match,
        ))
    if remittance in ("sent", "not_sent"):
        # JSONB containment against the record id, GIN-indexed (see
        # RemittanceNotification.payment_record_ids). Written as raw SQL
        # because the right-hand side here is a correlated column, not a
        # literal, which the ORM `contains()` form doesn't support.
        notified = select(RemittanceNotification.id).where(sa.and_(
            RemittanceNotification.status == SENT,
            sa.text("payment_remittance_notifications.payment_record_ids @> "
                    "to_jsonb(payment_records.id::text)"),
        ))
        stmt = stmt.where(notified.exists() if remittance == "sent"
                          else ~notified.exists())
    return stmt


def _payee_name_expr():
    """What the Payee column shows (app/api/v1/payments.py _payee_names): the
    claimant for a claim payment, the vendor name for everything else; ''
    reads as empty."""
    claimant = (select(ExpenseClaim.employee_name)
                .where(ExpenseClaim.id == PaymentRecord.doc_id)
                .correlate(PaymentRecord).scalar_subquery())
    return func.lower(func.nullif(sa.case(
        (PaymentRecord.doc_kind == "expense_claim", claimant),
        else_=PaymentRecord.vendor_name), ""))


def _bank_label_expr():
    """The Bank Account column's label (payments._bank_label): name, then
    " · …<masked>", then " · Card" for a credit card."""
    label = (BankAccount.name
             + func.coalesce(" · …" + BankAccount.account_masked, "")
             + sa.case((BankAccount.kind == "credit_card", " · Card"), else_=""))
    return lower(select(label).where(BankAccount.id == PaymentRecord.bank_account_id)
                 .correlate(PaymentRecord).scalar_subquery())


def _remittance_expr():
    """'sent' / 'not_sent' — the same existence check _remittance_status runs
    per page, so sorting agrees with the column."""
    sent = select(RemittanceNotification.id).where(sa.and_(
        RemittanceNotification.status == SENT,
        sa.text("payment_remittance_notifications.payment_record_ids @> "
                "to_jsonb(payment_records.id::text)"),
    )).exists()
    return sa.case((sent, "sent"), else_="not_sent")


# GET /payments click-to-sort whitelist (finance/src/pages/finance/PaymentsPage.tsx).
# Credit shows a dash unless something was netted, so 0 sorts as empty.
PAYMENT_SORT = {
    "payment_date": PaymentRecord.payment_date,
    "doc_number": lower(PaymentRecord.doc_number),
    "payee": _payee_name_expr(),
    "amount": PaymentRecord.amount,
    "credit_applied": sa.case((PaymentRecord.credit_applied > 0, PaymentRecord.credit_applied),
                              else_=None),
    "bank_account": _bank_label_expr(),
    "source": sa.case((PaymentRecord.batch_id.is_(None), "Single"), else_="Batch"),
    "status": PaymentRecord.status,
    "remittance": _remittance_expr(),
}


async def get_all(db: AsyncSession, *, page: int = 1, page_size: int = 50,
                  order: list | None = None,
                  **filters) -> tuple[list[PaymentRecord], int]:
    """`order` is a whitelisted ORDER BY from app.core.list_sort over
    PAYMENT_SORT; None keeps newest-first."""
    q = _filtered(**filters)
    total = (await db.execute(select(func.count()).select_from(q.subquery()))).scalar_one()
    items = list((await db.execute(
        q.order_by(*(order or (PaymentRecord.payment_date.desc(),
                               PaymentRecord.created_at.desc())))
        .offset((page - 1) * page_size).limit(page_size)
    )).scalars().all())
    return items, total


async def summary(db: AsyncSession, **filters) -> list[dict]:
    """Per-currency count and total across the WHOLE filter, not the page.

    A reversed payment (status 'cancelled') is no longer money paid, so it is
    left out of "Total Paid" (FIN-PAY-07, ISS-0388) — unless the status filter
    itself asks for cancelled payments."""
    stmt = _filtered(**filters)
    if not filters.get("status"):
        stmt = stmt.where(PaymentRecord.status != "cancelled")
    base = stmt.subquery()
    rows = (await db.execute(
        select(base.c.currency, func.count(), func.coalesce(func.sum(base.c.amount), 0))
        .group_by(base.c.currency).order_by(base.c.currency)
    )).all()
    return [{"currency": c, "count": n, "total": t} for c, n, t in rows]


async def payment_methods(db: AsyncSession) -> list[str]:
    """The methods payments are actually stored with, for the hub's Method
    filter (ISS-0388: it offered EFT / Cheque / Wire / Other while every
    payment made in the system says bank_transfer)."""
    return list((await db.execute(
        select(PaymentRecord.payment_method).distinct().order_by(PaymentRecord.payment_method)
    )).scalars().all())


async def export_rows(db: AsyncSession, **filters) -> list[PaymentRecord]:
    """Every matching record, pagination deliberately ignored."""
    q = _filtered(**filters)
    return list((await db.execute(
        q.order_by(PaymentRecord.payment_date.desc(), PaymentRecord.created_at.desc())
    )).scalars().all())


async def get_by_id(db: AsyncSession, payment_id: uuid.UUID) -> PaymentRecord | None:
    return (await db.execute(select(PaymentRecord).where(PaymentRecord.id == payment_id))).scalar_one_or_none()
