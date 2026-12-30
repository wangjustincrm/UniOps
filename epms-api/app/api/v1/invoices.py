"""Invoice endpoints."""
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select

from app.core.currency import same_currency
from app.core.deps import BearerToken, CurrentUserPayload, SessionDep, require_permission
from app.core.access_scope import build_scope, is_agreement_visible, scope_is_requester
from uniops_authz import has_permission

from app.core.ontology import sees_agreement_invoices, sees_freight_invoices
from app.crud import agreement as agreement_crud
from app.crud import agreement_receipt as agreement_receipt_crud
from app.crud import invoice as invoice_crud
from app.crud import po_fee as po_fee_crud
from app.schemas.po_fee import FeeLinkOut, FeeLinksPut
from app.crud import invoice_dedup
from app.crud import attach_receipts_task
from app.crud import vendor as vendor_crud
from app.crud.pr_owner import owner_id_of
from app.models.agreement import PurchaseAgreement
from app.models.po import PurchaseOrder
from app.models.pr import PurchaseRequest
from app.models.admin_audit_log import AdminAuditLog
from app.models.invoice import Invoice
from app.models.task import Task
from app.models.user import User
from app.schemas.agreement import AgreementListResponse
from app.schemas.agreement_receipt import ReceiptListResponse
from app.schemas.invoice import (
    AssignBillingPeriodRequest,
    AssignMatchRequest,
    DeclineMatchRequest,
    InvoiceChainResponse,
    InvoiceCreate,
    InvoiceDuplicateCheckResponse,
    InvoiceExceptionRequest,
    InvoiceHistoryEntry,
    InvoiceListResponse,
    InvoiceMatchRequest,
    InvoiceReceiptsRequest,
    InvoiceResponse,
    InvoiceUpdate,
    MatchReviewRequest,
    UnmatchRequest,
    SettleWithoutReceiptRequest,
)
from app.schemas.po import PoListResponse, PoResponse
from app.services.notification import queue_task_notification
from app.services.task_titles import task_title
from app.services import finance_client
from app.services.invoice_chain import build_chain
from app.services import finance_sync
from app.services import tax_prefill

router = APIRouter(prefix="/invoices", tags=["invoices"])

ApDep = Annotated[dict, Depends(require_permission("epms.invoice.match"))]
InvoiceUploadDep = Annotated[dict, Depends(require_permission("invoice_upload"))]


def _refuse_freight(inv) -> None:
    """Courier invoices (match_route='freight') are matched, finalised and
    deleted against shipments (the freight panel of its invoice page) — never against a PO or
    agreement here, which would leave its freight lines and shipments behind."""
    if inv is not None and inv.match_route == "freight":
        raise HTTPException(status_code=409,
                            detail="This is a courier invoice — it is matched to shipments on its invoice page")


async def _lock_invoice(db, invoice_id: uuid.UUID) -> Invoice | None:
    """Row-lock the invoice and reload it, for every path that turns an
    unmatched invoice into a matched one (POST /match, /mark-direct). Without
    it two concurrent requests both read `unmatched` and both write — an
    invoice matched to a PO AND sent to the Direct route is payable twice."""
    return (await db.execute(
        select(Invoice).where(Invoice.id == invoice_id).with_for_update()
        .execution_options(populate_existing=True))).scalar_one_or_none()


async def _is_ap(db, user: dict) -> bool:
    """Is this caller AP staff, regardless of an open task assignment?

    Same key and admission semantics as ApDep (primary ∪ additional roles).
    This used to be a hard-coded primary-role tuple, so a user holding
    ap_clerk only as an ADDITIONAL role passed ApDep but was treated as
    non-AP here: 403 on matching an invoice they were not assigned, and
    their own matches routed into match_review."""
    return await has_permission(
        db, uuid.UUID(user["sub"]), user.get("role") or "", "epms.invoice.match")


async def _attach_match_assignees(db, invoices: list) -> None:
    """Inject match_assignee_id / match_assignee_name onto ORM invoice instances."""
    ids = [inv.id for inv in invoices]
    if not ids:
        return
    rows = (await db.execute(
        select(Task.document_id, Task.assigned_user_id, User.full_name)
        .join(User, User.id == Task.assigned_user_id, isouter=True)
        .where(
            Task.type == "match_invoice",
            Task.document_type == "invoice",
            Task.document_id.in_(ids),
            Task.is_completed.is_(False),
        )
    )).all()
    by_doc = {r[0]: (r[1], r[2]) for r in rows}
    for inv in invoices:
        assignee = by_doc.get(inv.id)
        inv.match_assignee_id = assignee[0] if assignee else None
        inv.match_assignee_name = assignee[1] if assignee else None


async def _has_open_match_task(db, user_id: uuid.UUID, invoice_id: uuid.UUID) -> bool:
    """Return True if the user has an open match_invoice task for this invoice."""
    row = (await db.execute(select(Task.id).where(
        Task.type == "match_invoice",
        Task.document_type == "invoice",
        Task.document_id == invoice_id,
        Task.assigned_user_id == user_id,
        Task.is_completed.is_(False),
    ))).scalar_one_or_none()
    return row is not None


async def _require_invoice_match_access(db, user: dict, inv) -> None:
    """Authorise by THIS INVOICE's own match permission — AP staff, its
    uploader, or the holder of an open match_invoice task on it — never a
    generic scope, or an assignee with no related PR sees zero candidates
    and deadlocks. Shared by every invoice-scoped candidate endpoint
    (match-candidates, agreement-candidates, and agreement receipts) so all
    three enforce the identical rule instead of hand-rolled copies that can
    silently drift apart (review finding, Task 10 round 2 Finding B: the
    receipt endpoint used to gate on the generic epms.agreement.read instead
    of this, and several roles that can legitimately match an invoice — e.g.
    warehouse_staff, its own uploader — don't hold that permission, so they
    403'd on the receipt list and fell back to the no-evidence settlement
    path, silently bypassing the evidence chain Tasks 1-9 built)."""
    caller_id = uuid.UUID(user["sub"])
    is_uploader = inv.uploaded_by == caller_id
    if (not is_uploader and not await _is_ap(db, user)
            and not await _has_open_match_task(db, caller_id, inv.id)):
        raise HTTPException(status_code=403, detail="Not allowed to match this invoice")


async def _match_po_condition(db, user: dict, inv):
    """ISS-0173 (Cassie, 07/12/2026, option C): which POs a caller may allocate
    this invoice to. AP, and any role whose PO scope is unrestricted, keep every
    same-vendor PO (None = no extra filter). Everyone else — an assignee or the
    invoice's own uploader — gets their own POs (their PO scope: own PRs, POs
    they created, POs on their tasks) plus their department's POs, "department"
    meaning what `is_pr_in_departments` means: the PR is charged to one of the
    department's cost centers or was raised by one of its members. POs this
    invoice is already allocated to stay, so a re-match never loses them."""
    if await _is_ap(db, user):
        return None
    scope = await build_scope(db, user)
    if scope["po_subq"] is None:
        return None
    from sqlalchemy import or_
    from app.models.cost_center import CostCenter
    from app.models.invoice_allocation import InvoicePoAllocation
    conds = [PurchaseOrder.id.in_(scope["po_subq"]),
             PurchaseOrder.id.in_(select(InvoicePoAllocation.po_id)
                                  .where(InvoicePoAllocation.invoice_id == inv.id))]
    if inv.po_id is not None:
        conds.append(PurchaseOrder.id == inv.po_id)
    dept_id = (await db.execute(
        select(User.department_id).where(User.id == uuid.UUID(user["sub"]))
    )).scalar_one_or_none()
    if dept_id is not None:
        conds.append(PurchaseOrder.pr_id.in_(select(PurchaseRequest.id).where(or_(
            PurchaseRequest.cost_center_id.in_(
                select(CostCenter.id).where(CostCenter.department_id == dept_id)),
            PurchaseRequest.created_by.in_(
                select(User.id).where(User.department_id == dept_id)),
        ))))
    return or_(*conds)


async def _require_match_pos_allowed(db, user: dict, inv, po_ids) -> None:
    """The match POST's half of _match_po_condition: refuse a PO the caller's
    candidate list would not show them (ISS-0173)."""
    po_ids = {p for p in po_ids if p is not None}
    if not po_ids:
        return
    cond = await _match_po_condition(db, user, inv)
    if cond is None:
        return
    allowed = set((await db.execute(
        select(PurchaseOrder.id).where(PurchaseOrder.id.in_(po_ids), cond)
    )).scalars().all())
    if po_ids - allowed:
        raise HTTPException(status_code=403, detail=(
            "You can match this invoice only to your own POs or your department's POs — "
            "ask AP to match it"))


async def _is_agreement_owner(db, user: dict, inv) -> bool:
    """Is the caller the named owner of the agreement this invoice is matched
    to? The owner runs the agreement day to day and is the one who knows which
    month a bill belongs to, so moving the invoice's billing period is theirs
    to do as well as AP's (user decision 2026-10-13)."""
    if inv.agreement_id is None:
        return False
    owner_id = (await db.execute(
        select(PurchaseAgreement.owner_id).where(PurchaseAgreement.id == inv.agreement_id)
    )).scalar_one_or_none()
    return owner_id is not None and owner_id == uuid.UUID(user["sub"])


async def _has_open_attach_receipts_task(db, user_id: uuid.UUID, invoice_id: uuid.UUID) -> bool:
    return (await db.execute(select(Task.id).where(
        Task.type == "attach_receipts", Task.document_type == "invoice",
        Task.document_id == invoice_id, Task.assigned_user_id == user_id,
        Task.is_completed.is_(False),
    ).limit(1))).first() is not None


async def _require_invoice_receipt_access(db, user: dict, inv) -> None:
    """Who may list / attach receipts on an agreement invoice, or settle it
    without evidence: everyone _require_invoice_match_access admits, plus the
    agreement's owner and whoever holds the invoice's open attach_receipts task
    (the owner's fallback, a department manager).

    The owner records the delivery notes on the agreement and is the one who
    knows which of them a statement covers. Before this, an invoice AP had
    matched straight to the agreement could not be handed to them at all —
    assign-match only runs on unmatched/exception — and the owner opening it
    got a 403 the page showed as "Couldn't load this agreement's receipts"
    (user report 2026-10-20, AGR-202608-0008)."""
    caller_id = uuid.UUID(user["sub"])
    if await _is_agreement_owner(db, user, inv):
        return
    if await _has_open_attach_receipts_task(db, caller_id, inv.id):
        return
    try:
        await _require_invoice_match_access(db, user, inv)
    except HTTPException:
        raise HTTPException(status_code=403,
                            detail="Not allowed to attach receipts to this invoice")


async def _can_read_invoice(db, user: dict, inv, scope: dict) -> bool:
    """The invoice detail read gate, shared by GET /{id} and GET /{id}/chain.

    The chain endpoint used to hand-roll a shorter copy (is_visible only), so a
    caller who could open the invoice through the agreement arm below — e.g. a
    requester who owns the agreement — 404'd on the chain, and the page could
    not tell them a PA already locks the invoice."""
    caller_id = uuid.UUID(user["sub"])
    # Assigned to match it: the task in their inbox links here, so it opens
    # even for a role whose matrix row has no invoice view (a buyer or a
    # warehouse lead AP hands a courier invoice to) — otherwise the task is
    # a dead link. Personal assignment only (assigned_user_id = caller).
    if await _has_open_match_task(db, caller_id, inv.id):
        return True
    # Access Control Matrix gate — treat absence of view_invoice as not-found.
    if not scope["perms"].get("view_invoice", False):
        return False
    if not scope["restrict"]:
        return True
    # The receipt hand-off: an attach_receipts task can land on a department
    # manager whose scope does not otherwise reach this invoice. (The open
    # match task is checked above, before the matrix view gate.)
    if await _has_open_attach_receipts_task(db, caller_id, inv.id):
        return True
    # Matcher retention: the person who performed the match retains detail visibility
    # even after their task is completed (you can see what you acted on).
    if inv.matched_by == caller_id:
        return True
    # An invoice matched to an agreement is part of that agreement's record,
    # and that record is gated on epms.agreement.read with no row scope —
    # the same rule list_invoices applies to the agreement-scoped listing.
    # Without this the agreement page lists the invoice and clicking it
    # 404s, which trades an empty list for a dead link.
    if inv.agreement_id is not None and await has_permission(
        db, scope["user_id"], scope["role"], "epms.agreement.read"
    ) and await is_agreement_visible(db, inv.agreement_id, scope):
        return True
    # Same widening as the list: a courier invoice is worked by the freight manager.
    if inv.match_route == "freight" and await sees_freight_invoices(db, scope):
        return True
    return await invoice_crud.is_visible(db, inv, scope)


