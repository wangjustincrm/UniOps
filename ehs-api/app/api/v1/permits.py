"""Work permits.

Three permissions, because three different people are involved and conflating
them would be the defect. Anyone may request one — the person who needs the
work done is usually not the person authorised to allow it. Issuing is a
distinct authority. Closing is done by whoever hands the area back, which in
practice is the issuer or their relief, so it rides on the issue key.

Every response reports the *computed* status, not the stored one. A permit that
ran out at 18:00 reads as expired at 18:01 whether or not the sweep has been
round, because "the board still says ACTIVE" is how a crew re-enters a space on
yesterday's authorisation.
"""
from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.api.v1.incidents import _user_id
from app.core.deps import SessionDep
from uniops_authz import has_permission

from app.core.permissions import CanIssuePermit, CanManageSettings, CanRequestPermit
from app.crud import permit as crud
from app.services import permit as rules
from app.services import permit_forms as forms

router = APIRouter()


class PermitTypeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    code: str
    name: str
    description: str | None
    precautions: list
    requires_gas_test: bool
    required_signatures: list
    max_duration_hours: int
    # All four gases, not oxygen alone (rules.ALL_GASES_REQUIRED_TYPES).
    requires_all_gases: bool = False


class PermitIn(BaseModel):
    type_id: uuid.UUID
    work_description: str = Field(min_length=1)
    location_id: uuid.UUID | None = None
    equipment_id: uuid.UUID | None = None
    # ★ Round 23: several machines; given, it replaces `equipment_id`.
    equipment_ids: list[uuid.UUID] | None = Field(default=None, max_length=30)
    jsa_id: uuid.UUID | None = None
    contractor_company: str | None = Field(default=None, max_length=200)
    valid_from: datetime | None = None
    valid_to: datetime | None = None
    # ★ Round 12, PMT-01.
    hazard_ids: list[uuid.UUID] = Field(default_factory=list, max_length=30)
    control_ids: list[uuid.UUID] = Field(default_factory=list, max_length=60)
    # ★ Round 20, HSE's paper forms. Confined space: the space's name. Group
    # LOTO: the master this one continues. (★ Round 21: no building number —
    # "some areas do not have one"; the permit number is the LOTO's number.)
    space_name: str | None = Field(default=None, max_length=200)
    master_permit_id: uuid.UUID | None = None


class PermitPatch(BaseModel):
    work_description: str | None = None
    location_id: uuid.UUID | None = None
    equipment_id: uuid.UUID | None = None
    equipment_ids: list[uuid.UUID] | None = Field(default=None, max_length=30)
    jsa_id: uuid.UUID | None = None
    contractor_company: str | None = Field(default=None, max_length=200)
    valid_from: datetime | None = None
    valid_to: datetime | None = None
    # {precaution_key: true}
    precautions_confirmed: dict | None = None
    hazard_ids: list[uuid.UUID] | None = Field(default=None, max_length=30)
    control_ids: list[uuid.UUID] | None = Field(default=None, max_length=60)


class GasReadingIn(BaseModel):
    # Nullable and assessed, not defaulted. "We did not measure it" and "it was
    # fine" must not produce the same verdict on a confined space.
    oxygen_pct: Decimal | None = Field(default=None, ge=0, le=100)
    lel_pct: Decimal | None = Field(default=None, ge=0, le=100)
    h2s_ppm: Decimal | None = Field(default=None, ge=0)
    co_ppm: Decimal | None = Field(default=None, ge=0)
    other_note: str | None = Field(default=None, max_length=200)
    instrument: str | None = Field(default=None, max_length=100)
    taken_at: datetime | None = None
    # ★ Round 20, HSE-CS001: the paper's Place column and the tester's initials.
    place: str | None = Field(default=None, pattern="^(near|before_vent|after_vent|subsequent)$")
    initials: str | None = Field(default=None, max_length=10)


class GasReadingOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    taken_at: datetime
    taken_by_name: str | None
    oxygen_pct: Decimal | None
    lel_pct: Decimal | None
    h2s_ppm: Decimal | None
    co_ppm: Decimal | None
    other_note: str | None
    instrument: str | None
    place: str | None = None
    initials: str | None = None
    is_acceptable: bool
    failed: list
    # Computed on read: a passing test goes stale, and a two-hour-old reading
    # does not describe the space now.
    is_fresh: bool = True


