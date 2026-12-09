"""HSE's paper permits on screen (round 20): the confined space entry permit
HSE-CS001 and the group LOTO permit ENG-F600.01 with its sign on/off sheet
ENG-F601.01.

The permit itself, its gas readings, its signatures, issue and close stay in
permits.py; this router carries what the paper adds — its boxes, the people
picker limited to certified staff, the entrants log, the isolation table and
the authorized worker sign on/off. Every read and write follows the permit's
own access rule (permits._readable / permits._editable).
"""
from __future__ import annotations

import uuid
from datetime import date, datetime

from fastapi import APIRouter, HTTPException, Path, Query, status
from pydantic import BaseModel, ConfigDict, Field

from app.api.v1.incidents import _user_id
from app.api.v1.permits import _editable, _readable
from app.core.deps import SessionDep
from app.core.permissions import CanRequestPermit
from app.crud import permit as crud
from app.crud import permit_forms as paper
from app.services import permit_forms as forms

router = APIRouter()


def _items(pairs) -> list[dict]:
    return [{"key": k, "label": v} for k, v in pairs]


@router.get("/permit-forms")
async def paper_form_lists(user: CanRequestPermit):  # noqa: ARG001
    """The paper's boxes, in its order and wording — one definition, read by
    the screen and the printout alike."""
    return {
        "cs": {
            "ventilation": _items(forms.VENTILATION.items()),
            "gas_places": _items(forms.GAS_PLACES.items()),
            "training_checks": _items(forms.TRAINING_CHECKS),
            "risk_items": _items(forms.RISK_ITEMS),
            "hazards": _items(forms.HAZARDS),
            "ppe": _items(forms.PPE),
            "rescue_method": _items(forms.RESCUE_METHOD),
            "attendant_requirement": _items(forms.ATTENDANT_REQUIREMENT),
            "entrant_comm": _items(forms.ENTRANT_COMM),
            "entry_watch": _items(forms.ENTRY_WATCH),
            "backup_comm": _items(forms.BACKUP_COMM),
            # ★ Round 21: in HSE's sign-off order, the pre-entry gas tester
            # in its place among them.
            "roles": [{"key": k, "label": forms.cs_role_label(k),
                       "min": forms.ROSTER_ROLES[k][1] if k in forms.ROSTER_ROLES else 1,
                       "max": forms.ROSTER_ROLES[k][2] if k in forms.ROSTER_ROLES else 1,
                       "certs": [forms.CERTS[c].label for c in forms.certs_for_cs_role(k)],
                       "contractor": k in forms.CONTRACTOR_ROLES,
                       "replaceable": k in forms.REPLACEABLE_ROLES}
                      for k in forms.SIGNOFF_ORDER],
            "gas_tester_certs": [forms.CERTS[c].label
                                 for c in forms.certs_for_cs_role(forms.GAS_TESTER)],
            # ★ Round 22: `no_ok` — questions 2 and 3 may be answered No.
            "closing_checks": [{"key": k, "label": v, "no_ok": k in forms.CLOSING_NO_ACCEPTED}
                               for k, v in forms.CLOSING_CHECKS],
        },
        "loto": {
            "roles": [{"key": k, "label": v,
                       "certs": [forms.CERTS[c].label for c in forms.certs_for_loto_role(k)]}
                      for k, v in forms.LOTO_ROLES.items()],
        },
    }


# ── The people picker ────────────────────────────────────────────────────────

class CertOut(BaseModel):
    key: str
    label: str
    valid: bool
    found_as: str | None = None
    expires_on: date | None = None


class StaffOut(BaseModel):
    user_id: uuid.UUID
    full_name: str
    department_name: str | None = None
    certs: list[CertOut]


def _needs(form: str, capacity: str) -> list[str]:
    if form == "cs":
        if capacity not in forms.CS_CAPACITIES:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Unknown role")
        return forms.certs_for_cs_role(capacity)
    if capacity not in forms.LOTO_ROLES and capacity != "worker":
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Unknown role")
    return forms.certs_for_loto_role(capacity)


