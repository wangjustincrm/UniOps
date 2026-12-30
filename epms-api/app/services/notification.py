"""
Notification dispatcher — routes email/Teams notifications for task events.

Usage (fire-and-forget from API layer):
    import asyncio
    asyncio.create_task(
        dispatch_task_notification(task_id, db_session_factory)
    )
"""
from __future__ import annotations

import asyncio
import html
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import String, cast, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.notification_log import NotificationLog
from app.models.task import Task
from app.models.user import User
from app.models.config import CompanyConfig

logger = logging.getLogger(__name__)


# ── Per-module deep-link resolution ─────────────────────────────────────────────
# This notifier is system-wide (see settings): the shared tasks table holds tasks
# from every module, so an email link must land in the RIGHT module's frontend.
# approval-api is the sole writer; the document_types it emits are the fixed set
# below plus OA expense-claim types (document_type = claim_type.lower(), which is
# open-ended — custom forms included). Everything not explicitly mapped is
# therefore an OA expense claim and deep-links to OA's /expenses/{id}.
def _task_link(document_type: str, document_id: Any, task_type: str | None = None) -> str:
    # confirm_receipt: route the receiver straight to the New GR page, prefilled
    # with the PO (frontend already supports ?poId=).
    if task_type == "confirm_receipt":
        return f"{settings.EPMS_URL}/gr/new?poId={document_id}"
    dt = (document_type or "").lower()
    routes: dict[str, tuple[str, str]] = {
        "pr":          (settings.EPMS_URL,    "/pr/{id}"),
        "po":          (settings.EPMS_URL,    "/po/{id}"),
        "pa":          (settings.EPMS_URL,    "/pa/{id}"),
        "gr":          (settings.EPMS_URL,    "/gr/{id}"),
        "invoice":     (settings.EPMS_URL,    "/invoices/{id}"),
        # Purchase Agreement. Missing here since agr tasks were introduced, so
        # confirm_period / chase_agreement_invoice emails fell through to the
        # OA expense-claim default below and deep-linked to /expenses/<agr id>,
        # which 404s.
        "agr":         (settings.EPMS_URL,    "/agreements/{id}"),
        # PO sign-off tasks carry document_type "posign" but point at the PO
        # itself. Without this row they would fall through to the OA default
        # below and deep-link to /expenses/<po id>, exactly as agr once did.
        "posign":      (settings.EPMS_URL,    "/po/{id}"),
        "pa_dir":      (settings.OA_URL,      "/pa/{id}"),          # OA Direct PA detail
        "budget_plan": (settings.FINANCE_URL, "/budget/plans/{id}"),
        "vms_visit":   (settings.VMS_URL,     ""),                  # VMS routes by role from its root
        "vms_train":   (settings.VMS_URL,     ""),
        "vms_ppe":     (settings.VMS_URL,     ""),
        # HR module (hr-api): a performance review opens in the HR app.
        "hr_review":   (settings.HR_URL,      "/performance/reviews/{id}"),
        # A review cycle's per-reviewer task (PR-CYC-12) opens the reviewer's To do.
        "hr_cycle":    (settings.HR_URL,      "/performance/todo"),
        # HR's weekly count of overdue reviews opens the Overdue view.
        "hr_overdue":  (settings.HR_URL,      "/performance/overdue"),
        # A department manager's weekly count of their department's overdue
        # reviews opens My team on the department's overdue reviews.
        "hr_deptdue":  (settings.HR_URL,      "/performance/team/overdue"),
    }
    base, path = routes.get(dt, (settings.OA_URL, "/expenses/{id}"))  # default: OA expense claim
    return f"{base}{path.format(id=document_id)}"


# ── Template rendering ────────────────────────────────────────────────────────

def _render(template: str, variables: dict[str, Any], *, escape: bool, template_text: bool = True) -> str:
    """Replace {var} placeholders.

    In an admin template (``template_text``, the default) a variable this
    email does not have is logged and left out, never mailed as "{name}"
    (ISS-0452). Text that is not a template (a task's own title or
    description, which may hold braces of its own) keeps an unknown
    placeholder as it is, as before.

    ``escape`` is required so every caller has to decide what it is rendering:
    True for an HTML email body, False for plain text (an email subject, a
    Teams Adaptive Card, whose TextBlocks are markdown, not HTML). Escaping a
    subject would show recipients a literal ``&amp;`` / ``&#x27;``.

    Only the substituted VALUES are escaped, never the template: admin-written
    templates in company_config carry intentional markup (``<b>``, ``<a href>``),
    while the values (vendor names, task titles, visitor names, ...) are
    user-writable. Unescaped, anyone able to write such a field could have
    EPMS mail arbitrary HTML — a fake login link, say — from the company's own
    address under the EPMS header.
    """
    unknown: list[str] = []

    def replace(m: re.Match) -> str:
        key = m.group(1)
        val = variables.get(key)
        if val is None:
            if not template_text:
                return m.group(0)
            unknown.append(key)
            return ""
        return html.escape(str(val)) if escape else str(val)
    out = re.sub(r"\{(\w+)\}", replace, template)
    if unknown:
        logger.warning("email template variables not filled (left out): %s", ", ".join(sorted(set(unknown))))
    return out