def build_exception_task(inv, reason: str | None, actor_id: uuid.UUID | None) -> Task:
    """Construct (but do not persist/commit/notify) the resolve_exception
    AP-pool task for an invoice.

    Pulled out of _sync_exception_task so the one-shot backfill script
    (scripts/backfill_exception_tasks.py — invoices that reached
    status='exception' before this feature existed and so never got a task)
    can build the exact same task shape instead of a second hand-rolled copy
    that would drift out of sync with the live path.
    """
    return Task(
        type="resolve_exception", priority="normal",
        document_type="invoice", document_id=inv.id,
        document_number=inv.internal_ref,
        # 角色池(无指派人)——与 review_match 同理,这样才能命中共享邮箱。
        assigned_role="ap_clerk",
        created_by=actor_id,
        title=task_title("Resolve Match Exception", inv.internal_ref),
        description=(
            f"Invoice {inv.internal_ref} could not be matched within tolerance: "
            f"{reason} Please resolve the exception or return "
            f"the invoice to the supplier."
        ),
        vendor=inv.vendor_name, amount=inv.total_amount,
    )


async def _sync_exception_task(db, inv, result, actor_id: uuid.UUID) -> None:
    """Open (or close) the resolve_exception AP task for an invoice, given the
    outcome of a match/review action.

    Whole-branch review (finding 3): this used to live inline in the direct
    match_invoice() endpoint only. A delegate's over-tolerance match routes
    through match_review status first (require_review gate) — when AP later
    confirms it in the review panel, review_match() flips the status to
    "exception" same as a direct match would, but nothing downstream ever
    raised the task, so the delegate → AP-confirms → exception path (the
    scenario this branch exists to serve) landed in exception silently. Both
    call sites now share this helper so neither can drift out of sync again.
    """
    now_ts = datetime.now(timezone.utc)
    existing_exc_task = (await db.execute(select(Task).where(
        Task.type == "resolve_exception", Task.document_type == "invoice",
        Task.document_id == inv.id, Task.is_completed.is_(False),
    ))).scalar_one_or_none()
    if result.status == "exception":
        if existing_exc_task is None:
            exc_task = build_exception_task(inv, result.exception_reason, actor_id)
            db.add(exc_task)
            await db.flush()
            await db.refresh(exc_task)
            # Queued in the same commit as the task, so the notifier never sees the
            # row without its variables (or with the previous assignee).
            queue_task_notification(exc_task, extra_vars={"invoice_number": inv.internal_ref})
            await db.commit()
    elif existing_exc_task is not None:
        existing_exc_task.is_completed = True
        existing_exc_task.completed_at = now_ts
        existing_exc_task.completed_by = actor_id


async def _close_open_match_tasks(db, invoice_id, actor_id: uuid.UUID,
                                  *, exclude_task_id=None) -> None:
    """Close every open match_invoice task on an invoice that no longer needs one.

    Deliberately NOT filtered on `assigned_user_id != actor_id`: SQL's `<>` is
    NULL-blind, so a task decline_match bounced back to the ap_clerk POOL
    (assigned_user_id NULL, see that endpoint) matched neither the "mine" query
    nor the "everyone else's" one, and survived the match forever. Callers that
    already closed their own task pass its id as exclude_task_id instead.
    """
    conds = [
        Task.type == "match_invoice", Task.document_type == "invoice",
        Task.document_id == invoice_id, Task.is_completed.is_(False),
    ]
    if exclude_task_id is not None:
        conds.append(Task.id != exclude_task_id)
    now_ts = datetime.now(timezone.utc)
    for t in (await db.execute(select(Task).where(*conds))).scalars().all():
        t.is_completed = True
        t.completed_at = now_ts
        t.completed_by = actor_id


async def _on_invoice_matched(db, invoice) -> None:
    """发票 match 后,对**每一个**被这张发票买单的 PO 按是否达成 3-way 分流:
    - 已收货 → create_pa 任务(Requester)
    - 未收货 → confirm_receipt 催收货(物理→warehouse_staff 池 / 服务→Requester)

    一票多 PO 时表头 Invoice.po_id 只是其中一个;其余 PO 靠
    invoice_po_allocations 挂上来,同样要拿到任务,否则它们的货款没人提付款
    申请(生产 PO-400-2607-12)。3-way 判定统一走
    crud.po.po_has_three_way_matched_invoice —— 对表头 PO 等价于原来的
    `invoice.gr_id is not None`,对分摊 PO 则要求该 PO 自己有 GR。
    """
    from app.crud.po import po_collection_cleared, po_has_three_way_matched_invoice
    from app.models.invoice_allocation import InvoicePoAllocation
    from app.schemas.gr import is_physical

    po_ids: list[uuid.UUID] = []
    if invoice.po_id:
        po_ids.append(invoice.po_id)
    for pid in (await db.execute(
        select(InvoicePoAllocation.po_id)
        .where(InvoicePoAllocation.invoice_id == invoice.id).distinct()
    )).scalars().all():
        if pid not in po_ids:
            po_ids.append(pid)
    if not po_ids:
        return

    for po_id in po_ids:
        po = (await db.execute(
            select(PurchaseOrder).where(PurchaseOrder.id == po_id)
        )).scalar_one_or_none()
        if po is None:
            continue
        pr = None
        if po.pr_id:
            pr = (await db.execute(
                select(PurchaseRequest).where(PurchaseRequest.id == po.pr_id)
            )).scalar_one_or_none()

        three_way = (invoice.status == "matched"
                     and await po_has_three_way_matched_invoice(db, po.id))
        if three_way:
            # Collection gate (ISS-0146): received but not yet collected → no
            # create_pa yet; crud.gr raises it when the goods are collected.
            # No confirm_receipt either — there IS a receipt.
            if await po_collection_cleared(db, po):
                await _create_or_renotify_create_pa(db, po, pr, invoice)   # = 原 create_pa 逻辑抽出
        else:
            await _create_or_renotify_confirm_receipt(db, po, pr, invoice, is_physical(po.type))


async def _close_open_confirm_receipt(db, po_id) -> None:
    """收货已经有证据了 —— 关掉这个 PO 上还开着的催收货任务。

    在这个改动之前,全仓只有 crud.gr._on_three_way_reached 会关 confirm_receipt,
    而它只在 **GR 创建时**被调用。三方从别的路径达成时(生产 PO-089-2607-14:
    AP 手工重新 match,同一次请求里 gr_id 落库、create_pa 建了出来)那条催办
    没有任何代码碰它,于是永久挂在仓管的 Task Inbox 里,指向一张一天前就已经
    收完货、付完款的 PO。另一个关闭点 _withdraw_orphaned_po_tasks 只在**解绑
    发票**时跑,条件还是「PO 上再没有任何 matched 发票」—— 正好相反。
    """
    now = datetime.now(timezone.utc)
    rows = (await db.execute(select(Task).where(
        Task.type == "confirm_receipt", Task.document_type == "po",
        Task.document_id == po_id, Task.is_completed.is_(False),
    ))).scalars().all()
    for t in rows:
        t.is_completed = True
        t.completed_at = now


async def _create_or_renotify_create_pa(db, po, pr, invoice) -> None:
    """
    After an invoice is 3-way matched (has a GR), raise a create_pa task.

    Normal POs route to the linked PR's requester (personal assignee). NC-imported
    POs have no PR/requester, so they route to the erp_pa_officer pool
    (assigned_role + NULL assignee → broadcast to every holder of that role).
    A non-NC PO without a PR still gets no task (unchanged legacy behaviour).
    """
    # 先关催办,再决定建不建 create_pa:三方已经达成,货到底收没收这个问题已经
    # 有答案了,不该再挂着一条问它的任务 —— 哪怕下面因为没有 PR 而不建 create_pa。
    await _close_open_confirm_receipt(db, po.id)
    is_nc_orphan = pr is None and po.source == "nc"
    if pr is None and not is_nc_orphan:   # non-NC PO with no PR → don't build create_pa
        return
    # .first(): a PO that already carries duplicates (ISS-0172 follow-up) must
    # re-notify on one of them, not 500 on MultipleResultsFound.
    existing = (await db.execute(select(Task).where(
        Task.type == "create_pa", Task.document_type == "po",
        Task.document_id == po.id, Task.is_completed.is_(False),
    ).order_by(Task.created_at.desc()))).scalars().first()
    if existing is not None:
        queue_task_notification(existing, extra_vars={"invoice_number": invoice.internal_ref})
        return
    if is_nc_orphan:
        assigned_role, assigned_user_id = "erp_pa_officer", None
    else:
        assigned_role, assigned_user_id = "requester", pr.created_by
    task = Task(
        type="create_pa", priority="normal", document_type="po",
        document_id=po.id, document_number=po.number,
        assigned_role=assigned_role, assigned_user_id=assigned_user_id,
        title=task_title("Create Payment Application", po.number),
        description=(f"Invoice {invoice.internal_ref} has been matched to PO {po.number}. "
                     f"Please create a Payment Application to proceed with vendor payment."),
        vendor=po.vendor_name, amount=po.total,
    )
    db.add(task)
    await db.flush()
    await db.refresh(task)
    queue_task_notification(task, extra_vars={"invoice_number": invoice.internal_ref})


async def _create_or_renotify_confirm_receipt(db, po, pr, invoice, physical: bool) -> None:
    """
    After an invoice is matched to a PO without a GR yet, nudge someone to
    confirm receipt (physical → warehouse_staff pool; service → the PR's
    service OWNER, which falls back to its requester — crud.pr_owner).

    Never nudge a PO that already shows receipt evidence. The 3-way test above
    should have routed those to create_pa, so reaching here with goods already
    in the building means some other condition failed — and a nudge nobody can
    satisfy is worse than no nudge: these are exactly the POs (no GR document,
    only received_qty) where "go create a GR" will never happen.
    """
    from app.crud.po import po_has_receipt_evidence

    if await po_has_receipt_evidence(db, po.id):
        await _close_open_confirm_receipt(db, po.id)
        return
    if po.source == "nc":
        # Nobody here can answer this nudge: a PO mirrored from NC takes no
        # receipt made in EPMS (api/v1/gr.py _refuse_nc_mirror). Its receipt
        # arrives with the NC sync, which links it to this invoice and lets the
        # Task Inbox raise create_pa.
        return
    existing = (await db.execute(select(Task).where(
        Task.type == "confirm_receipt",
        Task.document_type == "po",
        Task.document_id == po.id,
        Task.is_completed.is_(False),
    ))).scalar_one_or_none()
    if existing is not None:
        queue_task_notification(existing, extra_vars={"invoice_number": invoice.internal_ref})
        return
    if physical:
        assigned_role, assigned_user_id = "warehouse_staff", None
    else:
        # Same assignee rule as the completion-date sweep
        # (tasks/service_gr_due.py) — the two paths raise the SAME
        # confirm_receipt task on the same PO and reuse each other's row, so a
        # different rule here would mean whichever fired first decided who
        # owns it. assigned_role keeps its "requester" pool label.
        assigned_role = "requester"
        assigned_user_id = owner_id_of(pr) if pr else None
    task = Task(
        type="confirm_receipt", priority="normal",
        document_type="po", document_id=po.id, document_number=po.number,
        assigned_role=assigned_role, assigned_user_id=assigned_user_id,
        title=task_title("Confirm Goods Receipt", po.number),
        description=(f"Invoice {invoice.internal_ref} has been matched to PO {po.number} "
                     f"but goods/service is not received yet. Please confirm receipt and create a GR."),
        vendor=po.vendor_name, amount=po.total,
    )
    db.add(task)
    await db.flush()
    await db.refresh(task)
    queue_task_notification(task, extra_vars={"invoice_number": invoice.internal_ref})


