"""Invitations — the Host's side (logged in).

    POST   /invitations                       create; emails the link to the contact (copy to the Host)
    GET    /invitations                       list (same visibility as visits)
    GET    /invitations/{id}                  detail with its rows
    PATCH  /invitations/{id}                  edit the visit details while open
    POST   /invitations/{id}/cancel           cancel; the link stops working
    POST   /invitations/{id}/regenerate-link  new link, the old one stops working
    POST   /invitations/{id}/resend           email the same link to the contact again

No approval: the Host's invitation is the approval (phase 1 decision). The
detail shows the link (and so its QR code) while the invitation is open; the
link only lets someone add rows (see app.services.invitations). Only
regenerate-link (and cancel) replace it.
"""
import uuid
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request, status
from sqlalchemy import func, select

from app.core.deps import CurrentUserPayload, SessionDep
from app.core.list_sort import apply_sort
from app.core.plant_time import plant_today
from app.core.request_meta import load_request_meta
from app.crud import audit as audit_crud
from app.models.invitation import Invitation, InvitationStatus
from app.models.user_mirror import User
from app.schemas.invitation import (
    EntryResponse,
    InvitationCreate,
    InvitationListResponse,
    InvitationResponse,
    InvitationUpdate,
    _check_range,
)
from app.services import area_rules
from app.services import invitations as svc
from app.services import notifications as notifications_svc

router = APIRouter(prefix="/invitations", tags=["invitations"])

_NOT_FOUND = "Invitation not found"

INVITATION_SORTABLE = {
    "start_date": Invitation.start_date,
    "company_or_event": func.lower(Invitation.company_or_event),
    "status": Invitation.status,
    "created_at": Invitation.created_at,
}


async def _host_names(db, ids) -> dict[uuid.UUID, str]:
    ids = list(set(ids))
    if not ids:
        return {}
    rows = (await db.execute(select(User.id, User.full_name).where(User.id.in_(ids)))).all()
    return {uid: name for uid, name in rows}


async def _require_active_zone(db, code: str) -> None:
    rules = await area_rules.rules_for(db, code)
    if rules is None or not rules.is_active:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Unknown or retired access zone '{code}'",
        )


async def _load_for(db, invitation_id: uuid.UUID, meta, *, manage: bool):
    inv = (await db.execute(
        select(Invitation).where(Invitation.id == invitation_id)
    )).scalar_one_or_none()
    if inv is None or not await svc.visible_to(db, inv, meta):
        # 404, not 403: do not reveal invitations outside the caller's scope.
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_NOT_FOUND)
    host_dept = await svc.host_department(db, inv.host_id)
    may = svc.can_manage(inv, meta, host_dept)
    if manage and not may:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the person who created the invitation, its Host, or their manager can change it",
        )
    return inv, may


def _require_open(inv: Invitation) -> None:
    if inv.status != InvitationStatus.open.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"This invitation is {inv.status}",
        )


async def _detail(db, inv: Invitation, may: bool, **extra) -> InvitationResponse:
    entries = await svc.live_entries(db, inv.id)
    names = await _host_names(db, [inv.host_id])
    return InvitationResponse.model_validate(inv).model_copy(update={
        "host_name": names.get(inv.host_id),
        "entry_count": len(entries),
        "entries": [EntryResponse.model_validate(e) for e in entries],
        "can_manage": may,
        "registration_url": svc.registration_url(inv) if svc.is_open(inv) else None,
        **extra,
    })


async def _audit(db, meta, action: str, inv: Invitation, *, before=None, notes=None) -> None:
    await audit_crud.log_event(
        db,
        user_id=meta.user_id,
        user_name=meta.user_name,
        action_type=action,
        entity_type="invitation",
        entity_id=inv.id,
        ip_address=meta.ip_address,
        user_agent=meta.user_agent,
        old_value=before,
        new_value=svc.snapshot(inv),
        notes=notes,
    )


async def _send_link(db, inv: Invitation, *, resent: bool) -> bool:
    host = (await db.execute(select(User).where(User.id == inv.host_id))).scalar_one_or_none()
    sent = await notifications_svc.notify_invitation_link(
        db, invitation=inv, host=host, url=svc.registration_url(inv), resent=resent,
    )
    if sent:
        inv.link_sent_at = datetime.now(timezone.utc)
        await db.flush()
    return sent


# ── List / get ──────────────────────────────────────────────────────────────-

