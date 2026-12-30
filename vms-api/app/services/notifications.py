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
from datetime import datetime
from email.message import EmailMessage
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user_mirror import User
from app.core.plant_time import fmt_date, fmt_datetime
from app.services import area_rules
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

def _send_smtp_blocking(*, cfg: dict[str, Any], to: str, subject: str, body: str) -> None:
    msg = EmailMessage()
    msg["From"] = cfg.get("from_email") or cfg.get("user") or "vms@example.com"
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)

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


async def _send_email(*, cfg: dict[str, Any], to: str, subject: str, body: str) -> bool:
    """Returns True if SMTP delivery was attempted, False if skipped (no config).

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
        await asyncio.to_thread(_send_smtp_blocking, cfg=cfg, to=to, subject=subject, body=body)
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
    group_count: int | None = None,
) -> tuple[str, str]:
    """Janitor PPE prep email — one block per visitor on the appointment.

    Fires after the visit is approved (or immediately for visits that don't
    need approval). The body lists the exact gear the Host requested for
    each person so the Janitor can pre-stage everything in one trip.

    `group_count`: one email for an invitation's visitors on one day (the
    invitation has no per-visitor sizes, only the Host's note).
    """
    if group_count is not None:
        return await _format_invitation_ppe_email(db, visit, host, group_count)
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


async def _format_invitation_ppe_email(
    db: AsyncSession, visit: Visit, host: User | None, group_count: int,
) -> tuple[str, str]:
    """Fixed subject (nothing typed goes into it); plain-text body."""
    people = f"{group_count} visitor{'' if group_count == 1 else 's'}"
    notes = ((visit.ppe_requested or {}).get("notes") or "").strip()
    subject = f"VMS — PPE prep needed for {people} ({fmt_date(visit.visit_date)})"
    body = (
        f"Visitors invited by the Host were confirmed and the Host requested PPE.\n\n"
        f"Visit date:     {fmt_date(visit.visit_date)}\n"
        f"Visitors:       {group_count}\n"
        f"Planned arrival:{_fmt_dt(visit.planned_arrival)}\n"
        f"Access area:    {await _area_text(db, visit)}\n"
        f"Host:           {host.full_name if host else '—'}\n"
        + (f"\nHost notes: {notes}\n" if notes else "")
        + "\nPlease pre-stage the gear before the visitors' planned arrival.\n"
    )
    return subject, body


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
    subj, body = await _format_ppe_request_email(db, visit, visitor, host, group_count)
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
# Every invitation email lives here. Subjects are fixed text: nothing typed by
# a Host or on the public form goes into a subject. Bodies are plain text, so
# what people typed can never become a link or formatting.

INVITATION_SUBJECT = "VMS — Visitor registration invitation"
INVITATION_HOST_COPY_SUBJECT = "VMS — Copy of your visitor registration invitation"


def _fmt_time(value) -> str:
    return value.strftime("%H:%M") if value is not None else "—"


def _format_invitation_email(inv, *, host_name: str, zone: str, url: str, resent: bool) -> str:
    days = (fmt_date(inv.start_date) if inv.start_date == inv.end_date
            else f"{fmt_date(inv.start_date)} to {fmt_date(inv.end_date)}")
    lines = [
        f"Hello {inv.contact_name},",
        "",
        f"{host_name} has invited your visitors to our site. Please enter each "
        f"person who will come, one row per visitor, using this link:",
        "",
        url,
        "",
        f"Company / event: {inv.company_or_event}",
        f"Date(s):         {days}",
        f"Planned times:   {_fmt_time(inv.arrival_time)} to {_fmt_time(inv.departure_time)} (plant time)",
        f"Area:            {zone}",
        f"Visitors:        about {inv.expected_visitors}",
        f"Host:            {host_name}",
    ]
    if inv.ppe_needed:
        lines.append("PPE:             protective equipment is needed and will be provided")
    if inv.message:
        lines += ["", "Message from the Host:", inv.message]
    lines += [
        "",
        f"The link works until the end of {fmt_date(inv.end_date)}. No login is needed.",
    ]
    if resent:
        lines.append("This is a reminder: the link is the same as in the earlier email.")
    lines += ["", "If you were not expecting this email, you can ignore it.", ""]
    return "\n".join(lines)


async def notify_invitation_link(db: AsyncSession, *, invitation, host: User | None,
                                 url: str, resent: bool = False) -> bool:
    """Send the registration link to the invitation's contact, with a copy to
    the Host. Returns True when the contact's email was handed to SMTP."""
    zone = await area_rules.zone_label(db, invitation.access_area)
    host_name = host.full_name if host else "Your host"
    body = _format_invitation_email(
        invitation, host_name=host_name, zone=zone, url=url, resent=resent,
    )
    smtp_cfg = await _load_smtp_config(db)
    sent = await _send_email(cfg=smtp_cfg, to=invitation.contact_email,
                             subject=INVITATION_SUBJECT, body=body)
    if host and host.email:
        copy = (f"This is a copy of the invitation sent to {invitation.contact_name} "
                f"<{invitation.contact_email}>.\n\n{body}")
        await _send_email(cfg=smtp_cfg, to=host.email,
                          subject=INVITATION_HOST_COPY_SUBJECT, body=copy)
    return sent


