"""Incident endpoints.

Reporting is open to every authenticated employee — `ehs.incident.report` is
granted to every role — because the whole point of the module is that the
person who saw it can file it. Everything after reporting is gated more
narrowly.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

from fastapi import APIRouter, HTTPException, Query, status

from app.core.deps import SessionDep
from app.core.permissions import (
    CanManageSettings,
    CanClassifyIncident,
    CanCloseIncident,
    CanInvestigate,
    CanRecordFiling,
    CanReadIncident,
    CanReportIncident,
)
from app.models.incident import Incident, IncidentPerson
from sqlalchemy import select
from app.models.mirrors import User
from uniops_authz import has_permission

from pydantic import BaseModel, ConfigDict, Field

from app.services import incident_type
from app.crud import incident as crud
from app.services import notify
from app.crud import investigation as inv_crud
from app.schemas.incident import (
    IncidentClassify,
    IncidentEdit,
    IncidentReclassify, ReopenIn,
    IncidentCreate,
    IncidentListItem,
    IncidentOut,
    IncidentPersonOut,
    MolReportFiledIn,
)
from app.schemas.wsib import Form7FiledIn, Form7Package
from app.schemas.investigation import (
    CauseActionOut,
    CauseOut,
    CausesReplace,
    CauseTreeOut,
    InvestigationIn,
    InvestigationOut,
    InvestigationSignIn,
)
from app.services.day_range import ONTARIO

router = APIRouter()


async def _may_read(db, payload: dict, incident) -> bool:
    """Whether this caller may see this incident.

    ehs.incident.read means "browse the register", and most people do not have
    it. But the person who filed a report, and anyone recorded as involved in
    one, can always see their own — without that, a worker submitting a report
    is bounced off the page they were just sent to, which is what happened.
    """
    if await has_permission(db, _user_id(payload), payload.get("role", ""),
                            "ehs.incident.read"):
        return True
    me = _user_id(payload)
    if incident.reported_by == me:
        return True
    involved = (await db.execute(
        select(IncidentPerson.id).where(
            IncidentPerson.incident_id == incident.id,
            IncidentPerson.user_id == me,
        ).limit(1)
    )).scalar_one_or_none()
    return involved is not None


async def _resolve_filer(db, user: dict) -> str | None:
    """★ Review R5: who recorded a filing, kept on the clock it stops."""
    from app.crud.incident import _resolve_name
    return await _resolve_name(db, _user_id(user))


def _user_id(payload: dict) -> uuid.UUID:
    try:
        return uuid.UUID(payload["sub"])
    except (KeyError, ValueError):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Token carries no usable subject") from None


async def sees_anonymous_reporters(db, user: dict) -> bool:
    """Only HSE learns who filed an anonymous report.

    Round 6, box 4: "an anonymous report ... will stay that way when other
    supervisors view it. only the HSE role can see what user ID was used to
    submit the incident to allow for further private discussions." Held to
    `ehs.incident.close`, which only the HSE Manager has.
    """
    return await has_permission(
        db, _user_id(user), user.get("role", ""), "ehs.incident.close")


async def hidden_reporters(db, user: dict, incident_ids) -> dict[uuid.UUID, uuid.UUID]:
    """For records hung on incidents: incident id → the reporter to keep hidden.

    Only anonymous reports, and only for a caller who is not HSE. A risk
    assessment, an action or a photo the reporter made on their own anonymous
    report would otherwise sign it with their name.
    """
    ids = {i for i in incident_ids if i is not None}
    if not ids or await sees_anonymous_reporters(db, user):
        return {}
    rows = (await db.execute(
        select(Incident.id, Incident.reported_by)
        .where(Incident.id.in_(ids), Incident.is_anonymous.is_(True),
               Incident.reported_by.is_not(None)))).all()
    return {r.id: r.reported_by for r in rows}


WITHHELD = "Withheld — anonymous report"


async def withheld_reporter(db, incident, user: dict) -> tuple[uuid.UUID, str | None] | None:
    """The anonymous reporter to keep hidden from this caller: their id and name.

    None for a named report, and for HSE, who alone may know who it was.
    """
    if not incident.is_anonymous or incident.reported_by is None:
        return None
    if await sees_anonymous_reporters(db, user):
        return None
    reporter = await db.get(User, incident.reported_by)
    return incident.reported_by, (reporter.full_name if reporter else None)


def is_the_reporter(person, hidden: tuple[uuid.UUID, str | None]) -> bool:
    """Whether a person named on the report is the anonymous reporter — by
    account, or, for a name typed in, by that name."""
    rid, name = hidden
    if person.user_id is not None:
        return person.user_id == rid
    return bool(name) and (person.person_name or "").strip().casefold() == name.casefold()


async def _to_out(db, incident, user: dict) -> IncidentOut:
    out = IncidentOut.model_validate(incident)
    out.persons = [  # type: ignore[assignment]
        p for p in await crud.load_persons(db, incident.id)
    ]
    out.deadlines = [  # type: ignore[assignment]
        d for d in await crud.load_deadlines(db, incident.id)
    ]
    out.events = [  # type: ignore[assignment]
        e for e in await crud.load_events(db, incident.id)
    ]
    out = IncidentOut.model_validate(out.model_dump())
    # ★ UAT 19 (SF-15): the hours lost and what they cost are HSE's — "seen
    # only by HSE" (round 10). Off the record for everybody else, not hidden.
    if not await has_permission(db, _user_id(user), user.get("role", ""), "ehs.settings.manage"):
        out.extra = {k: v for k, v in (out.extra or {}).items() if k != "lost_time"}
        out.lost_time_hours = None
        out.cost = None
    out.needs_five_whys = await inv_crud.needs_five_whys(db, incident)
    # ★ Its own question since UAT 17 made the whys optional on a near miss.
    out.food_safety_near_miss = (incident.form_kind == "near_miss"
                                 and await inv_crud.is_food_safety(db, incident))
    if incident.is_anonymous:
        if await sees_anonymous_reporters(db, user):
            # HSE: who it was, by name, for the private conversation.
            reporter = await db.get(User, incident.reported_by) if incident.reported_by else None
            out.anonymous_reporter_name = reporter.full_name if reporter else None
        else:
            # ★ Everybody else: nothing that leads back to a person. The name
            # was already dropped; the user id, the signature and the signer's
            # name were still being sent to anyone who could open it.
            out.reported_by = None
            out.signature = None
            out.signer_name = None
            out.signer_role = None
            # ★ Round 7, TC-08: "supervisor can view who was injured on an
            # anonymous medical incident." Somebody reporting their own injury
            # is named as the injured person, which names the reporter. Their
            # row keeps the injury and loses the name.
            hidden = await withheld_reporter(db, incident, user)
            if hidden is not None:
                for person in out.persons:
                    if is_the_reporter(person, hidden):
                        person.person_name = WITHHELD
                        person.user_id = None
    return out


@router.post("", response_model=IncidentOut, status_code=status.HTTP_201_CREATED)
async def create_incident(payload: IncidentCreate, db: SessionDep, user: CanReportIncident):
    await _may_pick_type(db, user, payload.incident_type)
    incident = await crud.create(db, payload, reporter_id=_user_id(user))
    # ★ Not told yet: this is a draft. The notice goes on submit — see below.
    return await _to_out(db, incident, user)


@router.get("", response_model=list[IncidentListItem])
async def list_incidents(
    db: SessionDep,
    user: CanReportIncident,
    status_in: list[str] | None = Query(default=None, alias="status"),
    form_kind: str | None = None,
    location_id: uuid.UUID | None = None,
    equipment_id: uuid.UUID | None = Query(
        default=None, description="Round 10: those naming this piece of equipment"),
    occurred_from: date | None = None,
    occurred_to: date | None = None,
    injury_class: list[str] | None = Query(default=None),
    department_id: uuid.UUID | None = None,
    no_department: bool = Query(
        default=False,
        description="Incidents with no department — what the dashboard calls "
                    "'Not recorded'."),
    body_part_label: str | None = None,
    injured_only: bool = Query(
        default=False, description="Only those where somebody was hurt."),
    recordable_only: bool = Query(
        default=False,
        description="What the recordable rate counts: medical aid, lost time, "
                    "or reportable to the Ministry."),
    limit: int = Query(default=50, le=200),
    offset: int = 0,
    # Round 6, box 1: "allow the incident register list to be sorted by status."
    # On the server, so it orders the whole register rather than the fifty rows
    # that happened to arrive.
    order: str = Query(default="newest", pattern="^(newest|oldest|status)$"),
    has_root_causes: bool = Query(default=False, description="Only those with a root cause identified"),
    has_actions: bool = Query(default=False, description="Only those with a corrective action not cancelled"),
    actions_state: str | None = Query(
        default=None, pattern="^(completed|outstanding)$",
        description="Round 10: only those with a corrective action completed, or one outstanding"),
    investigation_outstanding: bool = Query(
        default=False, description="Round 12: only those whose investigation is not signed off"),
    food_safety: bool = Query(
        default=False, description="UAT 14: only food-safety near misses"),
    investigation_signed: bool | None = Query(
        default=None, description="UAT 15: only those whose investigation is (or is not) signed"),
    sent_only: bool = Query(
        default=False, description="UAT 19: drafts left out, as every dashboard figure counts"),
    plant_department_id: uuid.UUID | None = Query(
        default=None, description="UAT 21: those that happened in this plant department"),
    no_plant_department: bool = Query(
        default=False, description="UAT 21: no place, or a place in no plant department"),
    not_food_safety: bool = Query(
        default=False, description="UAT 21: every incident but the food-safety near misses"),
):
    # Without ehs.incident.read the register is not browsable, but a person's
    # own reports are: the list narrows rather than refusing outright.
    mine_only = not await has_permission(
        db, _user_id(user), user.get("role", ""), "ehs.incident.read")
    rows = await crud.list_(
        db, statuses=status_in, form_kind=form_kind,
        location_id=location_id, equipment_id=equipment_id, limit=limit, offset=offset,
        occurred_from=occurred_from, occurred_to=occurred_to,
        injury_classes=injury_class, department_id=department_id,
        no_department=no_department, body_part_label=body_part_label,
        injured_only=injured_only, recordable_only=recordable_only,
        reported_by=_user_id(user) if mine_only else None, order=order,
        has_root_causes=has_root_causes, has_actions=has_actions,
        actions_state=actions_state,
        investigation_outstanding_only=investigation_outstanding,
        food_safety_only=food_safety,
        investigation_signed=investigation_signed, sent_only=sent_only,
        plant_department_id=plant_department_id, no_plant_department=no_plant_department,
        not_food_safety=not_food_safety,
    )
    return [IncidentListItem.model_validate(r) for r in rows]


class RegisterSummary(BaseModel):
    open: int
    under_investigation: int
    # Round 12, TC-05/Q6: open incidents whose investigation is owed or begun
    # and not signed off. See crud.investigation_outstanding.
    investigations_outstanding: int = 0
    closed: int
    root_causes: int
    corrective_actions: int
    # ★ Round 10, TC-10: "a capa counter tracking all the capa created,
    # completed and outstanding". `corrective_actions` is the created count.
    actions_completed: int = 0
    actions_outstanding: int = 0


@router.get("/summary", response_model=RegisterSummary)
async def register_summary(db: SessionDep, user: CanReportIncident):
    """The figures above the register.

    Round 7, TC-10: "create a dashboard on the incident registry with the
    following boxes, Open Incidents, number of closed incidents, Incidents under
    investigation, number of Root causes identified, number of CAPA's recorded."

    Over what this person's register shows: every incident with the register
    permission, their own reports without it — the same narrowing as the list,
    so a figure never counts rows the list would not show. ★ Drafts are not
    incidents yet and are left out, as everywhere else they are counted.
    Corrective actions cancelled are not counted as recorded.
    """
    from app.models.action import Action
    from app.models.incident import Cause
    from sqlalchemy import func

    mine_only = not await has_permission(
        db, _user_id(user), user.get("role", ""), "ehs.incident.read")
    seen = select(Incident.id).where(Incident.status != "draft")
    if mine_only:
        seen = seen.where(Incident.reported_by == _user_id(user))

    by_status = dict((await db.execute(
        select(Incident.status, func.count()).where(Incident.id.in_(seen))
        .group_by(Incident.status))).all())
    roots = (await db.execute(
        select(func.count()).select_from(Cause)
        .where(Cause.incident_id.in_(seen), Cause.cause_type == "root"))).scalar() or 0
    from app.crud.action import OPEN_STATUSES
    action_states = dict((await db.execute(
        select(Action.status, func.count()).where(Action.source_id.in_(seen))
        .group_by(Action.status))).all())
    outstanding = (await db.execute(
        select(func.count()).select_from(Incident)
        .where(Incident.id.in_(seen), crud.investigation_outstanding()))).scalar() or 0
    return RegisterSummary(
        investigations_outstanding=outstanding,
        open=sum(n for st, n in by_status.items() if st != "closed"),
        under_investigation=by_status.get("under_investigation", 0),
        closed=by_status.get("closed", 0),
        root_causes=roots,
        corrective_actions=sum(n for st, n in action_states.items() if st != "cancelled"),
        actions_completed=action_states.get("closed", 0),
        actions_outstanding=sum(action_states.get(st, 0) for st in OPEN_STATUSES))


class IncidentTypeOption(BaseModel):
    code: str
    label: str
    form_kind: str
    asks_injury_class: bool
    # Whether this type is one where the WSIB detail is worth asking for on the
    # report itself. Served rather than decided in the frontend for the same
    # reason the list is: a second copy of the rule would drift from this one.
    injury_detail: bool
    # What the injury picker opens on for this type. None means no default.
    default_injury_class: str | None = None


async def _may_pick_type(db, user: dict, code: str | None) -> None:
    t = incident_type.BY_CODE.get(code) if code else None
    if t is not None and t.custom and t not in incident_type.all_types():
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            f"{t.label} has been retired; pick another type")
    if t and t.pick_permission and not await has_permission(
            db, _user_id(user), user.get("role", ""), t.pick_permission):
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            f"{t.label} is chosen by a coordinator, supervisor or HSE")


@router.get("/types", response_model=list[IncidentTypeOption])
async def list_incident_types(db: SessionDep, user: CanReportIncident,
                              form_kind: str | None = None):
    """The incident types HSE's form offers, optionally for one form — those
    this person may pick.

    Served rather than hardcoded in the frontend: the list changed once already
    (three options became twelve on 31 August) and a second copy would drift.
    """
    types = incident_type.for_form(form_kind) if form_kind else incident_type.all_types()
    allowed = {}
    for t in types:
        if t.pick_permission and t.pick_permission not in allowed:
            allowed[t.pick_permission] = await has_permission(
                db, _user_id(user), user.get("role", ""), t.pick_permission)
    types = [t for t in types if not t.pick_permission or allowed[t.pick_permission]]
    return [IncidentTypeOption(code=t.code, label=t.label, form_kind=t.form_kind,
                               asks_injury_class=t.asks_injury_class,
                               default_injury_class=t.default_injury_class,
                               injury_detail=t.injury_detail) for t in types]


@router.get("/{incident_id}", response_model=IncidentOut)
async def get_incident(incident_id: uuid.UUID, db: SessionDep, user: CanReportIncident):
    incident = await crud.get(db, incident_id)
    if not await _may_read(db, user, incident):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "You can only open incidents you reported or were involved in",
        )
    return await _to_out(db, incident, user)


@router.post("/{incident_id}/submit", response_model=IncidentOut)
async def submit_incident(incident_id: uuid.UUID, db: SessionDep, user: CanReportIncident):
    """File a draft report.

    ★ Checked nothing at all: anybody able to report an incident could submit
    anybody else's draft, which files a statutory record in somebody else's
    name — and a draft is the one state where the person writing it has not
    finished deciding what it says.
    """
    incident = await crud.get(db, incident_id)
    if not await _may_read(db, user, incident):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "You can only submit reports you filed or were involved in",
        )
    await crud.submit(db, incident)
    # ★ Told when it is sent, not when it is created. It used to go out on
    # create, so a report whose create landed and whose submit did not left HSE
    # with a notice about a draft, and the submit that followed sent nothing.
    # crud.submit refuses anything but a draft, so this runs once per incident.
    # Same transaction: a submit that fails to save leaves no notice behind.
    await notify.incident_reported(db, incident)
    # ★ UAT 22: "when a worker creates an incident, assign it to their
    # supervisor with a task to perform an investigation" — and an email.
    await notify.investigation_assigned(db, incident)
    return await _to_out(db, incident, user)


async def _clocks_counted_from(db, incident) -> bool:
    """Whether this incident has a deadline that runs from when it happened —
    owed or already met (a filed report states the time)."""
    from app.models.statutory import StatutoryDeadline
    from app.services.deadlines import counted_from_occurrence
    return (await db.execute(
        select(StatutoryDeadline.id).where(
            StatutoryDeadline.source_type == "incident",
            StatutoryDeadline.source_id == incident.id,
            StatutoryDeadline.kind.in_(counted_from_occurrence(incident)))
        .limit(1))).first() is not None


@router.patch("/{incident_id}", response_model=IncidentOut)
async def edit_incident(
    incident_id: uuid.UUID, payload: IncidentEdit, db: SessionDep, user: CanClassifyIncident,
):
    """Correct the account of what happened. Round 6, box 4: "Supervisors shall
    have edit rights to all incidents, near misses and hazard assessments."

    Held to the investigate key, which area supervisors and HSE hold. A closed
    incident is reopened first, as for every other change to it; and a change to
    the account withdraws HSE's review, because what was reviewed is no longer
    what the record says. Every field is in the change log under the editor's
    name — an anonymous report stays anonymous: editing it records the editor,
    not the reporter.
    """
    incident = await crud.get(db, incident_id)
    if incident.status == "draft":
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "A draft is the reporter's; it can be edited once it is sent")
    crud.assert_open(incident, "the report")
    fields = payload.model_dump(exclude_unset=True)
    if "title" in fields and not fields["title"]:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "A report needs a title")
    if "occurred_at" in fields and fields["occurred_at"] is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            "A report needs to say when it happened")
    # ★ Round-6 review: a legal clock counted from when it happened (the MOL
    # 48 hours; WSIB where awareness was not recorded) must not be left counted
    # from a time the record no longer says. HSE may correct the time, and the
    # clocks still owed are recounted from it; anybody else is refused.
    previous = incident.occurred_at
    recount = False
    if ("occurred_at" in fields and fields["occurred_at"] != previous
            and await _clocks_counted_from(db, incident)):
        if not await has_permission(db, _user_id(user), user.get("role", ""),
                                    "ehs.incident.close"):
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "Only HSE can change when this happened, because statutory deadlines "
                "are counted from it.")
        recount = True
    if "location_id" in fields:
        incident.location_path = await crud._resolve_location_path(db, fields["location_id"])
    if "equipment_id" in fields:
        from app.services import equipment_ref
        await equipment_ref.check(db, fields["equipment_id"], incident.equipment_id)
    # ★ UAT 15, question M: "adding or changing only the batch code keeps the
    # HSE review." Anything else that actually changes still withdraws it.
    changed = {k for k, v in fields.items() if getattr(incident, k) != v}
    for key, value in fields.items():
        setattr(incident, key, value)
    if changed - {"batch_code"}:
        crud.withdraw_review(incident)
    await db.flush()
    if recount:
        from app.services import deadlines as deadline_service
        await deadline_service.recount_from_occurrence(db, incident)
    return await _to_out(db, incident, user)


@router.post("/{incident_id}/reclassify", response_model=IncidentOut)
async def reclassify_incident(
    incident_id: uuid.UUID, payload: IncidentReclassify, db: SessionDep, user: CanClassifyIncident,
):
    """Change what kind of incident it was, before it closes — round 7. Held to
    the investigate key, like editing the report. See crud.reclassify."""
    from app.services import incident_type as types
    incident = await crud.get(db, incident_id)
    before = (incident.extra or {}).get("incident_type")
    class_before = incident.injury_class
    incident = await crud.reclassify(
        db, incident, payload.incident_type, payload.injury_class, user_id=_user_id(user))
    after = (incident.extra or {}).get("incident_type")
    class_after = incident.injury_class
    # ★ Round 8, TC-13: emailed to the list for this change under Settings → Who
    # is told, and filed with the incident under Notifications sent. Only when
    # the kind, or how badly the person was hurt, really changed — the class
    # is now chosen in the same dialog, and it is what WSIB's clock turns on.
    if after != before or class_after != class_before:
        def name(code):
            t = types.BY_CODE.get(code) if isinstance(code, str) else None
            return t.label.split(" — ")[0] if t else "not recorded"

        def hurt(c):
            return (c or "nobody hurt").replace("_", " ")
        me = await db.get(User, _user_id(user))
        detail = (f"From {name(before)} to {name(after)}." if after != before
                  else f"{name(after)}.")
        if class_after != class_before:
            detail += f" How badly hurt: from {hurt(class_before)} to {hurt(class_after)}."
        # ★ Round 9, TC-04: "log who changed it, and the date in the timeline".
        await crud.record_event(db, incident, "kind_changed", by_id=_user_id(user), detail=detail)
        await notify.incident_status_changed(
            db, incident, "kind_changed", by_name=me.full_name if me else None,
            detail=detail)
    return await _to_out(db, incident, user)


@router.post("/{incident_id}/classify", response_model=IncidentOut)
async def classify_incident(
    incident_id: uuid.UUID,
    payload: IncidentClassify,
    db: SessionDep,
    user: CanClassifyIncident,
):
    """Set the injury class and the Ministry-reportable flag, and start the
    statutory clocks those two facts owe.

    The response carries the deadlines that now exist, so the caller can show
    the countdown immediately rather than re-fetching.
    """
    incident = await crud.get(db, incident_id)
    crud.assert_open(incident, "how it is classified")
    crud.withdraw_review(incident)
    was = incident.status
    await crud.classify(db, incident, payload, user_id=_user_id(user),
                        now=datetime.now(timezone.utc))
    # Only when this is what moved it. Re-classifying later is a correction to
    # an investigation already under way, not the start of one.
    if was != incident.status:
        await notify.incident_status_changed(
            db, incident, incident.status, by_name=incident.classified_by_name)
    return await _to_out(db, incident, user)


# ── Investigation and causes ────────────────────────────────────────────────


@router.post("/{incident_id}/hse-review", response_model=IncidentOut)
async def hse_review_incident(
    incident_id: uuid.UUID, db: SessionDep, user: CanCloseIncident,
):
    """Record HSE's review — the gate an injury or damage incident passes to close.

    Held behind `ehs.incident.close`, which only the HSE Manager has. A
    supervisor may investigate; the review is deliberately somebody else.
    """
    incident = await crud.get(db, incident_id)
    before = incident.hse_reviewed_at
    await crud.hse_review(db, incident, _user_id(user))
    # ★ Round 10, TC-08: "when the reopened incident has the HSE review
    # completed, or the incident is closed again, record both under the
    # timeline." Every review and every close is a row, not just the latest.
    if before is None and incident.hse_reviewed_at is not None:
        await crud.record_event(db, incident, "hse_reviewed", by_id=_user_id(user))
    await notify.incident_status_changed(
        db, incident, "hse_reviewed", by_name=incident.hse_reviewed_by_name)
    return await _to_out(db, incident, user)


@router.post("/{incident_id}/close", response_model=IncidentOut)
async def close_incident(incident_id: uuid.UUID, db: SessionDep, user: CanCloseIncident):
    """Close an incident. Refused where HSE has not reviewed one that needs it."""
    incident = await crud.get(db, incident_id)
    was = incident.status
    await crud.close(db, incident, _user_id(user))
    # Closing an already-closed incident is a no-op, and says nothing twice.
    if was != incident.status:
        await crud.record_event(db, incident, "closed", by_id=_user_id(user))
        await notify.incident_status_changed(
            db, incident, "closed",
            by_name=await crud._resolve_name(db, _user_id(user)))
    return await _to_out(db, incident, user)


@router.get("/{incident_id}/investigation", response_model=InvestigationOut | None)
async def get_investigation(incident_id: uuid.UUID, db: SessionDep, user: CanReportIncident):
    incident = await crud.get(db, incident_id)
    if not await _may_read(db, user, incident):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not your incident")
    inv = await inv_crud.get_investigation(db, incident_id)
    return InvestigationOut.model_validate(inv) if inv else None


@router.post("/{incident_id}/reopen", response_model=IncidentOut)
async def reopen_incident(
    incident_id: uuid.UUID, payload: ReopenIn, db: SessionDep, user: CanCloseIncident,
):
    """Put a closed incident back into investigation.

    Behind the same permission as closing: whoever may finish a record may
    unfinish it, and nobody else. The HSE review goes with it — whatever is
    about to change, the reviewed version is not the one that will be closed
    the second time.
    """
    incident = await crud.get(db, incident_id)
    # ★ Round 9: a reason is required, kept on the timeline and put in the email.
    await crud.reopen(db, incident, _user_id(user), reason=payload.reason)
    await notify.incident_status_changed(
        db, incident, "reopened", by_name=incident.reopened_by_name,
        detail=f"Reason: {payload.reason.strip()}")
    return await _to_out(db, incident, user)


@router.put("/{incident_id}/investigation", response_model=InvestigationOut)
async def upsert_investigation(
    incident_id: uuid.UUID, payload: InvestigationIn, db: SessionDep, user: CanClassifyIncident,
):
    incident = await crud.get(db, incident_id)
    crud.assert_open(incident, "the investigation")
    # ★ UAT 15, M: the investigation page saves everything on every save, so a
    # save that changed only the batch code must not read as a change here.
    before = await _investigation_state(db, incident)
    # ★ UAT 20 (c20-cost): the clock starts at the button; should that call
    # have been lost, at the first save of a new investigation.
    if before is None and incident.status != "draft":
        _start_clock(incident, _user_id(user))
        await _investigation_started(db, incident, user)
    inv = await inv_crud.upsert_investigation(db, incident, payload)
    if await _investigation_state(db, incident) != before:
        crud.withdraw_review(incident)
    # ★ UAT 22: a save that changes a signed investigation un-signs it (the
    # crud's rule), which is opening it again. The page asks for "Reopen the
    # investigation" first; this is the same for any other caller.
    if before is not None and before.get("completed_at") is not None and inv.completed_at is None:
        await _reopen_investigation(db, incident, _user_id(user))
    return InvestigationOut.model_validate(inv)


async def _investigation_state(db, incident) -> dict | None:
    """What the investigation says, without its bookkeeping — to tell a save
    that changed it from one that did not."""
    inv = await inv_crud.get_investigation(db, incident.id)
    if inv is None:
        return None
    skip = {"id", "incident_id", "created_at", "updated_at", "investigator_name"}
    import copy   # a list changed in place would otherwise compare equal to itself
    return {c.key: copy.deepcopy(getattr(inv, c.key)) for c in inv.__table__.columns if c.key not in skip}


async def _causes_state(db, incident) -> list[tuple]:
    """The causes as recorded — not their row ids, which a save may renew."""
    skip = {"id", "incident_id", "hazard_id", "created_at", "updated_at"}
    return sorted(
        tuple((c.key, str(getattr(cause, c.key))) for c in cause.__table__.columns if c.key not in skip)
        for cause in await inv_crud.list_causes(db, incident.id))


@router.post("/{incident_id}/investigation/sign", response_model=InvestigationOut)
async def sign_investigation(
    incident_id: uuid.UUID, payload: InvestigationSignIn, db: SessionDep, user: CanClassifyIncident,
):
    incident = await crud.get(db, incident_id)
    crud.assert_open(incident, "the investigation")
    inv = await inv_crud.sign_investigation(
        db, incident, payload.signature, user_id=_user_id(user),
        now=datetime.now(timezone.utc))
    # ★ UAT 22 (c21-clock): a reopening is timed to the signature after it.
    _close_reopening(incident, inv.completed_at)
    # ★ UAT 20 (c20-cost): the clock stops at the first signature. A re-sign
    # after an edit does not move it (models/incident.py).
    if incident.investigation_signed_at is None:
        incident.investigation_signed_at = inv.completed_at
    # ★ UAT 22: "when the investigation has the save and sign button pressed,
    # change the state to investigation completed." Every signature is on the
    # Timeline, and it is the end of the task to investigate.
    was = incident.status
    incident.status = INVESTIGATED
    await crud.record_event(db, incident, "investigation_completed", by_id=_user_id(user))
    from app.services import tasks as task_service
    await task_service.close_tasks_for(
        db, doc_type=task_service.DOC_INCIDENT, doc_id=incident.id,
        task_type=task_service.TASK_INVESTIGATE, completed_by=_user_id(user))
    await db.flush()
    if was != incident.status:
        await notify.incident_status_changed(
            db, incident, INVESTIGATED, by_name=inv.signed_by_name)
    return InvestigationOut.model_validate(inv)


@router.post("/{incident_id}/investigation/reopen", response_model=InvestigationOut)
async def reopen_investigation(
    incident_id: uuid.UUID, db: SessionDep, user: CanClassifyIncident,
):
    """★ UAT 22 (c21-clock): "if the investigation is opened again before it is
    marked HSE reviewed, track that time also and add the total time together.
    investigations that are reopened should also have that information added
    to the incidents history log."

    A signed investigation is opened again on purpose, with this button. Its
    signature is withdrawn (it is about to change) and so is HSE's review; the
    incident is back under investigation, the reopening is on the Timeline, and
    the time until the next Save and sign is added to the investigation time —
    unless HSE had reviewed the incident when it was reopened.
    """
    incident = await crud.get(db, incident_id)
    crud.assert_open(incident, "the investigation")
    inv = await inv_crud.get_investigation(db, incident.id)
    if inv is None or inv.completed_at is None:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "The investigation is not signed, so it is open already. "
                            "Edit it and press Save and sign.")
    inv.signature = None
    inv.signed_by = None
    inv.signed_by_name = None
    inv.completed_at = None
    await _reopen_investigation(db, incident, _user_id(user))
    return InvestigationOut.model_validate(inv)


# ── How long the investigation took (UAT 20, c20-cost) ──────────────────────

def _start_clock(incident: Incident, user_id: uuid.UUID) -> None:
    """Stamp the start once. Not on one already signed: an investigation
    signed before the start was recorded has no start to give it, and one
    stamped now would come after its signature."""
    if incident.investigation_started_at is None and incident.investigation_signed_at is None:
        incident.investigation_started_at = datetime.now(timezone.utc)
        incident.investigation_started_by = user_id


INVESTIGATING = "under_investigation"
# ★ "investigated", not "investigation_completed": the status column is
# String(20) on every EHS table (EhsCommonDims). Shown as "Investigation
# completed"; the Timeline's row for each signature is kind
# investigation_completed (ehs_incident_events.kind is String(30)).
INVESTIGATED = "investigated"


async def _investigation_started(db, incident: Incident, user: dict) -> None:
    """★ UAT 22: "when a worker clicks on the 'start the investigation'
    button, change the state to under investigation". From submitted only: a
    later state is further on, and a signed investigation is not started."""
    if incident.status != "submitted":
        return
    inv = await inv_crud.get_investigation(db, incident.id)
    if inv is not None and inv.completed_at is not None:
        return
    incident.status = INVESTIGATING
    await db.flush()
    await notify.incident_status_changed(
        db, incident, INVESTIGATING, by_name=await crud._resolve_name(db, _user_id(user)))


async def _reopen_investigation(db, incident: Incident, user_id: uuid.UUID) -> None:
    """Record a reopening of a signed investigation (UAT 22): a period of the
    clock, a row on the Timeline, and the incident back under investigation.
    Counted towards the time only if HSE had not reviewed the incident."""
    counted = incident.hse_reviewed_at is None
    name = await crud._resolve_name(db, user_id)
    incident.investigation_reopenings = [*(incident.investigation_reopenings or []), {
        "at": datetime.now(timezone.utc).isoformat(), "by": str(user_id), "by_name": name,
        "signed_at": None, "counted": counted}]
    crud.withdraw_review(incident)
    incident.status = INVESTIGATING
    await db.flush()
    await crud.record_event(
        db, incident, "investigation_reopened", by_id=user_id,
        detail=("The time until it is signed again is added to the investigation time."
                if counted else
                "HSE had reviewed the incident, so the time until it is signed again is "
                "not added to the investigation time."))


def _close_reopening(incident: Incident, signed_at: datetime | None) -> None:
    """The signature that ends the open reopening, if there is one. A changed
    measured time takes off HSE's confirmation of it — not HSE's own hours,
    which replace the measured ones."""
    rows = list(incident.investigation_reopenings or [])
    if not rows or rows[-1].get("signed_at") is not None or signed_at is None:
        return
    rows[-1] = {**rows[-1], "signed_at": signed_at.isoformat()}
    incident.investigation_reopenings = rows
    if rows[-1].get("counted") and incident.investigation_hours is None:
        incident.investigation_hours_confirmed_at = None
        incident.investigation_hours_confirmed_by = None
        incident.investigation_hours_confirmed_by_name = None


class ReopeningOut(BaseModel):
    at: datetime
    by_name: str | None
    signed_at: datetime | None
    counted: bool
    hours: Decimal | None


class InvestigationTimeOut(BaseModel):
    investigated: bool
    started_at: datetime | None
    started_by_name: str | None
    signed_at: datetime | None
    # Start to first signature, wall clock: nights and weekends included.
    measured_hours: Decimal | None
    # HSE's figure, when entered; null means "as measured".
    entered_hours: Decimal | None
    # What the cost uses: entered, else measured; null with `source` "rules"
    # means the Settings → Rules figure, "none" means no investigation cost.
    hours: Decimal | None
    source: str
    confirmed_at: datetime | None
    confirmed_by_name: str | None
    # ★ UAT 22: each reopening of the signed investigation, oldest first.
    reopenings: list[ReopeningOut] = Field(default_factory=list)


class InvestigationTimeIn(BaseModel):
    """HSE's hours, null for "as measured"; `confirm` to confirm them."""
    hours: Decimal | None = Field(default=None, ge=0, le=10000)
    confirm: bool = False


