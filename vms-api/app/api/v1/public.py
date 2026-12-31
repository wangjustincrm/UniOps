"""The public registration form — NO login.

The only vms-api endpoints that work without a token. The link's token opens
one invitation and nothing else; it lets anyone ADD a visitor row. Each row
gets its own edit key, returned once when it is added. Only a caller who sends
a row's key (header `X-Row-Keys`, comma-separated, at most 200) sees that row
or may change or remove it. The link may be posted at reception, so people
who scan it never see each other.

    GET    /public/invitations/{token}                     the form + the caller's own rows
    POST   /public/invitations/{token}/entries             add a row; answers its edit key once
    PUT    /public/invitations/{token}/entries/{entry_id}  change an own row (its key in X-Row-Keys)
    DELETE /public/invitations/{token}/entries/{entry_id}  remove an own row (its key in X-Row-Keys)

Rules:
  - every request is counted against the caller's address first (429 when
    over), before the body is read or anything is validated;
  - an unknown, expired or cancelled link answers 404, all with one message;
    a row that does not exist, belongs to another invitation, or whose key
    was not sent answers the same 404 as well;
  - the GET returns only what `PublicForm` lists — never the Host's email or
    phone, other people's rows or how many there are, health answers (not
    even the caller's own), other invitations, or any other VMS data;
  - rows can be added, changed or removed while the invitation is open;
  - a row the Host has confirmed (it became a visit) is shown as confirmed
    and is read-only: changing or removing it answers 409 to whoever holds
    its key (they already see the row, so the 409 reveals nothing; without
    the key it is the same 404 as any other row);
  - adding a row emails the Host, at most once per ROWS_EMAIL_INTERVAL per
    invitation;
  - a row is never matched to an existing visitor record;
  - every change is written to the VMS audit log, as the public form actor;
  - release switch 'off' (VMS Admin → Invitations): every link answers the
    same 404 as an unknown one, after the rate limit.
"""
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import ValidationError
from sqlalchemy import select

from app.core.deps import SessionDep
from app.core.public_guard import enforce
from app.crud import audit as audit_crud
from app.models.invitation import LIVE_ENTRY_STATUSES, EntryStatus, Invitation, InvitationEntry
from app.models.user_mirror import User
from app.schemas.invitation import (
    MAX_ENTRIES,
    PublicEntry,
    PublicEntryIn,
    PublicForm,
    PublicQuestion,
)
from app.services import area_rules
from app.services import invitations as svc
from app.services import notifications as notifications_svc

router = APIRouter(prefix="/public/invitations", tags=["public"])

KEYS_HEADER = "x-row-keys"
_NOT_FOUND = "This registration link is not valid or has expired. Please ask your host for a new one."
_ROW_NOT_FOUND = "Row not found"
_CLOSED = "This registration is closed. Please contact your host."
_CONFIRMED = "Your host has already confirmed this visitor, so it can no longer be changed here. Please contact your host."
_MAX_BODY = 16 * 1024
# Fields of the posted row that are not copied onto the row as they are.
_NOT_COLUMNS = ("health_answers", "privacy_notice_version")


async def _notice_version(db, data: dict) -> int:
    """The privacy notice version the form showed (stored on the row)."""
    current = (await svc.privacy_notice(db))["version"]
    return svc.notice_version_shown(data.get("privacy_notice_version"), current)


async def _invitation(db, token: str) -> Invitation:
    # Release switch 'off': every link looks unknown (same 404 and message).
    inv = await svc.by_token(db, token) if await svc.feature_public_open(db) else None
    if inv is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_NOT_FOUND)
    return inv


def _require_open(inv: Invitation) -> None:
    if not svc.is_open(inv):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_CLOSED)


def _keys(request: Request) -> set[str]:
    return svc.key_hashes(request.headers.get(KEYS_HEADER))


async def _read_entry(request: Request) -> dict:
    """The row in the body, read only after the rate limit, and capped."""
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > _MAX_BODY:
            raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                                detail="Request too large")
    try:
        return PublicEntryIn.model_validate_json(body or b"{}").model_dump()
    except ValidationError as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=e.errors(include_url=False, include_context=False, include_input=False),
        ) from e


async def _own_entry(db, inv: Invitation, entry_id: str, hashes: set[str]) -> InvitationEntry:
    """The row, if it is on this invitation, live, and the caller sent its key,
    locked against the Host confirming it at the same moment. A confirmed row
    answers 409: it can no longer be changed here."""
    try:
        eid = uuid.UUID(entry_id)
    except ValueError:
        eid = None
    row = None
    if eid is not None and hashes:
        row = (await db.execute(
            select(InvitationEntry).where(
                InvitationEntry.id == eid,
                InvitationEntry.invitation_id == inv.id,
                InvitationEntry.status.in_(LIVE_ENTRY_STATUSES),
                InvitationEntry.edit_key_hash.in_(hashes),
            ).with_for_update()
        )).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_ROW_NOT_FOUND)
    if row.status != EntryStatus.submitted.value:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_CONFIRMED)
    return row


