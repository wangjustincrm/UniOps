"""Personal QR code and the check-in page of an invitation visit (VMS phase 1, slice C).

Each visit made from an invitation row has its own check-in token
(app.services.invitations.issue_checkin_token).

    GET  /public/my-visit/{token}                    NO login: the visitor's own page
    GET  /check-in/{token}                           the check-in page (logged in)
    POST /check-in/{token}/confirm-declaration       the visitor confirms the contact's answers

The visitor's page shows their QR code; the QR code is the check-in link
`{VMS_PUBLIC_URL}/check-in/<token>`, which the Host's phone camera opens in
VMS. That page needs a login and answers only to someone who may see the
visit (the normal visit visibility rules); for anyone else, and for an
unknown token, it is the same 404.

The public page returns only `MyVisit`: the visitor's first name, the day,
the planned times (plant time), the Host's name and the area, and the
check-in link its QR code shows, and the privacy notice (text and version).
Never the last name, phone, email, company,
health data, other visitors or anything else. It is rate limited like the
public registration form, and answers 404 for an unknown token and for a
visit that is cancelled, over or marked no-show.

Printing the badge (which also checks in) stays POST /visits/{id}/print-badge
with its gates (app.crud.badge); check-out stays POST /visits/{id}/check-out.

Release switch (VMS Admin → Invitations): in mode 'off' every endpoint here
answers the same 404 as an unknown token; in 'pilot' and 'on' they work. The
visits themselves stay normal visits in every mode.
"""
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy import select

from app.core.deps import CurrentUserPayload, SessionDep
from app.core.plant_time import plant_today, to_plant
from app.core.public_guard import enforce
from app.core.request_meta import load_request_meta
from app.crud import audit as audit_crud
from app.crud import badge as badge_crud
from app.crud import health_decl as health_crud
from app.crud import visit as visit_crud
from app.models.user_mirror import User
from app.models.visit import HealthDeclStatus, Visit, VisitStatus
from app.models.visitor import Visitor
from app.services import area_rules
from app.services import invitations as svc

public_router = APIRouter(prefix="/public/my-visit", tags=["public"])
router = APIRouter(prefix="/check-in", tags=["check-in"])

_PUBLIC_NOT_FOUND = ("This link is not valid, or the visit is over or cancelled. "
                     "Please contact your host.")
_NOT_FOUND = "Visit not found"
# The visitor's page stops answering once the visit cannot happen any more.
_PUBLIC_GONE = frozenset({VisitStatus.cancelled, VisitStatus.checked_out, VisitStatus.no_show})


def _hhmm(value: datetime | None) -> str | None:
    return to_plant(value).strftime("%H:%M") if value is not None else None


# ── Public: the visitor's own page ──────────────────────────────────────────-

class MyVisit(BaseModel):
    """Everything the visitor's page may see. Nothing else leaves the server."""
    first_name: str
    visit_date: str
    # Plant wall-clock "HH:MM".
    planned_arrival: str | None
    planned_departure: str | None
    host_name: str
    # The area (zone) the visit is for, as VMS Admin → Zones names it.
    site: str
    # What the QR code encodes: the check-in page in VMS (login needed).
    check_in_url: str
    # The privacy notice (plain text) and its version, as on the registration form.
    privacy_notice: str = ""
    privacy_notice_version: int = 0


