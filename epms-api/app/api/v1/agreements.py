"""Purchase Agreement endpoints."""
import logging
import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select

from app.core.access_scope import _effective_role_codes, build_scope, is_agreement_visible
from app.core.authz import require_permission
from app.core.deps import BearerToken, CurrentUserPayload, SessionDep
from app.crud import agreement as agr_crud
from app.crud._list_order import sort_clauses
from app.crud.current_step import enrich_current_step
from app.crud import agreement_schedule as agr_sched_crud
from app.crud import vendor as vendor_crud
from app.models.agreement import PurchaseAgreement
from app.models.agreement_schedule import AgreementPaymentSchedule
from app.models.invoice import Invoice
from app.models.task import Task
from app.schemas.agreement import (
    AgreementActionRequest,
    AgreementCreate,
    AgreementListResponse,
    AgreementResponse,
    AgreementUpdate,
    ScheduleListResponse,
    ScheduleRowInvoice,
    ScheduleRowResponse,
)
from app.schemas.pr import ApprovalEventResponse
from app.services.approval_client import delegate_action
from app.services.budget_client import ensure_known_budget_code
from app.services.submit_rules import assert_creator_submits

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/agreements", tags=["purchase-agreements"])

AgrReadDep = Annotated[dict, Depends(require_permission("epms.agreement.read"))]
AgrWriteDep = Annotated[dict, Depends(require_permission("epms.agreement.write"))]


@router.get("", response_model=AgreementListResponse)
async def list_agreements(
    db: SessionDep,
    user: AgrReadDep,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    vendor_id: uuid.UUID | None = Query(default=None),
    agreement_type: str | None = Query(default=None),
    search: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, le=200),
    sort: str | None = Query(default=None),
    dir: Literal["asc", "desc"] = Query(default="asc"),
):
    sort_clauses(sort, dir, agr_crud.SORTABLE, ())   # unknown key → 422, before any work
    scope = await build_scope(db, user)
    items, total = await agr_crud.get_all(
        db, status=status_filter, vendor_id=vendor_id,
        agreement_type=agreement_type, search=search,
        ids_subq=scope["agr_subq"],
        page=page, page_size=page_size, sort=sort, dir=dir,
    )
    return {"items": items, "total": total}


@router.post("", response_model=AgreementResponse, status_code=status.HTTP_201_CREATED)
async def create_agreement(
    body: AgreementCreate, db: SessionDep, user: AgrWriteDep, token: BearerToken,
):
    vendor = await vendor_crud.get_by_id(db, body.vendor_id)
    if vendor is None:
        raise HTTPException(status_code=404, detail="Vendor not found")
    await ensure_known_budget_code(token, body.budget_code)
    return await agr_crud.create(
        db, body, vendor_name=vendor.name, created_by=uuid.UUID(user["sub"]),
    )


async def _visible_agreement_or_404(
    db, user: dict, agreement_id: uuid.UUID
) -> PurchaseAgreement:
    """Fetch an agreement the caller is actually entitled to, or 404.

    404 rather than 403, matching how every other document in this service
    answers an out-of-scope id (get_invoice, get_pa): the existence of an
    agreement is itself information.

    The permission gate (epms.agreement.read) says WHETHER this caller works
    with agreements at all; this says WHICH ones. Before this existed there was
    only the first half, and `requester` holds both epms.agreement.read and
    epms.agreement.write in the default matrix — so any requester could open,
    edit, and raise payments against every agreement in the company, related to
    them or not.
    """
    agr = await agr_crud.get_by_id(db, agreement_id)
    if agr is None:
        raise HTTPException(status_code=404, detail="Agreement not found")
    scope = await build_scope(db, user)
    if not await is_agreement_visible(db, agreement_id, scope):
        raise HTTPException(status_code=404, detail="Agreement not found")
    return agr


@router.get("/{agreement_id}", response_model=AgreementResponse)
async def get_agreement(agreement_id: uuid.UUID, db: SessionDep, user: AgrReadDep, token: BearerToken):
    agr = await _visible_agreement_or_404(db, user, agreement_id)
    # Who the current approval step is waiting on — see get_pr (ISS-0085).
    await enrich_current_step(db, "agr", [agr], token)
    return agr