@router.get("", response_model=InvoiceListResponse)
async def list_invoices(
    db: SessionDep,
    user: CurrentUserPayload,
    status: str | None = Query(default=None),
    vendor_id: uuid.UUID | None = Query(default=None),
    po_id: uuid.UUID | None = Query(default=None),
    agreement_id: uuid.UUID | None = Query(default=None),
    search: str | None = Query(default=None),
    sort: str | None = Query(
        default=None,
        description=(
            "Column key from crud.invoice.INVOICE_SORTABLE (unknown key -> 422); "
            "the legacy `-due_date` still means due_date descending. "
            "Omit for the default newest-first order."
        ),
    ),
    dir: Literal["asc", "desc"] = Query(default="asc"),
    overdue: bool = Query(
        default=False,
        description="Only invoices past their due date and not yet paid.",
    ),
    route: str | None = Query(
        default=None,
        pattern="^(po|agreement|freight|direct)$",
        description="po | agreement | freight | direct. 'po' includes legacy rows with no route.",
    ),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, le=200),
):
    scope = await build_scope(db, user)
    # Access Control Matrix gate — return empty when view_invoice is disabled.
    if not scope["perms"].get("view_invoice", False):
        return InvoiceListResponse(items=[], total=0)
    # own_uploads/task_user_id only WIDEN an already-restricted scope (OR-ed into
    # the PO-scope conditions in get_all). When the user is unrestricted
    # (po_subq=None, restrict=False) they must see ALL invoices — gating both on
    # restrict prevents own_uploads from collapsing the OR into
    # "uploaded_by == me" and hiding everyone else's invoices from a
    # requester-base user who also holds an unrestricted role (e.g. requester +
    # procurement_manager). task_user_id was already gated; own_uploads was not.
    own_uploads = scope["user_id"] if (scope_is_requester(scope) and scope["restrict"]) else None  # ISS-0282
    task_uid = uuid.UUID(user["sub"]) if scope["restrict"] else None
    po_subq = scope["po_subq"]
    # Listing scoped TO ONE AGREEMENT follows the agreement's own read gate, not
    # the invoice module's PO-chain scope.
    #
    # An agreement invoice has po_id NULL — the whole point of the route — so
    # `Invoice.po_id.in_(po_subq)` can never match one, and the two widening
    # conditions beside it (own uploads, own open task) only catch invoices the
    # caller personally handled. A requester, who holds epms.agreement.read and
    # view_invoice in the default matrix, therefore opened an agreement and read
    # "No invoices matched to this agreement yet" while seven were matched to it
    # — with the receipts that reconcile those invoices listed in full higher up
    # the same page. The page did not show less; it asserted something false.
    #
    # Everything else that page renders is gated on epms.agreement.read alone
    # with no row scope: the agreement itself (api/v1/agreements.py), its
    # receipts (api/v1/agreement_receipts.py). The invoice sub-list was the one
    # member inheriting a scope its siblings do not have. This aligns it.
    #
    # The widening is confined to the agreement_id filter: the general invoice
    # list, and every po_id-scoped call, keep the PO-chain scope untouched.
    #
    # Both halves are required. has_permission is WHETHER this caller works
    # with agreements (and it, not scope["perms"], because only it carries the
    # system_admin short-circuit — see its docstring); is_agreement_visible is
    # WHICH ones. The first version of this shipped with only the permission
    # half, which handed every agreement's invoices to any requester — the
    # default matrix grants them epms.agreement.read.
    if agreement_id is not None and await has_permission(
        db, scope["user_id"], scope["role"], "epms.agreement.read"
    ) and await is_agreement_visible(db, agreement_id, scope):
        po_subq = own_uploads = task_uid = None
    items, total = await invoice_crud.get_all(
        db, status=status, vendor_id=vendor_id, po_id=po_id, agreement_id=agreement_id, search=search,
        sort=sort, dir=dir, overdue=overdue, route=route,
        po_ids_subq=po_subq,
        own_uploads_user_id=own_uploads,
        task_user_id=task_uid,
        # Courier invoices are uploaded and matched on the Invoices page by
        # epms.freight.manage holders, who are often PO-restricted.
        freight_visible=task_uid is not None and await sees_freight_invoices(db, scope),
        # Agreement invoices hang off no PO either: the general list admits the
        # ones whose agreement the caller can open — the same arm the detail
        # gate (_can_read_invoice) has, so search finds what the agreement
        # page links to.
        agreement_visible=task_uid is not None and await sees_agreement_invoices(db, scope),
        agr_ids_subq=scope["agr_subq"],
        direct_subq=scope.get("direct_subq") if task_uid is not None else None,
        page=page, page_size=page_size,
    )
    await _attach_match_assignees(db, items)
    await invoice_crud.attach_claimed_receipts(db, items)
    return InvoiceListResponse(items=items, total=total)


@contextmanager
def _dedup_errors():
    """crud.invoice_dedup's refusals as HTTP errors (PRD INV-004)."""
    try:
        yield
    except invoice_dedup.DuplicateInvoice as e:
        raise HTTPException(status_code=409, detail=str(e))
    except invoice_dedup.UncheckableInvoiceNumber as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.get("/duplicate-check", response_model=InvoiceDuplicateCheckResponse)
async def duplicate_check(
    vendor_id: uuid.UUID,
    vendor_invoice_number: str,
    db: SessionDep,
    user: InvoiceUploadDep,
    exclude_id: uuid.UUID | None = None,
):
    """The upload form's live check — the same rule POST /invoices enforces.

    Against every invoice, so it tells an uploader about a copy they cannot
    open; it gives away only that copy's reference and status, which the 409
    on upload would name anyway. Declared before /{invoice_id} so that route
    does not swallow the path."""
    vendor = await vendor_crud.get_by_id(db, vendor_id)
    if vendor is None:
        raise HTTPException(status_code=404, detail="Vendor not found")
    try:
        hit = await invoice_dedup.find_duplicate(
            db, vendor.id, vendor.name, vendor_invoice_number, exclude_id=exclude_id)
    except invoice_dedup.UncheckableInvoiceNumber as e:
        return {"duplicate": False, "uncheckable": True, "detail": str(e)}
    if hit is None:
        return {"duplicate": False, "uncheckable": False, "detail": None}
    return {"duplicate": True, "uncheckable": False,
            "detail": str(invoice_dedup.DuplicateInvoice(vendor.name, vendor_invoice_number, hit)),
            "existing_ref": hit.ref}


@router.post("", response_model=InvoiceResponse, status_code=201)
async def upload_invoice(body: InvoiceCreate, db: SessionDep, user: InvoiceUploadDep, token: BearerToken):
    vendor = await vendor_crud.get_by_id(db, body.vendor_id)
    if vendor is None:
        raise HTTPException(status_code=404, detail="Vendor not found")
    # A carrier's invoice is always a courier invoice (matched to shipments,
    # paid by a Freight PA) — never a PO / agreement invoice. The upload form
    # switches to the courier review on its own; this keeps the rule for any
    # other caller.
    from app.models.freight import FreightCarrier
    if (await db.execute(select(FreightCarrier.id).where(
            FreightCarrier.vendor_id == body.vendor_id, FreightCarrier.is_active.is_(True))
            .limit(1))).scalar_one_or_none() is not None:
        raise HTTPException(status_code=409, detail=(
            f"{vendor.name} is a courier (Freight → Carriers) — its invoices are courier "
            "invoices, read per shipment and matched to tracking numbers"))
    # INV-004 — against every invoice, not only those this user can see.
    with _dedup_errors():
        await invoice_dedup.ensure_unique(db, vendor.id, vendor.name, body.vendor_invoice_number)
        async with invoice_dedup.key_violation_as_duplicate(vendor.name, body.vendor_invoice_number):
            inv = await invoice_crud.create(
                db, body, vendor_name=vendor.name, uploaded_by=uuid.UUID(user["sub"])
            )
    await tax_prefill.apply_tax_prefill(db, inv, token)   # 新增
    await finance_sync.sync_ap_invoice(db, inv, token)
    return inv


@router.get("/fee-link-candidates")
async def fee_link_candidates(
    db: SessionDep, _: ApDep,
    q: str | None = Query(default=None, max_length=100),
    limit: int = Query(default=50, ge=1, le=500),
    fee_type: str | None = Query(default=None, pattern="^(freight|customs|other)$"),
):
    """POs (with their arrivals) a freight / customs invoice can be linked to —
    NC orders with an arrival and approved EPMS POs — latest arrival first, plus the total that match — searched by
    PO number, vendor or arrival number, never filtered by the invoice's own
    vendor (a forwarder, not the PO's supplier)."""
    return await po_fee_crud.search_candidate_pos(db, q, limit, fee_type)


@router.get("/{invoice_id}/fee-links", response_model=list[FeeLinkOut])
async def get_fee_links(invoice_id: uuid.UUID, db: SessionDep, user: CurrentUserPayload):
    inv = await invoice_crud.get_by_id(db, invoice_id)
    if inv is None or not await _can_read_invoice(db, user, inv, await build_scope(db, user)):
        raise HTTPException(status_code=404, detail="Invoice not found")
    return await po_fee_crud.list_for_invoice(db, invoice_id)


@router.put("/{invoice_id}/fee-links", response_model=list[FeeLinkOut])
async def put_fee_links(invoice_id: uuid.UUID, body: FeeLinksPut, db: SessionDep, user: ApDep):
    """Replace which raw-material PO arrivals this fee invoice belongs to.
    Only a record of where the cost came from: the invoice's status, route and
    payment are untouched (design: 2026-10-23-po-fee-invoices)."""
    inv = await invoice_crud.get_by_id(db, invoice_id)
    if inv is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    links = [po_fee_crud.LinkIn(fee_type=l.fee_type, po_id=l.po_id, gr_id=l.gr_id,
                                invoice_line_id=l.invoice_line_id, note=l.note) for l in body.links]
    try:
        before, after = await po_fee_crud.replace_for_invoice(
            db, inv, links, actor_id=uuid.UUID(user["sub"]))
    except po_fee_crud.FeeLinkInvalid as exc:
        raise HTTPException(status_code=422, detail=str(exc))

    def _brief(rows: list[dict]) -> list[str]:
        return sorted(f"{r['fee_type']}:{r['po_number']}/{r['gr_number'] or '-'}"
                      + (f"@{r['invoice_line_id']}" if r["invoice_line_id"] else "")
                      + (f" ({r['note']})" if r.get("note") else "") for r in rows)
    if _brief(before) != _brief(after):
        db.add(AdminAuditLog(
            actor_id=uuid.UUID(user["sub"]), actor_email=user.get("email", ""),
            action="edit", system="epms", entity="invoice",
            record_id=inv.id, record_number=inv.internal_ref,
            before={"fee_links": _brief(before)}, after={"fee_links": _brief(after)},
        ))
    await db.commit()
    return after


