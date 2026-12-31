"""Email notifications (PRD §2.1.2.1 / VMS-PR-021..023).

Two automatic notifications fire when a visit needing training / PPE is
confirmed:
  - Training Contact (HR-designated) — visitor requires food-safety training
  - PPE Contact (Janitor-designated) — visitor requires PPE issuance

Trigger rule (PRD VMS-PR-007): GMP-zone + Laboratory areas need BOTH.

Implementation notes:
  - SMTP credentials come from the SAME source EPMS uses — `company_config`
    table. We don't replicate them in vms-api settings.
  - `smtplib` (sync stdlib) is wrapped in `asyncio.to_thread()` — no extra
    deps needed, fine for our low volume.
  - When SMTP isn't configured, we LOG the intended email and return without
    error. This is the "smoke-test mode" for dev and the graceful-degrade
    for prod misconfigs (visit still confirms, audit log records the attempt).
"""
from __future__ import annotations

import asyncio
import logging
import smtplib
import uuid
from dataclasses import dataclass
from datetime import datetime
from email.message import EmailMessage
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user_mirror import User
from app.core.plant_time import fmt_date, fmt_datetime
from app.services import area_rules, email_templates
from app.models.visit import Visit
from app.models.visitor import Visitor
from app.models.vms_config import VmsConfig

log = logging.getLogger(__name__)

async def _area_text(db: AsyncSession, visit: Visit) -> str:
    """The zone as plain-text emails show it: its name from VMS Admin → Zones
    ("Production — GMP Zone"), not its internal code (ISS-0406)."""
    return await area_rules.zone_label(db, visit.access_area)


# ── SMTP config (read from epms-api's company_config, same DB) ──────────────-

async def _load_smtp_config(db: AsyncSession) -> dict[str, Any]:
    """Resolve SMTP creds for outbound VMS email.

    Lookup order:
      1. `vms_config.smtp_settings` JSONB (VMS Admin panel — preferred).
      2. `public.company_config` (shared EPMS / OA SMTP — legacy fallback).

    Returns a dict with keys: host, port, user, password, use_tls, from_email.
    Missing fields are None; caller decides what to do (`_send_email` skips
    delivery when `host` is missing).
    """
    vms_row = (
        await db.execute(text("SELECT smtp_settings FROM vms_config LIMIT 1"))
    ).scalar_one_or_none()
    vms_cfg = vms_row if isinstance(vms_row, dict) else {}
    if vms_cfg.get("host"):
        return {
            "host":       vms_cfg.get("host"),
            "port":       vms_cfg.get("port"),
            "user":       vms_cfg.get("user"),
            "password":   vms_cfg.get("password"),
            "use_tls":    vms_cfg.get("use_tls"),
            "from_email": vms_cfg.get("from_email"),
        }

    # Fallback: shared epms-api SMTP. Same raw-SQL access pattern we used
    # before — vms-api doesn't model the full CompanyConfig.
    row = (
        await db.execute(
            text(
                "SELECT smtp_host, smtp_port, smtp_user, smtp_password, "
                "smtp_use_tls, smtp_from FROM company_config LIMIT 1"
            )
        )
    ).first()
    if row is None:
        return {}
    return {
        "host":       row[0],
        "port":       row[1],
        "user":       row[2],
        "password":   row[3],
        "use_tls":    row[4],
        "from_email": row[5],
    }


# ── SMTP send (blocking call, hidden behind to_thread) ──────────────────────-

def _send_smtp_blocking(*, cfg: dict[str, Any], to: str, subject: str, body: str,
                        html: str | None = None,
                        inline_image: tuple[bytes, str, str] | None = None) -> None:
    """`html`: also send an HTML part (multipart/alternative). `inline_image`:
    (bytes, subtype, content id) shown by the HTML as cid:<content id>
    (multipart/related). Without `html` the message is plain text, as before."""
    msg = EmailMessage()
    msg["From"] = cfg.get("from_email") or cfg.get("user") or "vms@example.com"
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)
    if html is not None:
        msg.add_alternative(html, subtype="html")
        if inline_image is not None:
            data, subtype, cid = inline_image
            msg.get_payload()[1].add_related(
                data, maintype="image", subtype=subtype, cid=f"<{cid}>",
                disposition="inline", filename=f"logo.{'jpg' if subtype == 'jpeg' else subtype}",
            )

    host = cfg["host"]
    port = int(cfg.get("port") or 25)
    use_tls = bool(cfg.get("use_tls"))

    if use_tls:
        with smtplib.SMTP(host, port, timeout=10) as s:
            s.starttls()
            if cfg.get("user"):
                s.login(cfg["user"], cfg.get("password") or "")
            s.send_message(msg)
    else:
        with smtplib.SMTP(host, port, timeout=10) as s:
            if cfg.get("user"):
                s.login(cfg["user"], cfg.get("password") or "")
            s.send_message(msg)


