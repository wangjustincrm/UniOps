"""Remittance preview / send — two scopes, one implementation.

A `batch` scope is every completed payment record sharing a batch_id; a
`payment` scope is one record. Both resolve through the same
`app.crud.remittance` grouping and the same `app.crud.remittance_send` send
path — that shared code path is the point of the design, not an incidental
overlap.

Preview is computed live on every call — it never reads cached block state,
so a vendor email filled in after the payment, or an invoice number attached
later, shows up immediately. The frontend's Refresh button is just a re-fetch
of this endpoint.

Each scope also has a `render` endpoint: same body as `send`, returns the
exact emails (From/To/Cc/subject/HTML) `send` would deliver, and sends
nothing. The panel shows it as a confirmation step so no advice leaves on a
single click.

Mounted onto the payments router. Route order matters: the payment-scoped
paths (`/{payment_id}/remittance/...`) must be registered before payments.py's
catch-all `GET /{payment_id}`, declared at the very bottom of that file.
"""
import uuid
from datetime import date

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.plant_time import plant_today
from app.core.deps import CurrentUser
from app.crud import payment_batch as batch_crud
from app.crud import payment_execute
from app.crud import remittance as rem
from app.crud import remittance_send as rsend
from app.db.base import get_db
from app.models.pa import PaymentApplication
from app.models.payment import PaymentRecord
from app.models.payment_batch import HAS_PAYMENTS, PaymentBatch
from app.models.remittance import SCOPE_BATCH, SCOPE_PAYMENT, SCOPE_SELECTION
from app.services import remittance_config as rc

router = APIRouter(tags=["payments"])


class RecipientRef(BaseModel):
    recipient_kind: str
    party_id: uuid.UUID
    # Fix 3 (Round 2 correction): resending is a deliberate, supported
    # operation, not the default — but it is a per-PAYEE decision, not a
    # per-REQUEST one. This used to live on SendRequest as a single flag
    # applied to every recipient in the request; a batch send covering ACME
    # (deliberately re-checked for resend) and BOREAL (merely unsent in this
    # scope, sent under the other) folded both under one boolean, so
    # deliberately resending ACME silently waived the duplicate guard for
    # BOREAL too. False refuses (as `skipped`) THIS payee if it is already
    # `sent` for the effective scope (app.crud.remittance.last_send_for_group's
    # cross-scope lookup) — enforced inside app/crud/remittance_send.py's
    # send_groups(), the same place block_reasons are enforced, not just here.
    resend: bool = False


# The date the advice TELLS THE PAYEE the money left, shared by every send
# scope. AP routinely sends the advice a day or two after the funds actually
# moved (bank cut-off, a cheque run signed the day before, a wire released
# late Friday), so the date stored on the payment record — the date the
# payment was RECORDED in UniOps — is not always the date the payee's bank
# will show. Sending a date the payee cannot reconcile against their own
# statement is exactly the confusion this exists to remove. It overrides what
# the advice DISPLAYS and nothing else: `PaymentRecord.payment_date` is
# accounting data behind the GL and is never rewritten from here.
PAYMENT_DATE_FIELD = Field(
    default=None,
    description="Payment date shown on the advice; defaults to each payment "
                "record's own payment_date when omitted.",
)


class SendRequest(BaseModel):
    recipients: list[RecipientRef] | None = None
    payment_date: date | None = PAYMENT_DATE_FIELD


class SelectionRequest(BaseModel):
    """Body for the selection-scope preview — a selection is a list of
    payment ids, so unlike batch/payment it cannot live in the path."""
    payment_ids: list[uuid.UUID]


class SelectionSendRequest(BaseModel):
    """Body for the selection-scope send. `recipients` carries the same
    per-payee `resend` flag (RecipientRef.resend) as the batch/payment send —
    there is deliberately no request-level resend flag; see RecipientRef's
    own docstring for why folding resend into one request-wide boolean was a
    bug (Fix 3 Round 2), not a shortcut to reintroduce here."""
    payment_ids: list[uuid.UUID]
    recipients: list[RecipientRef] | None = None
    payment_date: date | None = PAYMENT_DATE_FIELD


def _advice_date(value: date | None) -> date | None:
    """Validate the operator-supplied advice date. The only rule is that it
    cannot be in the future: this date describes money that has ALREADY
    moved (a remittance advice is only ever sent for a `completed` payment),
    so a future date is a typo, and one the payee would read as a promise.

    Backdating is the whole point and is deliberately unbounded — see
    PAYMENT_DATE_FIELD. "Future" means after today at the plant (Company
    Settings → Time Zone). The server's own `date.today()` is UTC: that only
    happened to be safe while the plant was west of UTC, and even then it let
    tomorrow's date through every evening after 19:00/20:00 Toronto time; a
    plant east of UTC would have had its real "today" refused every morning.
    """
    if value is not None and value > plant_today():
        raise HTTPException(status_code=400,
                             detail="Payment date cannot be in the future")
    return value


