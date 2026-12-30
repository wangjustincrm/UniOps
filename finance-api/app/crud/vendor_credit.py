"""Vendor Credit business rules.

This module is the ONLY place that normalises the sign of a credit amount.
Vendors print credit notes as negatives; the ledger stores positives. Doing it
here (rather than in the API layer, the frontend, or OCR) means every entry
path — manual upload today, QBO import in Phase C — gets the same treatment
and the CHECK constraint can be trusted.
"""
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.plant_time import plant_today
from uniops_numbering import next_number
from app.models.number_counter import FinanceNumberCounter
from app.models.mirrors import User
from app.models.vendor_credit import (
    AVAILABLE, EXHAUSTED, PENDING_REVIEW, SOURCE_UPLOAD, VOID, VendorCredit,
)
from app.schemas.vendor_credit import VendorCreditCreate

_ZERO = Decimal("0")
_CENT = Decimal("0.01")


class DuplicateCredit(Exception):
    """Same vendor already has a live credit with this document number."""

    def __init__(self, existing: VendorCredit):
        self.existing = existing
        super().__init__(
            f"Credit note {existing.vendor_credit_number} already recorded "
            f"as {existing.credit_number}"
        )


def _positive(v: Decimal) -> Decimal:
    return abs(Decimal(v)).quantize(_CENT)


async def _find_duplicate(db: AsyncSession, vendor_id: uuid.UUID,
                          doc_number: str) -> VendorCredit | None:
    """The fast-path twin of uq_vendor_credits_vendor_docno.

    Its predicate must stay identical to the index's, or the two disagree and
    the IntegrityError fallback in create() cannot find the row that won: the
    index is NOT scoped by source (a manually uploaded credit and the same
    vendor document later pulled in by the Phase C QBO import are one document,
    not two), so neither is this.
    """
    return (await db.execute(
        select(VendorCredit).where(
            VendorCredit.vendor_id == vendor_id,
            VendorCredit.vendor_credit_number == doc_number,
            VendorCredit.status != VOID,
        )
    )).scalars().first()


async def create(db: AsyncSession, *, payload: VendorCreditCreate,
                 uploaded_by: uuid.UUID,
                 uploaded_by_name: str | None,
                 source: str = SOURCE_UPLOAD,
                 source_ref: str | None = None,
                 opening_balance: bool = False,
                 imported_from_sync_run_id: uuid.UUID | None = None,
                 status: str = PENDING_REVIEW) -> VendorCredit:
    """The ONE write path into vendor_credits.

    The provenance keywords exist so the QBO import records a credit through
    exactly this function rather than issuing its own INSERT. That is what
    keeps _positive(), the duplicate check, and the numbering sequence
    unconditional: a second insert site would be a second place for the sign
    rule to be forgotten. Their defaults reproduce manual-upload behaviour, so
    existing callers are unaffected.

    `status` is a parameter for the same reason. An imported credit skips
    review because it was already reconciled inside QuickBooks; expressing that
    by post-hoc mutation would leave a pending_review row visible in the AP
    queue for the width of the transaction.
    """
    amount = _positive(payload.amount)
    tax = _positive(payload.tax_amount)
    total = amount + tax
    if total == _ZERO:
        raise ValueError("Credit total must not be zero")

    dup = await _find_duplicate(db, payload.vendor_id, payload.vendor_credit_number)
    if dup is not None:
        raise DuplicateCredit(dup)

    now = datetime.now(timezone.utc)
    # The number's date component is the plant's date (Company Settings →
    # Time Zone), like every other numbering helper in this service. The
    # containers run UTC, so date.today() would stamp tomorrow's date on
    # anything created after ~19:00/20:00 in Toronto. uploaded_at stays UTC.
    number = await next_number(
        db, VendorCredit.credit_number, f"VC-{plant_today():%Y%m%d}-", 4, counter=FinanceNumberCounter)

    vc = VendorCredit(
        credit_number=number,
        vendor_id=payload.vendor_id,
        vendor_name=payload.vendor_name,
        vendor_credit_number=payload.vendor_credit_number,
        credit_date=payload.credit_date,
        currency=payload.currency,
        amount=amount,
        tax_amount=tax,
        total_amount=total,
        applied_amount=_ZERO,
        remaining_amount=total,
        status=status,
        po_id=payload.po_id,
        po_number=payload.po_number,
        line_items=payload.line_items,
        file_name=payload.file_name,
        notes=payload.notes,
        source=source,
        source_ref=source_ref,
        opening_balance=opening_balance,
        imported_from_sync_run_id=imported_from_sync_run_id,
        uploaded_by=uploaded_by,
        uploaded_by_name=uploaded_by_name,
        uploaded_at=now,
    )
    # The _find_duplicate check above is check-then-act, not atomic: two
    # concurrent create() calls for the same (vendor_id, vendor_credit_number)
    # can both pass that SELECT before either commits. The loser would then
    # violate uq_vendor_credits_vendor_docno at flush and raise a raw
    # IntegrityError — but callers (the API route) only handle
    # DuplicateCredit and would surface that as a 500 instead of a 409. A
    # SAVEPOINT (begin_nested) scopes the failure to just this insert, so
    # catching it here still leaves the outer session/transaction usable:
    # we re-query for the row that won the race and raise DuplicateCredit
    # from it, same as the non-raced path above.
    try:
        async with db.begin_nested():
            db.add(vc)
            await db.flush()
    except IntegrityError:
        dup = await _find_duplicate(db, payload.vendor_id, payload.vendor_credit_number)
        if dup is not None:
            raise DuplicateCredit(dup) from None
        raise
    return vc