# The generic capacities, then the paper forms' roles (round 20).
CAPACITY_PATTERN = "^(" + "|".join(sorted(
    {"issuer", "receiver", "attendant", "gas_tester", "fire_watch"}
    | forms.CS_CAPACITIES | set(forms.LOTO_ROLES))) + ")$"


class SignatureIn(BaseModel):
    capacity: str = Field(pattern=CAPACITY_PATTERN)
    user_id: uuid.UUID | None = None
    person_name: str = Field(min_length=1, max_length=255)
    person_role: str | None = Field(default=None, max_length=150)
    external_company: str | None = Field(default=None, max_length=200)
    signature: str | None = None
    # ★ Round 21: a contractor named as a worker or rescuer on a confined space
    # permit has no training record here — the CS supervisor confirms having
    # seen it, and says what they saw.
    contractor_training_seen: bool = False
    contractor_training_note: str | None = Field(default=None, max_length=500)


class SignatureOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    phase: str
    capacity: str
    person_name: str
    person_role: str | None
    external_company: str | None
    signed_at: datetime
    user_id: uuid.UUID | None = None
    recorded_by_name: str | None = None
    replaced_at: datetime | None = None
    replaces_id: uuid.UUID | None = None
    contractor_training: dict | None = None


class ClosingIn(BaseModel):
    """★ HSE-CS001 page 3, "Confined Space Closing (Yes / No / N/A)", and the
    time work completed."""
    gas_alarm: str = Field(pattern="^(yes|no|na)$")
    gas_alarm_note: str | None = Field(default=None, max_length=1000)
    barriers_reinstalled: str = Field(pattern="^(yes|no|na)$")
    feeds_reconnected: str = Field(pattern="^(yes|no|na)$")
    loto_removed: str = Field(pattern="^(yes|no|na)$")
    crew_accounted: str = Field(pattern="^(yes|no|na)$")
    equipment_removed: str = Field(pattern="^(yes|no|na)$")
    work_completed_at: datetime


class CloseIn(BaseModel):
    closeout_note: str = Field(min_length=1)
    signature: SignatureIn
    # Required for a confined space permit raised on HSE's paper form.
    closing: ClosingIn | None = None


class SuspendIn(BaseModel):
    reason: str = Field(min_length=1, max_length=300)


class PermitOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    permit_no: str
    type_id: uuid.UUID | None
    type_label: str
    work_description: str
    location_id: uuid.UUID | None
    location_path: str | None
    department_name: str | None
    equipment_id: uuid.UUID | None
    # ★ Round 23: every machine named, in order, [{id, label}].
    equipment_items: list = Field(default_factory=list)
    jsa_id: uuid.UUID | None
    contractor_company: str | None
    # Who raised it, so the page offers the edit only to whoever may make it.
    requested_by: uuid.UUID | None = None
    requested_by_name: str | None
    valid_from: datetime | None
    valid_to: datetime | None
    precautions_confirmed: dict
    issued_at: datetime | None
    issued_by_name: str | None
    suspended_reason: str | None
    closed_at: datetime | None
    closed_by_name: str | None
    closeout_note: str | None
    qr_token: str | None
    hazard_items: list = Field(default_factory=list)
    control_items: list = Field(default_factory=list)
    # ★ Round 20: HSE's paper forms (permit_forms).
    details: dict = Field(default_factory=dict)
    master_permit_id: uuid.UUID | None = None
    # Confined space: who is inside now, from the entrants log.
    inside_now: list[str] = Field(default_factory=list)
    # Group LOTO: how many authorized workers are signed on, and so whether
    # the LOTO is valid — ★ "If no one is signed on, the LOTO is not valid."
    signed_on: int | None = None
    loto_valid: bool | None = None

    # What it actually is now, versus what the row last said. The stored value
    # is deliberately not exposed — nobody should be reading it.
    status: str
    blockers: list[str] = []