# Who may send remittance advice. Deliberately NOT
# `payment_execute._check_can_pay`: that bar is for *executing* a payment, and
# the 2026-08-13 SoD split exists precisely to keep AP Clerk away from it (see
# payment_execute._PAY_ROLES). Remittance advice is a notification about a
# payment that has ALREADY been executed and recorded — telling the payee is
# AP's job. Reusing the execution gate meant the only way to let AP send one
# was to grant them the authority to move money, i.e. to undo the split. So:
# the payment executors (who must not lose a capability they already had),
# plus ap_clerk. Derived from _PAY_ROLES rather than re-listed, so the two
# cannot drift the next time payment authority changes.
_SEND_ROLES = payment_execute._PAY_ROLES | {"ap_clerk"}
# system_admin is a PRIMARY-role grant only in this codebase — same split as
# _PAY_ROLES_ASSIGNED and budget_scope.FULL_ACCESS_ASSIGNED.
_SEND_ROLES_ASSIGNED = _SEND_ROLES - {"system_admin"}


async def _authorize(db: AsyncSession, user: dict) -> None:
    if user.get("role") in _SEND_ROLES:
        return
    try:
        user_id = uuid.UUID(str(user.get("sub", "")))
    except ValueError:
        raise HTTPException(status_code=403,
                            detail="Insufficient role to send remittance advice")
    # Additional (assigned) roles from identity's user_roles, same lookup the
    # payment gate uses — a Finance BP or AP Clerk granted through
    # role_management qualifies without a new primary role.
    codes = await payment_execute._user_role_codes(db, user_id, user.get("role", ""))
    if codes & _SEND_ROLES_ASSIGNED:
        return
    raise HTTPException(status_code=403,
                        detail="Insufficient role to send remittance advice")


async def _scope_context(db: AsyncSession, *, scope_kind: str,
                          scope_id: uuid.UUID) -> tuple[str, str, date]:
    """(reference, payment_method, payment_date) for the scope, or 404/409."""
    if scope_kind == SCOPE_BATCH:
        batch = (await db.execute(
            select(PaymentBatch).where(PaymentBatch.id == scope_id))).scalar_one_or_none()
        if batch is None:
            raise HTTPException(status_code=404, detail="Batch not found")
        # A partly paid batch has payments to advise too (its paid lines'
        # completed records); a failed one has none (ISS-0415).
        if batch.status not in HAS_PAYMENTS:
            raise HTTPException(status_code=409, detail=f"Batch is {batch.status}")
        return batch.batch_number, batch.payment_method, batch.batch_date
    rec = (await db.execute(
        select(PaymentRecord).where(PaymentRecord.id == scope_id))).scalar_one_or_none()
    if rec is None:
        raise HTTPException(status_code=404, detail="Payment record not found")
    if rec.status != rem.COMPLETED:
        raise HTTPException(status_code=409, detail=f"Payment is {rec.status}")
    return await _reference_for(db, rec), rec.payment_method, rec.payment_date


async def _reference_for(db: AsyncSession, rec: PaymentRecord) -> str:
    """The `reference` a single payment's remittance email shows in its
    subject and footer (remittance_template.py) — never the PA number
    (spec §3: internal document numbers are meaningless, and mean nothing
    good, to the vendor). The batch path already avoids this by using the
    batch number; here, `doc_number` IS `pa_number` for a vendor payment
    (payment_execute.execute sets `doc_number=pa.pa_number` on every PA
    record), so `rec.doc_number or rec.pa_number` used to resolve to the PA
    number every time for a vendor payee regardless of which field "won".

    A `payment` scope always covers exactly one PaymentRecord
    (resolve_scope), so for a vendor payee this is always exactly one PA —
    unlike a batch, which can span several, there is no ambiguity in using
    that PA's own vendor invoice number as the reference instead: it is the
    one identifier that is *also* meaningful to the vendor, not just
    "internal but at least not the PA number". Falls back to an opaque,
    PA-number-free payment reference only when the PA carries no invoice
    number at all (a Direct PA in that state is blocked from Send anyway —
    see app.crud.remittance.BLOCK_MISSING_INVOICE_NO — so this only matters
    for a still-blocked preview). Employee (expense_claim) payments are
    unaffected: the claim number is already the spec-sanctioned, meaningful
    reference for an employee (see remittance_template.py).
    """
    if rec.doc_kind in ("pa", "pa_dir") and rec.doc_id:
        pa = (await db.execute(
            select(PaymentApplication).where(PaymentApplication.id == rec.doc_id)
        )).scalar_one_or_none()
        if pa is not None:
            if rec.invoice_ids:  # paid invoice by invoice: only what this payment settled
                inv_no = batch_crud.join_invoice_numbers(
                    rec.invoice_ids, await batch_crud.invoice_numbers(db, rec.invoice_ids))
            else:
                inv_no = (await batch_crud.vendor_inv_no_map(db, [pa])).get(pa.id, "")
            if inv_no:
                return inv_no
            if pa.pa_type == "prepayment" and pa.po_number:
                return pa.po_number
        return f"PMT-{rec.id.hex[:8].upper()}"
    return rec.doc_number or str(rec.id)