@router.get("", response_model=InvitationListResponse)
async def list_invitations(
    request: Request,
    db: SessionDep,
    user: CurrentUserPayload,
    status_filter: Literal["open", "closed", "cancelled"] | None = Query(default=None, alias="status"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    sort: str | None = Query(None),
    dir: Literal["asc", "desc"] = Query("asc"),
):
    meta = await load_request_meta(db, user, request)
    q = apply_sort(select(Invitation), sort, dir, INVITATION_SORTABLE, tiebreak=Invitation.id,
                   default=(Invitation.start_date.desc(), Invitation.created_at.desc(), Invitation.id))
    q = svc.apply_visibility_scope(q, user_id=meta.user_id, role=meta.role,
                                   department_id=meta.department_id)
    if status_filter is not None:
        q = q.where(Invitation.status == status_filter)
    total = (await db.execute(select(func.count()).select_from(q.subquery()))).scalar_one()
    rows = list((await db.execute(q.offset((page - 1) * page_size).limit(page_size))).scalars().all())
    counts = await svc.entry_counts(db, [r.id for r in rows])
    names = await _host_names(db, [r.host_id for r in rows])
    items = [
        InvitationResponse.model_validate(r).model_copy(update={
            "host_name": names.get(r.host_id), "entry_count": counts.get(r.id, 0),
        })
        for r in rows
    ]
    return InvitationListResponse(items=items, total=total)


@router.get("/{invitation_id}", response_model=InvitationResponse)
async def get_invitation(invitation_id: uuid.UUID, request: Request, db: SessionDep,
                         user: CurrentUserPayload):
    meta = await load_request_meta(db, user, request)
    inv, may = await _load_for(db, invitation_id, meta, manage=False)
    return await _detail(db, inv, may)


# ── Create / update ─────────────────────────────────────────────────────────-

@router.post("", response_model=InvitationResponse, status_code=status.HTTP_201_CREATED)
async def create_invitation(payload: InvitationCreate, request: Request, db: SessionDep,
                            user: CurrentUserPayload):
    meta = await load_request_meta(db, user, request)
    if meta.role == "auditor":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="Auditors cannot create invitations")
    await _require_active_zone(db, payload.access_area)
    if payload.end_date < plant_today():
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail="The invitation's last day has already passed")
    host_id = payload.host_id or meta.user_id
    host = (await db.execute(select(User).where(User.id == host_id))).scalar_one_or_none()
    if host is None or not host.is_active:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail="Unknown or inactive host")

    data = payload.model_dump(exclude={"host_id"})
    inv = Invitation(**data, host_id=host_id, created_by=meta.user_id,
                     status=InvitationStatus.open.value)
    svc.issue_token(inv)
    db.add(inv)
    await db.flush()
    sent = await _send_link(db, inv, resent=False)
    await _audit(db, meta, "invitation.create", inv,
                 notes="link emailed" if sent else "link email not sent (no SMTP)")
    return await _detail(db, inv, True, email_sent=sent)


_NOT_NULL = {"company_or_event", "visit_purpose", "access_area", "start_date", "end_date",
             "arrival_time", "contact_name", "contact_email", "expected_visitors", "ppe_needed"}


@router.patch("/{invitation_id}", response_model=InvitationResponse)
async def update_invitation(invitation_id: uuid.UUID, payload: InvitationUpdate,
                            request: Request, db: SessionDep, user: CurrentUserPayload):
    meta = await load_request_meta(db, user, request)
    inv, may = await _load_for(db, invitation_id, meta, manage=True)
    _require_open(inv)
    changes = payload.model_dump(exclude_unset=True)
    for key in _NOT_NULL & changes.keys():
        if changes[key] is None:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                                detail=f"{key} cannot be empty")

    start = changes.get("start_date", inv.start_date)
    end = changes.get("end_date", inv.end_date)
    try:
        _check_range(start, end)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(e)) from e
    arrival = changes.get("arrival_time", inv.arrival_time)
    departure = changes.get("departure_time", inv.departure_time)
    if departure is not None and departure <= arrival:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail="Departure must be after arrival")

    entries = await svc.live_entries(db, inv.id)
    if any(not (start <= e.visit_date <= end) for e in entries):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Some visitors are registered for a day outside the new dates. "
                   "Keep those days, or ask the contact to change their rows first.",
        )
    new_area = changes.get("access_area")
    if new_area is not None and new_area != inv.access_area:
        await _require_active_zone(db, new_area)
        if entries:
            # The zone decides the health questions each row has answered.
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Visitors are already registered, so the area cannot be changed. "
                       "Cancel this invitation and create a new one.",
            )

    before = svc.snapshot(inv)
    for key, value in changes.items():
        setattr(inv, key, value)
    if "end_date" in changes:
        inv.token_expires_at = svc.expiry_for(inv)
    await db.flush()
    await _audit(db, meta, "invitation.update", inv, before=before)
    return await _detail(db, inv, may)


# ── Cancel / new link / resend ──────────────────────────────────────────────-

@router.post("/{invitation_id}/cancel", response_model=InvitationResponse)
async def cancel_invitation(invitation_id: uuid.UUID, request: Request, db: SessionDep,
                            user: CurrentUserPayload):
    meta = await load_request_meta(db, user, request)
    inv, may = await _load_for(db, invitation_id, meta, manage=True)
    if inv.status == InvitationStatus.cancelled.value:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail="This invitation is already cancelled")
    before = svc.snapshot(inv)
    inv.status = InvitationStatus.cancelled.value
    # Belt and braces: by_token refuses cancelled invitations, and the old
    # token no longer matches anything either.
    svc.issue_token(inv)
    await db.flush()
    await _audit(db, meta, "invitation.cancel", inv, before=before)
    return await _detail(db, inv, may)


@router.post("/{invitation_id}/regenerate-link", response_model=InvitationResponse)
async def regenerate_link(invitation_id: uuid.UUID, request: Request, db: SessionDep,
                          user: CurrentUserPayload):
    meta = await load_request_meta(db, user, request)
    inv, may = await _load_for(db, invitation_id, meta, manage=True)
    _require_open(inv)
    before = svc.snapshot(inv)
    svc.issue_token(inv)
    await db.flush()
    await _audit(db, meta, "invitation.regenerate_link", inv, before=before,
                 notes="new link; the previous link and its QR code no longer work")
    return await _detail(db, inv, may)


@router.post("/{invitation_id}/resend", response_model=InvitationResponse)
async def resend_invitation(invitation_id: uuid.UUID, request: Request, db: SessionDep,
                            user: CurrentUserPayload):
    meta = await load_request_meta(db, user, request)
    inv, may = await _load_for(db, invitation_id, meta, manage=True)
    _require_open(inv)
    before = svc.snapshot(inv)
    sent = await _send_link(db, inv, resent=True)
    await _audit(db, meta, "invitation.resend", inv, before=before,
                 notes="link emailed again" if sent else "email not sent (no SMTP)")
    return await _detail(db, inv, may, email_sent=sent)