async def _investigation_time_out(db, incident: Incident) -> InvestigationTimeOut:
    from app.services import incident_cost
    t = incident_cost.of_incident(incident)
    return InvestigationTimeOut(
        investigated=t.investigated,
        started_at=incident.investigation_started_at,
        started_by_name=await crud._resolve_name(db, incident.investigation_started_by),
        signed_at=incident.investigation_signed_at,
        measured_hours=t.measured, entered_hours=t.entered, hours=t.hours, source=t.source,
        confirmed_at=incident.investigation_hours_confirmed_at,
        confirmed_by_name=incident.investigation_hours_confirmed_by_name,
        reopenings=[ReopeningOut(at=r.at, by_name=r.by_name, signed_at=r.signed_at,
                                 counted=r.counted, hours=r.hours)
                    for r in incident_cost.reopenings(incident.investigation_reopenings)])


@router.post("/{incident_id}/investigation/start", response_model=InvestigationTimeOut)
async def start_investigation(incident_id: uuid.UUID, db: SessionDep, user: CanClassifyIncident):
    """★ UAT 20: "measure the time from when a worker clicks on the 'start the
    investigation' button". Pressing it again changes nothing, and neither does
    "Edit the investigation" on one begun before the start was recorded: it
    was started before now, and a start stamped now would understate it."""
    incident = await crud.get(db, incident_id)
    crud.assert_open(incident, "the investigation")
    if incident.status == "draft":
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "Submit the incident before opening an investigation")
    if await inv_crud.get_investigation(db, incident.id) is None:
        _start_clock(incident, _user_id(user))
    await db.flush()
    await _investigation_started(db, incident, user)
    return await _investigation_time_out(db, incident)


