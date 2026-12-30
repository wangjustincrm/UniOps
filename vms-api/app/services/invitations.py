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
from app.core.plant_time import plant_day_start
from app.models.invitation import EntryStatus, Invitation, InvitationEntry, InvitationStatus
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
    """The caller's own live rows: those whose key they sent."""
    if not hashes:
        return []
    return list((await db.execute(
        select(InvitationEntry)
        .where(InvitationEntry.invitation_id == invitation_id,
               InvitationEntry.status == EntryStatus.submitted.value,
               InvitationEntry.edit_key_hash.in_(hashes))
        .order_by(InvitationEntry.visit_date, InvitationEntry.created_at, InvitationEntry.id)
    )).scalars().all())


async def live_count(db: AsyncSession, invitation_id: uuid.UUID) -> int:
    return (await db.execute(
        select(func.count()).select_from(InvitationEntry).where(
            InvitationEntry.invitation_id == invitation_id,
            InvitationEntry.status == EntryStatus.submitted.value,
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
    return list((await db.execute(
        select(InvitationEntry)
        .where(InvitationEntry.invitation_id == invitation_id,
               InvitationEntry.status == EntryStatus.submitted.value)
        .order_by(InvitationEntry.visit_date, InvitationEntry.created_at, InvitationEntry.id)
    )).scalars().all())


async def entry_counts(db: AsyncSession, ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
    if not ids:
        return {}
    rows = (await db.execute(
        select(InvitationEntry.invitation_id, func.count())
        .where(InvitationEntry.invitation_id.in_(ids),
               InvitationEntry.status == EntryStatus.submitted.value)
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