async def _send_email(*, cfg: dict[str, Any], to: str, subject: str, body: str,
                      html: str | None = None,
                      inline_image: tuple[bytes, str, str] | None = None) -> bool:
    """Returns True if SMTP delivery was attempted, False if skipped (no config).
    `html` / `inline_image`: see `_send_smtp_blocking` (templated emails only).

    Exceptions during delivery are caught and logged — they don't fail the
    triggering visit. This is intentional: the visit succeeds; an unreachable
    SMTP server is an ops problem, not a user-blocking one.
    """
    if not cfg.get("host"):
        log.warning(
            "Skipping email to %s (subject=%r): no SMTP host configured",
            to, subject,
        )
        return False
    try:
        extra = {} if html is None else {"html": html, "inline_image": inline_image}
        await asyncio.to_thread(_send_smtp_blocking, cfg=cfg, to=to, subject=subject, body=body, **extra)
        log.info("Sent notification to %s (subject=%r)", to, subject)
        return True
    except Exception:
        log.exception("Failed to send notification to %s (subject=%r)", to, subject)
        return False


# ── Public dispatch entry point ─────────────────────────────────────────────-

def _format_training_email(
    visit: Visit, visitor: Visitor, host: User | None, area: str,
) -> tuple[str, str]:
    subject = (
        f"VMS — Food-safety training required: visitor {visitor.first_name} "
        f"{visitor.last_name}"
    )
    body = (
        f"A visit has been registered that requires food-safety training "
        f"briefing before the visitor can enter GMP / Laboratory zones.\n\n"
        f"Visitor:        {visitor.first_name} {visitor.last_name}\n"
        f"Company:        {visitor.company_name}\n"
        f"Visit date:     {fmt_date(visit.visit_date)}\n"
        f"Planned arrival:{_fmt_dt(visit.planned_arrival)}\n"
        f"Access area:    {area}\n"
        f"Host:           {host.full_name if host else '—'}\n"
        f"Visit ID:       {visit.id}\n\n"
        f"Please contact the Host to confirm training arrangements.\n"
    )
    return subject, body


def _format_ppe_email(
    visit: Visit, visitor: Visitor, host: User | None, area: str,
) -> tuple[str, str]:
    subject = (
        f"VMS — PPE issuance required: visitor {visitor.first_name} {visitor.last_name}"
    )
    body = (
        f"A visit has been registered that requires PPE issuance before the "
        f"visitor enters production / laboratory areas.\n\n"
        f"Visitor:        {visitor.first_name} {visitor.last_name}\n"
        f"Company:        {visitor.company_name}\n"
        f"Visit date:     {fmt_date(visit.visit_date)}\n"
        f"Planned arrival:{_fmt_dt(visit.planned_arrival)}\n"
        f"Access area:    {area}\n"
        f"Host:           {host.full_name if host else '—'}\n"
        f"Visit ID:       {visit.id}\n\n"
        f"Standard kit: hard hat, food-safe smock, hair net, shoe covers.\n"
        f"Adjust per the access area's requirements.\n"
    )
    return subject, body


def _format_ppe_item_lines(item: dict, visitor_label: str) -> list[str]:
    """Render one visitor's PPE block as plain-text lines."""
    clothing_size = item.get("clothing_size") or "—"
    if clothing_size == "other":
        clothing_size = f"other ({item.get('clothing_size_other') or 'not specified'})"

    footwear = item.get("footwear")
    if footwear == "shoes":
        shoe_size = item.get("shoe_size") or "—"
        if shoe_size == "other":
            shoe_size = f"other ({item.get('shoe_size_other') or 'not specified'})"
        footwear_line = f"  Footwear:      safety shoes (size {shoe_size})"
    elif footwear == "shoe_covers":
        footwear_line = "  Footwear:      shoe covers"
    else:
        footwear_line = "  Footwear:      —"

    return [
        f"- {visitor_label}",
        f"  Clothing size: {clothing_size}",
        footwear_line,
    ]


async def _format_ppe_request_email(
    db: AsyncSession,
    visit: Visit,
    visitor: Visitor,
    host: User | None,
) -> tuple[str, str]:
    """Janitor PPE prep email — one block per visitor on the appointment.

    Fires after the visit is approved (or immediately for visits that don't
    need approval). The body lists the exact gear the Host requested for
    each person so the Janitor can pre-stage everything in one trip.

    An invitation's per-day request is the `ppe_request` email template
    (`_render_invitation_ppe`).
    """
    req = visit.ppe_requested or {}
    items = req.get("items") or []

    # Resolve visitor display names so the Janitor sees who's who. The
    # request payload only has IDs.
    visitor_ids: list[uuid.UUID] = []
    for it in items:
        vid_raw = it.get("visitor_id")
        if not vid_raw:
            continue
        try:
            visitor_ids.append(uuid.UUID(str(vid_raw)))
        except (ValueError, TypeError):
            continue
    name_by_id: dict[uuid.UUID, str] = {}
    if visitor_ids:
        rows = (await db.execute(
            select(Visitor).where(Visitor.id.in_(visitor_ids))
        )).scalars().all()
        for v in rows:
            name_by_id[v.id] = f"{v.first_name} {v.last_name} ({v.company_name})"

    lines: list[str] = []
    if items:
        for it in items:
            try:
                vid = uuid.UUID(str(it.get("visitor_id"))) if it.get("visitor_id") else None
            except (ValueError, TypeError):
                vid = None
            label = name_by_id.get(vid) if vid else None
            label = label or "(visitor)"
            lines.extend(_format_ppe_item_lines(it, label))
            lines.append("")
    else:
        lines.append("(no per-visitor PPE entries)")

    extra_notes = (req.get("notes") or "").strip()
    notes_line = f"\nHost notes: {extra_notes}\n" if extra_notes else ""

    visitor_count = len(items)
    suffix = "" if visitor_count == 1 else f" (+{visitor_count - 1} more)"
    subject = (
        f"VMS — PPE prep needed for {visitor.first_name} {visitor.last_name}{suffix} "
        f"({fmt_date(visit.visit_date)})"
    )
    body = (
        f"A visit has been approved and the Host requested PPE staging.\n\n"
        f"Visit date:     {fmt_date(visit.visit_date)}\n"
        f"Planned arrival:{_fmt_dt(visit.planned_arrival)}\n"
        f"Access area:    {await _area_text(db, visit)}\n"
        f"Host:           {host.full_name if host else '—'}\n\n"
        f"PPE requested:\n"
        + "\n".join(lines)
        + f"{notes_line}\n"
        f"Please pre-stage the gear before the visitor's planned arrival.\n"
        f"\nVisit ID: {visit.id}\n"
    )
    return subject, body