@router.get("/{incident_id}/investigation-time", response_model=InvestigationTimeOut)
async def get_investigation_time(incident_id: uuid.UUID, db: SessionDep, user: CanReportIncident):
    """Read by whoever may open the incident; set by HSE only."""
    incident = await crud.get(db, incident_id)
    if not await _may_read(db, user, incident):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not your incident")
    return await _investigation_time_out(db, incident)


@router.put("/{incident_id}/investigation-time", response_model=InvestigationTimeOut)
async def put_investigation_time(
    incident_id: uuid.UUID, payload: InvestigationTimeIn, db: SessionDep, user: CanManageSettings,
):
    """★ UAT 20: "an editable field for the HSE role to confirm it … and a
    confirmation button for the HSE role to confirm the time is accurate."

    The hours are HSE's (null puts it back to the measured time). Changing them
    takes a confirmation off, since it confirmed another number; `confirm`
    confirms whatever the incident's hours are after the change.

    ★ UAT 22: refused on a closed incident. It was allowed, as the costing
    rather than the record; HSE: "in order to … edit the investigation time,
    the entire incident must be reopened following the reopening process."
    """
    from app.services import incident_cost
    incident = await crud.get(db, incident_id)
    crud.assert_open(incident, "its investigation time")
    entered = payload.hours.quantize(Decimal("0.01")) if payload.hours is not None else None
    if entered != incident.investigation_hours:
        incident.investigation_hours = entered
        incident.investigation_hours_confirmed_at = None
        incident.investigation_hours_confirmed_by = None
        incident.investigation_hours_confirmed_by_name = None
    if payload.confirm:
        if incident_cost.of_incident(incident).hours is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                                "There is no measured time to confirm; enter the hours first")
        incident.investigation_hours_confirmed_at = datetime.now(timezone.utc)
        incident.investigation_hours_confirmed_by = _user_id(user)
        incident.investigation_hours_confirmed_by_name = await crud._resolve_name(db, _user_id(user))
    await db.flush()
    return await _investigation_time_out(db, incident)