def _render_task_body(tpl: dict | None, task: Task, variables: dict[str, Any]) -> str:
    """HTML email body for a task: the admin template's body, else task.description.

    task.description is NOT a trusted template — it is plain text that the
    task's creator formats from document data (vendor names, VMS visitor
    names, GR storage locations, custom claim types). It is escaped as a whole
    before rendering; escaping leaves ``{var}`` placeholders intact, so a
    description carrying ``{recipient_name}`` still renders.
    """
    body = tpl.get("body") if tpl else None
    if body is None:
        body = html.escape(task.description or ("" if tpl else task.title))
        return _render(body, variables, escape=True, template_text=False)
    return _render(body, variables, escape=True)


# approval-api writes every approval task's description as
# "Step {n}/{total}: {label} {noun} required." (engine._create_approve_task);
# the over-budget pre-approval steps replace it with the justification.
_STEP_RE = re.compile(r"^Step (\d+)/(\d+): (.+) \S+ required\.$")
_CONDITION_LABELS = {"good": "Good", "discrepancy": "Discrepancy", "damaged": "Damaged"}


def _step_label(description: str | None) -> str:
    m = _STEP_RE.match((description or "").strip())
    if m:
        return f"{m.group(3)} (step {m.group(1)} of {m.group(2)})"
    if (description or "").lstrip("⚠️ ").startswith("OVER-BUDGET"):
        return "Over-budget pre-approval"
    return "—"


def _qty(value) -> str:
    """1.0000 → 1, 2.5000 → 2.5 (NUMERIC(15,4) quantities)."""
    try:
        return f"{value.normalize():f}"
    except AttributeError:
        return str(value)


async def _money_vars(db: AsyncSession, task: Task, dt: str) -> dict[str, Any]:
    """ISS-0386: the currency of the PO / PA / invoice a task is about. A
    create_pa task hangs on the PO but its email names an invoice, so there the
    invoice's own amount and currency are read, not the PO's."""
    from app.models.invoice import Invoice
    from app.models.pa import PaymentApplication
    from app.models.po import PurchaseOrder
    model = {"po": PurchaseOrder, "posign": PurchaseOrder, "pa": PaymentApplication,
             "pa_dir": PaymentApplication, "pa_frt": PaymentApplication,
             "invoice": Invoice}.get(dt)
    if model is None:
        return {}
    out: dict[str, Any] = {}
    if task.type == "create_pa" and dt == "po":
        inv = await _invoice_to_pay(db, task)
        # ISS-0413: {gr_number} fell back to the task's document number, so the
        # email said "GR PO-… is complete".
        out["gr_number"] = await _create_pa_gr_numbers(db, task, inv)
        if inv is not None:
            return {**out, "invoice_number": inv.internal_ref,
                    "currency": inv.currency or "CAD",
                    "amount": f"{inv.total_amount:.2f}"}
    currency = (await db.execute(
        select(model.currency).where(model.id == task.document_id))).scalar_one_or_none()
    return {**out, "currency": currency or "CAD"}


async def _create_pa_gr_numbers(db: AsyncSession, task: Task, inv) -> str:
    """The goods receipt(s) behind a create_pa email (ISS-0413): the GRs the
    invoice is matched to, else the PO's GRs that are not cancelled or
    rejected, else "—". Never the PO number."""
    if inv is not None and inv.gr_number:
        return inv.gr_number
    from app.models.gr import GoodsReceipt
    from app.schemas.gr import DEAD_GR_STATUSES
    numbers = (await db.execute(
        select(GoodsReceipt.number).where(
            GoodsReceipt.po_id == task.document_id,
            GoodsReceipt.status.notin_(DEAD_GR_STATUSES),
        ).order_by(GoodsReceipt.created_at))).scalars().all()
    return ", ".join(numbers) or "—"


async def _invoice_to_pay(db: AsyncSession, task: Task):
    """The invoice a create_pa email is about: the one the task was raised for,
    else the PO's latest matched invoice that no payment application claims yet
    (same claim rule as crud.po.payable_invoice_po_ids)."""
    from app.models.invoice import Invoice
    from app.models.invoice_allocation import InvoicePoAllocation
    from app.models.pa import PaymentApplication
    named = (task.notify_vars or {}).get("invoice_number")
    if named:
        return (await db.execute(
            select(Invoice).where(Invoice.internal_ref == named))).scalars().first()
    claimed = select(PaymentApplication.id).where(
        PaymentApplication.status.notin_(["cancelled", "rejected"]),
        PaymentApplication.invoice_ids.op("?")(cast(Invoice.id, String)),
    )
    return (await db.execute(
        select(Invoice).where(
            or_(Invoice.po_id == task.document_id,
                Invoice.id.in_(select(InvoicePoAllocation.invoice_id).where(
                    InvoicePoAllocation.po_id == task.document_id))),
            Invoice.status == "matched",
            ~claimed.exists(),
        ).order_by(Invoice.created_at.desc()).limit(1)
    )).scalars().first()