async def user_names(db: AsyncSession, ids) -> dict[uuid.UUID, str]:
    """Full names for user ids, from the shared users table (ISS-0089).

    The access token carries only `sub` and `role` (identity-api
    create_access_token), so a name read off the token was always None and
    "Recorded by" / "Reviewed by" showed "—". PRD UI-USER-001: a user actor is
    shown by full name."""
    ids = {i for i in ids if i is not None}
    if not ids:
        return {}
    rows = (await db.execute(
        select(User.id, User.full_name, User.email).where(User.id.in_(ids))
    )).all()
    return {r.id: r.full_name or r.email for r in rows}


class InvalidTransition(Exception):
    """The requested review action is not legal from the current status."""


def _stamp_review(credit: VendorCredit, reviewed_by: uuid.UUID,
                  reviewed_by_name: str | None, note: str | None) -> None:
    credit.reviewed_by = reviewed_by
    credit.reviewed_by_name = reviewed_by_name
    credit.reviewed_at = datetime.now(timezone.utc)
    if note is not None:
        credit.review_note = note


async def approve(db: AsyncSession, credit: VendorCredit, *,
                  reviewed_by: uuid.UUID, reviewed_by_name: str | None,
                  note: str | None) -> VendorCredit:
    # Who may approve is checked by the API route: since ISS-0239 the person
    # who recorded the credit may not (System Admin excepted). This function
    # only enforces the status transition.
    if credit.status != PENDING_REVIEW:
        raise InvalidTransition(
            f"Only a pending_review credit can be approved (is {credit.status})")
    credit.status = AVAILABLE
    _stamp_review(credit, reviewed_by, reviewed_by_name, note)
    await db.flush()
    return credit


async def reject(db: AsyncSession, credit: VendorCredit, *,
                 reviewed_by: uuid.UUID, reviewed_by_name: str | None,
                 note: str) -> VendorCredit:
    if credit.status != PENDING_REVIEW:
        raise InvalidTransition(
            f"Only a pending_review credit can be rejected (is {credit.status})")
    credit.status = VOID
    _stamp_review(credit, reviewed_by, reviewed_by_name, note)
    await db.flush()
    return credit


async def void(db: AsyncSession, credit: VendorCredit, *,
               reviewed_by: uuid.UUID, reviewed_by_name: str | None,
               note: str) -> VendorCredit:
    if credit.status != AVAILABLE:
        raise InvalidTransition(
            f"Only an available credit can be voided (is {credit.status})")
    if credit.applied_amount > _ZERO:
        raise InvalidTransition(
            "Credit has already been applied to a payment and cannot be voided")
    credit.status = VOID
    _stamp_review(credit, reviewed_by, reviewed_by_name, note)
    await db.flush()
    return credit


