"""Expense claim endpoints — EXP / MIL / TRV / CFM (OA module)."""
import logging
import re
import uuid
from typing import Annotated, Literal

import sqlalchemy as sa
from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel

from app.core.deps import BearerTokenDep, CurrentUserDep, SessionDep, UserOrEpmsServiceDep
from app.crud import expense as expense_crud
from app.schemas.expense import (
    ApprovalEventResponse,
    CfmFieldValue,
    ExpenseActionRequest,
    ExpenseClaimCreate,
    ExpenseClaimListItem,
    ExpenseClaimListResponse,
    ExpenseClaimResponse,
    ExpenseClaimUpdate,
    PaymentRecordRequest,
)
from app.services.approval_client import delegate_action
from app.services.attachment_helper import delete_from_file_server
from app.services import claim_pdf, finance_client

router = APIRouter(prefix="/expenses", tags=["expenses"])

logger = logging.getLogger(__name__)

# Roles that may VIEW payment-stage documents / OA payment attachments (kept for
# my_actions inbox logic, list visibility, and invoice-attachment read/delete).
# Intentionally fixed — payment authority is a hardcoded financial-role set,
# not part of the configurable approval workflow (unlike the step→role
# lookups in my_actions below, which are derived from workflow_defs).
#
# NOTE this is a VISIBILITY set, not the payment-execution gate — it still
# includes ap_clerk (2026-08-13: AP Clerk keeps read access to payment-stage
# docs/attachments after payment_officer took over execution; see finance-api's
# _FINANCE_ROLES in app/core/deps.py, which is the same split). Do not remove
# ap_clerk from here to "match" the pay gate below — that silently blinds AP.
_CAN_PAY = {"finance_bp", "finance_manager", "ap_clerk", "payment_officer", "system_admin"}

# Who may actually EXECUTE the pay action — mirrors finance-api's authoritative
# gate (_PAY_ROLES / _PAY_ROLES_ASSIGNED in app/crud/payment_execute.py) so this
# service's can_pay flag never grants a button finance-api's endpoint will 403,
# nor hides one that endpoint would allow. ap_clerk is deliberately NOT in this
# set — payment execution moved to payment_officer; system_admin is deliberately
# primary-role-only (this codebase's convention, see budget_scope.py's
# FULL_ACCESS_PRIMARY vs FULL_ACCESS_ASSIGNED).
_PAY_PRIMARY = {"payment_officer", "finance_manager", "finance_bp", "system_admin"}
_PAY_ASSIGNED = _PAY_PRIMARY - {"system_admin"}


def _action_key(claim_type: str) -> str:
    """Map claim_type to approval-api action key."""
    ct = claim_type.upper()
    mapping = {"EXP": "exp", "MIL": "mil", "TRV": "trv", "TRA": "tra"}
    if ct in mapping:
        return mapping[ct]
    if ct.startswith("CFM"):
        # e.g. "CFM_TRAVEL" → "cfm_travel" for per-form workflow override
        code = ct.replace("CFM", "cfm", 1).lower()
        return code
    return "cfm"  # fallback


# Base workflow action key (for participation/step lookup in company_config.workflow_defs).
_BASE_WF_KEY = {"EXP": "exp", "MIL": "mil", "TRV": "trv", "TRA": "tra"}


def _workflow_key(claim_type: str) -> str:
    ct = claim_type.upper()
    if ct.startswith("CFM"):
        return "cfm"
    return _BASE_WF_KEY.get(ct, "cfm")


async def _get_company_config(db):
    from sqlalchemy import select as sa_select
    from app.models.company_config_mirror import EpmsCompanyConfig
    return (await db.execute(sa_select(EpmsCompanyConfig).limit(1))).scalar_one_or_none()


async def _get_workflow_defs(db) -> dict:
    """Read action_key → steps[] from the EPMS company_config mirror (best-effort)."""
    cfg = await _get_company_config(db)
    return (cfg.workflow_defs or {}) if cfg else {}


async def claim_workflow_steps(db, claim_type: str, token: str | None = None) -> list[dict]:
    """The approval chain of a claim type (OA.md §7.6): the stored one, as
    before; when none is stored, the engine's built-in default, asked of
    approval-api — the engine runs that chain then, so the Approval Status card
    and the PDF must show it too (ISS-0420). Without a token, or when
    approval-api cannot answer: no steps, as before."""
    from app.services import approval_client

    wf = await _get_workflow_defs(db)
    steps = wf.get(_action_key(claim_type)) or wf.get(_workflow_key(claim_type)) or []
    if steps or not token:
        return steps
    return await approval_client.effective_workflow(_action_key(claim_type), token)


async def _user_role_codes(db, user_id: uuid.UUID, base_role: str) -> set[str]:
    """PRIMARY role + ADDITIONAL roles from identity's user_roles.

    Delegates to core.authz_matrix so there is ONE definition of "which roles
    does this user hold" in the service. The three local copies this replaced
    all read user_roles bare, without joining role_defs — so a role an admin
    had DEACTIVATED still granted OA approval rights and visibility to everyone
    holding it, while the matrix helper (used by invoice_attachments) correctly
    ignored it. Same table, two answers.
    """
    from app.core.authz_matrix import user_role_codes
    return await user_role_codes(db, user_id, base_role)


async def _approver_role_codes(db, user_id: uuid.UUID, base_role: str) -> set[str]:
    """The roles whose role-pool APPROVAL tasks are this user's.

    Only users granted Finance BP as an additional role approve as Finance BP
    (PORTAL.md 4.2); the engine refuses a primary-only one, so they get no
    approval task and no Approve button (ISS-0391). Payment work, which the
    primary role does carry, does not come through here.
    """
    codes = await _user_role_codes(db, user_id, base_role)
    if base_role == "finance_bp" and "finance_bp" not in await _user_role_codes(db, user_id, ""):
        codes = codes - {"finance_bp"}
    return codes


# `tasks` is shared by every service in the platform, keyed by document_type.
# These are the ones OA owns: the expense claim types, plus the per-form custom
# ones, which approval-api names `cfm_<code>`.
# A trailing % is matched with LIKE — approval-api names a custom form's
# document_type `cfm_<code>`, one per form.
OA_CLAIM_DOC_TYPES = ("exp", "mil", "trv", "tra", "cfm%")

# What OA's own Payment Application used, kept for the retired Direct PA's
# read paths (pa.py). `pa` is EPMS's; `pa_dir` was OA's.
PA_DOC_TYPES = ("pa", "pa_dir")