async def _document_vars(db: AsyncSession, task: Task) -> dict[str, Any]:
    """Template variables read from the task's document at send time.

    Tasks are written by approval-api (and others) with no room for these
    facts, so the templates' {comment} etc. used to go out as literal braces
    (ISS-0145) and the PR / GR emails lacked what PRD 3.9.2 and GR-N-001 list
    (ISS-0140). Reading them here covers every path into the dispatcher —
    the outbox, Send reminder, re-notification — alike. Call-site extra_vars
    still win. Never raises: a missing fact must not stop the email.
    """
    out: dict[str, Any] = {}
    try:
        # Savepoint: a failed lookup here must not abort the caller's
        # transaction (the task / outbox writes around the send).
        async with db.begin_nested():
            if (task.type or "").startswith("revise"):
                # Returned for revision: the engine records the return as an
                # approval event in the same transaction that creates this task.
                from app.models.approval import ApprovalEvent
                row = (await db.execute(
                    select(ApprovalEvent.comment, User.full_name)
                    .outerjoin(User, User.id == ApprovalEvent.actor_id)
                    .where(ApprovalEvent.document_type == task.document_type,
                           ApprovalEvent.document_id == task.document_id,
                           ApprovalEvent.action == "return")
                    .order_by(ApprovalEvent.created_at.desc())
                    .limit(1)
                )).first()
                out["comment"] = ((row.comment or "").strip() if row else "") or "—"
                out["returned_by"] = (row.full_name if row else None) or "—"

            dt = (task.document_type or "").lower()
            if dt == "pr":
                # PRD 3.9.2: PR emails carry the title, requester and currency.
                from app.models.pr import PurchaseRequest
                row = (await db.execute(
                    select(PurchaseRequest.title, PurchaseRequest.currency, User.full_name)
                    .outerjoin(User, User.id == PurchaseRequest.created_by)
                    .where(PurchaseRequest.id == task.document_id)
                )).first()
                if row:
                    out.update(pr_title=row.title, currency=row.currency or "CAD",
                               requester_name=row.full_name or "—")
                if (task.type or "").startswith("approve"):
                    out["step_label"] = _step_label(task.description)
            elif dt == "gr":
                # GR-N-001: PO number, delivery date, received items with
                # quantity and condition; 3.9.2: storage location for collection.
                from app.core.plant_time import fmt_date
                from app.models.gr import GoodsReceipt
                gr = (await db.execute(
                    select(GoodsReceipt).where(GoodsReceipt.id == task.document_id)
                )).scalar_one_or_none()
                if gr is not None:
                    out["po_number"] = gr.po_number
                    out["currency"] = gr.currency or "CAD"
                    out["delivery_date"] = fmt_date(gr.received_at)
                    # Same fallback the collect_goods task description uses.
                    out["storage_location"] = gr.storage_location or "Warehouse"
                    # Plain text, one line per item: values are escaped, and
                    # _build_email_html turns the newlines into <br>.
                    out["received_items"] = "\n".join(
                        f"• {li.description} — {_qty(li.qty_received)} {li.unit} "
                        f"({_CONDITION_LABELS.get(li.condition, li.condition)})"
                        for li in gr.line_items
                    ) or "—"
            else:
                out.update(await _money_vars(db, task, dt))
    except Exception as exc:  # noqa: BLE001
        logger.warning("Task %s: document facts for the email unavailable: %s", task.id, exc)
    return out


# OA document types (approval-api _expense_meta: EXP / MIL / TRV / TRA / CFM and
# custom forms as cfm_<code>; pa_dir = OA's retired Direct PA). Their task and
# reminder emails go out through this same notifier, which used to brand every
# one of them "EPMS" (ISS-0202).
_OA_DOCUMENT_TYPES = frozenset({"exp", "mil", "trv", "tra", "cfm", "pa_dir"})


def _email_brand(document_type: str | None) -> str:
    """Module name shown in the email header and footer: the module the task's
    document opens in (same split as _task_link). VMS visit and budget plan
    emails said "EPMS" because only OA types were mapped (ISS-0352; Cassie
    09/12/2026: the module's short name)."""
    dt = (document_type or "").lower()
    if dt in _OA_DOCUMENT_TYPES or dt.startswith("cfm_"):
        return "OA"
    if dt.startswith("vms_"):
        return "VMS"
    if dt == "budget_plan":
        return "Finance"
    return "EPMS"


def _document_ref(document_type: str | None, document_number: str | None) -> str:
    """"PR 123" — but just the number when it already starts with its type
    ("EXP-20261103-0008", "PR-20261103-0001"), so subjects do not read
    "EXP EXP-20261103-0008" (ISS-0202)."""
    dt = (document_type or "").upper()
    number = document_number or ""
    if not dt or number.upper().startswith(f"{dt}-"):
        return number
    return f"{dt} {number}"