async def _out(db, permit, *, with_blockers: bool = False) -> PermitOut:
    item = PermitOut.model_validate(permit)
    item.status = crud.effective(permit)
    form = forms.form_of(permit.details)
    if form == forms.FORM_CS:
        from app.crud import permit_forms as paper
        item.inside_now = [e.person_name for e in await paper.inside_now(db, permit.id)]
    elif form == forms.FORM_LOTO:
        from app.crud import permit_forms as paper
        item.signed_on = len(await paper.active_workers(db, permit.id))
        item.loto_valid = item.status == "issued" and item.signed_on > 0
    if with_blockers and item.status in ("draft", "suspended"):
        item.blockers = await crud.blockers(db, permit)
    return item


def _type_out(permit_type) -> PermitTypeOut:
    item = PermitTypeOut.model_validate(permit_type)
    item.requires_all_gases = rules.requires_all_gases(permit_type.code)
    return item


class PrecautionIn(BaseModel):
    # Kept for an item that already exists, so what permits ticked stays tied
    # to it; left out for a new one, which is given a key.
    key: str | None = Field(default=None, max_length=60)
    label: str = Field(min_length=2, max_length=200)
    help: str | None = Field(default=None, max_length=400)


class PrecautionsIn(BaseModel):
    precautions: list[PrecautionIn] = Field(min_length=1, max_length=40)


@router.put("/permit-types/{type_id}/precautions", response_model=PermitTypeOut)
async def set_precautions(
    type_id: uuid.UUID, payload: PrecautionsIn, db: SessionDep, user: CanManageSettings,  # noqa: ARG001
):
    """What has to be confirmed before a permit of this type is issued.

    Round 7 (answer box): "on permits, in the before work starts section,
    create a list to select the items to be confirmed before the permit can be
    raised. allow this list to be modified in the settings section." Applies to
    permits not yet issued; one already issued keeps the wording it was issued
    against (crud.issue).
    """
    import re
    permit_type = await crud.get_type(db, type_id)
    # ★ Review (uniops-8b): a key is kept only while its wording is. A draft
    # that ticked "Isolate the pump" would otherwise count as having confirmed
    # whatever HSE reworded it to; reworded, it is a new check, and the old
    # key is not reused for anything. (The help text is guidance, not what
    # is confirmed: changing it keeps the key.)
    was = {i.get("key"): (i.get("label") or "").strip() for i in (permit_type.precautions or [])}
    kept = {p.key for p in payload.precautions if p.key and was.get(p.key) == p.label.strip()}
    items, used = [], set()
    for p in payload.precautions:
        if p.key in kept and p.key not in used:
            key = p.key
        else:
            # A new check, or a reworded one: a key no check has had before.
            # Reserving only the last list's keys was not enough — reworded
            # once, an old key was free again next time, and a draft still
            # ticking it would count for whatever took it.
            slug = re.sub(r"[^a-z0-9]+", "_", p.label.lower()).strip("_")[:32] or "item"
            key = f"{slug}_{uuid.uuid4().hex[:6]}"
        used.add(key)
        item = {"key": key, "label": p.label.strip()}
        if p.help and p.help.strip():
            item["help"] = p.help.strip()
        items.append(item)
    permit_type.precautions = items
    await db.flush()
    return _type_out(permit_type)


@router.get("/permit-types", response_model=list[PermitTypeOut])
async def list_types(db: SessionDep, user: CanRequestPermit):  # noqa: ARG001
    return [_type_out(t) for t in await crud.list_types(db)]


async def _may_browse(db, payload: dict) -> bool:
    """Whether this caller may see permits other than their own."""
    return await has_permission(db, _user_id(payload), payload.get("role", ""),
                                "ehs.permit.read")


async def _editable(db, payload: dict, permit) -> None:
    """Whoever raised the permit, or whoever may issue permits.

    ★ The edit had no check of its own, so anybody who may request permits
    could change the times or the precautions on somebody else's. Gating it on
    `_readable` (b16710ed) was a read gate on a write: `ehs.permit.read` is
    held by the auditor and the JHSC, who are there to look. Raised in review
    by uniops-55 — the same shape as the session PATCH in round 5.
    """
    if permit.requested_by == _user_id(payload):
        return
    if await has_permission(db, _user_id(payload), payload.get("role", ""), "ehs.permit.issue"):
        return
    raise HTTPException(
        status.HTTP_403_FORBIDDEN,
        "Only whoever raised this permit, or somebody who issues permits, can change it")