@public_router.get("/{token}", response_model=MyVisit)
async def my_visit(token: str, request: Request, db: SessionDep):
    enforce(request, "load")
    # Release switch 'off': same 404 as an unknown token.
    visit = await svc.visit_by_checkin_token(db, token) if await svc.feature_public_open(db) else None
    if visit is None or visit.status in _PUBLIC_GONE:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_PUBLIC_NOT_FOUND)
    first_name = (await db.execute(
        select(Visitor.first_name).where(Visitor.id == visit.visitor_id)
    )).scalar_one_or_none()
    host_name = (await db.execute(
        select(User.full_name).where(User.id == visit.host_id)
    )).scalar_one_or_none()
    notice = await svc.privacy_notice(db)
    return MyVisit(
        first_name=first_name or "",
        visit_date=visit.visit_date.isoformat(),
        planned_arrival=_hhmm(visit.planned_arrival),
        planned_departure=_hhmm(visit.planned_departure),
        host_name=host_name or "",
        site=await area_rules.zone_label(db, visit.access_area),
        check_in_url=svc.check_in_url(visit.checkin_token),
        privacy_notice=notice["text"],
        privacy_notice_version=notice["version"],
    )


# ── Logged in: the check-in page ────────────────────────────────────────────-

class CheckInAnswer(BaseModel):
    id: str
    text: str
    answer: str


class CheckInDeclaration(BaseModel):
    result: HealthDeclStatus
    answers: list[CheckInAnswer]
    # The invitation's contact gave these answers: the visitor confirms them
    # on arrival (or answers again if something changed).
    filled_by_contact: bool
    visitor_confirmed_at: datetime | None
    confirmed_today: bool
    confirmed_by_name: str | None


class CheckInView(BaseModel):
    visit_id: str
    visitor_id: str
    invitation_id: str | None
    first_name: str
    last_name: str
    company_name: str
    id_verified: bool
    visit_date: str
    planned_arrival: datetime
    planned_departure: datetime | None
    access_area: str
    zone_label: str
    host_name: str
    status: VisitStatus
    actual_arrival: datetime | None
    # GMP-grade zone: a passing health declaration is needed.
    health_required: bool
    health_decl_status: HealthDeclStatus | None
    declaration: CheckInDeclaration | None
    # What still stops the badge, in words (empty when it can print).
    missing: list[str]
    # The first print (= check-in) would be accepted now.
    can_print: bool


async def _visit_for(db, token: str, meta) -> Visit:
    # Release switch 'off': same 404 as an unknown token. In 'pilot' whoever
    # is at reception may check a pilot Host's visitor in.
    found = await svc.visit_by_checkin_token(db, token) if await svc.feature_public_open(db) else None
    visit = await visit_crud.get_visit(db, found.id) if found is not None else None
    if visit is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_NOT_FOUND)
    host_dept = await visit_crud.fetch_host_department(db, visit.host_id)
    if not await visit_crud.visible_to(db, visit, meta, host_dept):
        # Same 404 as an unknown token: do not reveal visits outside the scope.
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_NOT_FOUND)
    return visit


def _confirmed_today(decl) -> bool:
    return (decl.visitor_confirmed_at is not None
            and to_plant(decl.visitor_confirmed_at).date() == plant_today())