async def approvable_document_ids(
    db, user_id: uuid.UUID, role: str, doc_types: tuple[str, ...] | None = None,
) -> set[uuid.UUID]:
    """Documents this user currently has an OPEN approve task on.

    The one definition of "is this mine to approve", used by the task inbox
    (my_actions), the OA task list (tasks.py) and the list endpoints below.
    It had been reimplemented three times, and the copies drifted — which is
    how the OA task list ended up with no department scope, no role union and
    no delegation months after my_actions had all three.

    Resolves the same way `_can_act_on_claim` does, so "it is in my list" and
    "the Approve button works" cannot disagree:
      * a task pinned to me;
      * a broadcast task (no assignee) whose role is in my role union, with
        `gm_or_opm` satisfied by holding either post;
      * the same two for anyone who has named me their stand-in today.

    `doc_types` scopes the answer to one service's documents. Callers should
    always pass it: `tasks` holds every service's work — on this data, PR, PO,
    PA and agreement tasks outnumber OA's by roughly two hundred to one — and
    an unscoped call drags all of an approver's EPMS work into Python only to
    discard it against a table of expense claims. A prefix entry (OA's
    `cfm_<code>` forms) is matched with LIKE.
    """
    from sqlalchemy import and_, func, or_, select
    from app.core.delegation import active_delegator_ids, delegated_broadcast_roles
    from app.models.task_mirror import TaskMirror as TM

    roles = await _approver_role_codes(db, user_id, role)
    assigned_roles = {r.lower() for r in roles}
    if "gm" in assigned_roles or "opm" in assigned_roles:
        assigned_roles.add("gm_or_opm")

    delegator_ids = await active_delegator_ids(db, user_id)
    deleg_roles = {r.lower() for r in await delegated_broadcast_roles(db, delegator_ids)}
    if "gm" in deleg_roles or "opm" in deleg_roles:
        deleg_roles.add("gm_or_opm")

    arms = [
        TM.assigned_user_id == user_id,
        and_(TM.assigned_user_id.is_(None), func.lower(TM.assigned_role).in_(assigned_roles)),
    ]
    if delegator_ids:
        arms.append(TM.assigned_user_id.in_(delegator_ids))
        if deleg_roles:
            arms.append(and_(TM.assigned_user_id.is_(None),
                             func.lower(TM.assigned_role).in_(deleg_roles)))

    from app.models.expense import ExpenseClaim as EC
    q = select(TM.document_id).where(
        TM.is_completed.is_(False),
        TM.type.like("approve_%"),
        or_(*arms),
        # Never the caller's own claim: the claimant cannot decide it (the
        # Approve button and the action endpoint refuse it, OA.md §10.2), so it
        # is no approval work for them in any list — the Portal inbox listed a
        # Finance BP claimant's own claims under Finance review (ISS-0451).
        TM.document_id.not_in(select(EC.id).where(EC.employee_id == user_id)),
    )
    if doc_types:
        exact = [d for d in doc_types if not d.endswith("%")]
        scope = [TM.document_type.like(d) for d in doc_types if d.endswith("%")]
        if exact:
            scope.append(TM.document_type.in_(exact))
        q = q.where(or_(*scope))
    return set((await db.execute(q)).scalars().all())


async def holds_payment_role(db, user_id: uuid.UUID, role: str) -> bool:
    """Does this user hold ANY payment-stage role, primary or assigned?

    `_CAN_PAY` used to be tested against the JWT's primary role alone in the
    list and detail gates, while the task list tested the full union. Payment
    roles here are usually assignments rather than primary roles, so the two
    disagreed for exactly the people who do the paying: a "Record Payment" card
    appeared in their inbox and the claim behind it answered 403. Seeing a row
    you cannot open is the failure the task-list fix was meant to end — this is
    the same failure one click further on.
    """
    if role in _CAN_PAY:
        return True
    return bool(await _user_role_codes(db, user_id, role) & _CAN_PAY)


def acted_on_documents(user_id: uuid.UUID):
    """Documents this user has personally acted on — as a SUBQUERY, not a set.

    The other half of "an approver sees what they approve": once they approve
    something the task closes, and without this the document would drop out of
    their list the moment they touched it.

    Deliberately NOT materialised. approval_events is one of the largest tables
    here — ~82k rows, and a long-serving department manager already accounts
    for over 15k of them. Pulling those ids into Python and passing them to
    `.in_()` sends one bind parameter per row: needless work on every list
    render today, and a hard failure later, since the wire protocol caps a
    statement at 32,767 parameters. Postgres evaluates this as a semi-join and
    sends nothing over the wire.
    """
    from sqlalchemy import select
    from app.models.approval_event_mirror import ApprovalEventMirror as AEM
    return select(AEM.document_id).where(AEM.actor_id == user_id)


async def _can_act_on_claim(db, claim, user_id: uuid.UUID, role: str | None = None) -> bool:
    """Authoritative check: is the user the assigned approver for the claim's current
    open step? Reads the shared `tasks` table (written by approval-api) and resolves
    role-based tasks (assigned_user_id NULL) against the user's role union — JWT base
    role (if provided; otherwise looked up from `users.role`) plus any ADDITIONAL
    roles in identity's user_roles (same DB, phase 3 — replaces the retired
    company_config.role_management assignments).

    `assigned_role == "gm_or_opm"` is a synthetic name (not a real role_code): it is
    satisfied by a user holding EITHER the 'gm' or the 'opm' role.

    NOTE: pa.py imports this too — it is load-bearing for both expense claims and PAs.
    """
    from sqlalchemy import select as sa_select
    from app.models.task_mirror import TaskMirror
    open_tasks = list((await db.execute(
        sa_select(TaskMirror).where(
            TaskMirror.document_id == claim.id,
            TaskMirror.is_completed.is_(False),
        )
    )).scalars().all())
    if not open_tasks:
        return False

    codes: set[str] | None = None
    approver_codes: set[str] = set()

    async def _codes() -> set[str]:
        nonlocal codes, approver_codes
        if codes is None:
            base_role = role
            if base_role is None:
                # Best-effort — no `users` mirror model exists in this service (see
                # get_approval_status below for the same raw-SQL pattern). A savepoint
                # keeps a missing/failed lookup from poisoning the outer transaction —
                # it just means the additional-role union has no base role in it.
                base_role = ""
                try:
                    async with db.begin_nested():
                        base_role = (await db.execute(sa.text(
                            "SELECT role FROM users WHERE id = :u"), {"u": str(user_id)})).scalar_one_or_none() or ""
                except Exception:
                    base_role = ""
            codes = await _user_role_codes(db, user_id, base_role)
            approver_codes = await _approver_role_codes(db, user_id, base_role)
        return codes

    for t in open_tasks:
        if t.assigned_user_id is not None and t.assigned_user_id == user_id:
            return True
        if t.assigned_user_id is None and t.assigned_role:
            assigned = t.assigned_role.lower()
            held = await _codes()
            if (t.type or "").startswith("approve"):
                held = approver_codes
            if assigned == "gm_or_opm":
                if "gm" in held or "opm" in held:
                    return True
            elif assigned in held:
                return True

    # Delegation (task-11): a delegate standing in for one or more delegators
    # today may act on any of the delegators' open approve tasks — pinned
    # directly to a delegator, or role-pool tasks for a role a delegator
    # holds. This function sees every open task on the document (unlike
    # my-actions' TM.type.like("approve_%") predicate), so the approve-type
    # guard is applied here explicitly.
    from app.core.delegation import active_delegator_ids, delegated_broadcast_roles
    delegator_ids = await active_delegator_ids(db, user_id)
    if delegator_ids:
        deleg_roles = await delegated_broadcast_roles(db, delegator_ids)
        for t in open_tasks:
            if not (t.type or "").startswith("approve"):
                continue
            if t.assigned_user_id is not None and t.assigned_user_id in delegator_ids:
                return True
            if t.assigned_user_id is None and t.assigned_role:
                assigned = t.assigned_role.lower()
                held = {r.lower() for r in deleg_roles}
                if "gm" in held or "opm" in held:
                    held.add("gm_or_opm")
                if assigned in held:
                    return True
    return False


_DELETABLE_STATUSES = ("draft", "returned", "submitted", "in_review")


def can_delete_claim(claim, user_id: uuid.UUID, role: str) -> bool:
    """Whether `user_id` may hard-delete `claim`. Pure — no queries.

    Deliberately does not check for a referencing TRV: that would be one query
    per row on every list render, for a case the status rule already makes
    unreachable. The DELETE endpoint runs that check.
    """
    if claim.claim_type != "TRA":
        return False
    if claim.status not in _DELETABLE_STATUSES:
        return False
    return role == "system_admin" or claim.employee_id == user_id


_CANCELLABLE_STATUSES = ("draft", "returned")


