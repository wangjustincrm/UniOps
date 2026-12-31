"""Invitations — the Host's side (logged in).

    POST   /invitations                       create; emails the link to the contact (copy to the Host)
    GET    /invitations                       list (same visibility as visits)
    GET    /invitations/{id}                  detail with its rows
    PATCH  /invitations/{id}                  edit the visit details while open
    POST   /invitations/{id}/cancel           cancel; the link stops working
    POST   /invitations/{id}/regenerate-link  new link, the old one stops working
    POST   /invitations/{id}/resend           email the same link to the contact again
    POST   /invitations/{id}/confirm          confirm every waiting row: one visitor + one visit each
    POST   /invitations/{id}/entries/{entry_id}/confirm  confirm one row (e.g. a late one)
    POST   /invitations/{id}/entries/{entry_id}/remove   remove a row; cancels its visit if confirmed
    POST   /invitations/{id}/send-back        email the contact a note asking to fix the list
    POST   /invitations/{id}/check-out-day    check out every visitor of one day who is on site

No approval: the Host's invitation is the approval (phase 1 decision). The
detail shows the link (and so its QR code) while the invitation is open; the
link only lets someone add rows (see app.services.invitations). Only
regenerate-link (and cancel) replace it.

Release switch: every route here answers 404 when the feature is closed for
the caller (app.services.invitations.feature_for).
"""
import uuid
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import func, select

from app.api.v1.visits import CANCELLABLE_STATUSES, can_check_out, cancel_visit_row, check_out_visit_row
from app.core.deps import BearerToken, CurrentUserPayload, SessionDep
from app.core.list_sort import apply_sort
from app.core.plant_time import plant_today
from app.core.request_meta import load_request_meta
from app.crud import audit as audit_crud
from app.crud import health_decl as health_crud
from app.crud import visit as visit_crud
from app.models.invitation import (
    LIVE_ENTRY_STATUSES,
    EntryStatus,
    Invitation,
    InvitationEntry,
    InvitationStatus,
)
from app.models.user_mirror import User
from app.models.visit import Visit, VisitStatus
from app.models.visitor import Visitor
from app.schemas.invitation import (
    EntryRemove,
    EntryResponse,
    GroupCheckOut,
    InvitationCreate,
    InvitationListResponse,
    InvitationResponse,
    InvitationUpdate,
    SendBack,
    _check_range,
)
from app.schemas.visit import PpeRequest, VisitCheckOut, VisitCreate
from app.services import area_rules
from app.services import invitations as svc
from app.services import notifications as notifications_svc

async def _feature_gate(db: SessionDep, user: CurrentUserPayload) -> None:
    """The release switch (VMS Admin → Invitations): when the feature is closed
    for the caller, every route here answers FastAPI's own 404, as if it did
    not exist. System admins too (they can put themselves on the pilot list)."""
    if not await svc.feature_for(db, user.get("sub")):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found")


router = APIRouter(prefix="/invitations", tags=["invitations"], dependencies=[Depends(_feature_gate)])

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
    entries = await svc.all_entries(db, inv.id)
    names = await _host_names(db, [inv.host_id])
    # Confirmed rows: their visit's status and the visitor's personal QR link.
    visit_ids = [e.visit_id for e in entries if e.visit_id is not None]
    visits = {v.id: v for v in (await db.execute(
        select(Visit).where(Visit.id.in_(visit_ids))
    )).scalars().all()} if visit_ids else {}

    def _entry(e: InvitationEntry) -> EntryResponse:
        out = EntryResponse.model_validate(e)
        v = visits.get(e.visit_id) if e.visit_id else None
        if v is None:
            return out
        return out.model_copy(update={
            "visit_status": v.status.value,
            "my_visit_url": svc.my_visit_url(v.checkin_token) if v.checkin_token else None,
        })

    return InvitationResponse.model_validate(inv).model_copy(update={
        "host_name": names.get(inv.host_id),
        "entry_count": sum(e.status in LIVE_ENTRY_STATUSES for e in entries),
        "entries": [_entry(e) for e in entries],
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
                            user: CurrentUserPayload, token: BearerToken):
    """Cancel the invitation. Its visits whose visitor has not arrived yet
    (confirmed / pending approval) are cancelled too, the way
    POST /visits/{id}/cancel does it; visits already checked in, checked out
    or marked no-show are left as they are and counted in the response."""
    meta = await load_request_meta(db, user, request)
    inv, may = await _load_for(db, invitation_id, meta, manage=True)
    await _lock_invitation(db, inv)
    if inv.status == InvitationStatus.cancelled.value:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail="This invitation is already cancelled")
    before = svc.snapshot(inv)
    inv.status = InvitationStatus.cancelled.value
    # Belt and braces: by_token refuses cancelled invitations, and the old
    # token no longer matches anything either.
    svc.issue_token(inv)
    await db.flush()
    visits = list((await db.execute(
        select(Visit).where(Visit.invitation_id == inv.id).order_by(Visit.visit_date, Visit.id)
        .with_for_update()
    )).scalars().all())
    cancelled = [v for v in visits if v.status in CANCELLABLE_STATUSES]
    left = [v for v in visits if v.status not in CANCELLABLE_STATUSES
            and v.status != VisitStatus.cancelled]
    for v in cancelled:
        await cancel_visit_row(db, v, meta, token, notes=f"invitation {inv.id} cancelled")
    await _audit(db, meta, "invitation.cancel", inv, before=before,
                 notes=f"{len(cancelled)} visit(s) cancelled; {len(left)} left as they are "
                       f"(visitor already arrived or marked no-show)")
    return await _detail(db, inv, may, visits_cancelled=len(cancelled), visits_left=len(left))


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