@router.get("/{agreement_id}/events", response_model=list[ApprovalEventResponse])
async def agreement_approval_events(
    agreement_id: uuid.UUID, db: SessionDep, user: AgrReadDep
):
    """The approval trail, actor names resolved — same contract as
    GET /pr/{id}/events. The detail page's timeline rendered role labels with
    no names because this endpoint did not exist, so the page had nothing to
    render them from."""
    await _visible_agreement_or_404(db, user, agreement_id)
    return await agr_crud.get_approval_events(db, agreement_id)


@router.patch("/{agreement_id}", response_model=AgreementResponse)
async def update_agreement(
    agreement_id: uuid.UUID, body: AgreementUpdate, db: SessionDep, user: AgrWriteDep,
    token: BearerToken,
):
    agr = await _visible_agreement_or_404(db, user, agreement_id)
    if agr.status not in agr_crud.EDITABLE_STATUSES:
        raise HTTPException(
            status_code=409,
            detail=f"Agreement is {agr.status}; only a draft agreement can be edited. "
                   "Changing terms after approval requires a new approval round.",
        )
    # Partial payload: None means "not sent".
    if body.budget_code is not None:
        await ensure_known_budget_code(token, body.budget_code)
    try:
        return await agr_crud.update(db, agr, body)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


async def on_agreement_active(db, agr) -> None:
    """What EPMS does once an agreement is approved and active: generate its
    payment schedule. Called by the approve action, and by an Approval
    Workflows save that left an agreement with every step of its new chain
    already given (approval-api approves it in the realignment)."""
    # 排期在这里生成,不在 approval-api 的 _post_approve_agr —— 那样 approval-api
    # 就得镜像 agreement_payment_schedule,为一个纯 EPMS 概念增加跨服务耦合点。
    # 状态机归 approval-api,排期归 EPMS。
    try:
        await agr_sched_crud.ensure_period_rows(db, agr)
        await db.commit()
        await db.refresh(agr)
    except ValueError:
        # build_period_rows 理论上不会在这里炸 —— validate_recurrence 在
        # create/update 时已经用同样的入参跑过一次,一份存进库的协议不该
        # 再产出无法生成排期的周期参数。但万一它还是炸了:此时审批已经在
        # approval-api 落地(状态已 active、审批任务已关闭),把 500 扔回
        # 前端只会让调用方误以为审批本身失败了,而它没有。所以这里既不
        # 重新抛出,也不静默吞掉——记一条 error 日志留痕,并且额外发一条
        # admin alert(照抄 gr.py 里 GR 自动完成成异常态时的同一套模式):
        # 一份 active 却没有排期行的循环协议,在所有 UI 上都不可见,而且
        # 永远不会有发票能自动认领到它,光靠日志没人会盯着看。
        logger.error(
            "ensure_period_rows failed for agreement %s (id=%s) after "
            "approval was already recorded as active; schedule not "
            "generated, needs manual resync",
            agr.number, agr.id, exc_info=True,
        )
        from app.services import notification as notification_service
        notification_service.fire_and_forget_admin_alert(
            f"[EPMS] Agreement {agr.number} is active with no payment schedule",
            (
                f"Recurring agreement <b>{agr.number}</b> was just approved and is now "
                f"<b>active</b>, but its payment schedule could not be generated "
                f"(its recurring cycle settings are invalid). No schedule rows exist, "
                f"so it will not show a schedule on any screen and no invoice will ever "
                f"auto-claim against it.\n\n"
                f"Please correct the agreement's cycle settings (recurring type / "
                f"expected invoice day / anchor month) and trigger a resync to "
                f"regenerate the schedule."
            ),
        )