def can_cancel_claim(claim, user_id: uuid.UUID, role: str) -> bool:
    """Whether `user_id` may cancel `claim` (ISS-0327, OA.md §7.3 Cancel).
    Pure — no queries.

    Reimbursement claims only: a Travel Application is deleted instead
    (TRA-005). Draft or returned (approval-api's valid_cancel). Its creator or
    a System Admin: the parties approval-api's cancel branch accepts — a draft
    or returned claim has no step holder. Cancelled is final; the claim, its
    approval history and attachments are kept."""
    if claim.claim_type == "TRA":
        return False
    if claim.status not in _CANCELLABLE_STATUSES:
        return False
    return role == "system_admin" or claim.created_by == user_id


def _expense_sortable():
    """Sortable columns of the Expense Claims / Travel Applications lists
    (sort=<key>&dir=asc|desc). "Date" on the Expense Claims list shows
    submitted_at, falling back to created_at for drafts; the Travel list's
    "Date" is submission_date. Status codes sort like their labels
    ("in_review" / "In Review"), so the code is used as is."""
    from sqlalchemy import func
    from app.core.list_sort import lower_text
    from app.models.expense import ExpenseClaim as EC
    return {
        "claim_number": lower_text(EC.claim_number),
        "claim_type": lower_text(EC.claim_type),
        "employee_name": lower_text(EC.employee_name),
        "department_name": lower_text(EC.department_name),
        "travel_destination": lower_text(EC.travel_destination),
        "net_amount": EC.net_amount,
        "status": lower_text(EC.status),
        "submission_date": EC.submission_date,
        "date": func.coalesce(EC.submitted_at, EC.created_at),
    }


def _expense_ordering(sort: str | None, dir: str):
    """ORDER BY for the expense list; None keeps the default newest-first."""
    from app.core.list_sort import sort_clauses
    from app.models.expense import ExpenseClaim as EC
    return sort_clauses(sort, dir, _expense_sortable(), tiebreak=[EC.created_at.desc(), EC.id])


def _list_item(claim, user_id: uuid.UUID, role: str) -> ExpenseClaimListItem:
    """Serialize one list row, stamping the server-computed delete / cancel permissions."""
    item = ExpenseClaimListItem.model_validate(claim)
    item.can_delete = can_delete_claim(claim, user_id, role)
    item.can_cancel = can_cancel_claim(claim, user_id, role)
    return item


@router.get("", response_model=ExpenseClaimListResponse)
async def list_expenses(
    db: SessionDep,
    user: CurrentUserDep,
    claim_type: Annotated[str | None, Query(alias="type")] = None,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    exclude_type: Annotated[str | None, Query(alias="exclude_type")] = None,
    my_claims: bool = False,
    sort: Annotated[str | None, Query(description="Column key; unknown -> 422")] = None,
    dir: Annotated[Literal["asc", "desc"], Query()] = "asc",
    page: int = 1,
    page_size: Annotated[int, Query(le=100)] = 20,
):
    """OA expense list — role-based visibility (PRD §B):
    All roles see their own submissions + claims in their approval queue.
    system_admin sees all.

    `exclude_type` (comma-separated) drops claim types from the result. The
    Expense Claims page sends `exclude_type=TRA`: a Travel Application shares
    this table but is not a reimbursement (total_amount 0, never reaches the
    payment path, and its detail route is /travel/:id) — without this it showed
    up on both /expenses and /travel. The Travel Applications page sends
    `type=TRA` instead and is unaffected.
    """
    from sqlalchemy import func, or_, select as sa_select
    from app.models.expense import ExpenseClaim as EC
    from app.schemas.expense import ExpenseClaimListItem

    role = user.get("role", "")
    user_id = uuid.UUID(user["sub"])
    excluded = [t.strip() for t in exclude_type.split(",") if t.strip()] if exclude_type else []
    ordering = _expense_ordering(sort, dir)

    # Full visibility: system_admin (config) and ap_clerk (processes payments across all
    # claims — must keep seeing a claim after it is marked paid, not just while approved).
    if role in ("system_admin", "ap_clerk"):
        employee_id = user_id if my_claims else None
        items, total = await expense_crud.list_claims(
            db, claim_type=claim_type, status=status_filter,
            employee_id=employee_id, exclude_types=excluded,
            order_by=ordering, page=page, page_size=page_size,
        )
        return ExpenseClaimListResponse(
            items=[_list_item(c, user_id, role) for c in items],
            total=total,
        )

    # An employee sees the documents they raised; an approver sees the documents
    # they approve. Nothing else. (Business rule, 2026-09-11.)
    #
    # The previous rule was far wider: if the caller's role appeared ANYWHERE in
    # a claim type's workflow_defs, they saw every non-draft claim of that type,
    # company-wide. dept_manager is a populous role, so in practice every
    # department manager could read every expense claim in the business —
    # requester name, purpose and amount. It was written to fix something real
    # (a claim vanished from an approver's list the moment they approved it),
    # but the fix was much broader than the problem, and the narrow answer was
    # already sitting in the same function: approval_events.
    #
    # Both halves of "the documents they approve" are needed — the open task
    # covers what is waiting for them now, approval_events covers what they have
    # already dealt with.
    # Open approve tasks are few (they close when acted on), so a set is fine
    # and lets tasks.py reuse the same answer in Python. approval_events is not
    # — see acted_on_documents.
    approvable = await approvable_document_ids(
        db, user_id, role, doc_types=OA_CLAIM_DOC_TYPES)

    conditions = [EC.employee_id == user_id]                    # raised by me
    conditions.append((EC.claim_type == "TRV") & (EC.created_by == user_id))  # filed for a traveler
    if approvable:
        conditions.append(EC.id.in_(approvable))                # waiting for me
    conditions.append(EC.id.in_(acted_on_documents(user_id)))   # acted on by me
    # A TRA is also the travelers' document once it has left the applicant's
    # drafts; they claim against it. Same rule as _can_view_claim.
    conditions.append((EC.status != "draft")
                      & EC.id.in_(expense_crud.traveler_claim_ids(user_id)))

    # Payment is a stage of the document's life, not an approval step, and it is
    # keyed on a role pool rather than a per-document task — so the finance
    # roles that settle claims need to see approved ones to do it. TRA excluded:
    # total_amount is 0 and it never enters the payment path.
    if await holds_payment_role(db, user_id, role):
        conditions.append((EC.status == "approved") & (EC.claim_type != "TRA"))

    q = sa_select(EC).where(or_(*conditions))
    if claim_type:
        q = q.where(EC.claim_type == claim_type)
    if excluded:
        q = q.where(EC.claim_type.not_in(excluded))
    if status_filter:
        q = q.where(EC.status == status_filter)

    total = (await db.execute(
        sa_select(func.count()).select_from(q.subquery())
    )).scalar_one()
    paged = list((await db.execute(
        q.order_by(*(ordering or [EC.created_at.desc()]))
        .offset((page - 1) * page_size).limit(page_size)
    )).scalars().all())

    return ExpenseClaimListResponse(
        items=[_list_item(c, user_id, role) for c in paged],
        total=total,
    )