async def _company_name(db: AsyncSession) -> str:
    """finance-api's `CompanyConfig` mirror deliberately maps only
    `role_management` / `remittance_config` (see app/models/mirrors.py) — it
    does not map `name`, so `CompanyConfig.__table__.c.name` does not exist on
    that ORM Table. Read the physical column with raw SQL instead, the same
    technique `app/services/remittance_config.py` uses for the SMTP columns.

    Checked via information_schema first rather than SELECT-then-catch: the
    finance-api test schema builds `company_config` from the mirror's own
    columns only (see tests/conftest.py's `_migrate`), so in tests — and in
    any deployment where epms-api's base migration hasn't run — the column is
    genuinely absent, not just NULL. A raw `SELECT name ...` in that case
    raises UndefinedColumn and aborts the whole async transaction; checking
    first keeps this a plain, side-effect-free fallback to "UniOps" instead.
    """
    has_col = (await db.execute(sa.text(
        "SELECT 1 FROM information_schema.columns"
        " WHERE table_name = 'company_config' AND column_name = 'name'"
    ))).scalar_one_or_none()
    if not has_col:
        return "UniOps"
    name = (await db.execute(sa.text(
        "SELECT name FROM company_config LIMIT 1"))).scalar_one_or_none()
    return name or "UniOps"


async def _serialize_groups(db: AsyncSession, groups: list[rem.PayeeGroup], *,
                             scope_kind: str, scope_id: uuid.UUID) -> list[dict]:
    """The one preview-response group shape, shared by every scope (batch,
    payment, selection) — do not let a new scope grow its own divergent
    shape here."""
    return [{
        "recipient_kind": g.recipient_kind,
        "party_id": str(g.party_id),
        "party_name": g.party_name,
        "email": g.email,
        "currency": g.currency,
        "total": str(g.total),
        "block_reasons": g.block_reasons,
        "lines": [{
            "reference": (l.vendor_ref if g.recipient_kind == "vendor"
                          else l.doc_number),
            "payment_date": l.payment_date.isoformat(),
            "amount": str(l.amount),
            "gross": str(l.gross),
            "credit_applied": str(l.credit_applied),
            "credit_notes": [{
                "vendor_credit_number": cn.vendor_credit_number,
                "applied_amount": str(cn.applied_amount),
            } for cn in l.credit_notes],
        } for l in g.lines],
        # Fix 2: cross-scope-aware — see rem.last_send_for_group's
        # docstring for why a same-scope-only lookup lies for a payment
        # that was actually sent under another scope.
        "last_send": await rem.last_send_for_group(
            db, scope_kind=scope_kind, scope_id=scope_id, group=g),
    } for g in groups]


def _send_summary(results: list[dict]) -> dict:
    """The one send-response shape, shared by every scope."""
    return {
        "sent": sum(1 for r in results if r["status"] == "sent"),
        "failed": sum(1 for r in results if r["status"] == "failed"),
        "skipped": sum(1 for r in results if r["status"] == "skipped"),
        "results": results,
    }


def _apply_recipients_filter(
    groups: list[rem.PayeeGroup], recipients: list[RecipientRef] | None,
) -> tuple[list[rem.PayeeGroup], set[tuple[str, uuid.UUID]]]:
    """Narrow `groups` to the requested recipients and derive the per-payee
    resend set — NOT a single blanket flag (see RecipientRef.resend's
    docstring for why folding this into one request-level boolean was the
    bug). `recipients is None` means "every non-blocked payee found by the
    preview", which carries no per-payee resend intent of its own. Blocked
    payees are refused inside send_groups regardless of what the client
    asks for — this filter only narrows *which* groups are attempted, it
    never widens or waives a block.
    """
    if recipients is None:
        return groups, set()
    wanted = {(r.recipient_kind, r.party_id) for r in recipients}
    resend_ids = {(r.recipient_kind, r.party_id) for r in recipients if r.resend}
    return [g for g in groups if (g.recipient_kind, g.party_id) in wanted], resend_ids


