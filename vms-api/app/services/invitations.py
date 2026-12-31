"""Invitations: the registration link, its expiry, who sees what, and the rows.

See app.models.invitation for the flow.

The link's token (`secrets.token_urlsafe(32)`) is stored as is, so the Host
can always see the link and its QR code, and "resend" sends the same link.
That is acceptable because the link alone reveals nothing about the visitors:
it shows the invitation's outline and lets someone ADD a row, like a poster at
reception. Seeing, changing or removing a row needs that row's own edit key,
which only the browser that added it holds (only its sha256 is stored). "Get a
new link" is the only thing that replaces the token; cancelling replaces it too.
"""
from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, status
from sqlalchemy import Select, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.plant_time import plant_day_start, plant_tz
from app.models.invitation import (
    LIVE_ENTRY_STATUSES,
    EntryStatus,
    Invitation,
    InvitationEntry,
    InvitationStatus,
)
from app.models.user_mirror import User
from app.services import area_rules
from app.services.health_questions import get_template

# Audit-log actor for what is done on the public form: there is no user row,
# and a real user id would make it look as if that person did it.
PUBLIC_ACTOR_ID = uuid.UUID(int=0)
PUBLIC_ACTOR_NAME = "Public registration form"

_FULL_SCOPE_ROLES = frozenset({"system_admin", "auditor"})
_MAX_TOKEN_LEN = 64

# Row edit keys sent back in the X-Row-Keys header: at most this many, each at
# most this long. Anything else in the header is ignored.
MAX_ROW_KEYS = 200
_MAX_KEY_LEN = 64
_MAX_KEYS_HEADER = MAX_ROW_KEYS * (_MAX_KEY_LEN + 2)


# ── Link token ──────────────────────────────────────────────────────────────-

def issue_token(inv: Invitation) -> str:
    """Give `inv` a new link (the previous one stops working) and return it."""
    inv.token = secrets.token_urlsafe(32)
    inv.token_expires_at = expiry_for(inv)
    return inv.token


def expiry_for(inv: Invitation) -> datetime:
    """The end of the invitation's last day, at the plant."""
    return plant_day_start(inv.end_date + timedelta(days=1))


def registration_url(inv: Invitation) -> str:
    return f"{settings.VMS_PUBLIC_URL.rstrip('/')}/register/{inv.token}"


async def by_token(db: AsyncSession, token: str) -> Invitation | None:
    """The invitation a link opens, or None when the link is unknown, expired
    or cancelled. All three look the same to the caller."""
    if not token or len(token) > _MAX_TOKEN_LEN:
        return None
    inv = (await db.execute(
        select(Invitation).where(Invitation.token == token)
    )).scalar_one_or_none()
    if inv is None or inv.status == InvitationStatus.cancelled.value:
        return None
    if datetime.now(timezone.utc) >= inv.token_expires_at:
        return None
    return inv


# ── Row edit keys ───────────────────────────────────────────────────────────-

def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def new_edit_key() -> tuple[str, str]:
    """(key for the browser, hash to store)."""
    key = secrets.token_urlsafe(24)
    return key, hash_key(key)


def key_hashes(header: str | None) -> set[str]:
    """Hashes of the row keys in an X-Row-Keys header (comma-separated). An
    oversized header, too many keys or a malformed key is ignored, not an error."""
    if not header or len(header) > _MAX_KEYS_HEADER:
        return set()
    out: set[str] = set()
    for part in header.split(","):
        part = part.strip()
        if not part or len(part) > _MAX_KEY_LEN or not part.isascii():
            continue
        out.add(hash_key(part))
        if len(out) >= MAX_ROW_KEYS:
            break
    return out


async def own_entries(db: AsyncSession, invitation_id: uuid.UUID, hashes: set[str]) -> list[InvitationEntry]:
    """The caller's own live rows (waiting or confirmed): those whose key they sent."""
    if not hashes:
        return []
    return list((await db.execute(
        select(InvitationEntry)
        .where(InvitationEntry.invitation_id == invitation_id,
               InvitationEntry.status.in_(LIVE_ENTRY_STATUSES),
               InvitationEntry.edit_key_hash.in_(hashes))
        .order_by(InvitationEntry.visit_date, InvitationEntry.created_at, InvitationEntry.id)
    )).scalars().all())