@router.post("", response_model=ExpenseClaimResponse, status_code=status.HTTP_201_CREATED)
async def create_expense(
    body: ExpenseClaimCreate,
    db: SessionDep,
    user: CurrentUserDep,
):
    allowed = ("EXP", "MIL", "TRV", "TRA")
    if body.claim_type not in allowed and not body.claim_type.startswith("CFM"):
        raise HTTPException(status_code=400, detail=f"claim_type must be one of {allowed} or CFM_<code>")

    user_id = uuid.UUID(user["sub"])
    if body.claimant_id and body.claim_type != "TRV":
        raise HTTPException(status_code=400,
            detail="Only travel expense claims can be filed for someone else")
    claimant_id = body.claimant_id or user_id

    # TRV reimbursement gate: must reference an APPROVED TRA the claimant travels on.
    roster_name = ""
    if body.claim_type == "TRV":
        if not body.travel_application_id:
            raise HTTPException(status_code=400,
                detail="A Travel Application is required for travel expense claims")
        tra = await _require_trv_application(db, body.travel_application_id, claimant_id)
        if claimant_id != user_id and user_id != tra.employee_id:
            raise HTTPException(status_code=403,
                detail="Only the applicant can file a claim for another traveler")
        roster_name = next(t.user_name for t in tra.travelers if t.user_id == claimant_id)

    # The token describes the caller, so it says nothing about someone else.
    on_behalf = claimant_id != user_id
    user_name = "" if on_behalf else (user.get("full_name") or user.get("name") or "")
    dept_id_raw = None if on_behalf else user.get("department_id")
    dept_id = uuid.UUID(dept_id_raw) if dept_id_raw else None
    dept_name = "" if on_behalf else (user.get("department_name") or "")

    # The access token carries only {sub, role, type} — full_name / department are
    # NOT in it (identity-api create_access_token). Resolve them from the shared
    # users/departments tables so the claim records a real employee & department;
    # otherwise the Expense Claims list shows a blank Employee column (prod claims
    # EXP-20260729-0001/0002, 2026-08-03). Best-effort — never block creation if
    # the identity tables are unavailable (mirrors the actor-name lookup below).
    if not user_name or not dept_name or dept_id is None:
        try:
            # SAVEPOINT so a failed lookup (e.g. identity tables absent) rolls
            # back cleanly and never poisons the outer create transaction.
            async with db.begin_nested():
                row = (await db.execute(
                    sa.text(
                        "SELECT u.full_name, u.department_id, d.name AS department_name "
                        "FROM users u LEFT JOIN departments d ON d.id = u.department_id "
                        "WHERE u.id = :uid"
                    ),
                    {"uid": claimant_id},
                )).first()
        except Exception:
            row = None
        if row is not None:
            user_name = user_name or (row.full_name or "")
            if dept_id is None:
                dept_id = row.department_id
            dept_name = dept_name or (row.department_name or "")

    user_name = user_name or roster_name or user.get("email", "")

    try:
        claim = await expense_crud.create_claim(
            db,
            data=body,
            user_id=claimant_id,
            user_name=user_name,
            department_id=dept_id,
            department_name=dept_name,
            prepared_by=user_id,
        )
    except ValueError as exc:  # TRV line rules (_check_trv_lines), EXP line cap
        raise HTTPException(status_code=422, detail=str(exc))
    return ExpenseClaimResponse.model_validate(claim)


@router.get("/my-actions", response_model=ExpenseClaimListResponse)
async def my_actions(db: SessionDep, user: CurrentUserDep):
    """Returns expense claims where the current user needs to take action.
    Used by Portal task inbox aggregation.

    The approval half reads the shared `tasks` table (written by approval-api) —
    the same source `_can_act_on_claim` gates the Approve button on, so the inbox
    lists exactly what the caller can actually act on. It used to select every
    claim parked at a workflow step whose role the caller holds, which had no
    department predicate at all: since `dept_manager` is a populous role, every
    department manager saw every company claim at that step (requester name and
    amount included). approval-api PINS a dept_manager task to the one manager
    who routes for that claim's department, so reading tasks restores the scope
    without this endpoint having to re-derive routing rules of its own.

    Trade-off, deliberate: a claim whose approval task was closed while the claim
    stayed open (the Mark Done incident) no longer appears here. It cannot be
    approved by anyone — it needs the heal script, not an inbox row.

    The payment half (approved claims for _CAN_PAY roles) is a role pool with no
    per-document task, so it stays role-based.
    """
    from sqlalchemy import or_, select
    from app.models.expense import ExpenseClaim as EC

    role = user.get("role", "")
    user_id = uuid.UUID(user["sub"])

    # Shared with the OA task list and the expense list — see
    # approvable_document_ids. This function used to carry its own copy of the
    # task matching (role union, gm_or_opm expansion, delegation); that copy was
    # the original, and the copies made from it are what drifted.
    approvable = await approvable_document_ids(
        db, user_id, role, doc_types=OA_CLAIM_DOC_TYPES)

    conditions = [
        EC.status.in_(["submitted", "in_review"]) & EC.id.in_(approvable)
    ] if approvable else []

    # TRA excluded — an approved Travel Application has total_amount 0 and never
    # enters the payment path, so it must not surface as a pay-action inbox item.
    if await holds_payment_role(db, user_id, role):
        pay_cond = (EC.status == "approved") & (EC.claim_type != "TRA")
        # Not the payer's own claim while the self_payment SoD rule is on: the
        # executor refuses it, so it is not work for them (TASK-007, ISS-0205).
        if await _self_payment_rule_enabled(db):
            pay_cond = pay_cond & (EC.employee_id != user_id)
        conditions.append(pay_cond)

    if not conditions:
        return ExpenseClaimListResponse(items=[], total=0)

    q = select(EC).where(or_(*conditions)).order_by(EC.created_at.desc()).limit(50)
    result = await db.execute(q)
    items = list(result.scalars().all())
    from app.schemas.expense import ExpenseClaimListItem
    return ExpenseClaimListResponse(
        items=[ExpenseClaimListItem.model_validate(c) for c in items],
        total=len(items),
    )



class ClaimStatusQuery(BaseModel):
    ids: list[uuid.UUID]


class ClaimStatusOut(BaseModel):
    id: uuid.UUID
    status: str


@router.post("/statuses", response_model=list[ClaimStatusOut])
async def claim_statuses(body: ClaimStatusQuery, db: SessionDep, user: CurrentUserDep):
    """Current status of the given claims, for the Portal Task Inbox.

    PORTAL.md INB-002 groups OA rows by claim status. Rows that reach the
    Portal only through the shared task feed (e.g. a System Admin's, who is not
    an approver and so gets nothing from my-actions) carry no status; Portal
    asks here. Read gate is the claim's own (_can_view_claim): ids the caller
    may not read are simply left out. At most 200 ids (the inbox page size)."""
    from sqlalchemy import select
    from app.models.expense import ExpenseClaim as EC

    ids = list(dict.fromkeys(body.ids))[:200]
    if not ids:
        return []
    user_id = uuid.UUID(user["sub"])
    role = user.get("role", "")
    claims = (await db.execute(select(EC).where(EC.id.in_(ids)))).scalars().all()
    return [ClaimStatusOut(id=c.id, status=c.status) for c in claims
            if await _can_view_claim(db, c, user_id, role)]

async def _require_trv_application(db, tra_id: uuid.UUID, claimant_id: uuid.UUID):
    """The approved TRA a TRV rests on, with the claimant on its roster. A TRV
    pays its claimant, so being the TRA's applicant is not enough."""
    tra = await expense_crud.get_by_id(db, tra_id)
    if not tra or tra.claim_type != "TRA":
        raise HTTPException(status_code=404, detail="Travel Application not found")
    if tra.status != "approved":
        raise HTTPException(status_code=400,
            detail="The selected Travel Application is not approved yet")
    if claimant_id not in {t.user_id for t in tra.travelers}:
        raise HTTPException(status_code=403,
            detail="The claimant is not listed as a traveler on this Travel Application")
    return tra