@router.get("/permit-staff", response_model=list[StaffOut])
async def certified_staff(
    db: SessionDep, user: CanRequestPermit,  # noqa: ARG001
    form: str = Query(pattern="^(cs|loto)$"),
    capacity: str = Query(max_length=30),
    search: str | None = Query(default=None, max_length=100),
):
    """★ HSE: "Staff picker limited to certified people." Only employees whose
    certificates for this role are valid today are offered."""
    need = _needs(form, capacity)
    return [
        StaffOut(user_id=u.id, full_name=u.full_name, department_name=dept,
                 certs=[CertOut(**vars(held.certs[k])) for k in need])
        for u, dept, held in await paper.certified_people(db, need, search=search)
    ]


# ── One read for the screen and the printout ────────────────────────────────

class RosterOut(BaseModel):
    id: uuid.UUID
    capacity: str
    user_id: uuid.UUID | None
    person_name: str
    signature: str | None
    signed_at: datetime
    recorded_by_name: str | None
    # ★ Round 21: a contractor (no account) and what the CS supervisor saw.
    external_company: str | None = None
    contractor_training: dict | None = None
    # ★ Round 21: a rescuer who left, and the one who took their place.
    replaced_at: datetime | None = None
    replaces_id: uuid.UUID | None = None
    # Each certificate the role needs, and whether it is valid today — the
    # training verification checklist with the evidence beside it.
    certs: list[CertOut] = Field(default_factory=list)


class EntryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    user_id: uuid.UUID | None
    person_name: str
    lock_applied: bool
    time_in: datetime
    time_out: datetime | None
    recorded_by_name: str | None
    out_recorded_by_name: str | None


class PointOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    seq: int
    device: str
    isolation_position: str | None
    lock_no: str | None
    completed_initials: str | None
    completed_at: datetime | None
    completed_by_name: str | None
    # ★ Round 22: so the screen does not offer Verify to whoever completed it.
    completed_by_id: uuid.UUID | None = None
    verified_initials: str | None
    verified_at: datetime | None
    verified_by_name: str | None
    removed_initials: str | None
    removed_at: datetime | None
    removed_by_name: str | None


class LotoWorkerOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    user_id: uuid.UUID | None
    person_name: str
    sign_on_signature: str
    signed_on_at: datetime
    lock_no: str | None
    verified_initials: str
    sign_off_signature: str | None
    signed_off_at: datetime | None
    recorded_by_name: str | None


class LinkOut(BaseModel):
    id: uuid.UUID
    permit_no: str
    status: str


class PaperOut(BaseModel):
    form: str | None
    roster: list[RosterOut]
    entries: list[EntryOut] = Field(default_factory=list)
    points: list[PointOut] = Field(default_factory=list)
    workers: list[LotoWorkerOut] = Field(default_factory=list)
    master: LinkOut | None = None
    continuations: list[LinkOut] = Field(default_factory=list)


def _link(p) -> LinkOut:
    return LinkOut(id=p.id, permit_no=p.permit_no, status=crud.effective(p))


@router.get("/permits/{permit_id}/paper", response_model=PaperOut)
async def paper_view(permit_id: uuid.UUID, db: SessionDep, user: CanRequestPermit):
    permit = await crud.get_permit(db, permit_id)
    await _readable(db, user, permit)
    form = forms.form_of(permit.details)
    sigs = await paper.roster(db, permit.id, with_left=True)
    standing = await paper.certificates(db, [s.user_id for s in sigs if s.user_id])
    needs = forms.certs_for_cs_role if form == forms.FORM_CS else forms.certs_for_loto_role
    roster = []
    for s in sigs:
        held = standing.get(s.user_id) if s.user_id else None
        certs = ([CertOut(**vars(held.certs[k])) for k in needs(s.capacity)]
                 if held and form else [])
        roster.append(RosterOut(
            id=s.id, capacity=s.capacity, user_id=s.user_id, person_name=s.person_name,
            signature=s.signature, signed_at=s.signed_at, recorded_by_name=s.recorded_by_name,
            certs=certs, external_company=s.external_company,
            contractor_training=s.contractor_training, replaced_at=s.replaced_at,
            replaces_id=s.replaces_id))
    out = PaperOut(form=form, roster=roster)
    if form == forms.FORM_CS:
        out.entries = [EntryOut.model_validate(e) for e in await paper.entries(db, permit.id)]
    elif form == forms.FORM_LOTO:
        out.points = [PointOut.model_validate(p) for p in await paper.points(db, permit.id)]
        out.workers = [LotoWorkerOut.model_validate(w)
                       for w in await paper.loto_workers(db, permit.id)]
        master = await db.get(type(permit), permit.master_permit_id) if permit.master_permit_id else None
        series = await paper.continuations(db, (master or permit).id)
        out.master = _link(master) if master else None
        out.continuations = [_link(p) for p in series] if master is None else []
    return out