async def _render_invitation_ppe(db: AsyncSession, ctx: "_TemplateContext", visit: Visit,
                                 host: User | None, group_count: int) -> "_Rendered":
    """The `ppe_request` template for one day of an invitation (the
    invitation has no per-visitor sizes, only the Host's note)."""
    notes = ((visit.ppe_requested or {}).get("notes") or "").strip()
    return _render(ctx.template("ppe_request"), {
        "visit_date": fmt_date(visit.visit_date),
        "visitors": f"{group_count} visitor{'' if group_count == 1 else 's'}",
        "visitor_count": str(group_count),
        "planned_arrival": _fmt_dt(visit.planned_arrival),
        "zone": await _area_text(db, visit),
        "host_name": host.full_name if host else "—",
        "ppe_notes": notes,
    })


async def notify_janitor_ppe_request(
    db: AsyncSession,
    *,
    visit: Visit,
    visitor: Visitor,
    host: User | None,
    group_count: int | None = None,
) -> bool:
    """Send the PPE-prep email to the configured Janitor contact.

    Caller decides *when* to fire (visit auto-confirms at create time, or
    visit clears approval at read time) and persists the idempotency flag
    (`visit.ppe_notified_at`). Returns True if SMTP delivery was attempted.
    """
    if not visit.ppe_requested:
        return False

    cfg = (await db.execute(
        text("SELECT notification_contacts FROM vms_config LIMIT 1")
    )).scalar_one_or_none()
    contacts: dict = cfg if isinstance(cfg, dict) else {}
    ppe_email = contacts.get("ppe_email")
    if not ppe_email:
        log.info(
            "Visit %s requests PPE but no janitor email is configured", visit.id,
        )
        return False

    # Inbox 落点先于邮件建立,且不受 SMTP 成败影响 —— 这封信是要求 Janitor 去
    # 备货的,光有邮件时 Task Inbox 里没有任何对应条目。
    from app.services.compliance import _user_id_for_email
    from app.services.visit_tasks import open_ppe_prep_task

    await open_ppe_prep_task(
        db, visit=visit, visitor=visitor,
        janitor_id=await _user_id_for_email(db, ppe_email), group_count=group_count,
    )

    smtp_cfg = await _load_smtp_config(db)
    if group_count is not None:
        ctx = await _template_context(db)
        rendered = await _render_invitation_ppe(db, ctx, visit, host, group_count)
        return await _send_templated(cfg=smtp_cfg, ctx=ctx, to=ppe_email, r=rendered)
    subj, body = await _format_ppe_request_email(db, visit, visitor, host)
    return await _send_email(cfg=smtp_cfg, to=ppe_email, subject=subj, body=body)


def _format_host_approval_email(
    visit: Visit, visitor: Visitor, approved: bool, area: str, reason: str | None = None,
) -> tuple[str, str]:
    """Subject + body for the email sent to the Host once approval resolves.
    `reason` is the approver's comment on a rejection, if there is one."""
    name = f"{visitor.first_name} {visitor.last_name}"
    if approved:
        subject = f"VMS — Visit approved: {name}"
        body = (
            f"Your visit appointment has been approved.\n\n"
            f"Visitor:     {name}\n"
            f"Company:     {visitor.company_name}\n"
            f"Visit date:  {fmt_date(visit.visit_date)}\n"
            f"Access area: {area}\n"
            f"Visit ID:    {visit.id}\n\n"
            f"You can now print the visitor badge when the guest arrives.\n"
        )
    else:
        subject = f"VMS — Visit rejected: {name}"
        body = (
            f"Your visit appointment has been rejected by an approver.\n\n"
            f"Visitor:     {name}\n"
            f"Company:     {visitor.company_name}\n"
            f"Visit date:  {fmt_date(visit.visit_date)}\n"
            f"Access area: {area}\n"
            f"Visit ID:    {visit.id}\n"
            + (f"Reason:      {reason}\n" if reason else "")
            + f"\nThe visit is now cancelled in VMS; you do not need to do anything. "
            f"If the visitor still needs to come, book a new visit.\n"
        )
    return subject, body