# ── Confirm rows → visits ───────────────────────────────────────────────────-
#
# Each confirmed row becomes a NEW visitor record (never matched to an
# existing one by email or name) and one confirmed Visit for that person on
# the row's day. No approval: the Host's invitation is the approval, so
# approval-api is never called and the visit is confirmed at once, exactly as
# a visit booked for a zone without managers (visits.submit_visit).
#
# Two Hosts (or a double click) cannot turn a row into two visits: the
# invitation row is locked first, then the rows, and only rows still
# `submitted` under that lock are confirmed. The public form locks a row
# before changing it, so it cannot edit a row being confirmed.

async def _lock_invitation(db, inv: Invitation) -> None:
    await db.execute(select(Invitation).where(Invitation.id == inv.id).with_for_update()
                     .execution_options(populate_existing=True))


async def _confirm_entry(db, meta, inv: Invitation, entry: InvitationEntry, *,
                         health: tuple[bool, dict]) -> Visit:
    """Turn one `submitted` row (locked by the caller) into a visitor and a
    confirmed visit. Writes the audit rows."""
    visitor = Visitor(
        first_name=entry.first_name, last_name=entry.last_name,
        company_name=entry.company_name or "", job_title=entry.job_title,
        phone=entry.phone, email=entry.email, visitor_type=entry.visitor_type,
    )
    db.add(visitor)
    await db.flush()
    await audit_crud.log_event(
        db, user_id=meta.user_id, user_name=meta.user_name, action_type="visitor.create",
        entity_type="visitor", entity_id=visitor.id, ip_address=meta.ip_address,
        user_agent=meta.user_agent, new_value=audit_crud.snapshot(visitor),
        notes=f"from invitation {inv.id}, row {entry.id}",
    )

    arrival, departure = svc.planned_times(inv, entry.visit_date)
    payload = VisitCreate(
        visitor_id=visitor.id, host_id=inv.host_id, visit_date=entry.visit_date,
        planned_arrival=arrival, planned_departure=departure,
        visit_purpose=inv.visit_purpose, access_area=inv.access_area,
        ppe_requested=PpeRequest(items=[], notes=inv.ppe_notes) if inv.ppe_needed else None,
    )
    visit = await visit_crud.create_visit(db, payload, created_by=meta.user_id)
    visit.invitation_id = inv.id
    visit.status = VisitStatus.confirmed
    visit.approval_status = None
    visit.host_notified_at = datetime.now(timezone.utc)  # no approval-result email
    # The visitor's personal QR code (emailed after the confirm, _send_check_in_links).
    svc.issue_checkin_token(visit)
    await db.flush()
    # The Janitor's PPE request goes once per invitation day (_ppe_for_days),
    # not once per visit.
    notes = [f"from invitation {inv.id}, row {entry.id}; no approval: the invitation is the approval"]

    applies, template = health
    answers = svc.health_declaration_from(entry, template) if applies else None
    if applies and answers is None:
        notes.append("health answers do not match the current questions: declaration left for arrival")
    await audit_crud.log_event(
        db, user_id=meta.user_id, user_name=meta.user_name, action_type="visit.create",
        entity_type="visit", entity_id=visit.id, ip_address=meta.ip_address,
        user_agent=meta.user_agent, new_value=audit_crud.snapshot(visit), notes="; ".join(notes),
    )

    if answers is not None:
        before = audit_crud.snapshot(visit)
        baked = health_crud.snapshot_answers(template, answers)
        result = health_crud.compute_result(template["questions"], baked)
        decl = await health_crud.submit_declaration(
            db, visit=visit, visitor_id=visitor.id,
            questionnaire_data={
                "template_version": template.get("version", 1),
                "answers": baked,
                "computed_result": result.value,
                # Entered by the invitation's contact on the registration form.
                "filled_by": health_crud.CONTACT_FILLED,
                "invitation_entry_id": str(entry.id),
            },
            result=result, signature=None, safety_training_confirmed=False,
        )
        await audit_crud.log_event(
            db, user_id=meta.user_id, user_name=meta.user_name, action_type="health_decl.submit",
            entity_type="visit", entity_id=visit.id, ip_address=meta.ip_address,
            user_agent=meta.user_agent, old_value=before,
            new_value={**audit_crud.snapshot(visit), "declaration": health_crud.declaration_record(decl)},
            notes=(f"result={result.value}; answers entered by the contact "
                   f"{inv.contact_name} on the registration form (row {entry.id})"),
        )
        # Only this visitor is stopped; the Host and Quality are told once.
        await svc.tell_health_failed(db, visit=visit, decl=decl, actor=meta)

    before = svc.snapshot(entry)
    entry.status = EntryStatus.confirmed.value
    entry.visit_id = visit.id
    await db.flush()
    await _audit_entry(db, meta, "invitation.entry.confirm", entry, before=before,
                       notes=f"visit {visit.id}")
    return visit