# ── The paper's boxes ────────────────────────────────────────────────────────

YNA = "^(yes|na)$"


class RescueMethodIn(BaseModel):
    non_entry_retrieval: str | None = Field(default=None, pattern=YNA)
    rescue_staff_onsite: str | None = Field(default=None, pattern=YNA)


class AttendantRequirementIn(BaseModel):
    trained_non_entry: str | None = Field(default=None, pattern=YNA)
    summon_rescue: str | None = Field(default=None, pattern=YNA)


def _keys(pairs) -> str:
    return "^(" + "|".join(k for k, _ in pairs) + ")$"


Text200 = Field(default=None, max_length=200)


class CsDetailsIn(BaseModel):
    """HSE-CS001 pages 1 and 2. Only the boxes given are changed."""
    space_name: str | None = Text200
    ventilation: str | None = Field(default=None, pattern="^(mechanical|natural)$")
    periodic_detection: bool | None = None
    detection_interval_min: int | None = Field(default=None, ge=1, le=1440)
    entrant_wears_detector: bool | None = None
    calibration_days: int | None = Field(default=None, ge=-3650, le=3650)
    oxygen_monitor_no: str | None = Field(default=None, max_length=30)
    training: dict[str, bool] | None = None
    risk_items: list[str] | None = None
    risk_other: str | None = Field(default=None, max_length=1000)
    hazards: list[str] | None = None
    hazards_other: str | None = Field(default=None, max_length=1000)
    ppe: list[str] | None = None
    ppe_other: str | None = Field(default=None, max_length=1000)
    rescue_method: RescueMethodIn | None = None
    attendant_requirement: AttendantRequirementIn | None = None
    entrant_comm: list[str] | None = None
    entrant_comm_other: str | None = Text200
    entry_watch: list[str] | None = None
    entry_watch_other: str | None = Text200
    backup_comm: list[str] | None = None
    backup_comm_other: str | None = Text200
    # ★ HSE: "Rescue plan per permit" — the standard plan (page 4) is printed
    # on every permit; this is what is particular to this space.
    rescue_plan_notes: str | None = Field(default=None, max_length=4000)


_CS_LISTS = {
    "risk_items": forms.RISK_ITEMS, "hazards": forms.HAZARDS, "ppe": forms.PPE,
    "entrant_comm": forms.ENTRANT_COMM, "entry_watch": forms.ENTRY_WATCH,
    "backup_comm": forms.BACKUP_COMM, "training": forms.TRAINING_CHECKS,
}


class LotoDetailsIn(BaseModel):
    """The group LOTO has no flat boxes of its own any more: ★ round 21, HSE
    removed the building number ("some areas do not have one")."""


@router.put("/permits/{permit_id}/details")
async def update_details(permit_id: uuid.UUID, payload: dict, db: SessionDep,
                         user: CanRequestPermit):
    permit = await crud.get_permit(db, permit_id)
    await _editable(db, user, permit)
    form = forms.form_of(permit.details)
    model = CsDetailsIn if form == forms.FORM_CS else LotoDetailsIn
    try:
        parsed = model.model_validate(payload)
    except Exception as exc:  # pydantic.ValidationError
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from None
    fields = parsed.model_dump(exclude_unset=True, mode="json")
    if form == forms.FORM_CS:
        for key, pairs in _CS_LISTS.items():
            value = fields.get(key)
            allowed = {k for k, _ in pairs}
            if value is None:
                continue
            bad = [v for v in (value if isinstance(value, list) else value.keys())
                   if v not in allowed]
            if bad:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                                    f"Not a box on the paper under {key}: {', '.join(bad)}")
        for group in ("rescue_method", "attendant_requirement"):
            if group in fields:
                fields[group] = {**((permit.details or {}).get(group) or {}),
                                 **{k: v for k, v in fields[group].items() if v is not None}}
    updated = await paper.update_details(db, permit, fields)
    from app.api.v1.permits import _out
    return await _out(db, updated, with_blockers=True)