@router.put("/{incident_id}/causes", response_model=CauseTreeOut)
async def replace_causes(
    incident_id: uuid.UUID, payload: CausesReplace, db: SessionDep, user: CanClassifyIncident,  # noqa: ARG001
):
    incident = await crud.get(db, incident_id)
    crud.assert_open(incident, "the causes")
    before = await _causes_state(db, incident)
    await inv_crud.replace_causes(db, incident, payload)
    if await _causes_state(db, incident) != before:   # UAT 15, M
        crud.withdraw_review(incident)
    return await _cause_tree(db, incident)


@router.get("/{incident_id}/cause-tree", response_model=CauseTreeOut)
async def cause_tree(incident_id: uuid.UUID, db: SessionDep, user: CanReportIncident):
    """Causes with the corrective actions hanging off each one.

    A root cause with nothing under it is flagged rather than left to the
    reader to notice — that gap is exactly what an audit looks for.
    """
    incident = await crud.get(db, incident_id)
    if not await _may_read(db, user, incident):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "You can only open incidents you reported or were involved in",
        )
    return await _cause_tree(db, incident)


async def _cause_tree(db, incident) -> CauseTreeOut:
    causes = await inv_crud.list_causes(db, incident.id)
    grouped = await inv_crud.actions_by_cause(db, incident.id)

    def _to_out(cause) -> CauseOut:
        actions = grouped.get(cause.id, [])
        out = CauseOut.model_validate(cause)
        out.actions = [CauseActionOut.model_validate(a) for a in actions]
        # Only root causes are expected to have actions; an immediate cause is
        # a description of what happened, not something to fix.
        out.needs_action = cause.cause_type == "root" and not actions
        return out

    immediate = [_to_out(c) for c in causes if c.cause_type == "immediate"]
    root = [_to_out(c) for c in causes if c.cause_type == "root"]
    return CauseTreeOut(
        incident_id=incident.id,
        incident_no=incident.incident_no,
        immediate=immediate,
        root=root,
        unaddressed_root_causes=sum(1 for c in root if c.needs_action),
    )