@router.post("/{agreement_id}/action", response_model=AgreementResponse)
async def agreement_action(
    agreement_id: uuid.UUID,
    body: AgreementActionRequest,
    db: SessionDep,
    user: CurrentUserPayload,
    token: BearerToken,
):
    # Gated by the open approval task, not by epms.agreement.write — approval
    # authority comes from the approval engine, mirroring po.py::po_action.
    agr = await _visible_agreement_or_404(db, user, agreement_id)
    # Only the creator or a System Admin submits — not the Owner or another
    # editor (§3.3.3; ISS-0228). Checked before the field gates below, so a
    # non-creator is told this first rather than asked to fix fields.
    if body.action == "submit":
        assert_creator_submits(agr.created_by, user, "agreement")
    # Owner is mandatory from the moment an agreement leaves draft. It is the
    # first thing _confirm_assignee (crud/agreement_schedule.py) looks at when
    # it has to decide who confirms a period; with no owner it falls back to
    # the department's manager, and with neither it creates a task nobody but
    # system_admin can see — which is how a live agreement ends up with a
    # period only an admin can confirm. Enforced HERE, on the submit action,
    # rather than on AgreementCreate: the create schema is shared with the
    # "Save as draft" path, and a draft is allowed to be incomplete. This is
    # also the only gate that survives a caller who skips the UI, since
    # owner_id can no longer be edited once the agreement leaves
    # EDITABLE_STATUSES.
    if body.action == "submit" and agr.owner_id is None:
        raise HTTPException(
            status_code=422,
            detail="Set an Owner before submitting this agreement for approval — "
                   "the owner is the person asked to confirm each period's service "
                   "before its invoice can be paid, and the owner cannot be changed "
                   "once the agreement is approved.",
        )
    # Whole-branch review finding: validate_milestones never checks emptiness
    # (recurring is protected the same way by validate_recurrence's own
    # coherence rule), so a milestone agreement could be submitted and
    # approved with zero stages. Once active, EDITABLE_STATUSES locks out any
    # further stage edits, and claim_milestone always requires a schedule_id
    # — so a milestone agreement with no rows can never be matched by any
    # invoice, forever. Block it here, at the one place that can still be
    # fixed (add a stage, then submit again).
    if body.action == "submit" and agr.agreement_type == "milestone":
        has_stage = (await db.execute(
            select(AgreementPaymentSchedule.id).where(
                AgreementPaymentSchedule.agreement_id == agr.id,
                AgreementPaymentSchedule.schedule_type == "milestone",
            ).limit(1)
        )).first()
        if has_stage is None:
            raise HTTPException(
                status_code=422,
                detail="Add at least one milestone stage before submitting this "
                       "agreement for approval — once approved and active, no stage "
                       "can be added, and no invoice will ever be matchable to it.",
            )
    # OneTime (Deposit): the attachments are the deposit PA's only evidence
    # (pa.py _apply_deposit_pa_rules), so an agreement without one must not be
    # approved only to be stopped at Create Deposit PA — found in DEV1 testing
    # 2026-11-17 (AGR-202611-0001 went all the way through with none).
    if body.action == "submit" and agr.agreement_type == "deposit":
        from app.models.agreement_attachment import AgreementAttachment
        has_att = (await db.execute(
            select(AgreementAttachment.id)
            .where(AgreementAttachment.agreement_id == agr.id).limit(1)
        )).first()
        if has_att is None:
            raise HTTPException(
                status_code=422,
                detail="Upload the signed agreement (or the deposit request) under "
                       "Attachments before submitting — it is the only evidence the "
                       "deposit PA is paid on.",
            )
    try:
        await delegate_action("agr", str(agreement_id), body.action, body.comment, token,
                              expected_step=body.expected_step)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    await db.refresh(agr)
    if agr.status == "active":
        await on_agreement_active(db, agr)
    return agr


@router.get("/{agreement_id}/schedule", response_model=ScheduleListResponse)
async def list_schedule(agreement_id: uuid.UUID, db: SessionDep, user: AgrReadDep):
    agr = await _visible_agreement_or_404(db, user, agreement_id)
    rows = await agr_sched_crud.list_rows(db, agreement_id)
    # 一期多票:按 invoice.schedule_id 一次查齐,别逐行查。
    by_row: dict[uuid.UUID, list[Invoice]] = {}
    if rows:
        invs = (await db.execute(
            select(Invoice).where(Invoice.schedule_id.in_([r.id for r in rows]))
            .order_by(Invoice.invoice_date, Invoice.created_at)
        )).scalars().all()
        for inv in invs:
            by_row.setdefault(inv.schedule_id, []).append(inv)
    items = []
    for r in rows:
        item = ScheduleRowResponse.model_validate(r)
        item.invoices = [ScheduleRowInvoice.model_validate(i) for i in by_row.get(r.id, [])]
        items.append(item)
    return {"items": items}