@router.delete("/permits/{permit_id}/signatures/{signature_id}", status_code=204)
async def remove_signature(permit_id: uuid.UUID, signature_id: uuid.UUID, db: SessionDep,
                           user: CanRequestPermit):
    """Take a name off the roster while the permit is being prepared — the
    wrong person picked, or somebody who will not be there."""
    from app.models.permit import PermitSignature
    permit = await crud.get_permit(db, permit_id)
    await _editable(db, user, permit)
    if crud.effective(permit) not in ("draft", "suspended"):
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"{permit.permit_no} is {crud.effective(permit)}: its signatures "
                            "are part of the record now")
    row = await db.get(PermitSignature, signature_id)
    if row is None or row.permit_id != permit.id or row.phase != "issue":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such signature on this permit")
    await db.delete(row)
    await db.flush()


@router.post("/permits/{permit_id}/signatures/{signature_id}/replace",
             response_model=RosterOut, status_code=201)
async def replace_rescuer(permit_id: uuid.UUID, signature_id: uuid.UUID, payload: dict,
                          db: SessionDep, user: CanRequestPermit):
    """★ Round 21, HSE: a rescuer "may leave when another one comes and takes
    his place" — allowed while the permit is live. The newcomer is named,
    checked and signs as any rescuer does; the one who left keeps their line
    with the time they left."""
    from app.api.v1.permits import SignatureIn
    permit = await crud.get_permit(db, permit_id)
    await _editable(db, user, permit)
    try:
        parsed = SignatureIn.model_validate({"capacity": "rescuer", **payload})
    except Exception as exc:  # pydantic.ValidationError
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from None
    row = await paper.replace_rescuer(db, permit, signature_id, parsed.model_dump(),
                                      recorder=_user_id(user))
    await db.refresh(row)
    return RosterOut(id=row.id, capacity=row.capacity, user_id=row.user_id,
                     person_name=row.person_name, signature=row.signature,
                     signed_at=row.signed_at, recorded_by_name=row.recorded_by_name,
                     external_company=row.external_company,
                     contractor_training=row.contractor_training, replaces_id=row.replaces_id)


# ── Confined space entrants log ──────────────────────────────────────────────

class EntryIn(BaseModel):
    # The worker, by who they are or by their line on the roster — a
    # contractor (round 21) has no account, only a line.
    user_id: uuid.UUID | None = None
    signature_id: uuid.UUID | None = None
    lock_applied: bool
    at: datetime | None = None


class ExitIn(BaseModel):
    at: datetime | None = None


@router.post("/permits/{permit_id}/entries", response_model=EntryOut, status_code=201)
async def record_entry(permit_id: uuid.UUID, payload: EntryIn, db: SessionDep,
                       user: CanRequestPermit):
    permit = await crud.get_permit(db, permit_id)
    await _editable(db, user, permit)
    if payload.user_id is None and payload.signature_id is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Say who is going in.")
    return await paper.enter(db, permit, user_id=payload.user_id,
                             signature_id=payload.signature_id,
                             lock_applied=payload.lock_applied, at=payload.at,
                             recorder=_user_id(user))


@router.post("/permits/{permit_id}/entries/{entry_id}/out", response_model=EntryOut)
async def record_exit(permit_id: uuid.UUID, entry_id: uuid.UUID, payload: ExitIn,
                      db: SessionDep, user: CanRequestPermit):
    permit = await crud.get_permit(db, permit_id)
    await _editable(db, user, permit)
    return await paper.leave(db, permit, entry_id, at=payload.at, recorder=_user_id(user))


# ── Group LOTO isolation points ──────────────────────────────────────────────