async def _ppe_for_days(db, meta, inv: Invitation, days) -> None:
    """The Janitor's PPE request for an invitation: one email and one "Prepare
    PPE" task per visit day, not one per visitor. "Already sent" is the day's
    own visits: once any visit of this invitation on that day has
    `ppe_notified_at`, later confirms that day (a late row) send nothing and
    their visits take the same timestamp. The task hangs on the day's first
    visit still expected, so a retry after a failed email finds the same open
    task instead of opening a second one. The Host (and area supervisor)
    copies, when the template asks for them, are ONE email for all the days
    sent here."""
    sent_days: list[tuple[Visit, int]] = []
    for day in sorted(days):
        day_visits = list((await db.execute(
            select(Visit).where(Visit.invitation_id == inv.id, Visit.visit_date == day)
            .order_by(Visit.created_at, Visit.id)
        )).scalars().all())
        expected = [v for v in day_visits if v.ppe_requested and v.status in CANCELLABLE_STATUSES]
        if not expected:
            continue
        sent_at = next((v.ppe_notified_at for v in day_visits if v.ppe_notified_at is not None), None)
        if sent_at is None:
            anchor = expected[0]
            visitor = (await db.execute(
                select(Visitor).where(Visitor.id == anchor.visitor_id))).scalar_one()
            host = (await db.execute(select(User).where(User.id == inv.host_id))).scalar_one_or_none()
            if not await notifications_svc.notify_janitor_ppe_request(
                db, visit=anchor, visitor=visitor, host=host, group_count=len(expected),
            ):
                continue
            sent_days.append((anchor, len(expected)))
            sent_at = datetime.now(timezone.utc)
            await audit_crud.log_event(
                db, user_id=meta.user_id, user_name=meta.user_name, action_type="invitation.ppe_request",
                entity_type="invitation", entity_id=inv.id, ip_address=meta.ip_address,
                user_agent=meta.user_agent,
                notes=f"PPE request emailed to the Janitor for {day.isoformat()}: "
                      f"{len(expected)} visitor(s); task on visit {anchor.id}",
            )
        for v in expected:
            if v.ppe_notified_at is None:
                v.ppe_notified_at = sent_at
        await db.flush()
    if sent_days:
        host = (await db.execute(select(User).where(User.id == inv.host_id))).scalar_one_or_none()
        await notifications_svc.notify_ppe_request_copies(db, invitation=inv, host=host,
                                                          days=sent_days)


async def _audit_entry(db, meta, action: str, entry: InvitationEntry, *, before=None,
                       notes=None) -> None:
    await audit_crud.log_event(
        db, user_id=meta.user_id, user_name=meta.user_name, action_type=action,
        entity_type="invitation_entry", entity_id=entry.id, ip_address=meta.ip_address,
        user_agent=meta.user_agent, old_value=before, new_value=svc.snapshot(entry),
        notes=notes if notes else f"invitation {entry.invitation_id}",
    )