@router.get("/{invoice_id}", response_model=InvoiceResponse)
async def get_invoice(invoice_id: uuid.UUID, db: SessionDep, user: CurrentUserPayload):
    inv = await invoice_crud.get_by_id(db, invoice_id)
    if inv is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    scope = await build_scope(db, user)
    if not await _can_read_invoice(db, user, inv, scope):
        raise HTTPException(status_code=404, detail="Invoice not found")
    await _attach_match_assignees(db, [inv])
    await invoice_crud.attach_claimed_receipts(db, [inv])
    await invoice_crud.attach_cumulative_variance(db, inv)
    await invoice_crud.attach_gr_value_pre_tax(db, inv)
    # AGR-032: receipt evidence is frozen while a non-cancelled PA lists the
    # invoice. Name that PA so the Receipt Evidence panel can lock up front
    # instead of answering the click with the 422 (ISS-0134).
    if inv.agreement_id is not None:
        held = await invoice_crud._invoice_referenced_by_active_pa(db, inv.id)
        inv.receipts_locked_by_pa = held.pa_number if held is not None else None
    return inv


@router.get("/{invoice_id}/chain", response_model=InvoiceChainResponse)
async def invoice_chain(invoice_id: uuid.UUID, db: SessionDep, user: CurrentUserPayload):
    """Match PO -> Link GR -> Create PA -> Payment for one invoice.

    Read-only. Visibility follows the invoice's own read gate exactly (a
    caller who cannot open the invoice gets the same 404 here), and the two
    PA-owned steps are additionally gated on view_pa so this cannot become a
    side channel onto payment state.
    """
    inv = await invoice_crud.get_by_id(db, invoice_id)
    if inv is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    scope = await build_scope(db, user)
    if not await _can_read_invoice(db, user, inv, scope):
        raise HTTPException(status_code=404, detail="Invoice not found")
    return await build_chain(db, inv, can_view_pa=scope["perms"].get("view_pa", False))


async def _guard_unmatch(db, inv) -> None:
    """The three things that make reversing a match unsafe.

    The predicate itself lives in crud.invoice.gr_unlink_blocker — Data
    Maintenance has to refuse a GR delete on exactly these three conditions,
    and two hand-kept copies of a safety check are two copies that drift. Only
    the wording is ours: this one talks to the person who clicked Unmatch.
    """
    blocker = await invoice_crud.gr_unlink_blocker(db, inv)
    if blocker is None:
        return
    if blocker.code == "agreement":
        raise HTTPException(
            status_code=422,
            detail=("This invoice is matched to an agreement, not a PO. Use Unmatch "
                    "Agreement instead — that route also releases the claimed receipts "
                    "and schedule rows this action would leave stranded."),
        )
    _raise_payment_blocker(blocker)


def _raise_payment_blocker(blocker) -> None:
    """The 422 for gr_unlink_blocker / payment_blocker's two payment codes."""
    if blocker.code == "in_payment":
        raise HTTPException(
            status_code=422,
            detail=(f"This invoice has already entered payment (status '{blocker.invoice_status}'). "
                    "Unmatching it would leave the payment without the evidence it was "
                    "approved on."),
        )
    raise HTTPException(
        status_code=422,
        detail=(f"Payment Application {blocker.pa_number} ({blocker.pa_status}) still claims this "
                "invoice. Cancel that payment application first."),
    )


async def _po_has_matched_invoice(db, po_id: uuid.UUID) -> bool:
    """Any invoice still matched to this PO, by header link or allocation —
    the weaker sibling of po_has_three_way_matched_invoice (no receipt
    requirement), which is what a confirm_receipt task waits on."""
    from app.models.invoice_allocation import InvoicePoAllocation

    header = (await db.execute(
        select(Invoice.id).where(Invoice.po_id == po_id,
                                 Invoice.status.in_(("matched", "exception", "match_review",
                                                     "approved", "paid"))).limit(1)
    )).scalar_one_or_none()
    if header is not None:
        return True
    return (await db.execute(
        select(InvoicePoAllocation.invoice_id)
        .join(Invoice, Invoice.id == InvoicePoAllocation.invoice_id)
        .where(InvoicePoAllocation.po_id == po_id).limit(1)
    )).scalar_one_or_none() is not None


async def _withdraw_orphaned_po_tasks(db, po_ids: list[uuid.UUID]) -> dict:
    """Close the tasks an unmatch just removed the justification for — and only
    those.

    These tasks hang off the PO, not off the invoice, so "this invoice was
    unmatched" is NOT sufficient reason to close them: another invoice may
    still be entitled to the same task. Each PO is re-decided from scratch
    against `po_has_three_way_matched_invoice`, which IS the PA receipt gate —
    so a PO whose gate would still admit a PA keeps its create_pa task, and
    the two can never disagree. (Closing tasks indiscriminately is how a
    document ends up with zero open tasks and nobody able to act on it.)
    """
    from app.crud.po import po_has_three_way_matched_invoice

    now = datetime.now(timezone.utc)
    summary: dict[str, list[str]] = {"create_pa_closed": [], "confirm_receipt_closed": []}

    for po_id in po_ids:
        checks = (
            ("create_pa", not await po_has_three_way_matched_invoice(db, po_id)),
            ("confirm_receipt", not await _po_has_matched_invoice(db, po_id)),
        )
        for task_type, orphaned in checks:
            if not orphaned:
                continue
            rows = (await db.execute(select(Task).where(
                Task.type == task_type, Task.document_type == "po",
                Task.document_id == po_id, Task.is_completed.is_(False),
            ))).scalars().all()
            for t in rows:
                t.is_completed = True
                t.completed_at = now
                summary[f"{task_type}_closed"].append(str(t.id))
    await db.flush()
    return summary


async def _audit_unmatch(db, inv, user: dict, scope_label: str,
                         before: dict, reason: str, cascade: dict) -> None:
    actor_id = uuid.UUID(user["sub"])
    actor_email = (await db.execute(
        select(User.email).where(User.id == actor_id)
    )).scalar_one_or_none()
    db.add(AdminAuditLog(
        actor_id=actor_id, actor_email=actor_email or "unknown",
        action="unmatch", system="epms", entity="invoice",
        record_id=inv.id, record_number=inv.internal_ref,
        before=before,
        after={"scope": scope_label, "reason": reason, "status": inv.status},
        cascade_summary=cascade,
    ))
    await db.flush()


# What the History tab shows (ISS-0170). Every one is written by the endpoint
# that performs the step, at that moment, so a later unmatch or re-match never
# rewrites an earlier entry. "edit" rows (data maintenance, fee links) stay out.
HISTORY_ACTIONS = ("assign_match", "decline_match", "match", "review_approve",
                   "review_reject", "resolve_exception", "rematch_on_edit", "unmatch")


def _match_target(inv) -> dict:
    """What an invoice is matched to right now, for a history entry."""
    return {
        "route": inv.match_route,
        "po_number": inv.po_number,
        "gr_number": inv.gr_number,
        "agreement_number": inv.agreement_number,
    }


async def _audit_invoice(db, inv, user: dict, action: str, after: dict,
                         before: dict | None = None) -> None:
    """One History entry for a step on this invoice (see HISTORY_ACTIONS).
    Same table and shape as _audit_unmatch; the caller's commit carries it."""
    actor_id = uuid.UUID(user["sub"])
    actor_email = user.get("email") or (await db.execute(
        select(User.email).where(User.id == actor_id)
    )).scalar_one_or_none()
    db.add(AdminAuditLog(
        actor_id=actor_id, actor_email=actor_email or "unknown",
        action=action, system="epms", entity="invoice",
        record_id=inv.id, record_number=inv.internal_ref,
        before=before, after=after,
    ))
    await db.flush()


@router.get("/{invoice_id}/history", response_model=list[InvoiceHistoryEntry])
async def invoice_history(invoice_id: uuid.UUID, db: SessionDep, user: CurrentUserPayload):
    """Every recorded step on the invoice, oldest first. Same read gate as the
    invoice itself."""
    inv = await invoice_crud.get_by_id(db, invoice_id)
    if inv is None or not await _can_read_invoice(db, user, inv, await build_scope(db, user)):
        raise HTTPException(status_code=404, detail="Invoice not found")
    rows = (await db.execute(
        select(AdminAuditLog, User.full_name)
        .outerjoin(User, User.id == AdminAuditLog.actor_id)
        .where(AdminAuditLog.entity == "invoice", AdminAuditLog.record_id == invoice_id,
               AdminAuditLog.action.in_(HISTORY_ACTIONS))
        .order_by(AdminAuditLog.created_at, AdminAuditLog.id)
    )).all()
    return [
        InvoiceHistoryEntry(
            id=row.id, action=row.action, created_at=row.created_at,
            actor_id=row.actor_id, actor_name=name or row.actor_email,
            before=row.before, after=row.after,
        )
        for row, name in rows
    ]


@router.post("/{invoice_id}/unmatch-po", response_model=InvoiceResponse)
async def unmatch_invoice_po(
    invoice_id: uuid.UUID, body: UnmatchRequest, db: SessionDep,
    user: ApDep, token: BearerToken,
):
    """Reverse a PO-route match entirely — the invoice returns to `unmatched`.

    Gated on epms.invoice.match (AP staff + admins) and deliberately NOT on
    _require_invoice_match_access: that helper also admits the invoice's
    uploader and whoever holds an open match task, which is the right rule for
    performing a match and the wrong one for tearing a completed one down.
    """
    inv = await invoice_crud.get_by_id(db, invoice_id)
    if inv is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    _refuse_freight(inv)
    await _guard_unmatch(db, inv)
    if inv.po_id is None:
        raise HTTPException(status_code=422, detail="This invoice is not matched to a PO")

    po_ids, before = await invoice_crud.unmatch_po(db, inv)
    cascade = await _withdraw_orphaned_po_tasks(db, po_ids)
    # inv.status is now "unmatched", so this closes any open resolve_exception
    # task the previous over-tolerance match had raised.
    await _sync_exception_task(db, inv, inv, uuid.UUID(user["sub"]))
    await _audit_unmatch(db, inv, user, "po", before, body.reason, cascade)
    await db.commit()
    await db.refresh(inv)
    # Back to unmatched means the AP mirror drops back to draft; sync_ap_invoice
    # already derives that from the status, so there is nothing to decide here.
    await finance_sync.sync_ap_invoice(db, inv, token)
    await _attach_match_assignees(db, [inv])
    await invoice_crud.attach_claimed_receipts(db, [inv])
    return inv


@router.post("/{invoice_id}/unmatch-gr", response_model=InvoiceResponse)
async def unmatch_invoice_gr(
    invoice_id: uuid.UUID, body: UnmatchRequest, db: SessionDep,
    user: ApDep, token: BearerToken,
):
    """Withdraw the goods-receipt link only. The PO match, its allocations and
    the invoice's status all stand."""
    inv = await invoice_crud.get_by_id(db, invoice_id)
    if inv is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    _refuse_freight(inv)
    await _guard_unmatch(db, inv)
    if inv.gr_id is None and not inv.gr_ids:
        raise HTTPException(status_code=422, detail="No goods receipt is linked to this invoice")

    po_ids, before = await invoice_crud.unmatch_gr(db, inv)
    cascade = await _withdraw_orphaned_po_tasks(db, po_ids)
    await _audit_unmatch(db, inv, user, "gr", before, body.reason, cascade)
    await db.commit()
    await db.refresh(inv)
    await finance_sync.sync_ap_invoice(db, inv, token)
    await _attach_match_assignees(db, [inv])
    await invoice_crud.attach_claimed_receipts(db, [inv])
    return inv