def _build_email_html(body_text: str, brand: str = "EPMS") -> str:
    """Wrap plain-text/simple-HTML body in a basic styled container."""
    return f"""
    <div style="font-family:sans-serif;max-width:600px;margin:auto;color:#1a1a1a">
      <div style="background:#085E5E;padding:16px 24px;border-radius:8px 8px 0 0">
        <span style="color:#fff;font-size:18px;font-weight:700">{brand}</span>
      </div>
      <div style="background:#f9fafb;padding:24px;border-radius:0 0 8px 8px">
        {body_text.replace(chr(10), "<br>")}
      </div>
      <p style="font-size:11px;color:#999;text-align:center;margin-top:16px">
        This is an automated notification from {brand}.
      </p>
    </div>
    """


def _shared_mailbox_for(notif_settings: dict, role: str | None) -> str | None:
    """共享邮箱地址(角色池任务专用);未配置/空串返回 None。"""
    if not role:
        return None
    mapping = notif_settings.get("role_shared_mailboxes") or {}
    if not isinstance(mapping, dict):
        return None
    addr = mapping.get(role)
    if isinstance(addr, str) and addr.strip():
        return addr.strip()
    return None


# ── SMTP config helper ────────────────────────────────────────────────────────

def _smtp_kwargs(cfg: CompanyConfig) -> dict:
    from app.core.config import settings
    return {
        "smtp_host": cfg.smtp_host or settings.SMTP_HOST,
        "smtp_port": cfg.smtp_port or settings.SMTP_PORT,
        "smtp_user": cfg.smtp_user or settings.SMTP_USER,
        "smtp_password": cfg.smtp_password or settings.SMTP_PASSWORD,
        "smtp_use_tls": cfg.smtp_use_tls if cfg.smtp_use_tls is not None else settings.SMTP_USE_TLS,
        "smtp_from": cfg.smtp_from or settings.SMTP_FROM,
    }


# ── Core dispatcher ───────────────────────────────────────────────────────────

async def dispatch_task_notification(
    task: Task,
    db: AsyncSession,
    *,
    template_key: str | None = None,
    extra_vars: dict[str, Any] | None = None,
    is_followup: bool = False,
    max_retries: int = 3,
) -> None:
    """
    Dispatch a notification for a single task.

    Resolves recipients, renders templates, sends via the user's preferred
    channel (email / teams / both / none), and logs each attempt.

    Non-blocking — all errors are caught and logged; never raises.
    """
    try:
        await _dispatch(
            task, db,
            template_key=template_key,
            extra_vars=extra_vars or {},
            is_followup=is_followup,
            max_retries=max_retries,
        )
    except Exception as exc:  # noqa: BLE001
        logger.error("Unhandled error in dispatch_task_notification for task %s: %s", task.id, exc)


@dataclass(frozen=True)
class TaskRecipients:
    """Who a task notification would actually reach.

    ``shared_mailbox`` set → the whole notification goes to that one address and
    to nobody else (a role-pool task whose role has a shared mailbox configured).
    ``requester_unassigned`` → the task is addressed to the 'requester' role with
    no concrete assignee: the role-wide fan-out must be suppressed and admins
    alerted instead (see the 59-recipient incident documented in _dispatch).
    """

    shared_mailbox: str | None = None
    users: tuple[User, ...] = ()
    requester_unassigned: bool = False