# ── WSIB Form 7 ─────────────────────────────────────────────────────────────


class PersonInjuryPatch(BaseModel):
    """Correcting what was recorded about an injury.

    The reporter names the body part from memory, often within minutes and
    sometimes from the other end of a radio. The person who knows is whoever
    assesses the injury afterwards, which is the investigation step — so the
    fields captured on the report have to be correctable there, or the figures
    keep the first guess forever.

    Ids and labels move together: the label is the snapshot that keeps the
    record readable after the vocabulary is renamed, the id is what the
    injury figures group on.
    """

    model_config = ConfigDict(extra="forbid")

    body_part_id: uuid.UUID | None = None
    body_part_label: str | None = Field(default=None, max_length=200)
    nature_of_injury_id: uuid.UUID | None = None
    nature_of_injury_label: str | None = Field(default=None, max_length=200)
    treatment: str | None = None
    sent_offsite: bool | None = None
    follow_up: str | None = None


@router.patch("/{incident_id}/persons/{person_id}", response_model=IncidentPersonOut)
async def update_person_injury(
    incident_id: uuid.UUID, person_id: uuid.UUID,
    payload: PersonInjuryPatch, db: SessionDep, user: CanInvestigate,  # noqa: ARG001
):
    incident = await crud.get(db, incident_id)
    # Same gate as the investigation itself: a closed incident is a closed
    # record, and correcting one means reopening it on purpose.
    crud.assert_open(incident, "the injury detail")
    person = await crud.get_person(db, incident_id, person_id)
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(person, field, value)
    await db.flush()
    return person


