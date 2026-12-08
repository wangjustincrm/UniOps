"""CRUD for Purchase Agreement (AGR)."""
import uuid
from datetime import date

from sqlalchemy import and_, func, literal, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.plant_time import plant_now, plant_today
from app.crud import agreement_schedule
from app.crud._list_order import lower_text, sort_clauses
from uniops_numbering import next_number
from app.models.document_counter import DocumentCounter
from app.models.agreement import PurchaseAgreement
from app.schemas.agreement import (
    AgreementCreate,
    AgreementUpdate,
    validate_deposit,
    validate_milestones,
    validate_recurrence,
    validate_validity_window,
)

# 只有 draft 可编辑 —— 一旦进入审批,改额度/有效期/供应商必须重走审批(spec §6)。
EDITABLE_STATUSES = ("draft", "returned")


async def _next_number(db: AsyncSession) -> str:
    ym = plant_now().strftime("%Y%m")
    return await next_number(db, PurchaseAgreement.number, f"AGR-{ym}-", width=4, counter=DocumentCounter)


async def get_by_id(db: AsyncSession, agreement_id: uuid.UUID) -> PurchaseAgreement | None:
    return (await db.execute(
        select(PurchaseAgreement).where(PurchaseAgreement.id == agreement_id)
    )).scalar_one_or_none()


# GET /agreements ?sort= keys → what the Agreements list's column shows
# (whitelist = the SQL-injection boundary; unknown key → 422).
SORTABLE = {
    "number": lower_text(PurchaseAgreement.number),
    "title": lower_text(PurchaseAgreement.title),
    "vendor_name": lower_text(PurchaseAgreement.vendor_name),
    # Labels House Account / Milestone / Recurring sort the same as the codes.
    "agreement_type": PurchaseAgreement.agreement_type,
    "valid_from": PurchaseAgreement.valid_from,
    "valid_to": PurchaseAgreement.valid_to,
    # "Consumed / Not to Exceed": the consumed figure is the cell's headline.
    "consumed_amount": PurchaseAgreement.consumed_amount,
    "status": PurchaseAgreement.status,
}
SORT_TIEBREAK = (PurchaseAgreement.id.asc(),)


async def get_all(
    db: AsyncSession,
    *,
    status: str | None = None,
    vendor_id: uuid.UUID | None = None,
    agreement_type: str | None = None,
    search: str | None = None,
    ids_subq=None,
    page: int = 1,
    page_size: int = 20,
    sort: str | None = None,
    dir: str = "asc",
) -> tuple[list[PurchaseAgreement], int]:
    order = sort_clauses(sort, dir, SORTABLE, SORT_TIEBREAK) or [PurchaseAgreement.created_at.desc()]
    q = select(PurchaseAgreement)
    # Row scope (access_scope.visible_agreement_subquery). None = unrestricted.
    if ids_subq is not None:
        q = q.where(PurchaseAgreement.id.in_(ids_subq))
    if status:
        q = q.where(PurchaseAgreement.status == status)
    if vendor_id:
        q = q.where(PurchaseAgreement.vendor_id == vendor_id)
    if agreement_type:
        q = q.where(PurchaseAgreement.agreement_type == agreement_type)
    if search:
        like = f"%{search}%"
        q = q.where(or_(
            PurchaseAgreement.number.ilike(like),
            PurchaseAgreement.title.ilike(like),
            PurchaseAgreement.vendor_name.ilike(like),
            PurchaseAgreement.vendor_reference.ilike(like),
            PurchaseAgreement.contract_no.ilike(like),
        ))

    total = (await db.execute(
        select(func.count()).select_from(q.subquery())
    )).scalar_one()

    rows = (await db.execute(
        q.order_by(*order)
         .offset((page - 1) * page_size).limit(page_size)
    )).scalars().all()
    return list(rows), total


async def create(
    db: AsyncSession,
    body: AgreementCreate,
    *,
    vendor_name: str,
    created_by: uuid.UUID,
) -> PurchaseAgreement:
    agr = PurchaseAgreement(
        number=await _next_number(db),
        vendor_name=vendor_name,
        created_by=created_by,
        **body.model_dump(exclude={"milestones"}),
    )
    db.add(agr)
    await db.flush()
    # `overdue_after_days` carries server_default="7", meant only for recurring
    # agreements (Task 1's model). SQLAlchemy cannot distinguish "explicit
    # None" from "never set" for a nullable column with a server_default —
    # confirmed empirically that resolving the value to None *before*
    # constructing PurchaseAgreement (e.g.
    # `overdue_after_days=body.overdue_after_days if body.agreement_type ==
    # "recurring" else None` folded into the constructor kwargs) makes no
    # difference: the column is still omitted from the INSERT and the server
    # default still fires, because SQLAlchemy treats "value is None" and
    # "attribute never touched" as the same thing at flush time regardless of
    # when in the code that None was decided. The only way to force a real
    # NULL past a server_default is a genuine UPDATE — server_default never
    # fires on UPDATE, which always sends an explicit bind value — hence the
    # reassignment here happens *after* the initial flush, not folded into
    # the constructor. See tests/test_agreement_update_rules.py for the
    # regression test (reads the row back in a fresh session).
    if body.agreement_type != "recurring":
        agr.overdue_after_days = None
    if body.milestones:
        await agreement_schedule.replace_milestone_rows(db, agr, body.milestones)
    await db.commit()
    await db.refresh(agr)
    return agr