async def get_by_id(db: AsyncSession, credit_id: uuid.UUID) -> VendorCredit | None:
    return (await db.execute(
        select(VendorCredit).where(VendorCredit.id == credit_id)
    )).scalars().first()


async def get_for_update(db: AsyncSession,
                         credit_id: uuid.UUID) -> VendorCredit | None:
    """Row-locked load for the mutating review routes.

    void()'s "has this already been applied?" guard is check-then-act. Under a
    plain SELECT, a void running alongside a Phase B credit application reads
    applied_amount = 0, passes the guard, and then marks void a credit the
    payment has meanwhile consumed. No CHECK constraint catches it: void moves
    no monetary column, so ck_vendor_credits_balance and
    ck_vendor_credits_nonneg both still hold. FOR UPDATE serialises the two.
    Read-only routes deliberately do not take this lock.
    """
    return (await db.execute(
        select(VendorCredit).where(VendorCredit.id == credit_id).with_for_update()
    )).scalars().first()


def _text(col):
    """Case-insensitive text sort key; '' counts as empty (sorts last)."""
    return func.lower(func.nullif(func.trim(col), ""))


# Sortable columns of the Vendor Credits list (sort=<key>&dir=asc|desc). The key
# goes into ORDER BY, so only these are accepted (unknown -> ValueError, which
# the router turns into a 422).
VENDOR_CREDIT_SORTABLE = {
    "credit_number": _text(VendorCredit.credit_number),
    "vendor_name": _text(VendorCredit.vendor_name),
    "vendor_credit_number": _text(VendorCredit.vendor_credit_number),
    "credit_date": VendorCredit.credit_date,
    "total_amount": VendorCredit.total_amount,
    "applied_amount": VendorCredit.applied_amount,
    "remaining_amount": VendorCredit.remaining_amount,
    "po_number": _text(VendorCredit.po_number),
}


class UnknownSortKey(ValueError):
    pass


async def get_all(db: AsyncSession, *, status: str | None = None,
                  vendor_id: uuid.UUID | None = None,
                  sort: str | None = None, dir: str = "asc",
                  limit: int = 100, offset: int = 0,
                  search: str | None = None) -> tuple[list[VendorCredit], int]:
    q = select(VendorCredit)
    c = select(func.count()).select_from(VendorCredit)
    term = (search or "").strip()
    if term:
        # ISS-0455 A6: one box finds a credit by vendor or by credit number
        # (ours, CR-…, or the vendor's own), case-insensitive, part of a word.
        escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        like = "%" + escaped + "%"
        match = or_(VendorCredit.vendor_name.ilike(like, escape="\\"),
                    VendorCredit.credit_number.ilike(like, escape="\\"),
                    VendorCredit.vendor_credit_number.ilike(like, escape="\\"))
        q = q.where(match)
        c = c.where(match)
    if status:
        q = q.where(VendorCredit.status == status)
        c = c.where(VendorCredit.status == status)
    if vendor_id:
        q = q.where(VendorCredit.vendor_id == vendor_id)
        c = c.where(VendorCredit.vendor_id == vendor_id)
    if sort is None:
        ordering = [VendorCredit.created_at.desc()]          # unchanged default
    elif sort not in VENDOR_CREDIT_SORTABLE:
        raise UnknownSortKey(f"unknown sort column {sort!r}")
    else:
        col = VENDOR_CREDIT_SORTABLE[sort]
        # nulls_last both ways (Postgres DESC puts NULLs first); created_at,
        # id keep the order stable so offset paging never repeats or skips.
        ordering = [(col.desc() if dir == "desc" else col.asc()).nulls_last(),
                    VendorCredit.created_at.desc(), VendorCredit.id]
    total = (await db.execute(c)).scalar_one()
    rows = (await db.execute(
        q.order_by(*ordering).limit(limit).offset(offset)
    )).scalars().all()
    return list(rows), total


class CreditUnavailable(ValueError):
    """An explicitly requested credit is not applicable to this payment.

    Inherits ValueError (not Exception) deliberately: `execute()`'s contract is
    "Raises LookupError (404), ValueError (409), PaymentPermissionError (403)",
    and a credit that has since been consumed or voided by the time the
    operator submits is exactly a 409 conflict — the transaction never
    commits, so no money moves, but the caller needs a message naming the
    credit rather than an unhandled 500. The same base class makes the batch
    runner's per-line `except (..., ValueError)` catch it too, isolating one
    bad line instead of aborting the whole run. Do not change this back to
    Exception.
    """