async def notify_host_approval_resolved(
    db: AsyncSession,
    *,
    visit: Visit,
    visitor: Visitor,
    host: User,
    approved: bool,
) -> bool:
    """Email the Host when their GMP visit's approval clears (approved or
    rejected). Returns True if delivery was attempted, False if skipped.

    Caller is responsible for idempotency — fire from a single transition
    site (the read-side `sync_status_from_approval` is a natural fit) and
    persist a flag so a second read doesn't re-send.
    """
    if not host or not host.email:
        return False
    smtp_cfg = await _load_smtp_config(db)
    reason = None
    if not approved:
        from app.services.approval import latest_decision
        event = await latest_decision(db, visit.id, ("reject",))
        reason = (event.comment or "").strip() if event else None
    subject, body = _format_host_approval_email(
        visit, visitor, approved=approved, area=await _area_text(db, visit), reason=reason,
    )
    return await _send_email(cfg=smtp_cfg, to=host.email, subject=subject, body=body)


async def notify_host_visit_cancelled(
    db: AsyncSession,
    *,
    visit: Visit,
    visitor: Visitor,
    host: User | None,
    cancelled_by: str,
) -> bool:
    """Tell the Host that someone else cancelled a visit they were hosting.

    A cancel used to fall through to the approval-result email and reach the
    Host as "rejected by an approver". The cancel endpoint now marks the visit
    notified itself and sends this instead — only when the canceller is not
    the Host.
    """
    if not host or not host.email:
        return False
    name = f"{visitor.first_name} {visitor.last_name}"
    subject = f"VMS — Visit cancelled: {name}"
    body = (
        f"A visit you were hosting has been cancelled by {cancelled_by}.\n\n"
        f"Visitor:     {name}\n"
        f"Company:     {visitor.company_name}\n"
        f"Visit date:  {fmt_date(visit.visit_date)}\n"
        f"Access area: {await _area_text(db, visit)}\n"
        f"Visit ID:    {visit.id}\n"
    )
    smtp_cfg = await _load_smtp_config(db)
    return await _send_email(cfg=smtp_cfg, to=host.email, subject=subject, body=body)


# ── Scheduler emails (reminders / overdue alerts) ───────────────────────────-

def _fmt_dt(value) -> str:
    """A datetime/date for an email body: '2026-NOV-11 14:30 EST' in the
    plant's time zone (Company Settings → Time Zone), '2026-NOV-11' for a
    date, '—' for None. The zone abbreviation stays: the mail may be read
    away from the plant."""
    if isinstance(value, datetime):
        return fmt_datetime(value, with_zone=True)
    return fmt_date(value)


async def notify_host_visit_reminder(
    db: AsyncSession, *, visit: Visit, visitor: Visitor, host: User | None,
) -> bool:
    """Day-before reminder to the Host (PRD VMS-PR-012).

    Fired by the scheduler the calendar day before `visit_date`. Returns True
    if delivery was attempted (caller persists `visit.reminder_sent_at`).
    """
    if not host or not host.email:
        return False
    name = f"{visitor.first_name} {visitor.last_name}"
    subject = f"VMS — Reminder: visit tomorrow — {name} ({visitor.company_name})"
    body = (
        f"This is a reminder that you are hosting a visitor tomorrow.\n\n"
        f"Visitor:        {name}\n"
        f"Company:        {visitor.company_name}\n"
        f"Visit date:     {_fmt_dt(visit.visit_date)}\n"
        f"Planned arrival:{_fmt_dt(visit.planned_arrival)}\n"
        f"Access area:    {await _area_text(db, visit)}\n"
        f"Visit ID:       {visit.id}\n\n"
        f"Print the visitor badge from VMS when the guest arrives.\n"
    )
    smtp_cfg = await _load_smtp_config(db)
    return await _send_email(cfg=smtp_cfg, to=host.email, subject=subject, body=body)


async def notify_host_overdue(
    db: AsyncSession, *, visit: Visit, visitor: Visitor, host: User | None,
) -> bool:
    """1-hour-overdue reminder to the Host (PRD VMS-CO-010), re-sent daily
    by the scheduler until the visitor is checked out.

    The visitor is still checked in past their planned departure. Returns True
    if delivery was attempted (caller persists `visit.overdue_reminder_sent_at`).
    """
    # 与 PPE 备货同理:这封信要求 Host 去 VMS 里签出访客,必须在收件箱里留痕。
    # 放在 host 判空之前 —— 任务的受理人就是 host,host 为空时 _ensure 自己会
    # 跳过,不需要在这里重复判断;而 host 有邮箱与否不该影响任务。
    from app.services.visit_tasks import open_check_out_task

    await open_check_out_task(
        db, visit=visit, visitor=visitor, host_id=host.id if host else None,
    )

    if not host or not host.email:
        return False
    name = f"{visitor.first_name} {visitor.last_name}"
    subject = f"VMS — Visitor overdue: {name} still on-site"
    body = (
        f"A visitor you are hosting is still checked in past their planned "
        f"departure time.\n\n"
        f"Visitor:          {name}\n"
        f"Company:          {visitor.company_name}\n"
        f"Planned departure:{_fmt_dt(visit.planned_departure)}\n"
        f"Checked in at:    {_fmt_dt(visit.actual_arrival)}\n"
        f"Access area:      {await _area_text(db, visit)}\n"
        f"Visit ID:         {visit.id}\n\n"
        f"Please check the visitor out in VMS once they have left.\n"
        f"You will receive this reminder daily until the visitor is checked out.\n"
    )
    smtp_cfg = await _load_smtp_config(db)
    return await _send_email(cfg=smtp_cfg, to=host.email, subject=subject, body=body)