async def update(
    db: AsyncSession, agr: PurchaseAgreement, body: AgreementUpdate
) -> PurchaseAgreement:
    previous_owner_id = agr.owner_id
    for field, value in body.model_dump(exclude_unset=True, exclude={"milestones"}).items():
        setattr(agr, field, value)

    # Re-run AgreementCreate's coherence rules against the MERGED state. A
    # schema-level validator on AgreementUpdate can't do this: PATCH is
    # partial and usually doesn't carry agreement_type/valid_from/valid_to/
    # not_to_exceed, so a validator that only sees the patch body has nothing
    # to judge those fields against — a client could otherwise PATCH a clean
    # agreement into a state create() would have rejected (task-3 review
    # Finding 1: quarterly with no anchor_month, weekly day > 7, a validity
    # window blown past the row cap, amount_pct stages with no ceiling; and
    # Finding 3 of the re-review: valid_to pushed before valid_from). Raises
    # plain ValueError, which the endpoint maps to 409.
    validate_validity_window(valid_from=agr.valid_from, valid_to=agr.valid_to)
    validate_deposit(agreement_type=agr.agreement_type, deposit_amount=agr.deposit_amount)
    validate_recurrence(
        agreement_type=agr.agreement_type,
        recurring_type=agr.recurring_type,
        expected_invoice_day=agr.expected_invoice_day,
        anchor_month=agr.anchor_month,
        active_months=agr.active_months,
        expected_amount_per_period=agr.expected_amount_per_period,
        tolerance_pct=agr.tolerance_pct,
        overdue_after_days=agr.overdue_after_days,
        valid_from=agr.valid_from,
        valid_to=agr.valid_to,
        schedule_start_date=agr.schedule_start_date,
    )

    # None = leave the stage rows alone; [] = clear them. Only a body that
    # actually carries the key (exclude_unset would drop an absent one, but
    # milestones defaults to None on AgreementUpdate so "not set" and
    # "explicitly None" already coincide) triggers a replace.
    if body.milestones is not None:
        validate_milestones(
            agreement_type=agr.agreement_type,
            milestones=body.milestones,
            not_to_exceed=agr.not_to_exceed,
        )
        await agreement_schedule.replace_milestone_rows(db, agr, body.milestones)

    # A live agreement's open confirm tasks have to follow its owner — see
    # agreement_schedule.reassign_open_confirm_tasks. Normally a no-op on this
    # path (EDITABLE_STATUSES is draft/returned, and no period is claimed before
    # an agreement goes active, so there is usually nothing open to move); the
    # Data Maintenance edit path is the one that reaches a live agreement.
    # Wired here too so the two write paths cannot drift apart.
    if agr.owner_id != previous_owner_id:
        await agreement_schedule.reassign_open_confirm_tasks(db, agr)
        from app.crud import attach_receipts_task
        await attach_receipts_task.reassign_for_agreement(db, agr)
    await db.commit()
    await db.refresh(agr)
    return agr


def _admissible_predicate(today: date):
    """The ONE place agreement admission is expressed: the agreement has been
    approved (status "active", or "expired") AND today is still inside
    `valid_to + grace_days`. Postgres `date - date` is an integer day count,
    so `(today - valid_to) <= grace_days` needs no interval construction.

    ⚠️ 有效期是在这里生效的,不靠任何后台任务。 The date test deliberately
    applies to "active" too, not just "expired". Since 2026-11-18 the daily
    sweep tasks/agreement_overdue.py::expire_lapsed_agreements moves "active"
    to "expired" once valid_to has passed (and back if valid_to is extended),
    but that status is for display and list filters only: it runs once a day,
    so between valid_to and the next sweep an agreement past its end still
    reads "active" — admission must not depend on it. An earlier form of this
    predicate admitted `status == "active"` unconditionally, which meant
    valid_to and grace_days had no effect on anything: approving an agreement
    produced a permanently open authorisation. With the NTE ceiling being
    warn-only by explicit user decision (spec §7 control #2), that left the
    feature with no enforced limit at all — exactly the "permanently open PO"
    it exists to replace, while the spec rates validity a *strong* control
    (§5.1, §7 control #3). Folding the comparison in here enforces the window
    on every read path with no background job to deploy, monitor or backfill.

    The "expired" arm is what lets that sweeper mark agreements expired
    without changing admission semantics — an expired agreement still takes
    its trailing invoices until valid_to + grace_days. Statuses that
    are not approvals of spend (draft / in_review / closed / cancelled) stay
    out regardless of dates.

    The grace window exists because a period's statement always arrives after
    the period closes — an agreement expiring 8/31 still has to absorb the
    invoice that lands 9/3 (spec §5.1, E7).

    `valid_from` is intentionally NOT part of the test: 1A exists to clear a
    backlog of already-issued invoices against a back-dated agreement, and the
    approval chain — not the calendar — is what authorises the start.

    Returns a SQLAlchemy ColumnElement, not a Python bool — used directly in
    `candidates_for_vendor`'s multi-row WHERE below AND by `is_admissible`'s
    single-row check, so there is exactly one copy of this rule (code review
    I-3 follow-through: an earlier round had two independent copies — this
    SQL clause and a Python if/elif in is_admissible — that happened to agree
    but had no structural reason to stay in sync). crud/invoice.py's agreement
    match branch calls is_admissible() for the same reason.
    """
    return and_(
        PurchaseAgreement.status.in_(("active", "expired")),
        (literal(today) - PurchaseAgreement.valid_to) <= PurchaseAgreement.grace_days,
    )