async def resolve_task_recipients(
    db: AsyncSession, task: Task, notif_settings: dict,
) -> TaskRecipients:
    """Resolve a task's recipients — the single source of truth for "who gets it".

    Extracted out of _dispatch so the manual "Send reminder" endpoint can tell
    the clicker WHO the nudge reaches (and refuse when it would reach nobody)
    using the exact rules the dispatcher applies a moment later, instead of a
    second copy that drifts away from this one.
    """
    # 角色池任务(无具体指派人)若为该角色配了共享邮箱,则整封只发共享邮箱:
    # 不再逐人发邮件、不发 Teams、也不看个人 notification_channel。
    shared_mailbox = (
        _shared_mailbox_for(notif_settings, task.assigned_role)
        if task.assigned_user_id is None
        else None
    )
    if shared_mailbox:
        return TaskRecipients(shared_mailbox=shared_mailbox)

    if task.assigned_user_id:
        recipient_id = task.assigned_user_id
        # Substitution, not widening: the delegator is away, so mailing
        # them is noise. active_delegate_id already returns None when the
        # stand-in is deactivated, which falls back to the delegator.
        if (task.type or "").startswith("approve"):
            from app.core.delegation import active_delegate_id
            stand_in = await active_delegate_id(db, task.assigned_user_id)
            if stand_in is not None:
                recipient_id = stand_in
        user = await db.get(User, recipient_id)
        if user and user.is_active:
            return TaskRecipients(users=(user,))
        return TaskRecipients()

    if task.assigned_role == "requester":
        # 'requester' 不是角色池:没有具体受理人就是没人可通知。走池群发会给全公司
        # 每个 requester 发邮件(2026-08-05: PMS 导入 PO 的 GR ack 群发 59 人×2 轮)。
        # 抑制群发,改为报警 admin。
        # ★ 别在这里断言成因:NULL 至少有两种来路 —— 单据丢了 PR 链(导入 PO),
        #   或建任务的代码压根没解析受理人(approval-api 的 create_prepayment_pa
        #   就这么干过)。告警只陈述观测到的现象,成因留给收件人看单据判断。
        return TaskRecipients(requester_unassigned=True)

    # All active holders of the role — PRIMARY (users.role) ∪ ADDITIONAL
    # (identity's user_roles, same physical DB). Mirrors the Task Inbox's
    # get_for_role role union (access_scope._effective_role_codes): a
    # broadcast task (a singleton post like gm/opm, or a role pool) is
    # visible in-app to every holder, INCLUDING those who hold the role as
    # a SECONDARY role — so the email fan-out must reach the same set, or a
    # GM/OPM holding the post as an additional role sees it in-app but gets
    # no email.
    secondary_ids = (await db.execute(
        text("SELECT user_id FROM user_roles WHERE role_code = :rc"),
        {"rc": task.assigned_role},
    )).scalars().all()
    holds = User.id.in_(secondary_ids)
    # ...except that a primary-only Finance BP cannot approve, sees no approval
    # task, and so gets no mail about one (PORTAL.md 4.2, ISS-0391).
    if not (task.assigned_role == "finance_bp" and (task.type or "").startswith("approve")):
        holds = or_(User.role == task.assigned_role, holds)
    result = await db.execute(select(User).where(User.is_active.is_(True), holds))
    return TaskRecipients(users=tuple(result.scalars().all()))