@router.post("/{incident_id}/mol-report/filed", response_model=IncidentOut)
async def mol_report_filed(
    incident_id: uuid.UUID, payload: MolReportFiledIn, db: SessionDep, user: CanRecordFiling,
):
    """Record that the s.51(1) written report went to the Ministry, stopping that clock.

    Every other clock in this table had a way to be discharged and this one did
    not, so it ran forever: WSIB's was stopped by recording the form, JHSC's by
    writing the reply, while the Ministry's 48 hours kept counting after the
    report had been sent — which is how the first acceptance round found it,
    with one incident showing an overdue legal obligation that had in fact been
    met days earlier. An obligation nobody can discharge is worse than no
    countdown at all: it trains people to ignore the one screen that must not
    be ignored.

    Certificate and policy-review clocks are not in the same position. Those
    roll — renewing or reviewing moves the date out — so they are never
    "satisfied" and need nothing here.
    """
    from app.services import deadlines as deadline_service

    incident = await crud.get(db, incident_id)
    deadline = next(
        (d for d in await crud.load_deadlines(db, incident.id) if d.kind == "mol_48h"),
        None,
    )
    if deadline is None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"{incident.incident_no} owes the Ministry nothing — it is not marked "
            "as reportable under OHSA s.51(1)",
        )
    if deadline.satisfied_at is not None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"The Ministry report for {incident.incident_no} was already recorded "
            f"on {deadline.satisfied_at.astimezone(ONTARIO).date().isoformat()}",
        )

    await deadline_service.satisfy(
        db, deadline,
        user_id=_user_id(user),
        user_name=await _resolve_filer(db, user),
        evidence_file_id=payload.evidence_file_id,
        evidence_note=payload.reference,
        when=payload.filed_at or datetime.now(timezone.utc),
    )
    return await _to_out(db, incident, user)