@router.post("/{agreement_id}/schedule/{row_id}/confirm", response_model=ScheduleRowResponse)
async def confirm_schedule_period(
    agreement_id: uuid.UUID, row_id: uuid.UUID, db: SessionDep, user: CurrentUserPayload
):
    # Owner ruling (Task 7 fix round #2): every other task-driven action in
    # this codebase (POST /tasks/{id}/complete, POST /gr/{id}/action, ...)
    # trusts that holding the task IS the authorization and doesn't re-check
    # the actor. This endpoint deliberately does NOT follow that convention:
    # recurring agreements skip goods receipt entirely, so this confirmation
    # is the ONLY human checkpoint before an invoice pays itself. If anyone
    # authenticated could click it, the control would be decorative — and it
    # would make create_confirm_task's "no resolvable assignee" system_admin
    # fallback unauditable, since an admin would have no way to tell whether
    # the circuit actually worked. Do not "harmonise" this back to match the
    # sibling endpoints; it is intentionally stricter.
    # NOT routed through _visible_agreement_or_404: holding the task IS the
    # authorization here, and a confirm_period task is routinely broadcast to a
    # role whose holder sits outside the agreement's own department. The actor
    # check below is stricter than the row scope, not weaker — see the note
    # above. (The row scope does grant that holder read access to the
    # agreement, via the open-task branch in visible_agreement_subquery, so
    # they can open the page the task points at.)
    agr = await agr_crud.get_by_id(db, agreement_id)
    if agr is None:
        raise HTTPException(status_code=404, detail="Agreement not found")
    row = (await db.execute(
        select(AgreementPaymentSchedule).where(AgreementPaymentSchedule.id == row_id)
    )).scalar_one_or_none()
    if row is None or row.agreement_id != agr.id:
        raise HTTPException(status_code=404, detail="Schedule row not found")

    caller_id = uuid.UUID(user["sub"])
    caller_role = user.get("role", "")
    if caller_role != "system_admin":
        # The row exists — 403, not 404: the caller just isn't the one who
        # may confirm it. Matched on document_id + document_number the same
        # way confirm_period() completes the task, so a caller holding some
        # OTHER period's task for this same agreement is refused too.
        # .scalars().all() + take the first — NOT .scalar_one_or_none(), which
        # 500s (MultipleResultsFound) the instant a duplicate open task exists
        # for the same agreement+period (code review finding, Task 4b: a
        # release-then-reclaim cycle used to leave the ORIGINAL task open,
        # so a later re-claim's create_confirm_task adds a second one with
        # the same document_number). crud.confirm_period already tolerates
        # duplicates this way; the two layers must agree.
        open_tasks = (await db.execute(
            select(Task).where(
                Task.document_type == "agr", Task.document_id == agr.id,
                Task.type == "confirm_period",
                Task.document_number == f"{agr.number} · {row.period_label}",
                Task.is_completed.is_(False),
            )
        )).scalars().all()
        task = open_tasks[0] if open_tasks else None
        if task is None:
            raise HTTPException(
                status_code=403,
                detail=f"There is no open confirmation task for {row.period_label} "
                       "to act on.")
        # Reuses the same base-role ∪ user_roles-grant union _confirm_assignee
        # resolves dept_manager through — "holds the task" must mean the same
        # thing on both sides (who gets assigned vs who may act), or a
        # grant-only dept_manager could be assigned the task and then be
        # unable to complete it.
        #
        # Whole-branch review finding (Phase 1B): the OR used to admit ANYONE
        # sharing the assignee's role, even for a task assigned to a SPECIFIC
        # person. _confirm_assignee stores the owner's own base role as
        # assigned_role when owner_id resolves (test_owner_assignee_...), so a
        # person-assigned task carries assigned_user_id=<owner> AND
        # assigned_role=<owner's base role> — and the old OR let every other
        # holder of that base role in the company confirm it. The role arm is
        # only meaningful for a genuine role-broadcast task (assigned_user_id
        # IS NULL, assigned_role='dept_manager' — see
        # test_confirm_endpoint_allows_a_user_who_holds_the_assigned_role_via_grant);
        # a task with a specific assignee must be gated on that assignee alone.
        effective_roles = await _effective_role_codes(db, caller_role, caller_id)
        holds_it = (
            task.assigned_user_id == caller_id if task.assigned_user_id is not None
            else task.assigned_role in effective_roles
        )
        if not holds_it:
            raise HTTPException(
                status_code=403,
                detail=f"Only the person assigned to confirm {row.period_label} "
                       f"(role: {task.assigned_role}) may confirm it.")

    try:
        row = await agr_sched_crud.confirm_period(db, agr, row_id, caller_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    await db.commit()
    await db.refresh(row)
    return row