async def notify_manager_overdue_escalation(
    db: AsyncSession,
    *,
    visit: Visit,
    visitor: Visitor,
    host: User | None,
    manager: User,
) -> bool:
    """4-hour-overdue escalation to the Host's Department Manager (VMS-CO-011).

    Returns True if delivery was attempted (caller persists
    `visit.overdue_escalated_at`).
    """
    if not manager or not manager.email:
        return False
    name = f"{visitor.first_name} {visitor.last_name}"
    subject = f"VMS — Escalation: visitor {name} overdue 4h+"
    body = (
        f"A visitor has been on-site more than four hours past their planned "
        f"departure and has not been checked out.\n\n"
        f"Visitor:          {name}\n"
        f"Company:          {visitor.company_name}\n"
        f"Host:             {host.full_name if host else '—'}\n"
        f"Planned departure:{_fmt_dt(visit.planned_departure)}\n"
        f"Checked in at:    {_fmt_dt(visit.actual_arrival)}\n"
        f"Access area:      {await _area_text(db, visit)}\n"
        f"Visit ID:         {visit.id}\n\n"
        f"Please follow up with the Host to confirm the visitor has left and "
        f"check them out in VMS.\n"
    )
    smtp_cfg = await _load_smtp_config(db)
    return await _send_email(cfg=smtp_cfg, to=manager.email, subject=subject, body=body)


async def maybe_dispatch_visit_notifications(
    db: AsyncSession,
    *,
    visit: Visit,
    visitor: Visitor,
    host: User | None,
) -> list[str]:
    """Send training email per the access-area rules. PPE notification has
    moved to a Host-driven opt-in (see `notify_janitor_ppe_request`) — this
    function only handles the training heads-up now.

    Returns the list of channels actually dispatched (`"training"`) for the
    audit log to record.
    """
    rules = await area_rules.rules_for(db, visit.access_area)
    if rules is None or not rules.compliance_tasks_at_check_in:
        return []

    cfg = (await db.execute(
        text("SELECT notification_contacts FROM vms_config LIMIT 1")
    )).scalar_one_or_none()
    contacts: dict = cfg if isinstance(cfg, dict) else {}

    training_email = contacts.get("training_email")
    if not training_email:
        log.info(
            "Visit %s in %s requires training but no training contact is configured",
            visit.id, visit.access_area,
        )
        return []

    smtp_cfg = await _load_smtp_config(db)
    subj, body = _format_training_email(visit, visitor, host, await _area_text(db, visit))
    if await _send_email(cfg=smtp_cfg, to=training_email, subject=subj, body=body):
        return ["training"]
    return ["training[skipped]"]


# ── Invitations (VMS phase 1) ───────────────────────────────────────────────-
# Every invitation email lives here, built from the admin-editable templates
# in app.services.email_templates (code defaults = the earlier wording).
# Subjects hold only admin text and system values: nothing typed by a Host,
# on the public form or by the contact. Each email goes as plain text plus
# an HTML part (everything escaped), with the logo inline when one is set.

INVITATION_SUBJECT = email_templates.TEMPLATES["invitation_link"].subject
INVITATION_HOST_COPY_SUBJECT = "VMS — Copy of your visitor registration invitation"
SEND_BACK_SUBJECT = email_templates.TEMPLATES["send_back"].subject
SEND_BACK_HOST_COPY_SUBJECT = "VMS — Copy of your request to check the visitor list"
ROWS_ADDED_SUBJECT = email_templates.TEMPLATES["rows_added"].subject
MY_VISIT_SUBJECT = email_templates.TEMPLATES["my_visit"].subject
MY_VISIT_CONTACT_SUBJECT = email_templates.TEMPLATES["contact_links"].subject
HEALTH_FAILED_SUBJECT = email_templates.TEMPLATES["health_failed"].subject
PPE_HOST_COPY_SUBJECT = "VMS — Copy of the PPE request sent to the PPE contact"
SUPERVISOR_COPY_PREFIX = "Copy: "


@dataclass(frozen=True)
class _Rendered:
    subject: str
    text: str
    fragment: str   # the body as escaped HTML paragraphs


class _TemplateContext:
    """The admin's template overrides and the logo, read once per email batch."""

    def __init__(self, overrides: dict | None, logo: tuple[bytes, str] | None):
        self.overrides = overrides if isinstance(overrides, dict) else {}
        self.logo = logo

    def template(self, key: str) -> email_templates.Effective:
        return email_templates.effective(email_templates.TEMPLATES[key], self.overrides)