async def _readable(db, payload: dict, permit) -> None:
    """The same rule `get_permit` applies, for the parts of a permit.

    ★ A permit's gas readings and signatures were guarded by `ehs.permit.read`
    while the permit itself is guarded by `ehs.permit.request` and narrowed to
    your own. So somebody who raised a permit could open it and sign it, and
    then be refused the list that shows their signature — which on screen is
    indistinguishable from the signature not having saved, and is what the
    third acceptance round reported: "signatures are not saved when worker is
    logged in but show when supervisor is logged in". They had saved. The
    signature list came back 403 and the screen had nothing to draw.

    The sub-resources are part of the document, so they follow the document.
    """
    if not await _may_open(db, payload, permit):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "You can only open permits you raised, are named on, or that are live")


async def _may_open(db, payload: dict, permit) -> bool:
    """Who may open a permit (UAT 20).

    ★ ENG-F601.01: "All Authorized Workers of LOTO for this job, must be signed
    on to this form." A worker signs themself on, so a worker must be able to
    open a LOTO raised by somebody else — and an entrant, a rescuer or the
    attendant must be able to read the confined space permit they are named
    on. A live permit is what hangs on the board by the job on paper, and its
    QR code leads to it, so any employee may read one; a draft stays with the
    person who raised it, the people named on it, and the register's readers.
    Reading only: changing a permit keeps its own rule (`_editable`).
    """
    me = _user_id(payload)
    if permit.requested_by == me or await _may_browse(db, payload):
        return True
    if crud.effective(permit) in ("issued", "suspended"):
        return True
    from app.models.permit import LotoWorker, PermitEntry, PermitSignature
    for model in (PermitSignature, PermitEntry, LotoWorker):
        named = (await db.execute(select(model.id).where(
            model.permit_id == permit.id, model.user_id == me).limit(1))).first()
        if named:
            return True
    return False


@router.get("/permits", response_model=list[PermitOut])
async def list_permits(
    db: SessionDep, user: CanRequestPermit,
    status_in: list[str] | None = Query(default=None, alias="status"),
    location_id: uuid.UUID | None = None,
    mine: bool = Query(default=False, description="Only the ones I asked for"),
    live: bool = Query(default=False, description="Only what is valid right now"),
):
    """The permits this caller may see.

    Gated on requesting rather than reading, and narrowed to your own when you
    hold only the first. Every role can raise a permit — the person who needs a
    tank cleaned is not the person authorised to allow entry — but reading the
    register is narrower, so the list refused outright and somebody who had
    just raised one was shown nothing. It looked exactly like the permit had
    not saved, which is what the second acceptance round reported: "it does not
    save once the raise it button is pressed." It had saved. They could not see
    it. The same rule the incident register already follows.
    """
    only_mine = mine or not await _may_browse(db, user)
    rows = await crud.list_permits(
        db, status_in=status_in, location_id=location_id,
        requester_id=_user_id(user) if only_mine else None, active_now=live)
    return [await _out(db, p) for p in rows]


@router.post("/permits", response_model=PermitOut, status_code=status.HTTP_201_CREATED)
async def create_permit(payload: PermitIn, db: SessionDep, user: CanRequestPermit):
    permit = await crud.create_permit(
        db, payload.model_dump(), requester_id=_user_id(user))
    return await _out(db, permit, with_blockers=True)


@router.get("/permits/{permit_id}", response_model=PermitOut)
async def get_permit(permit_id: uuid.UUID, db: SessionDep, user: CanRequestPermit):
    """One permit. Your own always; anyone else's needs the register."""
    permit = await crud.get_permit(db, permit_id)
    await _readable(db, user, permit)
    return await _out(db, permit, with_blockers=True)