async def live_count(db: AsyncSession, invitation_id: uuid.UUID) -> int:
    return (await db.execute(
        select(func.count()).select_from(InvitationEntry).where(
            InvitationEntry.invitation_id == invitation_id,
            InvitationEntry.status.in_(LIVE_ENTRY_STATUSES),
        )
    )).scalar_one()


def is_open(inv: Invitation) -> bool:
    return inv.status == InvitationStatus.open.value


# ── Who sees / manages ──────────────────────────────────────────────────────-

def apply_visibility_scope(stmt: Select, *, user_id: uuid.UUID, role: str,
                           department_id: uuid.UUID | None) -> Select:
    """Same rule as visits (crud.visit.apply_visibility_scope): admins and
    auditors see all; a department manager sees their own and those whose Host
    is in their department; anyone else what they created or host."""
    if role in _FULL_SCOPE_ROLES:
        return stmt
    own = or_(Invitation.created_by == user_id, Invitation.host_id == user_id)
    if role == "dept_manager" and department_id is not None:
        own = or_(own, Invitation.host_id.in_(
            select(User.id).where(User.department_id == department_id)
        ))
    return stmt.where(own)


async def visible_to(db: AsyncSession, inv: Invitation, meta) -> bool:
    stmt = apply_visibility_scope(
        select(Invitation.id).where(Invitation.id == inv.id),
        user_id=meta.user_id, role=meta.role, department_id=meta.department_id,
    )
    return (await db.execute(stmt)).first() is not None


async def host_department(db: AsyncSession, host_id: uuid.UUID) -> uuid.UUID | None:
    return (await db.execute(
        select(User.department_id).where(User.id == host_id)
    )).scalar_one_or_none()


def can_manage(inv: Invitation, meta, host_dept: uuid.UUID | None) -> bool:
    """Same as visits: creator, Host, the Host's department manager, admin.
    Auditors are read-only."""
    if meta.role == "auditor":
        return False
    return (
        meta.role == "system_admin"
        or inv.created_by == meta.user_id
        or inv.host_id == meta.user_id
        or (meta.role == "dept_manager" and host_dept is not None and host_dept == meta.department_id)
    )


# ── Rows ────────────────────────────────────────────────────────────────────-

async def live_entries(db: AsyncSession, invitation_id: uuid.UUID) -> list[InvitationEntry]:
    """Rows on the list: waiting for the Host or confirmed."""
    return list((await db.execute(
        select(InvitationEntry)
        .where(InvitationEntry.invitation_id == invitation_id,
               InvitationEntry.status.in_(LIVE_ENTRY_STATUSES))
        .order_by(InvitationEntry.visit_date, InvitationEntry.created_at, InvitationEntry.id)
    )).scalars().all())


async def all_entries(db: AsyncSession, invitation_id: uuid.UUID) -> list[InvitationEntry]:
    """Every row, removed ones included: what the Host's detail page lists."""
    return list((await db.execute(
        select(InvitationEntry)
        .where(InvitationEntry.invitation_id == invitation_id)
        .order_by(InvitationEntry.visit_date, InvitationEntry.created_at, InvitationEntry.id)
    )).scalars().all())


async def waiting_count(db: AsyncSession, invitation_id: uuid.UUID) -> int:
    """Rows the Host has not confirmed or removed yet."""
    return (await db.execute(
        select(func.count()).select_from(InvitationEntry).where(
            InvitationEntry.invitation_id == invitation_id,
            InvitationEntry.status == EntryStatus.submitted.value,
        )
    )).scalar_one()


def health_declaration_from(entry: InvitationEntry, template: dict) -> list[dict] | None:
    """The row's health answers as `[{id, answer}]` for the health declaration
    crud, or None when the row has none or they no longer answer exactly the
    current template's questions (Admin changed the questions after the row
    was entered): then nothing is filed and the declaration is taken on
    arrival, as for any visit."""
    answers = (entry.health_answers or {}).get("answers")
    if not answers:
        return None
    ids = {q.get("id") for q in template.get("questions", [])}
    if set(answers) != ids:
        return None
    return [{"id": qid, "answer": answers[qid]} for qid in sorted(ids)]