@router.post("/{invoice_id}/mark-direct", response_model=InvoiceResponse)
async def mark_invoice_direct(
    invoice_id: uuid.UUID, db: SessionDep, user: CurrentUserPayload, token: BearerToken,
):
    """Match an invoice to no PO and no agreement: it will be paid by a Direct
    PA (Payment Applications → Create Direct PA). Same rights as matching it to
    a PO — AP, its uploader, or whoever holds an open match task for it."""
    caller_id = uuid.UUID(user["sub"])
    if await _lock_invoice(db, invoice_id) is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    inv = await invoice_crud.get_by_id(db, invoice_id)
    if (not await _is_ap(db, user) and inv.uploaded_by != caller_id
            and not await _has_open_match_task(db, caller_id, invoice_id)):
        raise HTTPException(status_code=403, detail="Not allowed to match this invoice")
    try:
        await invoice_crud.mark_direct(db, inv, matched_by=caller_id)
    except invoice_crud.DirectRouteInvalid as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    await _audit_invoice(db, inv, user, "match", {**_match_target(inv), "status": inv.status})
    # Matching is done — nobody still needs to be asked to match it.
    await _close_open_match_tasks(db, inv.id, caller_id)
    await _sync_exception_task(db, inv, inv, caller_id)
    await db.commit()
    await db.refresh(inv)
    await finance_sync.sync_ap_invoice(db, inv, token)
    await _attach_match_assignees(db, [inv])
    await invoice_crud.attach_claimed_receipts(db, [inv])
    return inv


@router.post("/{invoice_id}/unmatch-direct", response_model=InvoiceResponse)
async def unmatch_invoice_direct(
    invoice_id: uuid.UUID, body: UnmatchRequest, db: SessionDep,
    user: ApDep, token: BearerToken,
):
    """Take an invoice back off the Direct PA route (to `unmatched`). AP only,
    as for unmatch-po; refused while a live PA still lists the invoice."""
    inv = await invoice_crud.get_by_id(db, invoice_id)
    if inv is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    if inv.match_route != "direct":
        raise HTTPException(status_code=422, detail="This invoice is not on the Direct PA route")
    await _guard_unmatch(db, inv)
    before = await invoice_crud.unmatch_direct(db, inv)
    await _audit_unmatch(db, inv, user, "direct", before, body.reason, {})
    await db.commit()
    await db.refresh(inv)
    await finance_sync.sync_ap_invoice(db, inv, token)
    await _attach_match_assignees(db, [inv])
    await invoice_crud.attach_claimed_receipts(db, [inv])
    return inv


@router.post("/{invoice_id}/unmatch-agreement", response_model=InvoiceResponse)
async def unmatch_invoice_agreement(
    invoice_id: uuid.UUID, body: UnmatchRequest, db: SessionDep,
    user: ApDep, token: BearerToken,
):
    """Reverse an agreement-route match entirely — the invoice returns to
    `unmatched`, and the billing period / milestone stage / house-account
    receipts it claimed go back to the agreement. AP only, as for unmatch-po;
    refused while the invoice is in payment or a live PA lists it."""
    if await _lock_invoice(db, invoice_id) is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    inv = await invoice_crud.get_by_id(db, invoice_id)
    _refuse_freight(inv)
    if inv.match_route != "agreement" and inv.agreement_id is None:
        raise HTTPException(status_code=422, detail="This invoice is not matched to an agreement")
    blocker = await invoice_crud.payment_blocker(db, inv)
    if blocker is not None:
        _raise_payment_blocker(blocker)
    try:
        before = await invoice_crud.unmatch_agreement(db, inv)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    # unmatched: closes any resolve_exception task, and the house-account
    # attach_receipts task (needs_receipt_evidence is None off the agreement).
    await _sync_exception_task(db, inv, inv, uuid.UUID(user["sub"]))
    await attach_receipts_task.sync_for_invoice(db, inv)
    await _audit_unmatch(db, inv, user, "agreement", before, body.reason, {})
    await db.commit()
    await db.refresh(inv)
    await finance_sync.sync_ap_invoice(db, inv, token)
    await _attach_match_assignees(db, [inv])
    await invoice_crud.attach_claimed_receipts(db, [inv])
    return inv


def _invoice_money_fields_changed(inv, body: InvoiceUpdate, prev_gr_ids) -> list[str]:
    """Which of the fields a PA is paid on this edit really changes. Compared by
    value, because the Edit form sends every field back even when untouched."""
    def dec(v):
        return Decimal(str(v)) if v is not None else None

    def cents(v):
        return None if v is None else v.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    def lines(items):
        return [(str(li.get("description") or "").strip(), dec(li.get("quantity")),
                 dec(li.get("unit_price")), bool(li.get("non_po_fee")))
                for li in items or []]

    def line_total_moved(sent, stored):
        # The form always sends qty x price as a raw float: that is not a change
        # to a stored total, even one (from OCR) that disagrees with qty x price.
        total = cents(dec(sent.get("line_total")))
        return (total != cents(dec(stored.get("line_total")))
                and total != cents(dec(sent.get("quantity")) * dec(sent.get("unit_price"))))

    moved: list[str] = []
    if body.amount is not None and dec(body.amount) != dec(inv.amount):
        moved.append("pre-tax amount")
    if body.tax_amount is not None and dec(body.tax_amount) != dec(inv.tax_amount):
        moved.append("tax")
    if body.currency is not None and body.currency.upper() != (inv.currency or "").upper():
        moved.append("currency")
    if body.line_items is not None:
        sent = [li.model_dump() for li in body.line_items]
        if lines(sent) != lines(inv.line_items) or any(
                line_total_moved(s, o) for s, o in zip(sent, inv.line_items or [])):
            moved.append("line items")
    if body.gr_ids is not None and set(body.gr_ids) != set(prev_gr_ids):
        moved.append("goods receipts")
    return moved


# ── After an edit of the figures: shared by Edit (PATCH) and Tax Lines (PUT) ──
# INV-3WM-005: "If a later edit changes the total or variance of an accepted
# invoice, the acceptance is revoked (note included) and the invoice returns
# to exception." Both routes that change an invoice's figures go through these
# three helpers, so the rule lives once (rematch_from_existing) — ISS-0425.

def accepted_numbers_of(inv) -> tuple[Decimal, Decimal | None] | None:
    """(total_amount, variance) of an invoice whose exception was ACCEPTED,
    taken BEFORE the edit lands (the edit mutates the same row) — see
    invoice_crud.rematch_from_existing. None when there is no acceptance."""
    if inv.status == "matched" and inv.exception_resolution == "accepted":
        return (inv.total_amount, inv.variance)
    return None


async def rematch_after_edit(db, result, user, *, prev_status: str,
                             accepted_numbers) -> Invoice:
    """Re-run the match against the invoice's current allocations; an accepted
    exception whose total or variance moved is revoked there (INV-3WM-005)."""
    try:
        result = await invoice_crud.rematch_from_existing(
            db, result, matched_by=uuid.UUID(user["sub"]), accepted_numbers=accepted_numbers)
    except invoice_crud.AllocationImbalance as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    if result.status != prev_status:
        # An edit moved the match outcome (e.g. revoked an accepted
        # exception, or cleared allocations that no longer balance).
        await _audit_invoice(db, result, user, "rematch_on_edit",
                             {**_match_target(result), "status": result.status},
                             before={"status": prev_status})
    return result


async def after_edit_outcome(db, result, *, prev_status: str, actor_id: uuid.UUID) -> None:
    """Tasks that follow the status an edit left the invoice in."""
    # An edit can MATCH the invoice: rematch_from_existing calls crud.match()
    # directly, and match() is where the status is set — every piece of
    # "the invoice just became matched" bookkeeping lives in the API layer
    # instead (the match and match-review endpoints), so this route ran none
    # of it. Same fix as resolve_exception above.
    #
    # Gated on the TRANSITION, not on the state. An already-matched invoice
    # stays matched across an edit, and _create_or_renotify_create_pa re-fires
    # the "please raise a Payment Application" email whenever it finds an open
    # task — running that on every edit of a matched invoice would mail the
    # requester again for each keystroke-level correction. Only a genuine
    # unmatched/exception -> matched crossing is news.
    if result.status == "matched" and prev_status != "matched":
        await _close_open_match_tasks(db, result.id, actor_id)
        await _on_invoice_matched(db, result)

    # Same call the match and match-review endpoints make, for the same reason:
    # an edit can land the invoice in "exception" (rematch_from_existing revokes
    # an acceptance whose numbers moved), and an invoice sitting in exception
    # with nobody told is the worst of the three outcomes. Also closes a stale
    # exception task when the edit takes the invoice back OUT of exception.
    await _sync_exception_task(db, result, result, actor_id)
    await attach_receipts_task.sync_for_invoice(db, result)


@router.patch("/{invoice_id}", response_model=InvoiceResponse)
async def update_invoice(
    invoice_id: uuid.UUID,
    body: InvoiceUpdate,
    db: SessionDep,
    user: InvoiceUploadDep,
    token: BearerToken,
):
    # Locked first: a Direct invoice's amounts must not change under a
    # create_direct that is snapshotting them (it holds the same row lock).
    if await _lock_invoice(db, invoice_id) is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    inv = await invoice_crud.get_by_id(db, invoice_id)
    _refuse_freight(inv)
    if inv.status not in ("unmatched", "exception", "matched"):
        raise HTTPException(
            status_code=409,
            detail=f"Cannot edit invoice in '{inv.status}' status"
        )
    if inv.match_route == "direct":
        # No goods receipt on the Direct route — linking one would make it look
        # 3-way matched. Unmatch it and match it to the PO instead.
        if body.gr_ids is not None:
            raise HTTPException(
                status_code=409,
                detail="This invoice is matched for a Direct PA and takes no goods receipt — "
                       "unmatch it first to match it to a PO.")
        # A Direct PA copies its amounts from the invoices when it is raised;
        # changing them underneath it would pay the old figures.
        held = await invoice_crud._invoice_referenced_by_active_pa(db, inv.id)
        if held is not None:
            raise HTTPException(
                status_code=409,
                detail=f"{held.pa_number} ({held.status}) pays this invoice — cancel it first, "
                       "then edit the invoice and raise a new Direct PA.")
    # Capture existing PO/GR links before update so we can re-match after
    prev_po_id = inv.po_id
    prev_gr_ids: list[uuid.UUID] = []
    if inv.gr_ids:
        prev_gr_ids = [uuid.UUID(gid) for gid in inv.gr_ids]
    elif inv.gr_id:
        prev_gr_ids = [inv.gr_id]

    # ISS-0125: a PA copies the invoice's figures when it is raised and pays
    # them. Changing them underneath a live PA re-ran the match, dropped the
    # invoice to Unmatched (detached from its PO, so Delete appeared) and left
    # the PA payable for the old amount. Same rule Unmatch already applies:
    # the PA has to let go of the invoice first. Dates and notes stay editable.
    held_by = await invoice_crud._invoice_referenced_by_active_pa(db, inv.id)
    if held_by is not None:
        moved = _invoice_money_fields_changed(inv, body, prev_gr_ids)
        if moved:
            raise HTTPException(
                status_code=409,
                detail=(f"Payment Application {held_by.pa_number} ({held_by.status}) pays this "
                        f"invoice, so its {', '.join(moved)} cannot be changed. Remove the "
                        "invoice from that payment application, or cancel it, first."))
        # Nothing moved, so the totals the PA was raised on stay as stored.
        for sent, stored in zip(body.line_items or [], inv.line_items or []):
            sent.line_total = Decimal(str(stored.get("line_total") or 0))

    prev_status = inv.status
    currency_changed = body.currency is not None and not same_currency(body.currency, inv.currency)
    caller_id = uuid.UUID(user["sub"])
    # Snapshot BEFORE the edit lands: crud.update mutates this same row, so
    # rematch_from_existing cannot tell "the figures moved" from "only a note
    # changed" unless it is handed the earlier pair. Only meaningful when there
    # is an accepted exception to preserve — see rematch_from_existing.
    accepted_numbers = accepted_numbers_of(inv)

    # INV-004: a new number must not be another invoice's. Compared by key, so
    # re-saving the form unchanged (or re-casing the number) is not "a change"
    # — that keeps the pre-existing dedup_exempt duplicates editable.
    number_changed = (
        body.vendor_invoice_number is not None
        and await invoice_dedup.invoice_key(db, body.vendor_invoice_number) != inv.vendor_invoice_key
    )
    with _dedup_errors():
        if number_changed:
            await invoice_dedup.ensure_unique(
                db, inv.vendor_id, inv.vendor_name, body.vendor_invoice_number, exclude_id=inv.id)
        async with invoice_dedup.key_violation_as_duplicate(
                inv.vendor_name, body.vendor_invoice_number or inv.vendor_invoice_number):
            result = await invoice_crud.update(db, inv, body)
            await db.flush()

    # Re-run match against current allocations so variance/status reflect edits.
    if prev_po_id is not None or inv.gr_ids:
        result = await rematch_after_edit(db, result, user, prev_status=prev_status,
                                          accepted_numbers=accepted_numbers)

    if currency_changed and (po := await invoice_crud.matched_po_in_other_currency(db, result)):
        raise HTTPException(status_code=422, detail=(
            f"This invoice is matched to {po.number}, which is in {po.currency or 'CAD'}. An invoice can only be "
            f"matched to purchase orders in its own currency. To change the currency to {result.currency}, "
            "unmatch it from the purchase order first."))

    await after_edit_outcome(db, result, prev_status=prev_status, actor_id=caller_id)

    # Sync the (possibly rematched) invoice to finance once: draft if still
    # unmatched/exception, posted if matched. Fail-open.
    await finance_sync.sync_ap_invoice(db, result, token)

    return result