@router.get("/{incident_id}/wsib-form7", response_model=Form7Package)
async def wsib_form7(incident_id: uuid.UUID, db: SessionDep, user: CanReadIncident):  # noqa: ARG001
    """Everything needed to fill in Form 7 in one sitting.

    UniOps does not file it — statutory submission goes through WSIB's own
    service. What this returns is the fields we hold plus the ones we do not,
    so whoever files knows what to gather before they start.
    """
    from app.services.wsib import build_package
    incident = await crud.get(db, incident_id)
    package = await build_package(db, incident)
    # ★ Round 7, TC-08: the worker on Form 7 is the injured person — on a
    # self-reported anonymous injury, the reporter. HSE files it and sees them.
    hidden = await withheld_reporter(db, incident, user)
    if hidden is not None and any(
            p.role == "injured" and is_the_reporter(p, hidden)
            for p in await crud.load_persons(db, incident.id)):
        package.worker_name = WITHHELD
        package.worker_employee_no = None
        package.worker_department = None
        package.worker_hire_date = None
    return package


@router.post("/{incident_id}/wsib-form7/filed", response_model=Form7Package)
async def wsib_form7_filed(
    incident_id: uuid.UUID, payload: Form7FiledIn, db: SessionDep, user: CanRecordFiling,
):
    """Record that Form 7 was filed, which is what stops the clock.

    The confirmation number WSIB returns is the evidence the obligation was
    discharged, so it is required rather than optional — a deadline marked
    satisfied with nothing behind it is worse than one still showing as open.
    """
    from app.services import deadlines as deadline_service
    from app.services.wsib import build_package

    incident = await crud.get(db, incident_id)
    deadline = next(
        (d for d in await crud.load_deadlines(db, incident.id) if d.kind == "wsib_form7"),
        None,
    )
    if deadline is None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"{incident.incident_no} owes WSIB nothing — it has not been classified "
            "as a medical-aid or lost-time injury",
        )
    if deadline.satisfied_at is not None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Form 7 for {incident.incident_no} was already recorded as filed on "
            f"{deadline.satisfied_at.astimezone(ONTARIO).date().isoformat()}",
        )

    await deadline_service.satisfy(
        db, deadline,
        user_id=_user_id(user),
        user_name=await _resolve_filer(db, user),
        evidence_file_id=payload.evidence_file_id,
        evidence_note=payload.confirmation_number,
        when=payload.filed_at or datetime.now(timezone.utc),
    )
    return await build_package(db, incident)