async def _dispatch(
    task: Task,
    db: AsyncSession,
    *,
    template_key: str,
    extra_vars: dict[str, Any],
    is_followup: bool,
    max_retries: int,
) -> None:
    from app.services.email import send_email
    from app.services.teams import send_teams_card
    from app.crud.config import get_or_create as get_config, role_display_name

    cfg = await get_config(db)

    # ── Resolve notification_settings + templates ───────────────────────────
    notif_settings: dict = cfg.notification_settings or {}
    email_templates: dict = cfg.email_templates or {}
    company_channel: str = notif_settings.get("default_channel", "email_only")
    teams_webhook: str | None = notif_settings.get("teams_webhook_url")

    # The company default_channel is a master switch: when set to "none",
    # notifications are suppressed for everyone, regardless of per-user
    # notification_channel. Per-user is NOT NULL (server default 'email_only'),
    # so `user.notification_channel or company_channel` would otherwise always
    # fall on the per-user value and silently defeat "disable notifications".
    if company_channel == "none":
        logger.info(
            "Notifications disabled company-wide (default_channel=none); skipping task %s",
            task.id,
        )
        return

    tpl_key = template_key or _infer_template(task.type, is_followup)
    tpl: dict | None = email_templates.get(tpl_key)

    # ── Resolve recipients ──────────────────────────────────────────────────
    resolved = await resolve_task_recipients(db, task, notif_settings)
    shared_mailbox = resolved.shared_mailbox

    # 共享邮箱路径只发邮件(不发 Teams),因此显式配成 teams_only 时整条通知不发。
    # 注意这里是“只在 teams_only 时抑制”,而不是“只在 email_only/both 时发送”:
    # 存储值若是意外/拼错的渠道,仍然应该发出邮件,与逐人路径的默认 email_only 一致。
    # ("none" 是主开关,已在上面提前 return。)
    if shared_mailbox and company_channel == "teams_only":
        logger.info(
            "Shared mailbox configured for role %s but company default_channel=%s "
            "excludes email; skipping task %s",
            task.assigned_role, company_channel, task.id,
        )
        return

    recipients: list[User] = list(resolved.users)
    if shared_mailbox is None:
        if resolved.requester_unassigned:
            logger.warning(
                "Requester task %s (%s %s) has no assignee — suppressing role-wide "
                "fan-out, alerting admins instead",
                task.id, task.type, task.document_number,
            )
            doc_link = _task_link(task.document_type, task.document_id, task_type=task.type)
            subject = f"[EPMS] Requester task has no assignee — {task.document_number}"
            # Deliberate HTML, so it bypasses _render: escape the task's own
            # values here by hand.
            body = (
                f"Task <b>{html.escape(task.title)}</b> for "
                f"{html.escape(task.document_type.upper())} "
                f"<b>{html.escape(task.document_number)}</b> is addressed to the requester role but has "
                f"no concrete assignee, so there is nobody to notify.\n\n"
                f"'requester' is not a role pool, so the role-wide email fan-out was "
                f"suppressed. Two things produce this: the task was created without "
                f"resolving an owner, or the document really has no linked PR (typically "
                f"an imported PO). Open the document to see which — if it does have a PR, "
                f"the task was mis-created and needs reassigning, not re-linking.\n\n"
                f'<a href="{html.escape(doc_link)}">Open document</a>'
            )
            for admin in await _admin_recipients(db):
                await _send_with_retry(
                    "email", task, admin, "admin_requester_broadcast_alert", db,
                    send_fn=(lambda a=admin: send_email(
                        a.email, subject, _build_email_html(body), **_smtp_kwargs(cfg))),
                    max_retries=max_retries,
                )
            return

        if not recipients:
            logger.debug("No recipients for task %s (role=%s)", task.id, task.assigned_role)
            return

    # ── Common template variables ───────────────────────────────────────────
    # Deep-link resolves per module from the document_type (this notifier serves
    # every module, not just EPMS — see _task_link).
    link = _task_link(task.document_type, task.document_id, task_type=task.type)

    base_vars: dict[str, Any] = {
        "company_name": cfg.name,
        "document_type": task.document_type.upper(),
        "document_number": task.document_number,
        "document_ref": _document_ref(task.document_type, task.document_number),
        "link": link,
        "po_id": str(task.document_id) if task.document_type == "po" else "",
        # Convenience aliases so templates can use natural names
        "pr_number": task.document_number,
        "po_number": task.document_number,
        "pa_number": task.document_number,
        "gr_number": task.document_number,
        "vendor": task.vendor or "",
        "vendor_name": task.vendor or "",
        "amount": str(task.amount) if task.amount else "",
        "currency": "",
        "task_title": task.title,
        "task_description": task.description or "",
        **await _document_vars(db, task),
        **extra_vars,
    }

    if shared_mailbox:
        team_vars = {
            **base_vars,
            "recipient_name": f"{role_display_name(cfg, task.assigned_role)} Team",
        }
        subject = (
            _render(tpl.get("subject", task.title), team_vars, escape=False, template_text="subject" in tpl)
            if tpl else task.title
        )
        body_html = _build_email_html(_render_task_body(tpl, task, team_vars),
                                     brand=_email_brand(task.document_type))
        await _send_with_retry(
            "email", task, None, tpl_key, db,
            send_fn=lambda: send_email(shared_mailbox, subject, body_html, **_smtp_kwargs(cfg)),
            max_retries=max_retries,
            recipient_email=shared_mailbox,
        )
        return

    for user in recipients:
        channel = user.notification_channel or company_channel
        if channel == "none":
            continue

        user_vars = {**base_vars, "recipient_name": user.full_name.split()[0]}

        # ── Email ───────────────────────────────────────────────────────────
        if channel in ("email_only", "both") and user.email:
            subject = (
                _render(tpl.get("subject", task.title), user_vars, escape=False, template_text="subject" in tpl)
                if tpl else task.title
            )
            # 与共享邮箱分支保持一致:无模板时也要渲染占位符,
            # 否则收件人会看到字面量 {recipient_name}。
            body_html = _build_email_html(_render_task_body(tpl, task, user_vars),
                                         brand=_email_brand(task.document_type))
            await _send_with_retry(
                "email", task, user, tpl_key, db,
                send_fn=lambda: send_email(user.email, subject, body_html, **_smtp_kwargs(cfg)),
                max_retries=max_retries,
            )

        # ── Teams ───────────────────────────────────────────────────────────
        if channel in ("teams_only", "both") and user.teams_account and teams_webhook:
            if tpl:
                card_title = _render(tpl.get("subject", task.title), user_vars, escape=False, template_text="subject" in tpl)
                card_body = _render(tpl.get("body", task.description or ""), user_vars, escape=False, template_text="body" in tpl)
            else:
                card_title = task.title
                card_body = _render(task.description or task.title, user_vars, escape=False, template_text=False)

            await _send_with_retry(
                "teams", task, user, tpl_key, db,
                send_fn=lambda: send_teams_card(teams_webhook, card_title, card_body, link=link),
                max_retries=max_retries,
            )


async def _send_with_retry(
    channel: str,
    task: Task,
    user: User | None,
    template_key: str,
    db: AsyncSession,
    *,
    send_fn,
    max_retries: int,
    recipient_email: str | None = None,
) -> None:
    """Try send_fn up to max_retries times with exponential backoff. Log each attempt.

    ``user`` is None for shared-mailbox deliveries — the log row then carries only
    the recipient address (notification_logs.user_id is nullable).
    """
    to_addr = recipient_email if recipient_email is not None else (user.email if user else None)
    user_id = user.id if user else None
    last_error: str | None = None
    for attempt in range(1, max_retries + 1):
        try:
            await send_fn()
            db.add(NotificationLog(
                task_id=task.id,
                user_id=user_id,
                recipient_email=to_addr,
                channel=channel,
                template_key=template_key,
                status="ok",
                attempt=attempt,
            ))
            await db.flush()
            return
        except Exception as exc:  # noqa: BLE001
            last_error = str(exc)
            logger.warning("Notification attempt %d/%d failed (channel=%s, recipient=%s): %s",
                           attempt, max_retries, channel, to_addr, exc)
            if attempt < max_retries:
                await asyncio.sleep(2 ** attempt)   # 2s, 4s backoff

    # All attempts failed — log failure
    db.add(NotificationLog(
        task_id=task.id,
        user_id=user_id,
        recipient_email=to_addr,
        channel=channel,
        template_key=template_key,
        status="failed",
        error_message=last_error,
        attempt=max_retries,
    ))
    await db.flush()