def planned_times(inv: Invitation, day) -> tuple[datetime, datetime | None]:
    """The invitation's arrival / departure wall-clock times on `day`, at the
    plant (the invitation's times are plant time, like the booking page's)."""
    tz = plant_tz()
    arrival = datetime.combine(day, inv.arrival_time, tzinfo=tz)
    departure = (datetime.combine(day, inv.departure_time, tzinfo=tz)
                 if inv.departure_time is not None else None)
    return arrival, departure


# The Host gets at most one "visitors were added" email per invitation in this
# window, so a group of 20 rows entered together sends one email, not 20.
ROWS_EMAIL_INTERVAL = timedelta(minutes=15)


def rows_email_due(inv: Invitation, now: datetime) -> bool:
    return inv.rows_notified_at is None or now - inv.rows_notified_at >= ROWS_EMAIL_INTERVAL


def host_url(inv: Invitation) -> str:
    """The invitation's page in VMS (login needed)."""
    return f"{settings.VMS_PUBLIC_URL.rstrip('/')}/invitations/{inv.id}"


async def entry_counts(db: AsyncSession, ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
    if not ids:
        return {}
    rows = (await db.execute(
        select(InvitationEntry.invitation_id, func.count())
        .where(InvitationEntry.invitation_id.in_(ids),
               InvitationEntry.status.in_(LIVE_ENTRY_STATUSES))
        .group_by(InvitationEntry.invitation_id)
    )).all()
    return {inv_id: n for inv_id, n in rows}


async def health_questions_for(db: AsyncSession, inv: Invitation) -> tuple[bool, dict]:
    """(applies, template): GMP-grade zones ask the health questions."""
    if not await area_rules.is_gmp_grade(db, inv.access_area):
        return False, {}
    return True, await get_template(db)


def check_entry(inv: Invitation, data: dict, applies: bool, template: dict) -> dict | None:
    """Validate a row against its invitation; returns the health_answers to
    store. 422 with a plain message when something is off."""
    day = data["visit_date"]
    if not (inv.start_date <= day <= inv.end_date):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="The visit date must be one of the invitation's days",
        )
    answers = data.get("health_answers")
    if not applies:
        if answers:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="This visit does not ask the health questions",
            )
        return None
    ids = {q.get("id") for q in template.get("questions", [])}
    if not answers or set(answers) != ids:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Please answer every health question for each visitor",
        )
    return {"version": template.get("version"), "answers": dict(answers)}


def snapshot(model) -> dict:
    """Audit snapshot without the link token or a row's key hash."""
    from app.crud.audit import snapshot as _snap

    out = _snap(model)
    out.pop("token", None)
    out.pop("edit_key_hash", None)
    return out


# ── Personal check-in token (slice C) ───────────────────────────────────────-
#
# Each visit made from an invitation row gets its own random token. The
# visitor's page /my-visit/<token> needs no login and shows only their first
# name, the day, the planned times, the Host and the area, plus a QR code of
# the check-in link /check-in/<token>, which opens in VMS behind the login and
# resolves to the visit only for someone who may see that visit.

def issue_checkin_token(visit) -> str:
    visit.checkin_token = secrets.token_urlsafe(24)
    return visit.checkin_token


def my_visit_url(token: str) -> str:
    """The visitor's own page (no login): their QR code."""
    return f"{settings.VMS_PUBLIC_URL.rstrip('/')}/my-visit/{token}"


def check_in_url(token: str) -> str:
    """What the visitor's QR code encodes: the check-in page in VMS (login)."""
    return f"{settings.VMS_PUBLIC_URL.rstrip('/')}/check-in/{token}"


def visit_url(visit_id) -> str:
    return f"{settings.VMS_PUBLIC_URL.rstrip('/')}/{visit_id}"


async def visit_by_checkin_token(db: AsyncSession, token: str):
    """The visit a check-in token belongs to, or None (unknown or malformed)."""
    from app.models.visit import Visit

    if not token or len(token) > _MAX_TOKEN_LEN or not token.isascii():
        return None
    return (await db.execute(
        select(Visit).where(Visit.checkin_token == token)
    )).scalar_one_or_none()