async def is_admissible(
    db: AsyncSession, agr: PurchaseAgreement, on_date: date | None = None
) -> bool:
    """Whether NEW spend may be raised against `agr` right now — an invoice
    match, or a Payment Application (Task 7). A targeted single-row query on
    the primary key evaluating `_admissible_predicate`, not a Python
    re-implementation of it — `agr` may be a caller's already-loaded (and
    potentially stale) copy; re-reading through the SAME predicate the list
    query uses is the whole point of factoring it out.
    """
    today = on_date or plant_today()
    row = (await db.execute(
        select(PurchaseAgreement.id).where(
            PurchaseAgreement.id == agr.id,
            _admissible_predicate(today),
        )
    )).scalar_one_or_none()
    return row is not None


async def candidates_for_vendor(
    db: AsyncSession, vendor_id: uuid.UUID, on_date: date | None = None
) -> list[PurchaseAgreement]:
    """Agreements an invoice from this vendor may be matched against —
    admission per `_admissible_predicate` (spec §5.1)."""
    today = on_date or plant_today()
    q = select(PurchaseAgreement).where(
        PurchaseAgreement.vendor_id == vendor_id,
        # A deposit agreement takes no invoices — its one payment is the
        # deposit PA, raised on its attachments (user decision 2026-11-17).
        PurchaseAgreement.agreement_type != "deposit",
        _admissible_predicate(today),
    ).order_by(PurchaseAgreement.number)
    return list((await db.execute(q)).scalars().all())


async def get_approval_events(db: AsyncSession, agreement_id: uuid.UUID):
    """The agreement's approval trail with actor names resolved.

    Same shape and same outer join as pr.get_approval_events — the timeline
    component is shared, so the payload must be too. document_type is "agr",
    which is what approval-api's engine writes for this document (verified
    against the events an approved agreement actually carries: submit at
    step 0, then one approve per step).
    """
    from app.models.approval import ApprovalEvent
    from app.models.user import User
    from app.schemas.pr import ApprovalEventResponse

    result = await db.execute(
        select(ApprovalEvent, User.full_name)
        .outerjoin(User, User.id == ApprovalEvent.actor_id)
        .where(ApprovalEvent.document_type == "agr",
               ApprovalEvent.document_id == agreement_id)
        .order_by(ApprovalEvent.created_at)
    )
    return [
        ApprovalEventResponse(
            **{c: getattr(ev, c) for c in ApprovalEventResponse.model_fields if c != "actor_name"},
            actor_name=full_name,
        )
        for ev, full_name in result.all()
    ]


# Non-approval actions written to the same trail, so Agreement Detail's Audit
# History lists them (ISS-0276). The engine and the timelines read only
# submit / approve / return / reject / cancel / recall, so these change no
# approval state. Kept to deposit agreements: their attachments are the
# deposit PA's only evidence (AGR-090 / AGR-092).
DEPOSIT_EVENT_ATTACHMENT_ADDED = "attachment_added"
DEPOSIT_EVENT_ATTACHMENT_REMOVED = "attachment_removed"
DEPOSIT_EVENT_PA_CREATED = "deposit_pa_created"


async def record_deposit_event(
    db: AsyncSession, agr: PurchaseAgreement, action: str, user: dict, comment: str | None,
) -> None:
    """One Audit History row on a deposit agreement; no-op on other types."""
    if agr.agreement_type != "deposit":
        return
    from app.models.approval import ApprovalEvent

    db.add(ApprovalEvent(
        document_type="agr",
        document_id=agr.id,
        document_number=agr.number,
        step_idx=0,
        action=action,
        actor_id=uuid.UUID(user["sub"]),
        actor_role=user.get("role") or "",
        comment=comment,
    ))