async def _template_context(db: AsyncSession) -> _TemplateContext:
    row = (await db.execute(
        text("SELECT email_templates, email_logo, email_logo_type FROM vms_config LIMIT 1")
    )).first()
    if row is None:
        return _TemplateContext({}, None)
    logo = None
    if row[1] and row[2] in ("png", "jpeg"):
        logo = (bytes(row[1]), row[2])
    return _TemplateContext(row[0], logo)


def _render(eff: email_templates.Effective, values: dict) -> _Rendered:
    return _Rendered(
        subject=email_templates.render_subject(eff.spec, eff.subject, values),
        text=email_templates.render_text(eff.body, values),
        fragment=email_templates.render_html_fragment(eff.body, values),
    )


async def _send_templated(*, cfg: dict[str, Any], ctx: _TemplateContext, to: str, r: _Rendered,
                          subject: str | None = None, prefix: str | None = None) -> bool:
    """Send one templated email: plain text + HTML (+ the inline logo).
    `prefix`: a first paragraph for copies ("This is a copy of …")."""
    subject = subject or r.subject
    body = f"{prefix}\n\n{r.text}" if prefix else r.text
    fragment = (email_templates.text_fragment(prefix) if prefix else "") + r.fragment
    html = email_templates.html_document(
        subject, fragment,
        logo_src=f"cid:{email_templates.LOGO_CID}" if ctx.logo else None,
    )
    inline = (ctx.logo[0], ctx.logo[1], email_templates.LOGO_CID) if ctx.logo else None
    return await _send_email(cfg=cfg, to=to, subject=subject, body=body, html=html, inline_image=inline)


async def _area_supervisor(db: AsyncSession, zone_code: str) -> str | None:
    from app.models.zone import Zone
    return (await db.execute(
        select(Zone.supervisor_email).where(Zone.code == zone_code)
    )).scalar_one_or_none() or None


async def _copies(db: AsyncSession, *, cfg: dict[str, Any], ctx: _TemplateContext,
                  eff: email_templates.Effective, r: _Rendered, zone_code: str,
                  host: User | None, host_subject: str | None, prefix: str,
                  already: list[str], supervisor_subject: str | None = None) -> None:
    """The Host's copy (when the template copies the Host) and the area
    supervisor's (when the template opts in and the zone has one). Nobody
    gets the same email twice."""
    seen = {a.lower() for a in already if a}
    if eff.copy_host and host and host.email and host.email.lower() not in seen:
        await _send_templated(cfg=cfg, ctx=ctx, to=host.email, r=r,
                              subject=host_subject or SUPERVISOR_COPY_PREFIX + r.subject,
                              prefix=prefix)
        seen.add(host.email.lower())
    if eff.copy_area_supervisor:
        sup = await _area_supervisor(db, zone_code)
        if sup and sup.lower() not in seen:
            await _send_templated(cfg=cfg, ctx=ctx, to=sup, r=r,
                                  subject=supervisor_subject or SUPERVISOR_COPY_PREFIX + r.subject,
                                  prefix=prefix)


def _fmt_time(value) -> str:
    return value.strftime("%H:%M") if value is not None else "—"


def _days(inv) -> str:
    return (fmt_date(inv.start_date) if inv.start_date == inv.end_date
            else f"{fmt_date(inv.start_date)} to {fmt_date(inv.end_date)}")


async def notify_invitation_link(db: AsyncSession, *, invitation, host: User | None,
                                 url: str, resent: bool = False) -> bool:
    """Send the registration link to the invitation's contact, with a copy to
    the Host. Returns True when the contact's email was handed to SMTP."""
    inv = invitation
    ctx = await _template_context(db)
    eff = ctx.template("invitation_link")
    host_name = host.full_name if host else "Your host"
    r = _render(eff, {
        "contact_name": inv.contact_name,
        "host_name": host_name,
        "company_or_event": inv.company_or_event,
        "zone": await area_rules.zone_label(db, inv.access_area),
        "arrival_time": _fmt_time(inv.arrival_time),
        "departure_time": _fmt_time(inv.departure_time),
        "link": email_templates.Link(url),
        "dates": _days(inv),
        "end_date": fmt_date(inv.end_date),
        "expected_visitors": str(inv.expected_visitors),
        "ppe": "protective equipment is needed and will be provided" if inv.ppe_needed else "",
        "host_message": f"Message from the Host:\n{inv.message}" if inv.message else "",
        "reminder": ("This is a reminder: the link is the same as in the earlier email."
                     if resent else ""),
    })
    smtp_cfg = await _load_smtp_config(db)
    sent = await _send_templated(cfg=smtp_cfg, ctx=ctx, to=inv.contact_email, r=r)
    await _copies(db, cfg=smtp_cfg, ctx=ctx, eff=eff, r=r, zone_code=inv.access_area, host=host,
                  host_subject=INVITATION_HOST_COPY_SUBJECT,
                  prefix=(f"This is a copy of the invitation sent to {inv.contact_name} "
                          f"<{inv.contact_email}>."),
                  already=[inv.contact_email])
    return sent