async def _can_view_claim(db, claim, user_id: uuid.UUID, role: str) -> bool:
    """Object-level read gate — the same rule list_expenses filters on.

    It has to be the same rule, or the list is decoration: a claim the list
    withholds but the detail endpoint serves is still readable by anyone who
    can guess a URL. The role-appears-in-workflow_defs test that used to sit
    here was exactly that hole — it let any holder of any step role read any
    claim of that type, company-wide.
    """
    if (claim.employee_id == user_id or role == "system_admin"
            or expense_crud.is_preparer(claim, user_id)):
        return True
    if (claim.claim_type == "TRA" and claim.status != "draft"
            and await expense_crud.is_listed_traveler(db, claim.id, user_id)):
        return True
    # Finance/AP settle claims they never approved; they need to read them.
    # Role UNION, not the JWT role: these are usually assignments here.
    if await holds_payment_role(db, user_id, role):
        return True
    from sqlalchemy import select as sa_select, func as sa_func
    from app.models.approval_event_mirror import ApprovalEventMirror as AEM
    acted = (await db.execute(
        sa_select(sa_func.count()).select_from(AEM).where(
            AEM.document_id == claim.id, AEM.actor_id == user_id
        )
    )).scalar_one()
    if acted:
        return True
    return await _can_act_on_claim(db, claim, user_id, role)


async def can_regenerate_pdf(db, claim, user: dict) -> bool:
    """Regenerate PDF is open to whoever may read the claim. Regenerating only
    re-renders what the claim and its approval record already say, so it is a
    read in substance — and the approvers who acted are exactly the people who
    notice a wrong name on the printed record."""
    return await _can_view_claim(db, claim, uuid.UUID(user["sub"]), user.get("role", ""))


@router.post("/{claim_id}/regenerate-pdf")
async def regenerate_claim_pdf(claim_id: uuid.UUID, db: SessionDep,
                               user: UserOrEpmsServiceDep, token: BearerTokenDep):
    """(Re)generate the claim's PDF and (re)attach it as <claim_number>.pdf.

    Backfills claims approved before PDFs existed, retries one whose
    approval-time generation failed, and refreshes it after a name or
    workflow-label change. Replaces the earlier file; never adds a second.

    Also called by epms-api with its service token for a claim an Approval
    Workflows save approved (WF-P-009 (e), ISS-0420); see
    deps.get_user_or_epms_service.
    """
    claim = await expense_crud.get_by_id(db, claim_id)
    if not claim:
        raise HTTPException(status_code=404, detail="Expense claim not found")
    from_epms = user.get("type") == "service"
    if not from_epms and not await can_regenerate_pdf(db, claim, user):
        raise HTTPException(status_code=403, detail="Not authorized to regenerate this document")
    if claim.claim_type != "TRA" and claim.status not in claim_pdf.PDF_STATUSES:
        raise HTTPException(status_code=409, detail="The PDF is only available once the claim is approved")
    if from_epms:
        # epms-api's token would file the PDF under EPMS; this service's own
        # token keeps it an OA file.
        from app.services.service_token import mint_service_token
        token = mint_service_token()
    try:
        return await claim_pdf.attach_pdf(db, claim, token)
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@router.get("/{claim_id}", response_model=ExpenseClaimResponse)
async def get_expense(claim_id: uuid.UUID, db: SessionDep, user: CurrentUserDep):
    claim = await expense_crud.get_by_id(db, claim_id)
    if not claim:
        raise HTTPException(status_code=404, detail="Expense claim not found")
    if not await _can_view_claim(db, claim, uuid.UUID(user["sub"]), user.get("role", "")):
        raise HTTPException(status_code=403, detail="Not authorized to view this expense claim")
    out = ExpenseClaimResponse.model_validate(claim)
    out.approval_events = await _claim_history(db, claim)
    if claim.claim_type.upper().startswith("CFM"):
        # The same reading the claim PDF prints under "Form Details".
        out.form_name, fields = await claim_pdf.cfm_form(db, claim)
        out.form_fields = [CfmFieldValue(label=k, value=v) for k, v in fields]
        _, out.user_notes = claim_pdf.cfm_answers(claim.notes)
    return out


async def _claim_history(db, claim) -> list[ApprovalEventResponse]:
    """The claim's history, from both tables it is written to, oldest first.

    Submit / approve / return / reject — and the comment typed with each — are
    recorded by approval-api in the shared `approval_events` table. Payment is
    recorded by finance-api (crud/payment_execute.py) in this service's own
    `expense_approval_events`, which is what `claim.approval_events` loads, and
    nothing else writes there. The detail endpoint used to serve only the
    latter, so the timeline showed nothing before payment — and the comment a
    requester types when submitting, often the only explanation of what the
    claim is for, vanished from the claim as soon as it was sent. Serving only
    the shared table would lose the payment row instead. Both, merged.
    """
    legacy = [ApprovalEventResponse.model_validate(e) for e in claim.approval_events]
    shared = await _shared_approval_events(db, claim.id)
    return sorted(legacy + shared, key=_history_order)


def _history_order(e) -> tuple:
    """Oldest first; ties broken submit-first, then by step.

    approval-api writes a submission and the steps it auto-skips in one
    transaction, so they share now() to the microsecond — ordered by time
    alone, a skipped step could read as approved before the claim was
    submitted (ISS-0216).
    """
    return (e.created_at, e.action != "submit", e.step_idx or 0)


# approval-api writes action="approve" rows no person decided — a skipped step
# (no Director, claimant holds the step, …) or a PMS-migration backfill. Their
# actor is the submitter, so naming them would show the claimant signing their
# own claim. Same markers as epms-api app/crud/signatories.py.
_MACHINE_APPROVAL_MARKERS = ("Auto-skipped", "Auto-approved on behalf of")


def is_machine_approval(comment: str | None) -> bool:
    return any(marker in (comment or "") for marker in _MACHINE_APPROVAL_MARKERS)


async def _shared_approval_events(db, claim_id: uuid.UUID) -> list[ApprovalEventResponse]:
    """Events approval-api recorded for the claim, with actor names resolved."""
    from sqlalchemy import bindparam, select as sa_select, text
    from app.models.approval_event_mirror import ApprovalEventMirror as AEM

    events = sorted((await db.execute(
        sa_select(AEM).where(AEM.document_id == claim_id)
    )).scalars().all(), key=_history_order)
    names: dict = {}
    actor_ids = list({e.actor_id for e in events})
    if actor_ids:
        try:
            async with db.begin_nested():
                q = text("SELECT id, full_name FROM users WHERE id IN :ids").bindparams(
                    bindparam("ids", expanding=True))
                names = {r[0]: r[1] for r in (await db.execute(q, {"ids": actor_ids})).all()}
        except Exception:
            names = {}
    return [
        ApprovalEventResponse(
            id=e.id, actor_id=e.actor_id,
            actor_name=("System" if e.action == "approve" and is_machine_approval(e.comment)
                        else names.get(e.actor_id) or e.actor_role),
            action=e.action, comment=e.comment, step_idx=e.step_idx,
            created_at=e.created_at,
        )
        for e in events
    ]


class ClaimPermissions(BaseModel):
    is_owner: bool
    can_edit: bool         # may save changes (PATCH) — see can_edit_claim
    can_submit: bool = False   # may submit — see can_submit_claim
    can_approve: bool      # may approve / return / reject the current pending step
    can_pay: bool          # may record payment (status = approved)
    can_delete: bool = False   # may hard-delete (unapproved Travel Applications only)
    can_cancel: bool = False   # may cancel (draft / returned claims, not TRA) — ISS-0327