@router.post("/{invoice_id}/match", response_model=InvoiceResponse)
async def match_invoice(
    invoice_id: uuid.UUID,
    body: InvoiceMatchRequest,
    db: SessionDep,
    user: CurrentUserPayload,
    token: BearerToken,
):
    caller_id = uuid.UUID(user["sub"])
    is_ap = await _is_ap(db, user)
    if await _lock_invoice(db, invoice_id) is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    inv = await invoice_crud.get_by_id(db, invoice_id)
    _refuse_freight(inv)
    if inv.match_route == "direct":
        raise HTTPException(status_code=409, detail="This invoice is matched for a Direct PA — unmatch it first")
    is_uploader = inv.uploaded_by == caller_id
    if not is_ap and not is_uploader and not await _has_open_match_task(db, caller_id, invoice_id):
        raise HTTPException(status_code=403, detail="Not allowed to match this invoice")
    if inv.status not in ("unmatched", "exception"):
        raise HTTPException(status_code=409, detail=f"Invoice already in status '{inv.status}'")
    if body.agreement_id is None:
        await _require_match_pos_allowed(
            db, user, inv,
            [a.po_id for a in body.allocations or []] + [body.po_id, body.reference_po_id])
    require_review = not (is_ap or is_uploader)
    from app.crud.invoice import (
        AgreementMatchInvalid,
        AllocationImbalance,
        FeeOnlyLinkRequired,
        LegacyMatchUnsupported,
    )
    try:
        # No GR picked in the request → attach the GRs that already received these
        # lines (goods-first, invoice-later). A selection sent by the caller, even
        # an empty one, is honoured verbatim.
        result = await invoice_crud.match(db, inv, body, matched_by=caller_id,
                                          require_review=require_review,
                                          auto_link_grs=body.gr_ids is None and body.gr_id is None)
        await _audit_invoice(db, result, user, "match",
                             {**_match_target(result), "status": result.status})

        # 完成调用者的 match 任务(指派场景)
        now_ts = datetime.now(timezone.utc)
        my_task = (await db.execute(select(Task).where(
            Task.type == "match_invoice", Task.document_type == "invoice",
            Task.document_id == inv.id, Task.assigned_user_id == caller_id,
            Task.is_completed.is_(False),
        ))).scalar_one_or_none()
        if my_task is not None:
            my_task.is_completed = True
            my_task.completed_at = now_ts
            my_task.completed_by = caller_id

        # Complete any OTHER open match_invoice tasks for this invoice (e.g. AP matched
        # directly while an assignee still had an open task — no orphans left behind).
        await _close_open_match_tasks(
            db, inv.id, caller_id,
            exclude_task_id=my_task.id if my_task is not None else None)

        if result.status == "match_review" and my_task is not None:
            # Route-aware description: an agreement match's variance is always
            # 0 (there is no PO line to compare against — that's the entire
            # point of the legacy_settlement escape hatch), so the PO route's
            # "non-zero variance (0)" wording would be self-contradictory here.
            #
            # Review fix (Important #2, Task 5 round 1): branch on
            # legacy_settlement rather than assuming every "agreement" route
            # match is a no-evidence legacy settlement. Task 5 made that no
            # longer true for house_account: a match with legacy_settlement
            # =False and legacy_settlement_reason=None told AP reviewers
            # "...as a legacy settlement (no receipt evidence): None" about an
            # invoice that was nothing of the sort — the exact opposite of what
            # happened. The whole point of narrowing legacy_settlement was to
            # make this review panel trustworthy.
            #
            # Whole-branch review (M2): there is deliberately NO
            # "backed by N claimed receipt(s)" branch here. Task 6 made
            # matching pure linkage — _match_to_agreement (crud/invoice.py)
            # releases any held evidence and leaves invoice.receipt_ids NULL
            # for every agreement type, and the house_account branch is a bare
            # `pass` that claims nothing — so `result.receipt_ids` is always
            # falsy by the time this runs. Mounting receipts is a separate act
            # on the invoice detail page (PUT /invoices/{id}/receipts), which
            # never creates a review task. A branch on receipt_ids here would
            # be dead code that reads as if this endpoint could still claim
            # evidence; if mounting ever moves back into /match, add it then.
            if result.match_route == "agreement":
                if result.legacy_settlement:
                    review_description = (
                        f"Invoice {inv.internal_ref} was matched to agreement "
                        f"{result.agreement_number} as a legacy settlement (no receipt "
                        f"evidence): {result.legacy_settlement_reason}. Please confirm the "
                        "linkage is correct. Approval of the payment amount happens later, "
                        "on the Payment Application approval chain."
                    )
                elif result.schedule_id is not None:
                    # recurring (auto-claimed or an explicit req.schedule_id)
                    # or milestone: claimed a real billing-schedule row —
                    # neither a legacy settlement nor receipt-backed, so say
                    # nothing that isn't true of both.
                    review_description = (
                        f"Invoice {inv.internal_ref} was matched to agreement "
                        f"{result.agreement_number} against a billing schedule row. "
                        "Please confirm the linkage is correct. Approval of the payment "
                        "amount happens later, on the Payment Application approval chain."
                    )
                else:
                    # Review fix (Important #2 follow-up, Task 5 round 2):
                    # recurring's FIFO auto-claim can legitimately come up
                    # empty (no pending/overdue row, or the amount is out of
                    # tolerance) — that's the ONLY way this branch used to be
                    # reached with schedule_id still None, and it's exactly why
                    # require_review got set. Nothing was claimed, so "against
                    # a billing schedule row" would be the same shape of lie
                    # Important #2 just fixed, just without the literal
                    # "None". The reviewer's actual job here isn't a plain
                    # approve/reject — it's to manually assign which billing
                    # period this invoice covers (the req.schedule_id escape
                    # hatch), so the description has to say that instead.
                    #
                    # Task 6 addendum: matching a house_account invoice to an
                    # agreement no longer sets legacy_settlement or
                    # receipt_ids at all — that used to be impossible (every
                    # house_account match set one or the other), so this
                    # branch was recurring-only. A delegate's plain
                    # house_account match now lands here too, and the
                    # recurring wording above ("no billing period could be
                    # auto-claimed... manually assign the billing period")
                    # would be nonsense for a house_account invoice, which has
                    # no billing periods at all. Distinguish by the
                    # agreement's type, not by what got claimed.
                    agr_type = (await db.execute(
                        select(PurchaseAgreement.agreement_type).where(
                            PurchaseAgreement.id == inv.agreement_id)
                    )).scalar_one_or_none()
                    if agr_type == "house_account":
                        review_description = (
                            f"Invoice {inv.internal_ref} was matched to agreement "
                            f"{result.agreement_number}. No receipt evidence or "
                            "no-evidence declaration has been recorded for it yet. "
                            "Please confirm the linkage is correct. Approval of the "
                            "payment amount happens later, on the Payment Application "
                            "approval chain."
                        )
                    else:
                        review_description = (
                            f"Invoice {inv.internal_ref} was matched to agreement "
                            f"{result.agreement_number}, but no billing period could be "
                            "auto-claimed (none pending, or the amount is outside "
                            "tolerance). Please review and manually assign the billing "
                            "period this invoice covers. Approval of the payment amount "
                            "happens later, on the Payment Application approval chain."
                        )
            else:
                # Whole-branch review (finding 5): don't open with the money
                # figure — that's what read as "approve this payment
                # difference" and caused AP to refuse the task in the first
                # place. Lead with the linkage-confirmation framing, same as
                # every agreement-route description above; the variance is
                # supporting detail, not the headline.
                review_description = (
                    f"Please confirm invoice {inv.internal_ref} is linked to the correct "
                    f"purchase order and goods receipt (variance {result.variance} vs PO "
                    "reference). Approval of the payment amount happens later, on the "
                    "Payment Application approval chain."
                )
            review = Task(
                type="review_match", priority="normal",
                document_type="invoice", document_id=inv.id,
                document_number=inv.internal_ref,
                # 角色池,不钉个人:钉住 assigned_user_id 会让 notification.py
                # 只发派单者一人,并跳过 AP 共享邮箱分支(它只在无指派人时才查)。
                assigned_role="ap_clerk",
                created_by=caller_id,
                title=task_title("Confirm Invoice Match", inv.internal_ref),
                description=review_description,
                vendor=inv.vendor_name, amount=inv.total_amount,
            )
            db.add(review)
            await db.flush()
            await db.refresh(review)
            # Queued in the same commit as the task, so the notifier never sees the
            # row without its variables (or with the previous assignee).
            queue_task_notification(review, extra_vars={"invoice_number": inv.internal_ref})
            await db.commit()

        # 超容差(exception)任务:开一条 AP 角色池任务;若发票重新匹配后
        # 不再落在 exception(改判 matched/match_review),关掉遗留的开放任务
        # —— 否则会留下一条指向"已不再是 exception"发票的僵尸任务。
        # match_review() 复核落定 exception 时也要走这条路径,故抽成共享
        # helper(见 finding 3)——两处都调用同一份逻辑,不会再各改各的。
        await _sync_exception_task(db, inv, result, caller_id)

        if result.status == "matched":
            # A reference-only (fee-only) match produces zero InvoicePoAllocation
            # rows — that's the clean signal to skip the create_pa notification.
            # Before this feature a "matched" invoice always had >=1 allocation,
            # so this check changes nothing on the pre-existing PO-allocation path.
            from app.models.invoice_allocation import InvoicePoAllocation
            has_alloc = (await db.execute(
                select(InvoicePoAllocation.id)
                .where(InvoicePoAllocation.invoice_id == result.id).limit(1)
            )).first() is not None
            if has_alloc:
                await _on_invoice_matched(db, result)

        # A house_account match with no receipts yet hands the receipt
        # reconciliation to the agreement owner (attach_receipts).
        await attach_receipts_task.sync_for_invoice(db, result)

        # Sync to finance: posted if matched, draft otherwise. Fail-open.
        await finance_sync.sync_ap_invoice(db, result, token)

        await _attach_match_assignees(db, [result])
        await invoice_crud.attach_claimed_receipts(db, [result])
        return result
    except (AgreementMatchInvalid, AllocationImbalance, LegacyMatchUnsupported, FeeOnlyLinkRequired) as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