# ── Lost-time hours and the Estimated Incident Cost (UAT 19, SF-15) ─────────

class LostTimeIn(BaseModel):
    """A, B and C of HSE's formula, entered on a lost-time injury."""

    hours_per_shift: Decimal | None = Field(default=None, ge=0, le=24)
    first_day_hours_missed: Decimal | None = Field(default=None, ge=0, le=24)
    shifts_missed: Decimal | None = Field(default=None, ge=0, le=1000)


class LostTimeOut(LostTimeIn):
    hours_lost: Decimal | None = None
    estimated_cost: Decimal | None = None
    # What the cost still needs under Rules, by key; empty once it is complete.
    rates_missing: list[str] = Field(default_factory=list)


async def _lost_time_out(db, incident) -> LostTimeOut:
    from app.models.config import EhsConfig
    from app.services import incident_cost
    entry = (incident.extra or {}).get("lost_time") or {}
    config = await db.get(EhsConfig, 1)
    rules = config.lost_time_rules if config else {}
    hours = incident_cost.hours_lost(entry)
    estimate = incident.cost if incident.cost is not None else incident_cost.estimate(
        incident_cost.rates(rules), hours, incident_cost.of_incident(incident))
    return LostTimeOut(
        **{k: entry.get(k) for k in incident_cost.INPUTS},
        hours_lost=hours, estimated_cost=estimate,
        rates_missing=incident_cost.missing_rates(rules))


@router.get("/{incident_id}/lost-time", response_model=LostTimeOut)
async def get_lost_time(incident_id: uuid.UUID, db: SessionDep, user: CanManageSettings):  # noqa: ARG001
    """★ UAT 19: HSE's three figures on a lost-time injury, the hours lost and
    the Estimated Incident Cost they make (services/incident_cost.py)."""
    return await _lost_time_out(db, await crud.get(db, incident_id))


@router.put("/{incident_id}/lost-time", response_model=LostTimeOut)
async def put_lost_time(
    incident_id: uuid.UUID, payload: LostTimeIn, db: SessionDep, user: CanManageSettings,  # noqa: ARG001
):
    """Hours a shift (A), hours missed on the first day (B), full shifts missed
    (C). Hours lost, B + A × C, is kept on the incident with them, so the
    dashboard's Lost time hours adds up the same figures this shows."""
    from app.services import incident_cost
    incident = await crud.get(db, incident_id)
    # ★ UAT 22: "when an incident is closed, make all the data in the form
    # read only" — the hours lost with the rest.
    crud.assert_open(incident, "its hours lost")
    if incident.injury_class != "lost_time":
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "Hours lost are recorded on a lost-time injury")
    entry = {k: (str(v) if v is not None else None) for k, v in payload.model_dump().items()}
    incident.extra = {**(incident.extra or {}), "lost_time": entry}
    incident.lost_time_hours = incident_cost.hours_lost(entry)
    await db.flush()
    return await _lost_time_out(db, incident)