async def _self_payment_rule_enabled(db) -> bool:
    """identity's sod_rules `self_payment`, read the way finance-api's
    _sod_enabled reads it: no row → off. Same physical DB; no model here, so
    raw SQL in a savepoint. If the table cannot be read at all, answer "on":
    then the button is hidden from the claimant rather than shown for a
    payment the executor may refuse."""
    try:
        async with db.begin_nested():
            enabled = (await db.execute(sa.text(
                "SELECT enabled FROM sod_rules WHERE rule_code = 'self_payment'"
            ))).scalar_one_or_none()
    except Exception:
        return True
    return bool(enabled)


def can_edit_claim(claim, user_id: uuid.UUID, role: str) -> bool:
    """Who update_expense lets save changes (OA.md §7.3 Save / Edit): the
    claimant, whoever filed a TRV on their behalf, and a System Admin or
    Finance Manager by PRIMARY role. The detail page used to offer Edit to the
    first two only, so an admin could edit by URL but saw no button (ISS-0221)."""
    return (claim.employee_id == user_id or expense_crud.is_preparer(claim, user_id)
            or role in ("system_admin", "finance_manager"))


def can_submit_claim(claim, user_id: uuid.UUID, role: str) -> bool:
    """Who expense_action lets submit (OA.md §7.3 Submit): the claimant or
    the claim's creator, and a System Admin by PRIMARY role. Not the Finance
    Manager — they may edit someone else's claim but not send it."""
    return user_id in (claim.employee_id, claim.created_by) or role == "system_admin"


@router.get("/{claim_id}/permissions", response_model=ClaimPermissions)
async def get_claim_permissions(claim_id: uuid.UUID, db: SessionDep, user: CurrentUserDep):
    """Whether the current user may act on this claim — resolved server-side against the
    shared tasks table plus the user's role union (JWT base role ∪ identity user_roles
    additional roles), since approval roles (Finance BP, etc.) are assignments, not JWT
    role claims."""
    claim = await expense_crud.get_by_id(db, claim_id)
    if not claim:
        raise HTTPException(status_code=404, detail="Expense claim not found")

    user_id = uuid.UUID(user["sub"])
    role = user.get("role", "")
    is_admin = role == "system_admin"
    is_owner = claim.employee_id == user_id

    can_approve = False
    if claim.status in ("submitted", "in_review") and not is_owner:
        can_approve = is_admin or await _can_act_on_claim(db, claim, user_id, role)

    can_pay = False
    if claim.status == "approved" and claim.claim_type != "TRA":
        codes = await _user_role_codes(db, user_id, role)
        # Mirrors finance-api's authoritative gate (_PAY_ROLES / _PAY_ROLES_ASSIGNED)
        # — NOT _CAN_PAY, which is a visibility set and still includes ap_clerk.
        can_pay = role in _PAY_PRIMARY or bool(codes & _PAY_ASSIGNED)
        # PAY-003: the executor refuses a claimant paying their own claim
        # while the self_payment SoD rule is on (finance-api
        # _check_self_payment, against claim.employee_id). Without this the
        # button showed and Confirm Payment was refused (ISS-0205).
        if can_pay and is_owner and await _self_payment_rule_enabled(db):
            can_pay = False

    return ClaimPermissions(
        is_owner=is_owner,
        can_edit=can_edit_claim(claim, user_id, role),
        can_submit=can_submit_claim(claim, user_id, role),
        can_approve=can_approve,
        can_pay=can_pay,
        can_delete=can_delete_claim(claim, user_id, role),
        can_cancel=can_cancel_claim(claim, user_id, role),
    )


class ApprovalStepOut(BaseModel):
    step_idx: int
    role: str
    label: str
    state: str                       # waiting | current | approved | returned | rejected
    actor_name: str | None = None
    actor_role: str | None = None
    acted_at: str | None = None      # ISO timestamp
    action: str | None = None        # approve | return | reject
    comment: str | None = None
    # Pending step only: the person its open approve task is assigned to, as
    # "Name (delegated: Stand-in)" while a delegation covers them (EPMS ABS-006,
    # same wording as epms-api crud/current_step.py). None for a role-pool task.
    approver_name: str | None = None


@router.get("/{claim_id}/approval-status", response_model=list[ApprovalStepOut])
async def get_approval_status(claim_id: uuid.UUID, db: SessionDep, user: CurrentUserDep,
                              token: BearerTokenDep):
    """Approval chain for a claim: each workflow step + who approved / who is pending.

    Steps come from company_config.workflow_defs (the configured chain); states are
    overlaid from the shared approval_events table (who acted, when) and the claim's
    current status / approval_step_idx.
    """
    from sqlalchemy import select as sa_select, text, bindparam
    from app.models.approval_event_mirror import ApprovalEventMirror as AEM

    claim = await expense_crud.get_by_id(db, claim_id)
    if not claim:
        raise HTTPException(status_code=404, detail="Expense claim not found")

    if not await _can_view_claim(db, claim, uuid.UUID(user["sub"]), user.get("role", "")):
        raise HTTPException(status_code=403, detail="Not authorized to view this expense claim")

    steps = await claim_workflow_steps(db, claim.claim_type, token)

    events = list((await db.execute(
        sa_select(AEM).where(AEM.document_id == claim_id).order_by(AEM.created_at.asc())
    )).scalars().all())
    approve_by_step = {e.step_idx: e for e in events if e.action == "approve"}
    terminal = next((e for e in events if e.action == "reject"), None)
    # approval-api resets approval_step_idx to 0 on return (the resubmission
    # resumes from the return event's step), so for a returned claim the last
    # return event — not the index — says which step sent it back. Reading the
    # index marked step 1 "returned" (or "approved", hiding it) and left the
    # step that actually returned it "waiting" (ISS-0194). Same reading as
    # epms/src/lib/approvalTimeline.ts.
    last_return = next((e for e in reversed(events) if e.action == "return"), None)

    # Resolve actor display names from the shared users table (best-effort).
    names: dict = {}
    actor_ids = list({e.actor_id for e in events})
    if actor_ids:
        try:
            q = text("SELECT id, full_name FROM users WHERE id IN :ids").bindparams(
                bindparam("ids", expanding=True))
            names = {r[0]: r[1] for r in (await db.execute(q, {"ids": actor_ids})).all()}
        except Exception:
            names = {}

    current = claim.approval_step_idx
    status = claim.status
    out: list[ApprovalStepOut] = []
    for i, step in enumerate(steps):
        ev = approve_by_step.get(i)
        machine = ev is not None and is_machine_approval(ev.comment)
        if status == "draft":
            state = "waiting"
        elif status == "cancelled":
            # Cancelled from draft or returned (ISS-0327): nothing is pending.
            # The engine leaves approval_step_idx at 0, which read as step 1
            # "current" with a Send reminder link. Steps approved before a
            # return keep their record.
            state = "approved" if ev else "waiting"
        elif status in ("approved", "paid"):
            state = "approved"
        elif status == "rejected":
            if ev:
                state = "approved"
            elif terminal is not None and i == terminal.step_idx:
                state = "rejected"
                ev, machine = terminal, False
            elif i < current:
                state = "approved"
            else:
                state = "waiting"
        elif status == "returned":
            returned_at = last_return.step_idx if last_return is not None else current
            if i == returned_at:
                state = "returned"
                ev, machine = last_return, False   # who returned it, when, why
            elif ev or i < returned_at:
                state = "approved"
            else:
                state = "waiting"
        else:  # submitted / in_review
            if ev:
                state = "approved"
            elif i < current:
                state = "approved"   # auto-skipped or already cleared
            elif i == current:
                state = "current"
            else:
                state = "waiting"

        approver_name = None
        if state == "current":
            approver_name = await _pending_approver_label(db, claim.id)

        out.append(ApprovalStepOut(
            step_idx=i,
            role=step.get("role", ""),
            label=step.get("label") or step.get("role", f"Step {i + 1}"),
            state=state,
            actor_name=(names.get(ev.actor_id) if ev and not machine else None),
            actor_role=(ev.actor_role if ev else None),
            acted_at=(ev.created_at.isoformat() if ev else None),
            action=(ev.action if ev else None),
            comment=(ev.comment if ev else None),
            approver_name=approver_name,
        ))
    return out