# 发票可匹配的 PO 状态(与前端 MATCHABLE_PO_STATUSES 一致)。
# closed 不在其中:已关闭(含 PMS 导入按 PAID 收口)的 PO 不再进入候选(2026-07-10)。
# nc_milk 在其中(2026-10-29):奶单的发票也要在 UniOps 匹配付款;它的 NC 到货照样
# 镜像成 GR,所以三单匹配、create_pa 都走得通。nc_pending(NC 未审批)仍不在。
_MATCHABLE_PO_STATUSES = ("issued", "approved", "partially_received", "fully_received", "nc_milk")


@router.get("/{invoice_id}/match-candidates", response_model=PoListResponse)
async def list_match_candidates(
    invoice_id: uuid.UUID,
    db: SessionDep,
    user: CurrentUserPayload,
):
    """该发票可分摊的候选 PO(同 vendor、开放状态)。按【发票的匹配权限】授权,
    不走通用 PO scope — 否则没有相关 PR 的被指派人一个候选都看不到(死锁)。"""
    inv = await invoice_crud.get_by_id(db, invoice_id)
    if inv is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    await _require_invoice_match_access(db, user, inv)

    stmt = (select(PurchaseOrder)
            .where(PurchaseOrder.vendor_id == inv.vendor_id,
                   PurchaseOrder.status.in_(_MATCHABLE_PO_STATUSES))
            .order_by(PurchaseOrder.number))
    po_cond = await _match_po_condition(db, user, inv)
    if po_cond is not None:
        stmt = stmt.where(po_cond)
    # The server refuses a PO in another currency (ISS-0376), so none is offered.
    pos = [p for p in (await db.execute(stmt)).scalars().all()
           if same_currency(p.currency, inv.currency)]

    # 每条 PO line 被【其他发票】累计分摊的税前额 —— 前端据此显示真实 Remaining。
    # 排除当前发票自身(重匹配时它的旧分摊会整体重建,不应占额度)。
    if pos:
        from decimal import Decimal
        from sqlalchemy import func as sa_func
        from app.models.invoice_allocation import InvoicePoAllocation
        sums = dict((await db.execute(
            select(InvoicePoAllocation.po_line_id,
                   sa_func.sum(InvoicePoAllocation.allocated_amount))
            .where(InvoicePoAllocation.po_id.in_([p.id for p in pos]),
                   InvoicePoAllocation.po_line_id.isnot(None),
                   InvoicePoAllocation.invoice_id != invoice_id)
            .group_by(InvoicePoAllocation.po_line_id)
        )).all())
        # 每张 PO 被【其他发票】累计分摊的总额(所有 po_line_id 之和)—— 总额匹配模式下
        # 前端据此显示该 PO 的真实 Remaining。
        po_totals = dict((await db.execute(
            select(InvoicePoAllocation.po_id,
                   sa_func.sum(InvoicePoAllocation.allocated_amount))
            .where(InvoicePoAllocation.po_id.in_([p.id for p in pos]),
                   InvoicePoAllocation.invoice_id != invoice_id)
            .group_by(InvoicePoAllocation.po_id)
        )).all())
        for po in pos:
            for li in po.line_items:
                li.already_allocated = sums.get(li.id)
            po.already_allocated_total = po_totals.get(po.id) or Decimal("0")
    return PoListResponse(
        items=[PoResponse.model_validate(po) for po in pos],
        total=len(pos),
    )


@router.get("/{invoice_id}/agreement-candidates", response_model=AgreementListResponse)
async def list_agreement_candidates(
    invoice_id: uuid.UUID,
    db: SessionDep,
    user: CurrentUserPayload,
):
    """Agreements this invoice may be matched to (same vendor, inside the
    admission window). Authorised exactly like list_match_candidates — by the
    invoice's match permission, NOT by a generic agreement scope, or an assignee
    with no related PR sees zero candidates and deadlocks."""
    inv = await invoice_crud.get_by_id(db, invoice_id)
    if inv is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    await _require_invoice_match_access(db, user, inv)

    items = await agreement_crud.candidates_for_vendor(db, inv.vendor_id)
    return {"items": items, "total": len(items)}


@router.get("/{invoice_id}/agreements/{agreement_id}/receipts", response_model=ReceiptListResponse)
async def list_invoice_agreement_receipts(
    invoice_id: uuid.UUID,
    agreement_id: uuid.UUID,
    db: SessionDep,
    user: CurrentUserPayload,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
):
    """Agreement receipts for one of THIS INVOICE's candidate agreements — a
    separate, invoice-scoped route from GET /agreements/{id}/receipts (which
    stays gated on epms.agreement.read for the agreement detail page).

    Review finding (Task 10 round 2, Finding B): the house_account matching
    UI (MatchPanel) used to call the epms.agreement.read-gated route
    directly. That permission is not granted to every role that can
    legitimately match an invoice — warehouse_staff, supervisor, cfo,
    vendor_manager, erp_pa_officer among them — so those callers 403'd on
    the receipt list the instant they picked a house_account agreement, and
    fell back to the legacy no-evidence settlement path with no idea real
    evidence existed. An agreement receipt carries strictly less information
    than the agreement itself, which this same caller can already reach via
    agreement-candidates, so authorising this route the identical way
    (_require_invoice_match_access, shared with match-candidates and
    agreement-candidates — not a parallel copy) is safe: it can only ever
    widen access to something already visible one layer up, and the
    candidates_for_vendor membership check below still stops it from
    becoming "any authenticated user reads any agreement's receipts" —
    agreement_id must be one of the invoice's OWN admissible candidates.
    """
    inv = await invoice_crud.get_by_id(db, invoice_id)
    if inv is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    await _require_invoice_receipt_access(db, user, inv)

    # The agreement the invoice is ALREADY matched to always qualifies — it can
    # have aged out of the admission window since, and its receipts are exactly
    # what the matched invoice still has to reconcile against.
    if agreement_id != inv.agreement_id:
        candidates = await agreement_crud.candidates_for_vendor(db, inv.vendor_id)
        if not any(agr.id == agreement_id for agr in candidates):
            raise HTTPException(status_code=404, detail="Agreement not found")

    items = await agreement_receipt_crud.list_for_agreement(db, agreement_id, status=status_filter)
    return {"items": items, "total": len(items)}


@router.put("/{invoice_id}/receipts", response_model=InvoiceResponse)
async def set_invoice_receipts(
    invoice_id: uuid.UUID,
    body: InvoiceReceiptsRequest,
    db: SessionDep,
    user: CurrentUserPayload,
):
    """挂凭证是发票详情页上独立于 /match 的一个动作(Task 7 —— 见 Task 6 对
    InvoiceMatchRequest 的拆分)。全量覆盖语义:body.receipt_ids 就是这张
    发票挂载后应持有的完整集合,没列出的会被释放回 open。授权与
    match-candidates / agreement-candidates / 发票范围内的凭证列表同源
    (_require_invoice_match_access),不另抄一份判定。"""
    inv = await invoice_crud.get_by_id(db, invoice_id)
    if inv is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    _refuse_freight(inv)
    await _require_invoice_receipt_access(db, user, inv)

    try:
        result = await invoice_crud.set_receipts(
            db, inv, body.receipt_ids, body.variance_reason)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    # Attaching closes the attach_receipts task; clearing every receipt
    # (an empty PUT) re-opens one.
    await attach_receipts_task.sync_for_invoice(db, result)
    return result