@router.patch("/permits/{permit_id}", response_model=PermitOut)
async def update_permit(
    permit_id: uuid.UUID, payload: PermitPatch, db: SessionDep, user: CanRequestPermit,
):
    permit = await crud.get_permit(db, permit_id)
    await _editable(db, user, permit)
    updated = await crud.update_permit(db, permit, payload.model_dump(exclude_unset=True),
                                       user_id=_user_id(user))
    return await _out(db, updated, with_blockers=True)


@router.get("/permits/{permit_id}/gas", response_model=list[GasReadingOut])
async def list_readings(permit_id: uuid.UUID, db: SessionDep, user: CanRequestPermit):
    await _readable(db, user, await crud.get_permit(db, permit_id))
    out = []
    for row in await crud.readings_for(db, permit_id):
        item = GasReadingOut.model_validate(row)
        item.is_fresh = rules.reading_is_fresh(row.taken_at)
        out.append(item)
    return out


@router.post("/permits/{permit_id}/gas", response_model=GasReadingOut,
             status_code=status.HTTP_201_CREATED)
async def record_reading(
    permit_id: uuid.UUID, payload: GasReadingIn, db: SessionDep, user: CanRequestPermit,
):
    """Log an atmospheric test. The verdict is computed from the standard's
    limits — a failing test on a live permit suspends it immediately."""
    permit = await crud.get_permit(db, permit_id)
    # ★ Like the edit, this had no check of its own: anybody who may request
    # permits could log a test on somebody else's — a failing one stops live
    # work, a passing one clears it.
    await _editable(db, user, permit)
    row = await crud.record_reading(
        db, permit, payload.model_dump(), user_id=_user_id(user))
    item = GasReadingOut.model_validate(row)
    item.is_fresh = rules.reading_is_fresh(row.taken_at)
    return item


@router.get("/permits/{permit_id}/signatures", response_model=list[SignatureOut])
async def list_signatures(permit_id: uuid.UUID, db: SessionDep, user: CanRequestPermit):
    await _readable(db, user, await crud.get_permit(db, permit_id))
    return await crud.signatures_for(db, permit_id)


@router.post("/permits/{permit_id}/signatures", response_model=SignatureOut,
             status_code=status.HTTP_201_CREATED)
async def add_signature(
    permit_id: uuid.UUID, payload: SignatureIn, db: SessionDep, user: CanRequestPermit,
):
    """Sign in one of the capacities the permit type requires, on a permit
    being prepared — the window the screen offers it in."""
    permit = await crud.get_permit(db, permit_id)
    await _editable(db, user, permit)
    if crud.effective(permit) not in ("draft", "suspended"):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"{permit.permit_no} is {crud.effective(permit)}: it can no longer be signed")
    from app.crud import permit_forms as paper
    data = payload.model_dump()
    await paper.check_roster_add(db, permit, data, recorder=_user_id(user))
    return await crud.sign(db, permit, data, phase="issue", recorded_by=_user_id(user))


@router.post("/permits/{permit_id}/issue", response_model=PermitOut)
async def issue_permit(permit_id: uuid.UUID, db: SessionDep, user: CanIssuePermit):
    """Authorise the work. Refuses with the whole list of what is missing."""
    permit = await crud.get_permit(db, permit_id)
    issued = await crud.issue(db, permit, user_id=_user_id(user))
    return await _out(db, issued)


@router.post("/permits/{permit_id}/suspend", response_model=PermitOut)
async def suspend_permit(
    permit_id: uuid.UUID, payload: SuspendIn, db: SessionDep, user: CanIssuePermit,  # noqa: ARG001
):
    permit = await crud.get_permit(db, permit_id)
    return await _out(db, await crud.suspend(db, permit, reason=payload.reason),
                      with_blockers=True)


@router.post("/permits/{permit_id}/close", response_model=PermitOut)
async def close_permit(
    permit_id: uuid.UUID, payload: CloseIn, db: SessionDep, user: CanIssuePermit,
):
    """Hand the area back. Needs a signature attesting everyone is out."""
    permit = await crud.get_permit(db, permit_id)
    closed = await crud.close(
        db, permit, user_id=_user_id(user), note=payload.closeout_note,
        signature=payload.signature.model_dump(),
        closing=payload.closing.model_dump(mode="json") if payload.closing else None)
    return await _out(db, closed)