async def tell_health_failed(db: AsyncSession, *, visit, decl, actor) -> None:
    """An invitation visitor's declaration failed: email the Host and Quality
    (VMS Admin → Notification Contacts) once per declaration, without the
    answers, and write one audit row saying who was emailed. Nothing is
    recorded as sent when no email could be handed to SMTP, so a later
    failing declaration tries again."""
    from app.crud import audit as audit_crud
    from app.models.health_declaration import HealthDeclaration
    from app.models.visit import HealthDeclStatus
    from app.models.visitor import Visitor
    from app.services import notifications as notifications_svc

    if visit.invitation_id is None or decl.result != HealthDeclStatus.failed:
        return
    # Under a row lock: two failing submits at once send one email.
    decl = (await db.execute(
        select(HealthDeclaration).where(HealthDeclaration.id == decl.id).with_for_update()
        .execution_options(populate_existing=True)
    )).scalar_one()
    if decl.failed_notified_at is not None:
        return
    visitor = (await db.execute(select(Visitor).where(Visitor.id == decl.visitor_id))).scalar_one()
    host = (await db.execute(select(User).where(User.id == visit.host_id))).scalar_one_or_none()
    quality = await notifications_svc.quality_email(db)
    sent = await notifications_svc.notify_health_failed(
        db, visit=visit, visitor=visitor, host=host, quality=quality, url=visit_url(visit.id),
    )
    notes = [f"failed health declaration of visitor {visitor.id}"]
    notes.append(f"emailed: {', '.join(sent)}" if sent else "no email sent (no SMTP or no address)")
    if not quality:
        notes.append("no Quality contact email set (VMS Admin → Notification Contacts): Host only")
    if sent:
        decl.failed_notified_at = datetime.now(timezone.utc)
        await db.flush()
    await audit_crud.log_event(
        db, user_id=actor.user_id, user_name=actor.user_name,
        action_type="health_decl.failed_notified", entity_type="visit", entity_id=visit.id,
        ip_address=actor.ip_address, user_agent=actor.user_agent, notes="; ".join(notes),
    )


# ── Privacy notice (slice D) ────────────────────────────────────────────────-

async def privacy_notice(db: AsyncSession) -> dict:
    """{text, version, updated_at} of the notice the public pages show: the
    default line and version 0 when none was ever saved (VMS Admin → Privacy
    Notice)."""
    from sqlalchemy import text as sql_text

    from app.services.email_templates import privacy_notice as notice_of

    stored = (await db.execute(
        sql_text("SELECT privacy_notice FROM vms_config LIMIT 1")
    )).scalar_one_or_none()
    return notice_of(stored)


def notice_version_shown(sent: int | None, current: int) -> int:
    """The version the form says it showed, when it is a real one (0 up to
    the current version); otherwise the current version."""
    return sent if isinstance(sent, int) and 0 <= sent <= current else current


# ── Release switch (VMS Admin → Invitations) ────────────────────────────────-
# The only place that reads vms_config.invitations_mode. Every entry point of
# the invitation feature asks one of the two questions below.

INVITATION_MODES = ("off", "pilot", "on")


async def feature_switch(db: AsyncSession) -> tuple[str, list[str]]:
    """(mode, pilot user ids). No config row or an unknown value = 'off'."""
    from app.models.vms_config import VmsConfig

    row = (await db.execute(
        select(VmsConfig.invitations_mode, VmsConfig.invitations_pilot_user_ids).limit(1)
    )).first()
    if row is None or row[0] not in INVITATION_MODES:
        return "off", []
    return row[0], [str(u) for u in (row[1] or [])]


async def feature_for(db: AsyncSession, user_id) -> bool:
    """May this logged-in user see and use invitations (create, list, manage)?
    'on': everyone; 'pilot': only the users in the pilot list; 'off': nobody.
    System admins follow the same rule (they can add themselves to the list)."""
    mode, pilot = await feature_switch(db)
    if mode == "on":
        return True
    if mode == "pilot" and user_id is not None:
        return str(user_id) in pilot
    return False


async def feature_public_open(db: AsyncSession) -> bool:
    """Do the links work: the registration form, the visitor's own page and
    the check-in page? Closed only when the mode is 'off' (in 'pilot' an
    invitation can only exist if a pilot Host made it)."""
    mode, _ = await feature_switch(db)
    return mode != "off"