async def _preview(db: AsyncSession, user: dict, *, scope_kind: str,
                    scope_id: uuid.UUID) -> dict:
    await _authorize(db, user)
    reference, method, _ = await _scope_context(db, scope_kind=scope_kind, scope_id=scope_id)
    records = await rem.resolve_scope(db, scope_kind, scope_id)
    groups = await rem.build_groups(db, records)
    settings_ = await rc.load(db)
    return {
        "enabled": settings_ is not None,
        "reference": reference,
        "payment_method": method,
        "groups": await _serialize_groups(db, groups, scope_kind=scope_kind, scope_id=scope_id),
    }


async def _send_args(db: AsyncSession, user: dict, body: SendRequest, *,
                     scope_kind: str, scope_id: uuid.UUID) -> dict:
    """Everything send_groups / render_groups need for a batch or payment
    scope, validated. One function so the confirmation preview (`_render`)
    and the real send (`_send`) cannot resolve the scope, recipients, sender
    or date differently."""
    await _authorize(db, user)
    advice_date = _advice_date(body.payment_date)
    reference, method, _ = await _scope_context(db, scope_kind=scope_kind, scope_id=scope_id)
    sender = await rc.load(db)
    if sender is None:
        raise HTTPException(status_code=409,
                             detail="Remittance email is not configured or is switched off")
    groups = await rem.build_groups(db, await rem.resolve_scope(db, scope_kind, scope_id))
    groups, resend_ids = _apply_recipients_filter(groups, body.recipients)
    return dict(scope_kind=scope_kind, scope_id=scope_id, groups=groups,
                reference=reference, payment_method=method,
                company_name=await _company_name(db), sender=sender,
                resend_ids=resend_ids, payment_date=advice_date)


async def _render(db: AsyncSession, user: dict, body: SendRequest, *,
                   scope_kind: str, scope_id: uuid.UUID) -> dict:
    """The emails `_send` would send for the same body — nothing is sent."""
    args = await _send_args(db, user, body, scope_kind=scope_kind, scope_id=scope_id)
    return {"emails": await rsend.render_groups(db, **args)}


async def _send(db: AsyncSession, user: dict, body: SendRequest, *,
                 scope_kind: str, scope_id: uuid.UUID) -> dict:
    args = await _send_args(db, user, body, scope_kind=scope_kind, scope_id=scope_id)
    results = await rsend.send_groups(
        db, **args, actor_id=uuid.UUID(str(user["sub"])))
    # No trailing db.commit() here — app/crud/remittance_send.py's
    # send_groups() already commits the log row right after EACH payee's send
    # attempt (see its module docstring). A trailing commit at this level
    # would (a) be a no-op for everything send_groups already committed, and
    # (b) misleadingly imply the rows were still pending on an uncommitted
    # transaction that this handler might never reach — e.g. if something
    # between send_groups returning and here raised, the sends would still be
    # durable; a reader who saw a trailing commit here could wrongly assume
    # the opposite.
    return _send_summary(results)


def _selection_reference(records: list[PaymentRecord], groups: list[rem.PayeeGroup]) -> str:
    """A plain ad-hoc label for a selection send — deliberately never a
    PA/document number (spec §3: internal document numbers mean nothing
    good to the vendor; see _reference_for's docstring for the same rule
    applied to a single payment). A selection has no natural single
    document behind it the way a batch (batch_number) or a single payment
    (its own invoice number) does, so this is just a count, optionally
    prefixed with the payee's name once grouping has resolved one."""
    count = f"{len(records)} payment{'' if len(records) == 1 else 's'}"
    return f"{groups[0].party_name} — {count}" if groups else count


async def _resolve_selection(db: AsyncSession, payment_ids: list[uuid.UUID]
                              ) -> tuple[list[PaymentRecord], list[rem.PayeeGroup]]:
    records = await rem.resolve_records(db, payment_ids)
    groups = await rem.build_groups(db, records)
    if len(groups) > 1:
        raise HTTPException(
            status_code=400,
            detail="Selection spans more than one payee; send them separately.")
    return records, groups