async def _form(db, inv: Invitation, hashes: set[str], *, edit_key: str | None = None) -> PublicForm:
    applies, template = await svc.health_questions_for(db, inv)
    host_name = (await db.execute(
        select(User.full_name).where(User.id == inv.host_id)
    )).scalar_one_or_none()
    own = await svc.own_entries(db, inv.id, hashes)
    notice = await svc.privacy_notice(db)
    return PublicForm(
        company_or_event=inv.company_or_event,
        start_date=inv.start_date,
        end_date=inv.end_date,
        host_name=host_name or "",
        zone_label=await area_rules.zone_label(db, inv.access_area),
        is_open=svc.is_open(inv),
        is_full=await svc.live_count(db, inv.id) >= MAX_ENTRIES,
        health_questions_required=applies,
        health_questions=[
            PublicQuestion(id=str(q.get("id")), text=str(q.get("text")))
            for q in template.get("questions", [])
        ] if applies else [],
        entries=[_public_entry(e) for e in own],
        edit_key=edit_key,
        privacy_notice=notice["text"],
        privacy_notice_version=notice["version"],
    )


def _public_entry(e: InvitationEntry) -> PublicEntry:
    return PublicEntry(
        id=e.id, first_name=e.first_name, last_name=e.last_name, company_name=e.company_name,
        job_title=e.job_title, phone=e.phone, email=e.email, visitor_type=e.visitor_type,
        visit_date=e.visit_date, is_late=e.is_late, status=e.status,
    )


async def _audit(db, request: Request, ip: str, action: str, entry: InvitationEntry,
                 *, before=None) -> None:
    await audit_crud.log_event(
        db,
        user_id=svc.PUBLIC_ACTOR_ID,
        user_name=svc.PUBLIC_ACTOR_NAME,
        action_type=action,
        entity_type="invitation_entry",
        entity_id=entry.id,
        ip_address=ip,
        user_agent=request.headers.get("user-agent"),
        old_value=before,
        new_value=svc.snapshot(entry),
        notes=f"invitation {entry.invitation_id}",
    )


# ── Endpoints ───────────────────────────────────────────────────────────────-

@router.get("/{token}", response_model=PublicForm)
async def get_form(token: str, request: Request, db: SessionDep):
    enforce(request, "load")
    inv = await _invitation(db, token)
    return await _form(db, inv, _keys(request))


@router.post("/{token}/entries", response_model=PublicForm, status_code=status.HTTP_201_CREATED)
async def add_entry(token: str, request: Request, db: SessionDep):
    ip = enforce(request, "submit")
    inv = await _invitation(db, token)
    _require_open(inv)
    data = await _read_entry(request)
    applies, template = await svc.health_questions_for(db, inv)
    answers = svc.check_entry(inv, data, applies, template)

    # Lock the invitation row so two submits cannot both take the last place,
    # and re-read it (list confirmed? Host emailed lately?) under the lock.
    await db.execute(select(Invitation).where(Invitation.id == inv.id).with_for_update()
                     .execution_options(populate_existing=True))
    if await svc.live_count(db, inv.id) >= MAX_ENTRIES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This invitation is full. Please contact your host.",
        )
    key, key_hash = svc.new_edit_key()
    entry = InvitationEntry(
        invitation_id=inv.id,
        **{k: v for k, v in data.items() if k not in _NOT_COLUMNS},
        health_answers=answers,
        edit_key_hash=key_hash,
        is_late=inv.list_confirmed_at is not None,
        privacy_notice_version=await _notice_version(db, data),
        status=EntryStatus.submitted.value,
    )
    db.add(entry)
    await db.flush()
    await _audit(db, request, ip, "invitation.entry.add", entry)
    await _tell_host_rows_added(db, inv)
    return await _form(db, inv, _keys(request) | {key_hash}, edit_key=key)


async def _tell_host_rows_added(db, inv: Invitation) -> None:
    """Email the Host that visitors were added: at most once per
    ROWS_EMAIL_INTERVAL per invitation (the invitation row is locked)."""
    now = datetime.now(timezone.utc)
    if not svc.rows_email_due(inv, now):
        return
    host = (await db.execute(select(User).where(User.id == inv.host_id))).scalar_one_or_none()
    sent = await notifications_svc.notify_host_rows_added(
        db, invitation=inv, host=host, waiting=await svc.waiting_count(db, inv.id),
        url=svc.host_url(inv),
        interval_minutes=int(svc.ROWS_EMAIL_INTERVAL.total_seconds() // 60),
    )
    if sent:
        inv.rows_notified_at = now
        await db.flush()


@router.put("/{token}/entries/{entry_id}", response_model=PublicForm)
async def update_entry(token: str, entry_id: str, request: Request, db: SessionDep):
    ip = enforce(request, "submit")
    inv = await _invitation(db, token)
    _require_open(inv)
    hashes = _keys(request)
    entry = await _own_entry(db, inv, entry_id, hashes)
    data = await _read_entry(request)
    applies, template = await svc.health_questions_for(db, inv)
    answers = svc.check_entry(inv, data, applies, template)

    before = svc.snapshot(entry)
    for key, value in data.items():
        if key not in _NOT_COLUMNS:
            setattr(entry, key, value)
    entry.health_answers = answers
    entry.privacy_notice_version = await _notice_version(db, data)
    await db.flush()
    await _audit(db, request, ip, "invitation.entry.update", entry, before=before)
    return await _form(db, inv, hashes)


@router.delete("/{token}/entries/{entry_id}", response_model=PublicForm)
async def remove_entry(token: str, entry_id: str, request: Request, db: SessionDep):
    ip = enforce(request, "submit")
    inv = await _invitation(db, token)
    _require_open(inv)
    hashes = _keys(request)
    entry = await _own_entry(db, inv, entry_id, hashes)

    before = svc.snapshot(entry)
    entry.status = EntryStatus.removed.value
    await db.flush()
    await _audit(db, request, ip, "invitation.entry.remove", entry, before=before)
    return await _form(db, inv, hashes)