async def notify_invitation_send_back(db: AsyncSession, *, invitation, host: User | None,
                                      url: str, note: str) -> bool:
    """Ask the contact to fix the list (the Host's note as plain text, the same
    link), with a copy to the Host. True when the contact's email was handed
    to SMTP."""
    inv = invitation
    ctx = await _template_context(db)
    eff = ctx.template("send_back")
    r = _render(eff, {
        "contact_name": inv.contact_name,
        "host_name": host.full_name if host else "Your host",
        "company_or_event": inv.company_or_event,
        "note": note,
        "link": email_templates.Link(url),
    })
    smtp_cfg = await _load_smtp_config(db)
    sent = await _send_templated(cfg=smtp_cfg, ctx=ctx, to=inv.contact_email, r=r)
    await _copies(db, cfg=smtp_cfg, ctx=ctx, eff=eff, r=r, zone_code=inv.access_area, host=host,
                  host_subject=SEND_BACK_HOST_COPY_SUBJECT,
                  prefix=(f"This is a copy of the email sent to {inv.contact_name} "
                          f"<{inv.contact_email}>."),
                  already=[inv.contact_email])
    return sent


async def notify_host_rows_added(db: AsyncSession, *, invitation, host: User | None,
                                 waiting: int, url: str, interval_minutes: int) -> bool:
    """Tell the Host that visitors were added on the registration form. The
    caller throttles it (app.services.invitations.rows_email_due)."""
    if host is None or not host.email:
        return False
    ctx = await _template_context(db)
    eff = ctx.template("rows_added")
    r = _render(eff, {
        "host_name": host.full_name,
        "company_or_event": invitation.company_or_event,
        "dates": _days(invitation),
        "waiting": str(waiting),
        "link": email_templates.Link(url),
        "interval_minutes": str(interval_minutes),
    })
    smtp_cfg = await _load_smtp_config(db)
    sent = await _send_templated(cfg=smtp_cfg, ctx=ctx, to=host.email, r=r)
    await _copies(db, cfg=smtp_cfg, ctx=ctx, eff=eff, r=r, zone_code=invitation.access_area,
                  host=host, host_subject=None,
                  prefix=f"This is a copy of the email sent to the Host, {host.full_name}.",
                  already=[host.email])
    return sent


async def notify_ppe_request_copies(db: AsyncSession, *, invitation, host: User | None,
                                    days: list[tuple[Visit, int]]) -> None:
    """After a confirm: ONE copy of the day(s)' PPE requests for the Host
    (when the `ppe_request` template copies the Host) and one for the area
    supervisor (when opted in), not one per day. `days`: (the day's anchor
    visit, visitors that day) for each request handed to SMTP."""
    if not days:
        return
    ctx = await _template_context(db)
    eff = ctx.template("ppe_request")
    if not eff.copy_host and not eff.copy_area_supervisor:
        return
    parts = [await _render_invitation_ppe(db, ctx, v, host, n) for v, n in days]
    r = _Rendered(
        subject=PPE_HOST_COPY_SUBJECT,
        text="\n\n".join(f"{p.subject}\n\n{p.text}" for p in parts),
        fragment="<hr>".join(email_templates.text_fragment(p.subject) + p.fragment for p in parts),
    )
    contacts = (await db.execute(
        text("SELECT notification_contacts FROM vms_config LIMIT 1")
    )).scalar_one_or_none() or {}
    ppe_email = contacts.get("ppe_email") or ""
    await _copies(db, cfg=await _load_smtp_config(db), ctx=ctx, eff=eff, r=r,
                  zone_code=invitation.access_area, host=host, host_subject=PPE_HOST_COPY_SUBJECT,
                  supervisor_subject=PPE_HOST_COPY_SUBJECT,
                  prefix=f"This is a copy of the PPE request(s) sent to the PPE contact <{ppe_email}>.",
                  already=[ppe_email])


# ── Slice C: personal check-in QR codes, failed health declarations ─────────-


