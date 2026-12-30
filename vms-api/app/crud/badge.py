"""Badge printing CRUD.

`print_badge` is the atomic write that the entire S1-E (Week 5) flow hangs on:

  * First print on a visit → INSERT vms_badge_prints row AND flip the visit
    to `checked_in` (records `actual_arrival`).
  * Subsequent prints → INSERT only. A `reprint_reason` is required by the
    schema; the visit's status is left alone.

Pre-conditions enforced here (in addition to the API-layer scope check):
  * Visit must not be `cancelled`, `checked_out`, or `no_show`.
  * Visit must not be `pending_approval` (S2 approval gate — once the
    approval-api integration lands, that state means the badge can't print
    until dept_manager / quality_manager have signed off).
  * Every visitor on the visit (primary + additional) must be ID verified
    (VMS-CI-005, open item OI-15 — ISS-0449). The visit page already said so;
    the badge page opened by its URL printed anyway.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.plant_time import plant_today, to_plant
from app.models.badge_print import BadgePrint
from app.crud.health_decl import CONTACT_FILLED
from app.models.health_declaration import HealthDeclaration
from app.services import area_rules
from app.models.visit import HealthDeclStatus, Visit, VisitStatus
from app.models.visitor import Visitor


ID_NOT_VERIFIED = 'Tick "ID Verified" for every visitor before printing the badge.'


# Statuses from which a badge CANNOT be printed at all.
_TERMINAL = frozenset({
    VisitStatus.cancelled, VisitStatus.checked_out, VisitStatus.no_show,
})

async def _all_ids_verified(db: AsyncSession, visit: Visit) -> bool:
    """True when every person on the visit has "ID Verified" ticked."""
    wanted: list[uuid.UUID] = []
    for vid in [visit.visitor_id, *(visit.additional_visitor_ids or [])]:
        try:
            wanted.append(uuid.UUID(str(vid)))
        except (ValueError, TypeError):
            continue
    if not wanted:
        return False
    flags = (await db.execute(
        select(Visitor.id, Visitor.id_verified).where(Visitor.id.in_(wanted))
    )).all()
    verified = {row_id for row_id, ok in flags if ok}
    return all(v in verified for v in wanted)


async def is_printable(db: AsyncSession, visit: Visit) -> tuple[bool, str | None]:
    """Returns (allowed, reason). `reason` is set when not allowed."""
    if visit.status in _TERMINAL:
        return False, f"Cannot print badge for a visit in status '{visit.status.value}'"
    if visit.status == VisitStatus.pending_approval:
        return False, "Visit is pending approval — badge cannot print until approved"
    if not await _all_ids_verified(db, visit):
        return False, ID_NOT_VERIFIED
    # PRD §2.2.2 VMS-CI-010: GMP-grade zones require a passing health
    # declaration. `not_required` / null / `failed` all block the print path.
    rules = await area_rules.rules_for(db, visit.access_area)
    if rules is not None and rules.requires_health_declaration:
        if visit.health_decl_status != HealthDeclStatus.passed:
            return False, (
                f"Health declaration required before printing a {rules.name} badge"
            )
        if visit.invitation_id is not None and not await _contact_answers_confirmed_today(db, visit):
            return False, NOT_CONFIRMED_TODAY
    return True, None


NOT_CONFIRMED_TODAY = (
    "The visitor must confirm today, on the check-in page, the health answers "
    "their contact gave before the badge prints."
)


async def _contact_answers_confirmed_today(db: AsyncSession, visit: Visit) -> bool:
    """Invitation visits: a declaration whose answers the invitation's contact
    gave (slice B) counts only once the visitor confirmed it on arrival, on
    the plant's today. A declaration the visitor filed themselves (on the
    check-in page or the visit page) needs no confirmation."""
    decls = (await db.execute(
        select(HealthDeclaration).where(HealthDeclaration.visit_id == visit.id)
    )).scalars().all()
    for d in decls:
        if (d.questionnaire_data or {}).get("filled_by") != CONTACT_FILLED:
            continue
        if d.visitor_confirmed_at is None or to_plant(d.visitor_confirmed_at).date() != plant_today():
            return False
    return True


async def print_badge(
    db: AsyncSession,
    *,
    visit: Visit,
    printed_by: uuid.UUID,
    template_used: str = "standard",
    reprint_reason: str | None = None,
) -> tuple[BadgePrint, bool]:
    """Insert a badge-print row.

    Returns (row, was_first_print). When `was_first_print` is True, the visit
    has been atomically transitioned to `checked_in` and its `actual_arrival`
    set to the same timestamp as `printed_at`.

    Raises 422 if:
      - the visit is in a terminal / pre-approval state, or
      - this is a reprint and `reprint_reason` is missing.
    """
    ok, why = await is_printable(db, visit)
    if not ok:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=why,
        )

    # Detect first-print by checking whether check-in has already happened.
    # `actual_arrival is None` is the canonical "never printed before" signal.
    is_first = visit.actual_arrival is None

    if not is_first and not reprint_reason:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Reprint requires a reason (PRD VMS-LB-008)",
        )

    now = datetime.now(timezone.utc)

    row = BadgePrint(
        visit_id=visit.id,
        printed_by=printed_by,
        # Let server_default handle printed_at on first INSERT, but we want
        # it identical to the visit's actual_arrival for first prints.
        printed_at=now,
        reprint_reason=reprint_reason if not is_first else None,
        template_used=template_used,
    )
    db.add(row)

    if is_first:
        visit.actual_arrival = now
        visit.status = VisitStatus.checked_in

    await db.flush()
    await db.refresh(row)
    return row, is_first


async def list_badge_prints(
    db: AsyncSession, visit_id: uuid.UUID
) -> list[BadgePrint]:
    """Chronological list of badge prints for a visit."""
    rows = (
        await db.execute(
            select(BadgePrint)
            .where(BadgePrint.visit_id == visit_id)
            .order_by(BadgePrint.printed_at)
        )
    ).scalars().all()
    return list(rows)


async def count_badge_prints(db: AsyncSession, visit_id: uuid.UUID) -> int:
    return (
        await db.execute(
            select(func.count(BadgePrint.id)).where(BadgePrint.visit_id == visit_id)
        )
    ).scalar_one()