async def _pending_approver_label(db, claim_id: uuid.UUID) -> str | None:
    """Who the claim's open approve task waits on — "Name", or "Name
    (delegated: Stand-in)" while an active delegation covers them, so a reader
    can tell why someone else is expected to act (ABS-006, ISS-0222). Only a
    task assigned to a person; a role-pool task names nobody."""
    from sqlalchemy import bindparam, select as sa_select, text
    from app.core.delegation import active_delegate_id
    from app.models.task_mirror import TaskMirror

    task = (await db.execute(
        sa_select(TaskMirror).where(
            TaskMirror.document_id == claim_id,
            TaskMirror.is_completed.is_(False),
            TaskMirror.type.like("approve_%"),
            TaskMirror.assigned_user_id.is_not(None),
        ).order_by(TaskMirror.created_at.asc(), TaskMirror.id.asc()).limit(1)
    )).scalars().first()
    if task is None:
        return None
    try:
        async with db.begin_nested():
            stand_in_id = await active_delegate_id(db, task.assigned_user_id)
            ids = [i for i in (task.assigned_user_id, stand_in_id) if i]
            q = text("SELECT id, full_name FROM users WHERE id IN :ids").bindparams(
                bindparam("ids", expanding=True))
            names = {r[0]: r[1] for r in (await db.execute(q, {"ids": ids})).all()}
    except Exception:
        return None
    name = names.get(task.assigned_user_id)
    stand_in = names.get(stand_in_id) if stand_in_id else None
    if name and stand_in:
        return f"{name} (delegated: {stand_in})"
    return name


class ReminderOut(BaseModel):
    sent: bool
    document_number: str
    recipients: list[str]
    next_allowed_at: str


@router.post("/{claim_id}/remind", response_model=ReminderOut)
async def remind_claim_approver(
    claim_id: uuid.UUID, db: SessionDep, user: CurrentUserDep, token: BearerTokenDep,
):
    """Nudge whoever holds this claim's open approval step ("Send reminder" on
    the Approval Status card).

    The read gate is the only gate — anyone who may open the claim may chase it,
    same as PR/PO in EPMS. The send itself, the recipient resolution and the 24h
    cooldown happen in epms-api, whose 409/429 refusals are passed through
    verbatim: they are sentences written for the clicker.
    """
    from app.services.epms_reminder_client import ReminderRefused, send_expense_reminder

    claim = await expense_crud.get_by_id(db, claim_id)
    if not claim:
        raise HTTPException(status_code=404, detail="Expense claim not found")
    if not await _can_view_claim(db, claim, uuid.UUID(user["sub"]), user.get("role", "")):
        raise HTTPException(status_code=403, detail="Not authorized to view this expense claim")
    if claim.status not in ("submitted", "in_review"):
        raise HTTPException(
            status_code=409,
            detail="This claim is not waiting on an approver right now, so there is nobody to remind.",
        )
    try:
        return await send_expense_reminder(claim.id, claim.claim_type, token)
    except ReminderRefused as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail)
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@router.patch("/{claim_id}", response_model=ExpenseClaimResponse)
async def update_expense(
    claim_id: uuid.UUID,
    body: ExpenseClaimUpdate,
    db: SessionDep,
    user: CurrentUserDep,
    token: BearerTokenDep,
):
    claim = await expense_crud.get_by_id(db, claim_id)
    if not claim:
        raise HTTPException(status_code=404, detail="Expense claim not found")
    user_id = uuid.UUID(user["sub"])
    if not can_edit_claim(claim, user_id, user.get("role", "")):
        raise HTTPException(status_code=403, detail="Cannot edit another employee's claim")
    if (claim.claim_type == "TRV" and body.travel_application_id
            and body.travel_application_id != claim.travel_application_id):
        await _require_trv_application(db, body.travel_application_id, claim.employee_id)
    old_line_ids = {li.id for li in claim.line_items}
    try:
        await expense_crud.update_claim(db, claim, body)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    # A receipt scanned on a line that this edit removed belongs to no saved
    # line any more; it goes with the line (ATT-OA-005, ISS-0197). Files
    # attached by hand stay. Best-effort on the file server, like delete above.
    # Only for whoever may delete the claim's attachments anyway (the rule in
    # expense_attachments.delete_claim_attachment, unchanged).
    removed = (expense_crud.lines_removed_by(body, old_line_ids, claim)
               if expense_crud.may_delete_attachments(claim, user_id, user.get("role", ""))
               else set())
    for att in await expense_crud.scans_of_lines(db, claim.id, removed):
        if att.file_id:
            try:
                await delete_from_file_server(uuid.UUID(att.file_id), token)
            except Exception:
                logger.warning("file-api delete failed for %s; continuing", att.file_id)
        await db.delete(att)
    await db.flush()
    await db.refresh(claim, ["line_items", "trip_items", "attachments", "approval_events"])
    return ExpenseClaimResponse.model_validate(claim)


@router.delete("/{claim_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_travel_application(
    claim_id: uuid.UUID,
    db: SessionDep,
    user: CurrentUserDep,
    token: BearerTokenDep,
):
    """Hard-delete an unapproved Travel Application.

    Restricted to TRA: EXP/MIL/TRV carry budget and payment consequences, so
    this does not open hard delete for them. The record is gone for good —
    approval history included — and the claim number is retired (numbering
    takes max-suffix + 1 and never reuses a gap).
    """
    from sqlalchemy import func, select as sa_select
    from app.models.expense import ExpenseClaim as EC

    claim = await expense_crud.get_by_id(db, claim_id)
    if not claim:
        raise HTTPException(status_code=404, detail="Expense claim not found")

    user_id = uuid.UUID(user["sub"])
    role = user.get("role", "")

    # Type and status are checked before ownership on purpose: the owner of an
    # approved TRA should be told it is too late, not that they lack rights.
    if claim.claim_type != "TRA":
        raise HTTPException(
            status_code=409,
            detail=f"Only Travel Applications can be deleted, not {claim.claim_type}",
        )
    if claim.status not in _DELETABLE_STATUSES:
        raise HTTPException(
            status_code=409,
            detail=f"Cannot delete a Travel Application in status '{claim.status}'",
        )
    if not can_delete_claim(claim, user_id, role):
        raise HTTPException(
            status_code=403,
            detail="Only the applicant can delete this Travel Application",
        )

    # travel_application_id is ON DELETE SET NULL, so a referencing TRV would
    # silently lose its authorization basis. Unreachable today (the TRV gate
    # requires an APPROVED TRA, and approved is not deletable) — one query to
    # keep it that way if the two rules ever drift.
    referencing = (await db.execute(
        sa_select(func.count()).select_from(EC)
        .where(EC.travel_application_id == claim_id)
    )).scalar_one()
    if referencing:
        raise HTTPException(
            status_code=409,
            detail="This Travel Application is referenced by a travel expense claim",
        )

    # Drop attachment blobs before the rows cascade away, otherwise file-api
    # accumulates orphans. Best-effort: the claim going away matters more.
    for att in claim.attachments:
        if att.file_id:
            try:
                await delete_from_file_server(uuid.UUID(att.file_id), token)
            except Exception:
                logger.warning("file-api delete failed for %s; continuing", att.file_id)

    await expense_crud.delete_claim(db, claim)
    await db.commit()