SEND_BACK_SUBJECT = "VMS — Please check your visitor list"
SEND_BACK_HOST_COPY_SUBJECT = "VMS — Copy of your request to check the visitor list"
ROWS_ADDED_SUBJECT = "VMS — Visitors added to your invitation"


def _format_send_back_email(inv, *, host_name: str, note: str, url: str) -> str:
    return "\n".join([
        f"Hello {inv.contact_name},",
        "",
        f"{host_name} has looked at the visitor list for {inv.company_or_event} "
        f"and asks you to check it. Their note:",
        "",
        note,
        "",
        "Please open the same link as before to change or remove your rows, or "
        "to add the ones that are missing:",
        "",
        url,
        "",
        "Rows your host has already confirmed cannot be changed on the form; "
        "please contact your host about those.",
        "",
    ])


async def notify_invitation_send_back(db: AsyncSession, *, invitation, host: User | None,
                                      url: str, note: str) -> bool:
    """Ask the contact to fix the list (the Host's note as plain text, the same
    link), with a copy to the Host. True when the contact's email was handed
    to SMTP."""
    host_name = host.full_name if host else "Your host"
    body = _format_send_back_email(invitation, host_name=host_name, note=note, url=url)
    smtp_cfg = await _load_smtp_config(db)
    sent = await _send_email(cfg=smtp_cfg, to=invitation.contact_email,
                             subject=SEND_BACK_SUBJECT, body=body)
    if host and host.email:
        copy = (f"This is a copy of the email sent to {invitation.contact_name} "
                f"<{invitation.contact_email}>.\n\n{body}")
        await _send_email(cfg=smtp_cfg, to=host.email,
                          subject=SEND_BACK_HOST_COPY_SUBJECT, body=copy)
    return sent


async def notify_host_rows_added(db: AsyncSession, *, invitation, host: User | None,
                                 waiting: int, url: str, interval_minutes: int) -> bool:
    """Tell the Host that visitors were added on the registration form. The
    caller throttles it (app.services.invitations.rows_email_due)."""
    if host is None or not host.email:
        return False
    days = (fmt_date(invitation.start_date) if invitation.start_date == invitation.end_date
            else f"{fmt_date(invitation.start_date)} to {fmt_date(invitation.end_date)}")
    body = "\n".join([
        f"Hello {host.full_name},",
        "",
        f"Visitors were added to your invitation for {invitation.company_or_event} ({days}).",
        f"Waiting for your review: {waiting}",
        "",
        "Open the invitation to review the list, then confirm it (or remove rows, "
        "or send it back to the contact):",
        "",
        url,
        "",
        f"You get at most one of these emails every {interval_minutes} minutes per invitation.",
        "",
    ])
    smtp_cfg = await _load_smtp_config(db)
    return await _send_email(cfg=smtp_cfg, to=host.email, subject=ROWS_ADDED_SUBJECT, body=body)


# ── Slice C: personal check-in QR codes, failed health declarations ─────────-

MY_VISIT_SUBJECT = "VMS — Your visit and your check-in QR code"
MY_VISIT_HOST_COPY_SUBJECT = "VMS — Copy of a visitor's check-in QR code"
MY_VISIT_CONTACT_SUBJECT = "VMS — Check-in QR codes for your visitors"
MY_VISIT_CONTACT_HOST_COPY_SUBJECT = "VMS — Copy of the check-in QR codes sent to the contact"
HEALTH_FAILED_SUBJECT = "VMS — A visitor's health declaration failed"