def _applicable(vendor_id: uuid.UUID, currency: str):
    """The credits a payment to this vendor may use, oldest first."""
    return select(VendorCredit).where(
        VendorCredit.vendor_id == vendor_id,
        VendorCredit.currency == currency,
        VendorCredit.status == AVAILABLE,
        VendorCredit.remaining_amount > _ZERO,
    ).order_by(VendorCredit.credit_date, VendorCredit.created_at)


async def applicable_credits(db: AsyncSession, *, vendor_id: uuid.UUID,
                             currency: str) -> list[VendorCredit]:
    """Read-only list for a preview: no locks."""
    return list((await db.execute(_applicable(vendor_id, currency))).scalars().all())


async def select_credits_for_payment(
    db: AsyncSession, *, vendor_id: uuid.UUID, currency: str, base: Decimal,
    credit_ids: list[uuid.UUID] | None = None, lock: bool = True,
) -> list[tuple[VendorCredit, Decimal]]:
    """Pick credits to net off a payment of `base`, oldest first.

    credit_ids is THREE-VALUED and must be compared with `is None`:
      None  -> automatic FIFO over every applicable credit
      []    -> apply nothing this run
      [ids] -> apply only these, and fail loudly if any is not applicable

    Locking differs by mode on purpose. The automatic path uses SKIP LOCKED so
    two concurrent batches paying the same vendor take disjoint credits instead
    of blocking each other. The explicit path blocks, because the operator was
    shown these exact credits and applying a subset silently would make the
    preview a lie. lock=False is for the read-only preview, which must not hold
    locks across a human's think time.
    """
    if credit_ids is not None and len(credit_ids) == 0:
        return []
    if base <= _ZERO:
        return []

    q = _applicable(vendor_id, currency)

    if credit_ids is not None:
        q = q.where(VendorCredit.id.in_(credit_ids))
        if lock:
            q = q.with_for_update()
    elif lock:
        q = q.with_for_update(skip_locked=True)

    rows = list((await db.execute(q)).scalars().all())

    if credit_ids is not None:
        found = {r.id for r in rows}
        missing = [str(cid) for cid in credit_ids if cid not in found]
        if missing:
            raise CreditUnavailable(
                "These credits are no longer available for this payment: "
                + ", ".join(missing)
            )

    picks: list[tuple[VendorCredit, Decimal]] = []
    remaining_base = base
    for credit in rows:
        if remaining_base <= _ZERO:
            break
        take = min(credit.remaining_amount, remaining_base)
        if take <= _ZERO:
            continue
        picks.append((credit, take))
        remaining_base -= take
    return picks


async def apply_credits(
    db: AsyncSession, picks: list[tuple[VendorCredit, Decimal]], *,
    payment_record_id: uuid.UUID, batch_id: uuid.UUID | None,
    doc_kind: str, doc_id: uuid.UUID, doc_number: str | None,
    applied_by: uuid.UUID,
) -> Decimal:
    """Consume `picks` against one payment and return the total applied.

    Call this only AFTER the PaymentRecord has been flushed — its id is stored
    on every application row. Runs in the caller's transaction so the payment
    and the credit decrements commit or roll back together; a partial outcome
    here is money that exists in one place and not the other.
    """
    from app.models.vendor_credit import VendorCreditApplication

    total = _ZERO
    now = datetime.now(timezone.utc)
    for credit, take in picks:
        credit.applied_amount = credit.applied_amount + take
        credit.remaining_amount = credit.remaining_amount - take
        if credit.remaining_amount <= _ZERO:
            credit.status = EXHAUSTED
        db.add(VendorCreditApplication(
            credit_id=credit.id,
            payment_record_id=payment_record_id,
            batch_id=batch_id,
            doc_kind=doc_kind,
            doc_id=doc_id,
            doc_number=doc_number,
            applied_amount=take,
            applied_at=now,
            applied_by=applied_by,
        ))
        total += take
    return total