def _numbers(nums: list[int]) -> str:
    """[1, 3, 4] -> "1, 3 and 4"."""
    said = [str(n) for n in nums]
    return f"{', '.join(said[:-1])} and {said[-1]}" if len(said) > 1 else said[0]


def empty_line_problem(claim) -> str | None:
    """Why this claim's lines cannot be submitted yet, or None (ISS-0404).

    A draft may be saved with a 0 km trip or an empty travel line; an approver
    must not get one. Empty = no description (besides the "[Category]" the form
    puts in front) and no amount — a line with either of them is let through."""
    if claim.claim_type == "MIL":
        zero = [t.trip_number for t in claim.trip_items if t.distance_km <= 0]
        if len(zero) == 1:
            return f"Trip {zero[0]} has 0 km. Enter its distance or remove the trip before submitting."
        if zero:
            return (f"Trips {_numbers(zero)} have 0 km. "
                    "Enter their distance or remove the trips before submitting.")
    if claim.claim_type == "TRV":
        empty = [li.line_number for li in claim.line_items
                 if li.total_amount == 0 and not re.sub(r"^\[[^\]]*\]", "", li.description).strip()]
        if len(empty) == 1:
            return (f"Line {empty[0]} has no description and no amount. "
                    "Fill it in or remove it before submitting.")
        if empty:
            return (f"Lines {_numbers(empty)} have no description and no amount. "
                    "Fill them in or remove them before submitting.")
    return None


@router.post("/{claim_id}/action", response_model=ExpenseClaimResponse)
async def expense_action(
    claim_id: uuid.UUID,
    body: ExpenseActionRequest,
    db: SessionDep,
    user: CurrentUserDep,
    token: BearerTokenDep,
):
    """Submit, approve, return, reject, recall, or cancel an expense claim.

    All workflow actions except 'pay' are delegated to approval-api, which
    reads workflow_defs[action_key] from CompanyConfig and updates
    expense_claims.status / approval_step_idx directly in the shared DB.
    """
    claim = await expense_crud.get_by_id(db, claim_id)
    if not claim:
        raise HTTPException(status_code=404, detail="Expense claim not found")

    action = body.action.lower()
    user_id = uuid.UUID(user["sub"])

    # Only the claimant may submit their own claim. approval-api's submit branch
    # validates the STATUS and nothing else, and it cannot take a blanket
    # created_by gate of its own: an NC-imported PO's created_by is the nc-sync
    # service account, so the same rule there would lock a real person out of
    # the sign-off flow. The owner test is unambiguous per-service, so it lives
    # here. Without it, anyone who knew a claim id could push someone else's
    # half-finished draft into approval — after which the owner cannot edit it
    # (only draft/returned are editable) and has to get an approver to send it
    # back. `employee_id` is OA's owner of record; created_by is checked too so
    # an on-behalf-of draft stays submittable by whoever raised it.
    if action == "submit":
        if not can_submit_claim(claim, user_id, user.get("role", "")):
            raise HTTPException(
                status_code=403,
                detail="Only the claimant can submit this expense claim",
            )
        problem = empty_line_problem(claim)
        if problem:
            raise HTTPException(status_code=409, detail=problem)

    # EXP-007 / TRV-008: receipt-based claims require ≥1 attachment before submission.
    # A TRV made only of date-range lines is exempt: those are claimed at a
    # daily rate and an invoice is optional (business rule 2026-10-16).
    trv_all_period = claim.claim_type == "TRV" and bool(claim.line_items) and all(
        li.period_from is not None for li in claim.line_items)
    if action == "submit" and claim.claim_type in ("EXP", "TRV") and not trv_all_period:
        from sqlalchemy import func, select
        from app.models.expense import ExpenseAttachment
        att_count = (await db.execute(
            select(func.count()).select_from(ExpenseAttachment)
            .where(ExpenseAttachment.claim_id == claim_id)
        )).scalar_one()
        if att_count == 0:
            raise HTTPException(
                status_code=409,
                detail="At least one receipt attachment is required before submission",
            )

    # OA.md §7.3 Approve / Return / Reject: "never the claimant" — whatever
    # their role, System Admin included. The detail page already hides the
    # buttons (get_claim_permissions: can_approve needs `not is_owner`), but a
    # claimant who also holds a shared step (a Finance BP pool, WF-SELF-002)
    # could still decide their own claim by calling this endpoint
    # (ISS-0417/0423). approval-api's engine refuses it as well, for callers
    # that go to it directly; this gives the plain 403 first.
    if action in ("approve", "return", "reject") and claim.employee_id == user_id:
        raise HTTPException(
            status_code=403,
            detail="The claimant cannot approve, return or reject their own claim",
        )

    # 'pay' is an expense-api concern (budget booking); handled locally.
    if action == "pay":
        raise HTTPException(
            status_code=400,
            detail="Use POST /expenses/{id}/pay to record payment",
        )

    # All other actions (submit / approve / return / reject / recall / cancel)
    # are delegated to approval-api which drives the configurable workflow.
    key = _action_key(claim.claim_type)
    status_before = claim.status
    try:
        await delegate_action(key, str(claim_id), action, body.comment, token,
                              expected_step=body.expected_step)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc))

    # approval-api wrote back to the shared DB; refresh to get updated state.
    # Columns too, not only the relationships: refresh(claim, [names]) reloads
    # just those names, so status stayed whatever it was before the action.
    await db.refresh(claim)
    await db.refresh(claim, ["line_items", "trip_items", "attachments", "approval_events"])

    # The action that finished the chain files the claim's PDF, with the
    # approval record on it. Usually the last approve — but a submit can finish
    # it too when the engine skips every step, hence the status transition
    # rather than the action name. Best-effort: the approval has already
    # happened in approval-api, so a PDF failure must not turn it into an error
    # for the approver — Regenerate PDF on the claim is the retry.
    if status_before != "approved" and claim.status == "approved":
        try:
            await claim_pdf.attach_pdf(db, claim, token)
        except Exception:
            logger.warning("claim PDF generation failed for %s", claim.claim_number, exc_info=True)
            await db.rollback()
            await db.refresh(claim)          # rollback expired every column
        await db.refresh(claim, ["line_items", "trip_items", "attachments", "approval_events"])
    return ExpenseClaimResponse.model_validate(claim)


@router.post("/{claim_id}/pay", response_model=ExpenseClaimResponse)
async def record_payment(
    claim_id: uuid.UUID,
    body: PaymentRecordRequest,
    db: SessionDep,
    user: CurrentUserDep,
    token: BearerTokenDep,
):
    """Record bank transfer for an approved expense claim.

    Pure forward (Phase a A0): finance-api's unified executor owns the whole
    payment — can_pay/SoD, status flip, payment_records, posting event, the
    OA audit row AND the idempotent budget booking. Nothing OA-side anymore.
    """
    claim = await expense_crud.get_by_id(db, claim_id)
    if not claim:
        raise HTTPException(status_code=404, detail="Expense claim not found")

    # An approved TRA has total_amount 0 and must never enter the payment path.
    if claim.claim_type == "TRA":
        raise HTTPException(status_code=409, detail="Travel Applications are not payable")

    try:
        await finance_client.execute_payment(
            doc_kind="expense_claim", doc_id=claim_id, bearer_token=token,
            bank_account_id=body.bank_account_id,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc))

    await db.refresh(claim, ["line_items", "trip_items", "attachments", "approval_events"])
    return ExpenseClaimResponse.model_validate(claim)