async def _locked_entry(db, inv: Invitation, entry_id: uuid.UUID) -> InvitationEntry:
    entry = (await db.execute(
        select(InvitationEntry)
        .where(InvitationEntry.id == entry_id, InvitationEntry.invitation_id == inv.id)
        .with_for_update().execution_options(populate_existing=True)
    )).scalar_one_or_none()
    if entry is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Row not found")
    return entry


@router.post("/{invitation_id}/confirm", response_model=InvitationResponse)
async def confirm_list(invitation_id: uuid.UUID, request: Request, db: SessionDep,
                       user: CurrentUserPayload):
    """Confirm every row still waiting: one visitor and one confirmed visit
    each. Rows already confirmed are left as they are, so a second click (or a
    second Host) changes nothing."""
    meta = await load_request_meta(db, user, request)
    inv, may = await _load_for(db, invitation_id, meta, manage=True)
    await _lock_invitation(db, inv)
    _require_open(inv)
    rows = list((await db.execute(
        select(InvitationEntry)
        .where(InvitationEntry.invitation_id == inv.id,
               InvitationEntry.status == EntryStatus.submitted.value)
        .order_by(InvitationEntry.visit_date, InvitationEntry.created_at, InvitationEntry.id)
        .with_for_update().execution_options(populate_existing=True)
    )).scalars().all())
    if not rows:
        return await _detail(db, inv, may)
    await _require_active_zone(db, inv.access_area)
    health = await svc.health_questions_for(db, inv)
    before = svc.snapshot(inv)
    made = [(entry, await _confirm_entry(db, meta, inv, entry, health=health)) for entry in rows]
    await _ppe_for_days(db, meta, inv, {v.visit_date for _, v in made})
    links = await _send_check_in_links(db, inv, made)
    if inv.list_confirmed_at is None:
        inv.list_confirmed_at = datetime.now(timezone.utc)
    await db.flush()
    await _audit(db, meta, "invitation.confirm_list", inv, before=before,
                 notes=f"{len(rows)} row(s) confirmed; {links}")
    return await _detail(db, inv, may)


@router.post("/{invitation_id}/entries/{entry_id}/confirm", response_model=InvitationResponse)
async def confirm_entry(invitation_id: uuid.UUID, entry_id: uuid.UUID, request: Request,
                        db: SessionDep, user: CurrentUserPayload):
    """Confirm one row, e.g. a late visitor added after the list was confirmed."""
    meta = await load_request_meta(db, user, request)
    inv, may = await _load_for(db, invitation_id, meta, manage=True)
    await _lock_invitation(db, inv)
    _require_open(inv)
    entry = await _locked_entry(db, inv, entry_id)
    if entry.status != EntryStatus.submitted.value:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail=f"This row is already {entry.status}")
    await _require_active_zone(db, inv.access_area)
    visit = await _confirm_entry(db, meta, inv, entry, health=await svc.health_questions_for(db, inv))
    await _ppe_for_days(db, meta, inv, {visit.visit_date})
    links = await _send_check_in_links(db, inv, [(entry, visit)])
    await _audit(db, meta, "invitation.check_in_links", inv, notes=f"row {entry.id}: {links}")
    return await _detail(db, inv, may)


async def _send_check_in_links(db, inv: Invitation, made) -> str:
    """Email each newly confirmed visitor their personal QR code link;
    visitors without an email go to the contact in one list; the Host gets
    one summary. Returns what was sent, for the caller's audit row."""
    rows = [{
        "first_name": e.first_name, "last_name": e.last_name, "email": e.email,
        "visit_date": v.visit_date, "url": svc.my_visit_url(v.checkin_token),
    } for e, v in made]
    host = (await db.execute(select(User).where(User.id == inv.host_id))).scalar_one_or_none()
    sent, contact_sent = await notifications_svc.notify_visitor_check_in_links(
        db, invitation=inv, host=host, rows=rows, host_url=svc.host_url(inv),
    )
    with_email = sum(1 for r in rows if r["email"])
    notes = f"personal QR code links: {sent} of {with_email} visitor email(s) sent"
    if with_email < len(rows):
        notes += (f"; {len(rows) - with_email} visitor(s) without email listed to the contact"
                  + ("" if contact_sent else " (email not sent)"))
    return notes