async def _selection_preview(db: AsyncSession, user: dict,
                              payment_ids: list[uuid.UUID]) -> dict:
    await _authorize(db, user)
    records, groups = await _resolve_selection(db, payment_ids)
    scope_id = rem.selection_scope_id(payment_ids)
    settings_ = await rc.load(db)
    return {
        "enabled": settings_ is not None,
        "reference": _selection_reference(records, groups),
        # A selection has no single natural payment_method the way a batch
        # or a lone payment does; every record in it was, in practice, paid
        # the same way (that's what made them selectable as one advice), so
        # the first record's is representative. Empty selection -> "".
        "payment_method": records[0].payment_method if records else "",
        "groups": await _serialize_groups(
            db, groups, scope_kind=SCOPE_SELECTION, scope_id=scope_id),
    }


async def _selection_send_args(db: AsyncSession, user: dict,
                               body: SelectionSendRequest) -> dict:
    """Selection-scope counterpart of `_send_args` — shared by the
    confirmation preview and the real send for the same reason."""
    await _authorize(db, user)
    advice_date = _advice_date(body.payment_date)
    records, groups = await _resolve_selection(db, body.payment_ids)
    scope_id = rem.selection_scope_id(body.payment_ids)
    sender = await rc.load(db)
    if sender is None:
        raise HTTPException(status_code=409,
                             detail="Remittance email is not configured or is switched off")
    groups, resend_ids = _apply_recipients_filter(groups, body.recipients)
    return dict(scope_kind=SCOPE_SELECTION, scope_id=scope_id, groups=groups,
                reference=_selection_reference(records, groups),
                payment_method=records[0].payment_method if records else "",
                company_name=await _company_name(db), sender=sender,
                resend_ids=resend_ids, payment_date=advice_date)


async def _selection_render(db: AsyncSession, user: dict,
                             body: SelectionSendRequest) -> dict:
    args = await _selection_send_args(db, user, body)
    return {"emails": await rsend.render_groups(db, **args)}


async def _selection_send(db: AsyncSession, user: dict,
                           body: SelectionSendRequest) -> dict:
    args = await _selection_send_args(db, user, body)
    results = await rsend.send_groups(
        db, **args, actor_id=uuid.UUID(str(user["sub"])))
    # See _send's comment above — send_groups already commits per payee.
    return _send_summary(results)


@router.get("/batches/{batch_id}/remittance/preview")
async def preview_batch(batch_id: uuid.UUID, user: CurrentUser,
                         db: AsyncSession = Depends(get_db)):
    return await _preview(db, user, scope_kind=SCOPE_BATCH, scope_id=batch_id)


@router.post("/batches/{batch_id}/remittance/render")
async def render_batch(batch_id: uuid.UUID, user: CurrentUser,
                        body: SendRequest = SendRequest(),
                        db: AsyncSession = Depends(get_db)):
    return await _render(db, user, body, scope_kind=SCOPE_BATCH, scope_id=batch_id)


@router.post("/batches/{batch_id}/remittance/send")
async def send_batch(batch_id: uuid.UUID, user: CurrentUser,
                      body: SendRequest = SendRequest(),
                      db: AsyncSession = Depends(get_db)):
    return await _send(db, user, body, scope_kind=SCOPE_BATCH, scope_id=batch_id)


@router.post("/remittance/selection/preview")
async def preview_selection(body: SelectionRequest, user: CurrentUser,
                             db: AsyncSession = Depends(get_db)):
    return await _selection_preview(db, user, body.payment_ids)


@router.post("/remittance/selection/render")
async def render_selection(body: SelectionSendRequest, user: CurrentUser,
                            db: AsyncSession = Depends(get_db)):
    return await _selection_render(db, user, body)


@router.post("/remittance/selection/send")
async def send_selection(body: SelectionSendRequest, user: CurrentUser,
                          db: AsyncSession = Depends(get_db)):
    return await _selection_send(db, user, body)


@router.get("/{payment_id}/remittance/preview")
async def preview_payment(payment_id: uuid.UUID, user: CurrentUser,
                           db: AsyncSession = Depends(get_db)):
    return await _preview(db, user, scope_kind=SCOPE_PAYMENT, scope_id=payment_id)


@router.post("/{payment_id}/remittance/render")
async def render_payment(payment_id: uuid.UUID, user: CurrentUser,
                          body: SendRequest = SendRequest(),
                          db: AsyncSession = Depends(get_db)):
    return await _render(db, user, body, scope_kind=SCOPE_PAYMENT, scope_id=payment_id)


@router.post("/{payment_id}/remittance/send")
async def send_payment(payment_id: uuid.UUID, user: CurrentUser,
                        body: SendRequest = SendRequest(),
                        db: AsyncSession = Depends(get_db)):
    return await _send(db, user, body, scope_kind=SCOPE_PAYMENT, scope_id=payment_id)