class PointIn(BaseModel):
    device: str = Field(min_length=1, max_length=200)
    isolation_position: str | None = Field(default=None, max_length=100)
    lock_no: str | None = Field(default=None, max_length=40)


class PointPatch(BaseModel):
    device: str | None = Field(default=None, min_length=1, max_length=200)
    isolation_position: str | None = Field(default=None, max_length=100)
    lock_no: str | None = Field(default=None, max_length=40)


class InitialsIn(BaseModel):
    initials: str = Field(min_length=1, max_length=10)


@router.post("/permits/{permit_id}/loto-points", response_model=PointOut, status_code=201)
async def add_point(permit_id: uuid.UUID, payload: PointIn, db: SessionDep,
                    user: CanRequestPermit):
    permit = await crud.get_permit(db, permit_id)
    await _editable(db, user, permit)
    return await paper.add_point(db, permit, payload.model_dump())


@router.patch("/permits/{permit_id}/loto-points/{point_id}", response_model=PointOut)
async def edit_point(permit_id: uuid.UUID, point_id: uuid.UUID, payload: PointPatch,
                     db: SessionDep, user: CanRequestPermit):
    permit = await crud.get_permit(db, permit_id)
    await _editable(db, user, permit)
    return await paper.edit_point(db, permit, point_id, payload.model_dump(exclude_unset=True))


@router.delete("/permits/{permit_id}/loto-points/{point_id}", status_code=204)
async def delete_point(permit_id: uuid.UUID, point_id: uuid.UUID, db: SessionDep,
                       user: CanRequestPermit):
    permit = await crud.get_permit(db, permit_id)
    await _editable(db, user, permit)
    await paper.delete_point(db, permit, point_id)


@router.post("/permits/{permit_id}/loto-points/{point_id}/{step}", response_model=PointOut)
async def mark_point(permit_id: uuid.UUID, point_id: uuid.UUID, payload: InitialsIn,
                     db: SessionDep, user: CanRequestPermit,
                     step: str = Path(pattern="^(completed|verified|removed)$")):
    permit = await crud.get_permit(db, permit_id)
    await _editable(db, user, permit)
    return await paper.mark_point(db, permit, point_id, step=step,
                                  initials=payload.initials, user_id=_user_id(user))


# ── Group LOTO authorized worker sign on/off ─────────────────────────────────

class SignOnIn(BaseModel):
    user_id: uuid.UUID
    signature: str = Field(min_length=1)
    lock_no: str = Field(min_length=1, max_length=40)
    # ★ "… walk the isolation and confirm that the LOTO provides full
    # protection and confirms this by signing verification."
    verified_initials: str = Field(min_length=1, max_length=10)


class SignOffIn(BaseModel):
    signature: str = Field(min_length=1)


async def _self_or_editable(db, user: dict, permit, person_id: uuid.UUID | None) -> None:
    """An authorized worker signs themself on and off; whoever runs the permit
    may record it for them on the shared tablet."""
    if person_id is not None and person_id == _user_id(user):
        return
    await _editable(db, user, permit)


@router.post("/permits/{permit_id}/loto-workers", response_model=LotoWorkerOut, status_code=201)
async def sign_on(permit_id: uuid.UUID, payload: SignOnIn, db: SessionDep,
                  user: CanRequestPermit):
    permit = await crud.get_permit(db, permit_id)
    await _self_or_editable(db, user, permit, payload.user_id)
    return await paper.sign_on(db, permit, payload.model_dump(), recorder=_user_id(user))


@router.post("/permits/{permit_id}/loto-workers/{worker_id}/sign-off", response_model=LotoWorkerOut)
async def sign_off(permit_id: uuid.UUID, worker_id: uuid.UUID, payload: SignOffIn,
                   db: SessionDep, user: CanRequestPermit):
    from app.models.permit import LotoWorker
    permit = await crud.get_permit(db, permit_id)
    row = await db.get(LotoWorker, worker_id)
    await _self_or_editable(db, user, permit, row.user_id if row else None)
    return await paper.sign_off(db, permit, worker_id, signature=payload.signature)