@router.post("/{invitation_id}/entries/{entry_id}/remove", response_model=InvitationResponse)
async def remove_entry(invitation_id: uuid.UUID, entry_id: uuid.UUID, payload: EntryRemove,
                       request: Request, db: SessionDep, user: CurrentUserPayload,
                       token: BearerToken):
    """Take a row off the list, before or after it was confirmed. A confirmed
    row's visit is cancelled the way POST /visits/{id}/cancel does it, as long
    as the visitor has not checked in."""
    meta = await load_request_meta(db, user, request)
    inv, may = await _load_for(db, invitation_id, meta, manage=True)
    await _lock_invitation(db, inv)
    _require_open(inv)
    entry = await _locked_entry(db, inv, entry_id)
    if entry.status == EntryStatus.removed.value:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail="This row is already removed")
    reason = (payload.reason or "").strip() or None
    visit = None
    if entry.status == EntryStatus.confirmed.value and entry.visit_id is not None:
        visit = await visit_crud.get_visit(db, entry.visit_id)
        if visit is not None and visit.status not in (*CANCELLABLE_STATUSES, VisitStatus.cancelled):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"This visitor's visit is already {visit.status.value.replace('_', ' ')}, "
                       "so the row cannot be removed",
            )
    before = svc.snapshot(entry)
    cancelled = visit is not None and visit.status in CANCELLABLE_STATUSES
    if cancelled:
        await cancel_visit_row(db, visit, meta, token,
                               notes=f"row removed from invitation {inv.id}"
                                     + (f": {reason}" if reason else ""))
    entry.status = EntryStatus.removed.value
    entry.removed_reason = reason
    await db.flush()
    await _audit_entry(db, meta, "invitation.entry.remove", entry, before=before,
                       notes=f"invitation {inv.id}; removed by the Host"
                             + (f"; visit {visit.id} cancelled" if cancelled else ""))
    return await _detail(db, inv, may)


# ── Send back ───────────────────────────────────────────────────────────────-

@router.post("/{invitation_id}/send-back", response_model=InvitationResponse)
async def send_back(invitation_id: uuid.UUID, payload: SendBack, request: Request,
                    db: SessionDep, user: CurrentUserPayload):
    """Ask the contact to fix the list: the Host's note and the same link by
    email (copy to the Host). Rows not yet confirmed stay editable."""
    meta = await load_request_meta(db, user, request)
    inv, may = await _load_for(db, invitation_id, meta, manage=True)
    _require_open(inv)
    note = payload.note.strip()
    host = (await db.execute(select(User).where(User.id == inv.host_id))).scalar_one_or_none()
    sent = await notifications_svc.notify_invitation_send_back(
        db, invitation=inv, host=host, url=svc.registration_url(inv), note=note,
    )
    await _audit(db, meta, "invitation.send_back", inv,
                 notes=f"note: {note}" + ("" if sent else " (email not sent: no SMTP)"))
    return await _detail(db, inv, may, email_sent=sent)


# ── Group check-out ─────────────────────────────────────────────────────────-

@router.post("/{invitation_id}/check-out-day", response_model=InvitationResponse)
async def check_out_day(invitation_id: uuid.UUID, payload: GroupCheckOut, request: Request,
                        db: SessionDep, user: CurrentUserPayload):
    """Check out every visitor of this invitation who is checked in on
    `visit_date`, each through the same check-out as POST /visits/{id}/check-out
    (one audit row each). Says how many were checked out and how many of that
    day's visitors were not on site. Works whatever the invitation's status:
    a cancelled invitation keeps the visits of visitors already on site."""
    meta = await load_request_meta(db, user, request)
    inv, may = await _load_for(db, invitation_id, meta, manage=True)
    await _lock_invitation(db, inv)
    day_visits = list((await db.execute(
        select(Visit).where(Visit.invitation_id == inv.id, Visit.visit_date == payload.visit_date)
        .order_by(Visit.created_at, Visit.id).with_for_update().execution_options(populate_existing=True)
    )).scalars().all())
    on_site = [v for v in day_visits if v.status == VisitStatus.checked_in]
    not_on_site = [v for v in day_visits if v.status not in (VisitStatus.checked_in, VisitStatus.cancelled)]
    host_dept = await svc.host_department(db, inv.host_id)
    # All or nothing: a visit the caller may not check out stops the group
    # before anyone is checked out (visits of one invitation share its Host).
    if any(not can_check_out(v, meta, host_dept) for v in on_site):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="Cannot check out a visit you do not host")
    one = VisitCheckOut(badge_returned=payload.badge_returned, ppe_returned=payload.ppe_returned,
                        notes=(payload.notes or "").strip() or None)
    for v in on_site:
        await check_out_visit_row(db, v, meta, host_dept, one)
    await _audit(db, meta, "invitation.check_out_day", inv,
                 notes=f"{payload.visit_date.isoformat()}: {len(on_site)} checked out; "
                       f"{len(not_on_site)} not on site")
    return await _detail(db, inv, may, checked_out=len(on_site), not_on_site=len(not_on_site))