def _format_my_visit_email(inv, *, first_name: str, day, host_name: str, zone: str, url: str) -> str:
    return "\n".join([
        f"Hello {first_name},",
        "",
        f"{host_name} has confirmed your visit to our site.",
        "",
        f"Date:            {fmt_date(day)}",
        f"Planned times:   {_fmt_time(inv.arrival_time)} to {_fmt_time(inv.departure_time)} (plant time)",
        f"Area:            {zone}",
        f"Host:            {host_name}",
        "",
        "When you arrive, show your personal QR code to your host. Open this "
        "link on your phone to see it:",
        "",
        url,
        "",
        "Please do not share this link: it is yours only.",
        "",
    ])


def _format_my_visit_contact_email(inv, *, host_name: str, zone: str, rows: list[dict]) -> str:
    lines = [
        f"Hello {inv.contact_name},",
        "",
        f"{host_name} has confirmed these visitors for {inv.company_or_event}. "
        "They gave no email address, so here is each one's personal check-in "
        "QR code link. Please pass each link on to that visitor only; they "
        "show the QR code to their host when they arrive.",
        "",
        f"Planned times:   {_fmt_time(inv.arrival_time)} to {_fmt_time(inv.departure_time)} (plant time)",
        f"Area:            {zone}",
        f"Host:            {host_name}",
        "",
    ]
    for r in rows:
        lines += [f"{r['first_name']} {r['last_name']} ({fmt_date(r['visit_date'])}):", r["url"], ""]
    return "\n".join(lines)


async def notify_visitor_check_in_links(db: AsyncSession, *, invitation, host: User | None,
                                        rows: list[dict]) -> tuple[int, bool]:
    """Email each confirmed visitor their personal check-in link
    (/my-visit/<token>), with a copy to the Host. Visitors without an email
    address are listed, each with their link, in one email to the
    invitation's contact (copy to the Host).

    `rows`: {first_name, last_name, email, visit_date, url}. Returns (visitor
    emails handed to SMTP, whether the contact's list was)."""
    if not rows:
        return 0, False
    zone = await area_rules.zone_label(db, invitation.access_area)
    host_name = host.full_name if host else "Your host"
    smtp_cfg = await _load_smtp_config(db)
    sent_visitors = 0
    no_email = []
    for r in rows:
        if not r.get("email"):
            no_email.append(r)
            continue
        body = _format_my_visit_email(invitation, first_name=r["first_name"], day=r["visit_date"],
                                      host_name=host_name, zone=zone, url=r["url"])
        if await _send_email(cfg=smtp_cfg, to=r["email"], subject=MY_VISIT_SUBJECT, body=body):
            sent_visitors += 1
        if host and host.email:
            copy = (f"This is a copy of the email sent to {r['first_name']} {r['last_name']} "
                    f"<{r['email']}>.\n\n{body}")
            await _send_email(cfg=smtp_cfg, to=host.email, subject=MY_VISIT_HOST_COPY_SUBJECT, body=copy)
    sent_contact = False
    if no_email:
        body = _format_my_visit_contact_email(invitation, host_name=host_name, zone=zone, rows=no_email)
        sent_contact = await _send_email(cfg=smtp_cfg, to=invitation.contact_email,
                                         subject=MY_VISIT_CONTACT_SUBJECT, body=body)
        if host and host.email:
            copy = (f"This is a copy of the email sent to {invitation.contact_name} "
                    f"<{invitation.contact_email}>.\n\n{body}")
            await _send_email(cfg=smtp_cfg, to=host.email,
                              subject=MY_VISIT_CONTACT_HOST_COPY_SUBJECT, body=copy)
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
    zone = await _area_text(db, visit)
    name = f"{visitor.first_name} {visitor.last_name}".strip()
    company = f" ({visitor.company_name})" if visitor.company_name else ""
    body = "\n".join([
        "Hello,",
        "",
        f"The health declaration of {name}{company} for their visit on "
        f"{fmt_date(visit.visit_date)} to {zone} has failed. This visitor cannot "
        "enter this area and their badge does not print. Other visitors of the "
        "same invitation are not affected.",
        "",
        f"Host:            {host.full_name if host else '—'}",
        "",
        "The visit in VMS (login needed):",
        url,
        "",
        "The answers are not in this email; they are on the visit in VMS.",
        "",
    ])
    smtp_cfg = await _load_smtp_config(db)
    sent: list[str] = []
    targets = []
    if host and host.email:
        targets.append(host.email)
    if quality and quality.lower() not in {t.lower() for t in targets}:
        targets.append(quality)
    for to in targets:
        if await _send_email(cfg=smtp_cfg, to=to, subject=HEALTH_FAILED_SUBJECT, body=body):
            sent.append(to)
    return sent