async def notify_visitor_check_in_links(db: AsyncSession, *, invitation, host: User | None,
                                        rows: list[dict], host_url: str | None = None,
                                        ) -> tuple[int, bool]:
    """Email each confirmed visitor their personal check-in link
    (/my-visit/<token>). Visitors without an email address are listed, each
    with their link, in one email to the invitation's contact. The Host gets
    ONE summary of who got a link and who was sent via the contact (not a
    copy per visitor); the area supervisor a copy of it when opted in.

    `rows`: {first_name, last_name, email, visit_date, url}. Returns (visitor
    emails handed to SMTP, whether the contact's list was)."""
    if not rows:
        return 0, False
    inv = invitation
    ctx = await _template_context(db)
    zone = await area_rules.zone_label(db, inv.access_area)
    host_name = host.full_name if host else "Your host"
    common = {
        "host_name": host_name, "zone": zone,
        "arrival_time": _fmt_time(inv.arrival_time),
        "departure_time": _fmt_time(inv.departure_time),
    }
    smtp_cfg = await _load_smtp_config(db)
    sent_visitors = 0
    emailed: list[tuple[dict, bool]] = []
    no_email = []
    mine = ctx.template("my_visit")
    for r in rows:
        if not r.get("email"):
            no_email.append(r)
            continue
        rendered = _render(mine, {
            **common, "visitor_first_name": r["first_name"],
            "visit_date": fmt_date(r["visit_date"]), "link": email_templates.Link(r["url"]),
        })
        ok = await _send_templated(cfg=smtp_cfg, ctx=ctx, to=r["email"], r=rendered)
        sent_visitors += ok
        emailed.append((r, ok))
    sent_contact = False
    if no_email:
        links: list = []
        for i, r in enumerate(no_email):
            if i:
                links.append("\n\n")
            links += [f"{r['first_name']} {r['last_name']} ({fmt_date(r['visit_date'])}):\n",
                      email_templates.Link(r["url"])]
        rendered = _render(ctx.template("contact_links"), {
            **common, "contact_name": inv.contact_name, "company_or_event": inv.company_or_event,
            "visitor_links": links,
        })
        sent_contact = await _send_templated(cfg=smtp_cfg, ctx=ctx, to=inv.contact_email, r=rendered)

    if host and host.email:
        def _who(r):
            return f"- {r['first_name']} {r['last_name']} ({fmt_date(r['visit_date'])})"
        to_visitors = ("Emailed to the visitor:\n" + "\n".join(
            f"{_who(r)} <{r['email']}>" + ("" if ok else " (not sent)") for r, ok in emailed
        )) if emailed else ""
        to_contact = (
            f"Sent to the contact {inv.contact_name} <{inv.contact_email}>, as these visitors "
            f"gave no email" + ("" if sent_contact else " (not sent)") + ":\n"
            + "\n".join(_who(r) for r in no_email)
        ) if no_email else ""
        summary = ctx.template("check_in_summary")
        rendered = _render(summary, {
            "host_name": host.full_name, "company_or_event": inv.company_or_event, "zone": zone,
            "visitor_count": str(len(rows)),
            "sent_to_visitors": to_visitors, "sent_to_contact": to_contact,
            "link": email_templates.Link(host_url) if host_url else "",
        })
        await _send_templated(cfg=smtp_cfg, ctx=ctx, to=host.email, r=rendered)
        await _copies(db, cfg=smtp_cfg, ctx=ctx, eff=summary, r=rendered,
                      zone_code=inv.access_area, host=host, host_subject=None,
                      prefix=f"This is a copy of the email sent to the Host, {host.full_name}.",
                      already=[host.email])
    return sent_visitors, sent_contact


async def quality_email(db: AsyncSession) -> str | None:
    """VMS Admin → Notification Contacts → Quality contact email, or None."""
    contacts = (await db.execute(
        text("SELECT notification_contacts FROM vms_config LIMIT 1")
    )).scalar_one_or_none() or {}
    return contacts.get("quality_email") or None


async def notify_health_failed(db: AsyncSession, *, visit: Visit, visitor: Visitor,
                               host: User | None, quality: str | None, url: str) -> list[str]:
    """Tell the Host and Quality that an invitation visitor's health
    declaration failed: who, which day, which area. Never the answers.
    Returns the addresses the email was handed to SMTP for."""
    ctx = await _template_context(db)
    eff = ctx.template("health_failed")
    name = f"{visitor.first_name} {visitor.last_name}".strip()
    company = f" ({visitor.company_name})" if visitor.company_name else ""
    r = _render(eff, {
        "visitor": f"{name}{company}",
        "visit_date": fmt_date(visit.visit_date),
        "zone": await _area_text(db, visit),
        "host_name": host.full_name if host else "—",
        "link": email_templates.Link(url),
    })
    smtp_cfg = await _load_smtp_config(db)
    sent: list[str] = []
    targets = []
    if host and host.email:
        targets.append(host.email)
    if quality and quality.lower() not in {t.lower() for t in targets}:
        targets.append(quality)
    for to in targets:
        if await _send_templated(cfg=smtp_cfg, ctx=ctx, to=to, r=r):
            sent.append(to)
    if targets:
        await _copies(db, cfg=smtp_cfg, ctx=ctx, eff=eff, r=r, zone_code=visit.access_area,
                      host=host, host_subject=None,
                      prefix=f"This is a copy of the email sent to {', '.join(targets)}.",
                      already=targets)
    return sent


async def send_template_test(db: AsyncSession, *, key: str, subject: str, body: str,
                             to: str) -> bool:
    """VMS Admin → Email Templates → "Send test to me": the given subject and
    body (already checked) with the sample values and the logo, to `to` (the
    logged-in admin). True when it was handed to SMTP."""
    ctx = await _template_context(db)
    spec = email_templates.TEMPLATES[key]
    eff = email_templates.Effective(spec=spec, subject=subject, body=body, copy_host=None,
                                    copy_area_supervisor=None, is_default=False)
    r = _render(eff, email_templates.sample_values(spec))
    return await _send_templated(cfg=await _load_smtp_config(db), ctx=ctx, to=to, r=r,
                                 subject=f"[Test] {r.subject}")