# ── ★ Round 22: LOTO log on / off from a phone, by the permit's QR code ─────
#
# HSE (c21-other): "have the workers scan the loto permit QR code from their
# mobile device and a log on or off form will be presented where they can
# easily sign onto and off the permit without having to navigate to the entire
# form … the logged in workers name, a green coloured log on and a blue
# coloured log off button, a signature field, and a save button. this
# information would be visible on the main form."
#
# The same sign on/off sheet (ENG-F601.01) as the permit's own screen — the
# rows land in LotoWorker and show there — for the signed-in worker only: the
# phone never names anybody else. The rules are the sheet's: log on only while
# the LOTO is live, with a valid LOTO certificate, a lock number and the
# verification initials; log off whenever signed on.

class LotoMeOut(BaseModel):
    permit_id: uuid.UUID
    permit_no: str
    status: str
    live: bool
    person_name: str | None
    has_loto_cert: bool
    # Why logging on would be refused, said before the worker signs.
    cannot_log_on: str | None = None
    signed_on: LotoWorkerOut | None = None
    workers_on: int
    # ★ Round 23: what is locked out, so the worker sees it is the right LOTO.
    work_description: str | None = None
    equipment: list[str] = Field(default_factory=list)


class LotoMeIn(BaseModel):
    action: str = Field(pattern="^(on|off)$")
    signature: str = Field(min_length=1)
    lock_no: str | None = Field(default=None, max_length=40)
    verified_initials: str | None = Field(default=None, max_length=10)


async def _loto_me(db, user: dict, permit) -> LotoMeOut:
    me = _user_id(user)
    state = crud.effective(permit)
    active = await paper.active_workers(db, permit.id)
    mine = next((w for w in active if w.user_id == me), None)
    held = (await paper.certificates(db, [me]))[me]
    has_cert = not held.missing([forms.CERT_LOTO.key])
    reason = None
    if mine is not None:
        reason = "You are signed on."
    elif state != "issued":
        reason = f"{permit.permit_no} is {state}: nobody signs on to it."
    elif not has_cert:
        reason = ("You have no valid Lockout/Tagout (LOTO) certificate, so you cannot sign on. "
                  "Speak to your supervisor or HSE.")
    return LotoMeOut(
        permit_id=permit.id, permit_no=permit.permit_no, status=state, live=state == "issued",
        person_name=await paper._name(db, me), has_loto_cert=has_cert, cannot_log_on=reason,
        signed_on=LotoWorkerOut.model_validate(mine) if mine else None,
        workers_on=len(active), work_description=permit.work_description,
        equipment=[str(i.get("label") or "") for i in (permit.equipment_items or [])
                   if isinstance(i, dict) and i.get("label")])


@router.get("/permits/{permit_id}/loto-me", response_model=LotoMeOut)
async def loto_me(permit_id: uuid.UUID, db: SessionDep, user: CanRequestPermit):
    permit = await crud.get_permit(db, permit_id)
    await _readable(db, user, permit)
    paper._require_loto(permit)
    return await _loto_me(db, user, permit)


@router.post("/permits/{permit_id}/loto-me", response_model=LotoMeOut)
async def loto_me_save(permit_id: uuid.UUID, payload: LotoMeIn, db: SessionDep,
                       user: CanRequestPermit):
    """Log the signed-in worker on or off. Nobody else is named from here."""
    permit = await crud.get_permit(db, permit_id)
    await _readable(db, user, permit)
    paper._require_loto(permit)
    me = _user_id(user)
    if payload.action == "on":
        if not (payload.lock_no or "").strip():
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                                "Enter the number of the lock you put on.")
        if not (payload.verified_initials or "").strip():
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                                "Walk the isolation and initial the verification.")
        await paper.sign_on(db, permit, {
            "user_id": me, "signature": payload.signature, "lock_no": payload.lock_no,
            "verified_initials": payload.verified_initials}, recorder=me)
    else:
        mine = next((w for w in await paper.active_workers(db, permit.id) if w.user_id == me),
                    None)
        if mine is None:
            raise HTTPException(status.HTTP_409_CONFLICT,
                                f"You are not signed on to {permit.permit_no}.")
        await paper.sign_off(db, permit, mine.id, signature=payload.signature)
    return await _loto_me(db, user, permit)