def _infer_template(task_type: str, is_followup: bool) -> str:
    """Map task type to a template key; types with no template of their own
    get the generic "new task" one (task_assigned), never another type's."""
    if is_followup:
        return "daily_pending_reminder"
    return {
        "approve_pr": "pr_approval_request",
        "revise_pr": "pr_returned",
        "create_po": "po_creation_request",
        "approve_po": "po_approval_request",
        "sign_po": "po_signature_request",
        "revise_po_signoff": "po_signoff_returned",
        "place_order": "po_place_order",
        "acknowledge_gr": "gr_created",
        "collect_goods": "gr_collection_ready",
        "confirm_service_gr": "service_gr_pending",
        "create_pa": "create_pa_reminder",
        "confirm_receipt": "confirm_receipt",
        "approve_pa": "pa_approval_request",
        "process_pa": "pa_process_request",
        "settle_prepayment": "prepayment_settlement_overdue",
        "match_invoice": "match_invoice_assigned",
        "review_match": "match_review_request",
        "resolve_exception": "exception_resolution_request",
    }.get(task_type, "task_assigned")


# ── Admin alerting ────────────────────────────────────────────────────────────

async def _admin_recipients(db: AsyncSession) -> list[User]:
    """Active system_admin holders (primary users.role ∪ additional user_roles)
    that have an email address."""
    secondary_ids = (await db.execute(
        text("SELECT user_id FROM user_roles WHERE role_code = 'system_admin'")
    )).scalars().all()
    result = await db.execute(
        select(User).where(
            User.is_active.is_(True),
            or_(User.role == "system_admin", User.id.in_(secondary_ids)),
        )
    )
    return [u for u in result.scalars().all() if u.email]


async def send_admin_alert(subject: str, body_html: str, db: AsyncSession | None = None) -> None:
    """Email every active system admin. Never raises; honors the company-wide
    default_channel='none' master switch. Task-independent (no NotificationLog)."""
    try:
        if db is None:
            from app.db.session import AsyncSessionLocal
            async with AsyncSessionLocal() as session:
                await send_admin_alert(subject, body_html, db=session)
            return

        from app.services.email import send_email
        from app.crud.config import get_or_create as get_config

        cfg = await get_config(db)
        if (cfg.notification_settings or {}).get("default_channel") == "none":
            logger.info("Admin alert suppressed (default_channel=none): %s", subject)
            return
        wrapped = _build_email_html(body_html)
        for admin in await _admin_recipients(db):
            try:
                await send_email(admin.email, subject, wrapped, **_smtp_kwargs(cfg))
            except Exception as exc:  # noqa: BLE001
                logger.warning("Admin alert to %s failed: %s", admin.email, exc)
    except Exception as exc:  # noqa: BLE001
        logger.error("send_admin_alert failed (%s): %s", subject, exc)


async def send_signoff_complete(po_id, db: AsyncSession | None = None) -> None:
    """Tell whoever raised a PO sign-off that every signatory has signed.

    Deliberately an email and not a Task: the remaining step happens in NC, so
    UniOps has nothing to mark done and a task would sit open forever. Never
    raises — a failed notification must not roll back the signature that
    triggered it.
    """
    try:
        if db is None:
            from app.db.session import AsyncSessionLocal
            async with AsyncSessionLocal() as session:
                await send_signoff_complete(po_id, db=session)
            return

        from app.crud.config import get_or_create as get_config
        from app.models.po import PurchaseOrder
        from app.services.email import send_email

        po = (await db.execute(
            select(PurchaseOrder).where(PurchaseOrder.id == po_id)
        )).scalar_one_or_none()
        if po is None or po.signoff_submitted_by is None:
            return
        recipient = (await db.execute(
            select(User).where(User.id == po.signoff_submitted_by)
        )).scalar_one_or_none()
        if recipient is None or not recipient.email or not recipient.is_active:
            return

        cfg = await get_config(db)
        settings_map = cfg.notification_settings or {}
        if settings_map.get("default_channel") == "none":
            return
        # Respect the recipient's own delivery preference, same as _dispatch.
        if recipient.notification_channel in ("none", "teams_only"):
            return

        signatories = ", ".join(
            f"{s.signer_name}" for s in sorted(po.signoff_signatures, key=lambda x: x.step_idx)
        ) or "—"
        tpl = (cfg.email_templates or {}).get("po_signoff_complete") or {}
        variables = {
            "company_name": cfg.name,
            "recipient_name": recipient.full_name,
            "po_number": po.number,
            "signatories": signatories,
            "link": _task_link("posign", po.id),
        }
        subject = _render(tpl.get("subject", "PO {po_number} is fully signed"), variables, escape=False)
        body = _render(tpl.get("body", "PO {po_number} has been signed."), variables, escape=True)
        await send_email(recipient.email, subject, _build_email_html(body), **_smtp_kwargs(cfg))
    except Exception as exc:  # noqa: BLE001
        logger.error("send_signoff_complete failed for PO %s: %s", po_id, exc)