@router.post("/{invoice_id}/billing-period", response_model=InvoiceResponse)
async def assign_invoice_billing_period(
    invoice_id: uuid.UUID,
    body: AssignBillingPeriodRequest,
    db: SessionDep,
    user: CurrentUserPayload,
):
    """Link a matched recurring invoice to a billing period after the fact.

    /match takes a schedule_id, but only while the invoice is still unmatched —
    and an invoice that the automatic claim could not place lands in
    match_review with no period, gets approved there without gaining one, and
    then can never be paid ("not linked to a billing period") because /match
    refuses to run twice and the agreement's tolerance is no longer editable.
    This is the way out of that state, authorised like every other action on
    this page (_require_invoice_match_access) — plus the agreement's owner,
    who can also move a linked invoice to another period.
    """
    inv = await invoice_crud.get_by_id(db, invoice_id)
    if inv is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    _refuse_freight(inv)
    if not await _is_agreement_owner(db, user, inv):
        await _require_invoice_match_access(db, user, inv)
    try:
        return await invoice_crud.assign_billing_period(db, inv, body.schedule_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@router.post("/{invoice_id}/settle-without-receipt", response_model=InvoiceResponse)
async def settle_invoice_without_receipt(
    invoice_id: uuid.UUID,
    body: SettleWithoutReceiptRequest,
    db: SessionDep,
    user: CurrentUserPayload,
):
    """显式声明这张发票没有任何签收凭证(Task 7)。释放它可能还持有的凭证 ——
    一张自称无凭证的发票不该继续锁着几份真凭证。授权同 set_invoice_receipts。"""
    inv = await invoice_crud.get_by_id(db, invoice_id)
    if inv is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    _refuse_freight(inv)
    await _require_invoice_receipt_access(db, user, inv)

    try:
        result = await invoice_crud.settle_without_receipt(db, inv, body.reason)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    await attach_receipts_task.sync_for_invoice(db, result)
    return result


@router.post("/{invoice_id}/decline-match", response_model=InvoiceResponse)
async def decline_match(
    invoice_id: uuid.UUID,
    body: DeclineMatchRequest,
    db: SessionDep,
    user: CurrentUserPayload,
):
    """被指派人退回匹配指派(必填原因):任务弹回给指派人(created_by)并通知,
    发票保持 unmatched。没有退回路径时,不熟悉该供应商的被指派人会卡死。"""
    inv = await invoice_crud.get_by_id(db, invoice_id)
    if inv is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    _refuse_freight(inv)
    if not body.note.strip():
        raise HTTPException(status_code=422, detail="A note is required when declining")
    caller_id = uuid.UUID(user["sub"])
    task = (await db.execute(select(Task).where(
        Task.type == "match_invoice",
        Task.document_type == "invoice",
        Task.document_id == inv.id,
        Task.assigned_user_id == caller_id,
        Task.is_completed.is_(False),
    ))).scalar_one_or_none()
    if task is None:
        raise HTTPException(status_code=403, detail="No active match assignment for you on this invoice")

    caller_name = (await db.execute(
        select(User.full_name).where(User.id == caller_id)
    )).scalar_one_or_none()

    # 弹回指派人;指派人缺失(历史数据)则退给 ap_clerk 角色池
    if task.created_by is not None:
        task.assigned_user_id = task.created_by
        task.assigned_role = "assigned"
    else:
        task.assigned_user_id = None
        task.assigned_role = "ap_clerk"
    task.title = task_title("Match Invoice", inv.internal_ref, "assignment declined")
    await _audit_invoice(db, inv, user, "decline_match", {"note": body.note.strip()})
    task.description = (
        f"{caller_name or 'The assignee'} declined this match assignment: {body.note.strip()} "
        f"Please match the invoice yourself or reassign it."
    )
    await db.flush()
    await db.refresh(task)
    # Queued in the same commit as the task, so the notifier never sees the
    # row without its variables (or with the previous assignee).
    queue_task_notification(task, extra_vars={"invoice_number": inv.internal_ref})
    await db.commit()
    await _attach_match_assignees(db, [inv])
    await invoice_crud.attach_claimed_receipts(db, [inv])
    return inv


@router.post("/{invoice_id}/assign-match", response_model=InvoiceResponse)
async def assign_match(
    invoice_id: uuid.UUID,
    body: AssignMatchRequest,
    db: SessionDep,
    user: ApDep,
):
    """AP 将这张发票的 PO 匹配工作指派给某个用户(任何角色)。重复调用=改派。
    快递发票同样可以指派:受理人凭这条 match_invoice 任务匹配运单(freight.py
    _can_match),无需 epms.freight.manage。"""
    inv = await invoice_crud.get_by_id(db, invoice_id)
    if inv is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    if inv.status not in ("unmatched", "exception"):
        raise HTTPException(status_code=409, detail=f"Invoice already in status '{inv.status}'")

    assignee = await db.get(User, body.user_id)
    if assignee is None or not assignee.is_active:
        raise HTTPException(status_code=404, detail="Assignee not found or inactive")

    assigner_id = uuid.UUID(user["sub"])
    existing = (await db.execute(select(Task).where(
        Task.type == "match_invoice",
        Task.document_type == "invoice",
        Task.document_id == inv.id,
        Task.is_completed.is_(False),
    ))).scalar_one_or_none()

    # Whole-branch review (D): the assignment task's copy was hard-coded PO
    # wording — "Match invoice X to PO" / "allocate its lines to the PO lines"
    # — and told anyone assigned on the agreement route to do something that
    # does not exist there. There are no PO lines on an agreement, and no
    # allocation step; what that person actually has to do is record the
    # receipts on the agreement and then come back and claim them.
    # Same defect and same fix as the review_match copy above.
    #
    # The branch is on `inv.agreement_id`, not on match_route or agreement
    # type: assignment is allowed while the invoice is still "unmatched" or
    # "exception", and in that state the invoice usually has NO agreement link
    # yet (AP assigns first, the route is decided later by whoever matches).
    # PO wording is the right default for that genuinely-unknown case — this
    # only re-words the case where the link already exists, i.e. the invoice
    # was matched to an agreement and then knocked back to exception, or AP
    # pre-linked it. No lookup, no guess.
    if inv.match_route == "freight":
        title = task_title("Match Courier Invoice", inv.internal_ref)
        description = (
            f"You have been assigned to match courier invoice {inv.internal_ref} "
            f"({inv.vendor_name}, {inv.currency} {inv.total_amount}). Open the invoice, "
            f"check that each shipment, pickup and fee has the right cost center, "
            f"then press Finalize."
        )
    elif inv.agreement_id is not None:
        agr_number = (await db.execute(
            select(PurchaseAgreement.number).where(
                PurchaseAgreement.id == inv.agreement_id))).scalar_one_or_none()
        agr_label = f"agreement {agr_number}" if agr_number else "its agreement"
        title = task_title("Match Invoice", inv.internal_ref, agr_number or "agreement")
        description = (
            f"You have been assigned to match invoice {inv.internal_ref} "
            f"({inv.vendor_name}, {inv.currency} {inv.total_amount}) to {agr_label}. "
            f"There is no purchase order or goods receipt on this route: open the "
            f"agreement, make sure the supporting receipts are recorded, then "
            f"open the invoice and claim them."
        )
    else:
        title = task_title("Match Invoice", inv.internal_ref)
        description = (
            f"You have been assigned to match invoice {inv.internal_ref} "
            f"({inv.vendor_name}, {inv.currency} {inv.total_amount}) to its purchase order(s). "
            f"Open the invoice and allocate its lines to the PO lines."
        )
    if existing is not None:
        existing.assigned_user_id = assignee.id
        existing.created_by = assigner_id
        existing.description = description
        # Title too, not just the description: a reassignment after the route
        # became known would otherwise keep the stale PO title in the inbox
        # list, which is the only text the assignee sees before opening it.
        existing.title = title
        task = existing
    else:
        task = Task(
            type="match_invoice", priority="normal",
            document_type="invoice", document_id=inv.id,
            document_number=inv.internal_ref,
            assigned_role="assigned",            # 非真实角色,防止角色池广播
            assigned_user_id=assignee.id,
            created_by=assigner_id,
            title=title,
            description=description,
            vendor=inv.vendor_name, amount=inv.total_amount,
        )
        db.add(task)
    await _audit_invoice(db, inv, user, "assign_match", {
        "assignee_id": str(assignee.id), "assignee_name": assignee.full_name,
        "reassigned": existing is not None,
    })
    await db.flush()
    await db.refresh(task)
    # Queued in the same commit as the task, so the notifier never sees the
    # row without its variables (or with the previous assignee).
    queue_task_notification(task, extra_vars={"invoice_number": inv.internal_ref})
    await db.commit()
    await _attach_match_assignees(db, [inv])
    await invoice_crud.attach_claimed_receipts(db, [inv])
    return inv


@router.post("/{invoice_id}/match-review", response_model=InvoiceResponse)
async def match_review(
    invoice_id: uuid.UUID,
    body: MatchReviewRequest,
    db: SessionDep,
    user: ApDep,
    token: BearerToken,
):
    inv = await invoice_crud.get_by_id(db, invoice_id)
    if inv is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    _refuse_freight(inv)
    if body.action == "reject" and not (body.note or "").strip():
        raise HTTPException(status_code=422, detail="A note is required when rejecting")
    reviewer_id = uuid.UUID(user["sub"])
    # A reject clears the match, so what was reviewed is read before it.
    reviewed = _match_target(inv)
    try:
        result = await invoice_crud.review_match(db, inv, body.action, body.note, reviewer_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    await _audit_invoice(
        db, result, user, "review_approve" if body.action == "approve" else "review_reject",
        {"note": (body.note or "").strip() or None, "status": result.status}, before=reviewed)

    # 完成 open review 任务
    review_task = (await db.execute(select(Task).where(
        Task.type == "review_match", Task.document_type == "invoice",
        Task.document_id == inv.id, Task.is_completed.is_(False),
    ))).scalar_one_or_none()
    prev_assignee = review_task.created_by if review_task else None   # match 者
    if review_task is not None:
        review_task.is_completed = True
        review_task.completed_at = datetime.now(timezone.utc)
        review_task.completed_by = reviewer_id

    # Finding 3: an approve here can land the invoice in "exception" just like
    # a direct match_invoice() call does (over-tolerance variance, confirmed
    # by AP) — raise the same resolve_exception task, via the same helper
    # match_invoice() uses, so the delegate → AP-confirms → exception path
    # doesn't silently skip it. A no-op on reject (status goes to unmatched).
    await _sync_exception_task(db, inv, result, reviewer_id)

    if body.action == "reject" and prev_assignee is not None:
        # Route-neutral wording: this task fires on ANY rejected match_review,
        # PO or agreement. "to PO" was accurate before the agreement route
        # could reach this state; review_match() clears match_route on reject,
        # so by here there is no reliable per-route signal left to branch on
        # anyway — the fix is to not need one.
        redo = Task(
            type="match_invoice", priority="normal",
            document_type="invoice", document_id=inv.id,
            document_number=inv.internal_ref,
            assigned_role="assigned", assigned_user_id=prev_assignee,
            created_by=reviewer_id,
            title=task_title("Re-match Invoice", inv.internal_ref),
            description=(
                f"Your match of invoice {inv.internal_ref} was rejected: {body.note} "
                f"Please match it again."
            ),
            vendor=inv.vendor_name, amount=inv.total_amount,
        )
        db.add(redo)
        await db.flush()
        await db.refresh(redo)
        queue_task_notification(redo, extra_vars={"invoice_number": inv.internal_ref})

    if result.status == "matched":
        await _on_invoice_matched(db, result)
    await attach_receipts_task.sync_for_invoice(db, result)
    await finance_sync.sync_ap_invoice(db, result, token)
    await _attach_match_assignees(db, [result])
    await invoice_crud.attach_claimed_receipts(db, [result])
    return result


@router.delete("/{invoice_id}", status_code=204)
async def delete_invoice(
    invoice_id: uuid.UUID,
    db: SessionDep,
    user: InvoiceUploadDep,
    token: BearerToken,
):
    inv = await invoice_crud.get_by_id(db, invoice_id)
    if inv is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    _refuse_freight(inv)
    try:
        # Complete all open match_invoice / review_match / resolve_exception tasks
        # before hard delete so no orphaned tasks reference a non-existent invoice.
        caller_id = uuid.UUID(user["sub"])
        now_ts = datetime.now(timezone.utc)
        open_tasks = (await db.execute(select(Task).where(
            Task.type.in_(["match_invoice", "review_match", "resolve_exception",
                           "attach_receipts"]),
            Task.document_type == "invoice",
            Task.document_id == invoice_id,
            Task.is_completed.is_(False),
        ))).scalars().all()
        for t in open_tasks:
            t.is_completed = True
            t.completed_at = now_ts
            t.completed_by = caller_id
        await db.flush()
        await invoice_crud.delete(db, inv)
        # After the delete has flushed (so a refusal above never reaches
        # Finance), before commit: Finance voids it or nothing is deleted.
        await finance_sync.void_deleted_invoices(db, token)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except finance_sync.FinanceVoidFailed as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@router.post("/{invoice_id}/exception", response_model=InvoiceResponse)
async def resolve_exception(
    invoice_id: uuid.UUID,
    body: InvoiceExceptionRequest,
    db: SessionDep,
    user: ApDep,
    token: BearerToken,
):
    inv = await invoice_crud.get_by_id(db, invoice_id)
    if inv is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    _refuse_freight(inv)
    caller_id = uuid.UUID(user["sub"])
    try:
        result = await invoice_crud.resolve_exception(db, inv, body, resolved_by=caller_id)
        await _audit_invoice(db, result, user, "resolve_exception", {
            "resolution": body.resolution, "note": body.note, "status": result.status})
        exc_task = (await db.execute(select(Task).where(
            Task.type == "resolve_exception", Task.document_type == "invoice",
            Task.document_id == inv.id, Task.is_completed.is_(False),
        ))).scalar_one_or_none()
        # The task is done only when the invoice leaves "exception" (INV-3WM-007).
        # "Request credit note" leaves it there: the task stays open as the
        # follow-up until the credit arrives and AP accepts, edits, re-matches or
        # deletes the invoice (ISS-0171). A vendor credit is not linked to an
        # invoice, so its arrival cannot close the task by itself.
        if exc_task is not None:
            if result.status != "exception":
                exc_task.is_completed = True
                exc_task.completed_at = datetime.now(timezone.utc)
                exc_task.completed_by = caller_id
            elif body.resolution == "credit_note_requested":
                exc_task.title = task_title("Awaiting Credit Note", inv.internal_ref)
                exc_task.description = (
                    f"A credit note was requested from the vendor for invoice "
                    f"{inv.internal_ref}: {body.note} When it arrives, accept or "
                    f"edit the invoice so it leaves exception."
                )
        # Accepting an exception IS a match decision — it lands the invoice in
        # "matched" exactly as review_match() approve does. Everything that hangs
        # off "this invoice is now matched" therefore has to run here too, or for
        # this route it never runs at all:
        #
        #  * the assignee's match_invoice task. assign_match is allowed while an
        #    invoice sits in "exception", so the sequence "AP matches → variance
        #    → exception → AP assigns someone to re-match → AP accepts the
        #    variance themselves" leaves that assignee holding a task for work
        #    that no longer exists, on an invoice POST /match now 409s on. Four
        #    such rows were open in prod on 2026-09-09 (INV-2026-0031 / 0342 /
        #    0348 / 0379), the oldest since 2026-08-13, and nothing in the
        #    codebase would ever have closed them.
        #  * the downstream create_pa / confirm_receipt prompts, which only
        #    _on_invoice_matched raises. In prod the GR-creation path
        #    (crud.gr._on_three_way_reached) happened to cover all four, but it
        #    only does so for POs that get a GR *after* the acceptance — an
        #    already-received PO accepted here would raise neither.
        #
        # crud.resolve_exception only reaches "matched" for resolution="accepted";
        # every other resolution leaves the invoice in "exception", where all
        # three task types are still legitimately open.
        if result.status == "matched":
            await _close_open_match_tasks(db, result.id, caller_id)
            await _on_invoice_matched(db, result)
        await attach_receipts_task.sync_for_invoice(db, result)
        # Sync to finance: posted if matched, draft otherwise. Fail-open.
        await finance_sync.sync_ap_invoice(db, result, token)
        return result
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