async def _view(db, visit: Visit) -> CheckInView:
    visitor = (await db.execute(select(Visitor).where(Visitor.id == visit.visitor_id))).scalar_one()
    names = dict((await db.execute(
        select(User.id, User.full_name).where(User.id == visit.host_id)
    )).tuples().all())
    rules = await area_rules.rules_for(db, visit.access_area)
    health_required = bool(rules and rules.requires_health_declaration)

    decl = await health_crud.get_declaration(db, visit_id=visit.id, visitor_id=visit.visitor_id)
    declaration = None
    if decl is not None:
        confirmer = None
        if decl.visitor_confirmed_by is not None:
            confirmer = (await db.execute(
                select(User.full_name).where(User.id == decl.visitor_confirmed_by)
            )).scalar_one_or_none()
        declaration = CheckInDeclaration(
            result=decl.result,
            answers=[CheckInAnswer(id=str(a.get("id", "")), text=str(a.get("text", "")),
                                   answer=str(a.get("answer", "")))
                     for a in (decl.questionnaire_data or {}).get("answers", [])],
            filled_by_contact=(decl.questionnaire_data or {}).get("filled_by") == health_crud.CONTACT_FILLED,
            visitor_confirmed_at=decl.visitor_confirmed_at,
            confirmed_today=_confirmed_today(decl),
            confirmed_by_name=confirmer,
        )

    missing: list[str] = []
    if visit.status == VisitStatus.confirmed:
        if not visitor.id_verified:
            missing.append('Check the visitor\'s photo ID and tick "ID verified"')
        if health_required:
            if declaration is None:
                missing.append("The visitor answers the health questions")
            elif declaration.result == HealthDeclStatus.failed:
                missing.append("The health declaration failed: this visitor cannot enter this area today")
            elif declaration.filled_by_contact and not declaration.confirmed_today:
                missing.append("The visitor confirms the health answers their contact gave")
    can_print = visit.actual_arrival is None and (await badge_crud.is_printable(db, visit))[0]

    return CheckInView(
        visit_id=str(visit.id), visitor_id=str(visitor.id),
        invitation_id=str(visit.invitation_id) if visit.invitation_id else None,
        first_name=visitor.first_name, last_name=visitor.last_name,
        company_name=visitor.company_name or "", id_verified=bool(visitor.id_verified),
        visit_date=visit.visit_date.isoformat(),
        planned_arrival=visit.planned_arrival, planned_departure=visit.planned_departure,
        access_area=visit.access_area, zone_label=await area_rules.zone_label(db, visit.access_area),
        host_name=names.get(visit.host_id, ""), status=visit.status,
        actual_arrival=visit.actual_arrival, health_required=health_required,
        health_decl_status=visit.health_decl_status, declaration=declaration,
        missing=missing, can_print=can_print,
    )


@router.get("/{token}", response_model=CheckInView)
async def get_check_in(token: str, request: Request, db: SessionDep, user: CurrentUserPayload):
    meta = await load_request_meta(db, user, request)
    return await _view(db, await _visit_for(db, token, meta))


@router.post("/{token}/confirm-declaration", response_model=CheckInView)
async def confirm_declaration(token: str, request: Request, db: SessionDep, user: CurrentUserPayload):
    """The visitor taps "I confirm these answers are true today" on the Host's
    phone. Recorded on the declaration (visitor_confirmed_at / _by: the
    logged-in user whose phone it is) and in the audit log. Only a passing
    declaration the invitation's contact filled in can be confirmed; if
    something changed, the visitor answers the questions again instead
    (POST /visits/{id}/health-declaration)."""
    meta = await load_request_meta(db, user, request)
    visit = await _visit_for(db, token, meta)
    if meta.role == "auditor":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="Auditors cannot confirm health declarations")
    if visit.status != VisitStatus.confirmed:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"This visit is {visit.status.value.replace('_', ' ')}: there is nothing to confirm",
        )
    decl = await health_crud.get_declaration(db, visit_id=visit.id, visitor_id=visit.visitor_id)
    if decl is None or (decl.questionnaire_data or {}).get("filled_by") != health_crud.CONTACT_FILLED:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail="There are no answers from the contact to confirm")
    if decl.result != HealthDeclStatus.passed:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This declaration failed. If something changed, answer the questions again.",
        )
    before = {**audit_crud.snapshot(visit), "declaration": health_crud.declaration_record(decl)}
    decl.visitor_confirmed_at = datetime.now(timezone.utc)
    decl.visitor_confirmed_by = meta.user_id
    await db.flush()
    await audit_crud.log_event(
        db, user_id=meta.user_id, user_name=meta.user_name,
        action_type="health_decl.visitor_confirm", entity_type="visit", entity_id=visit.id,
        ip_address=meta.ip_address, user_agent=meta.user_agent, old_value=before,
        new_value={**audit_crud.snapshot(visit), "declaration": health_crud.declaration_record(decl)},
        notes=(f"visitor {visit.visitor_id} confirmed on arrival the answers their contact gave; "
               f"on the phone of {meta.user_name}"),
    )
    return await _view(db, visit)