async def send_pa_approved(pa_id, db: AsyncSession | None = None) -> None:
    """Tell the PA's requester it has been approved (final step) — ISS-0137 /
    PA-007, when Portal → Notification Settings → "PA Approved — Notify
    Requester" is on (off by default).

    An email and not a Task: the requester has nothing to do next (payment is
    the Payment Officer's). Never raises — a failed notification must not undo
    the approval that triggered it.
    """
    try:
        if db is None:
            from app.db.session import AsyncSessionLocal
            async with AsyncSessionLocal() as session:
                await send_pa_approved(pa_id, db=session)
            return

        from app.crud.config import get_or_create as get_config
        from app.models.pa import PaymentApplication
        from app.services.email import send_email

        cfg = await get_config(db)
        settings_map = cfg.notification_settings or {}
        if not settings_map.get("pa_approved_notify_requester", True):
            return
        if settings_map.get("default_channel") == "none":
            return
        pa = (await db.execute(
            select(PaymentApplication).where(PaymentApplication.id == pa_id)
        )).scalar_one_or_none()
        if pa is None or pa.status != "approved" or pa.created_by is None:
            return
        recipient = (await db.execute(
            select(User).where(User.id == pa.created_by)
        )).scalar_one_or_none()
        if recipient is None or not recipient.email or not recipient.is_active:
            return
        # Respect the recipient's own delivery preference, same as _dispatch.
        if recipient.notification_channel in ("none", "teams_only"):
            return

        tpl = (cfg.email_templates or {}).get("pa_approved") or {}
        variables = {
            "company_name": cfg.name,
            "recipient_name": recipient.full_name,
            "pa_number": pa.pa_number,
            "link": _task_link("pa", pa.id),
        }
        subject = _render(tpl.get("subject", "Your PA {pa_number} has been approved"), variables, escape=False)
        body = _render(tpl.get("body", "Payment Application {pa_number} has been approved."), variables, escape=True)
        await send_email(recipient.email, subject, _build_email_html(body), **_smtp_kwargs(cfg))
    except Exception as exc:  # noqa: BLE001
        logger.error("send_pa_approved failed for PA %s: %s", pa_id, exc)


def fire_and_forget_pa_approved(pa_id) -> None:
    """Schedule the PA-approved email to the requester (own DB session)."""
    from app.core.background import spawn
    spawn(send_pa_approved(pa_id), name=f"pa_approved:{pa_id}")


def fire_and_forget_signoff_complete(po_id) -> None:
    """Schedule the sign-off completion email (own DB session)."""
    from app.core.background import spawn
    spawn(send_signoff_complete(po_id), name=f"signoff_complete:{po_id}")


def fire_and_forget_admin_alert(subject: str, body_html: str) -> None:
    """Schedule an admin alert email in the background (own DB session)."""
    from app.core.background import spawn
    spawn(send_admin_alert(subject, body_html), name=f"admin_alert:{subject[:40]}")


# ── Queueing / immediate send ────────────────────────────────────────────────

def queue_task_notification(task: Task, *, extra_vars: dict[str, Any] | None = None) -> None:
    """Ask the notifier (app/tasks/task_notifier.py) to notify this task's
    holder once more, under the admin's policy for its type.

    A NEW task needs no call at all — every task is born un-notified and the
    notifier picks it up. Call this for an EXISTING task whose holder should
    hear about it again (reassigned, another invoice arrived), or to hand the
    notifier template variables only the call site knows. Changes ride on the
    caller's session, so they land with its commit.
    """
    task.notify_vars = dict(extra_vars) if extra_vars else None
    task.notified_at = None


def send_task_notification_now(task: Task, **kwargs) -> None:
    """Send right away, outside the per-type policy — for an explicit human
    action such as "Send reminder", which must not wait for the notifier or be
    swallowed by a type the admin set to digest/off.

    Call AFTER the commit that persists whatever the send depends on: the
    background coroutine re-reads the task in its own session.
    """
    from app.core.background import spawn
    spawn(_notify_in_background(task.id, **kwargs), name=f"notify:{task.id}")


async def _notify_in_background(task_id, **kwargs) -> None:
    """Run in a fresh DB session so it doesn't share the request session."""
    from app.db.session import AsyncSessionLocal
    from sqlalchemy import select as sa_select

    try:
        async with AsyncSessionLocal() as db:
            result = await db.execute(sa_select(Task).where(Task.id == task_id))
            task = result.scalar_one_or_none()
            if task is None:
                return
            await dispatch_task_notification(task, db, **kwargs)
            await db.commit()
    except Exception as exc:  # noqa: BLE001
        logger.error("Background notification error for task %s: %s", task_id, exc)
