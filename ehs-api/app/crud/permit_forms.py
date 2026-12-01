"""The database side of HSE's paper permits (round 20).

Rules — what each box means and what is still missing — are in
app/services/permit_forms.py. This module reads certificates, keeps the
repeating rows (confined space entries, LOTO isolation points, LOTO authorized
worker sign on/off) and answers the questions the permit gate asks.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timezone

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.mirrors import Department, User
from app.models.permit import LotoPoint, LotoWorker, Permit, PermitEntry, PermitSignature
from app.models.training import Course, TrainingRecord, WorkerCertification
from app.services import permit_forms as forms
from app.services.day_range import plant_today


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def _name(db: AsyncSession, user_id: uuid.UUID | None) -> str | None:
    if user_id is None:
        return None
    return (await db.execute(select(User.full_name).where(User.id == user_id))).scalar()


def _effective(permit: Permit) -> str:
    from app.crud.permit import effective
    return effective(permit)


# ── Certificates ─────────────────────────────────────────────────────────────

@dataclass
class CertHeld:
    key: str
    label: str
    valid: bool = False
    # What the certificate is called in the record, and when it runs out —
    # shown beside the name so the CS supervisor sees why, not just "no".
    found_as: str | None = None
    expires_on: date | None = None


@dataclass
class PersonCerts:
    user_id: uuid.UUID
    certs: dict[str, CertHeld] = field(default_factory=dict)

    def missing(self, keys: list[str]) -> list[str]:
        return [forms.CERTS[k].label for k in keys if not self.certs[k].valid]


def _better(a: CertHeld, expires: date | None, valid: bool) -> bool:
    """Whether a newly found record beats the one held: valid first, then the
    later expiry (never expiring is latest)."""
    if valid != a.valid:
        return valid
    if a.found_as is None:
        return True
    if a.expires_on is None:
        return False
    return expires is None or expires > a.expires_on


async def certificates(
    db: AsyncSession, user_ids: list[uuid.UUID], *, today: date | None = None,
) -> dict[uuid.UUID, PersonCerts]:
    """Each person's standing against every certificate the paper permits ask for.

    Read from training records and worker certifications alike. A training
    record counts only when every name it carries is the certificate: the label
    it was recorded under and, when it is tied to a course, that course's name
    today. ★ On the live data a course coded "LOTO" was renamed "Good
    Manufacturing Processes (GMP)" while six records still read "Lockout
    Tagout" — those are NOT counted until HSE says which they are.
    """
    today = today or plant_today()
    out = {uid: PersonCerts(uid, {k: CertHeld(k, c.label) for k, c in forms.CERTS.items()})
           for uid in user_ids}
    if not user_ids:
        return out

    def offer(uid, names: list[str | None], expires: date | None, shown: str):
        held = out.get(uid)
        if held is None:
            return
        for key in forms.CERTS:
            if names and all(forms.name_meets(key, n) for n in names):
                valid = forms.cert_valid(expires, today)
                current = held.certs[key]
                if _better(current, expires, valid):
                    current.valid, current.found_as, current.expires_on = valid, shown, expires

    rows = (await db.execute(
        select(TrainingRecord.user_id, TrainingRecord.course_label, Course.name,
               TrainingRecord.expires_on)
        .outerjoin(Course, Course.id == TrainingRecord.course_id)
        .where(TrainingRecord.user_id.in_(user_ids)))).all()
    for uid, label, course_name, expires in rows:
        names = [label] + ([course_name] if course_name is not None else [])
        offer(uid, names, expires, label)
    certs = (await db.execute(
        select(WorkerCertification.user_id, WorkerCertification.cert_type_label,
               WorkerCertification.expires_on)
        .where(WorkerCertification.user_id.in_(user_ids)))).all()
    for uid, label, expires in certs:
        offer(uid, [label], expires, label)
    return out


async def certified_people(
    db: AsyncSession, need: list[str], *, search: str | None = None, limit: int = 50,
) -> list[tuple[User, str | None, PersonCerts]]:
    """★ HSE: "Staff picker limited to certified people." Active employees
    holding every certificate in `need`, valid today."""
    stmt = select(User).where(User.is_active.is_(True))
    if search and search.strip():
        stmt = stmt.where(User.full_name.ilike(f"%{search.strip()}%"))
    users = list((await db.execute(stmt.order_by(User.full_name))).scalars())
    standing = await certificates(db, [u.id for u in users])
    depts = {d.id: d.name for d in (await db.execute(select(Department))).scalars()}
    out = []
    for u in users:
        held = standing[u.id]
        if all(held.certs[k].valid for k in need):
            out.append((u, depts.get(u.department_id), held))
            if len(out) >= limit:
                break
    return out


async def require_certs(db: AsyncSession, user_id: uuid.UUID | None, need: list[str],
                        *, who: str, role_label: str) -> None:
    if user_id is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            f"{role_label} must be picked from the staff list — the certificate check "
            "needs the person's training record.")
    missing = (await certificates(db, [user_id]))[user_id].missing(need)
    if missing:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            f"{who} cannot be {role_label}: no valid certificate for " + ", ".join(missing) + ".")


# ── Roster (signatures in the paper's roles) ────────────────────────────────

async def roster(db: AsyncSession, permit_id: uuid.UUID) -> list[PermitSignature]:
    return list((await db.execute(
        select(PermitSignature).where(PermitSignature.permit_id == permit_id,
                                      PermitSignature.phase == "issue")
        .order_by(PermitSignature.signed_at))).scalars())


def _same_person(sig: PermitSignature, user_id, name: str) -> bool:
    if user_id is not None and sig.user_id is not None:
        return sig.user_id == user_id
    return sig.person_name.strip().lower() == (name or "").strip().lower()


async def check_roster_add(db: AsyncSession, permit: Permit, payload: dict) -> None:
    """What the paper and HSE refuse when somebody is added to a role."""
    form = forms.form_of(permit.details)
    capacity = payload["capacity"]
    user_id, name = payload.get("user_id"), payload["person_name"]
    if not payload.get("signature"):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            "Each name on the permit is signed for.")
    existing = await roster(db, permit.id)
    if form == forms.FORM_CS:
        if capacity not in forms.CS_CAPACITIES:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                                f"'{capacity}' is not a role on the confined space permit")
        label = (forms.ROSTER_ROLES[capacity][0] if capacity in forms.ROSTER_ROLES
                 else "the pre-entry gas tester")
        await require_certs(db, user_id, forms.certs_for_cs_role(capacity), who=name,
                            role_label=label)
        same_role = [s for s in existing if s.capacity == capacity]
        if any(_same_person(s, user_id, name) for s in same_role):
            raise HTTPException(status.HTTP_409_CONFLICT, f"{name} is already named as {label}.")
        most = forms.ROSTER_ROLES[capacity][2] if capacity in forms.ROSTER_ROLES else 1
        if most is not None and len(same_role) >= most:
            raise HTTPException(status.HTTP_409_CONFLICT,
                                f"The permit has room for {most} {label}"
                                f"{'s' if most > 1 else ''} and they are all named.")
        # ★ HSE: "An entrant cannot be the first aider." "Attendant never enters."
        clash = {"worker": ("first_aid", "attendant"), "first_aid": ("worker",),
                 "attendant": ("worker",)}.get(capacity, ())
        for other in clash:
            if any(_same_person(s, user_id, name) for s in existing if s.capacity == other):
                raise HTTPException(
                    status.HTTP_409_CONFLICT,
                    f"{name} is named as {forms.ROSTER_ROLES[other][0]} and cannot also be "
                    f"{label}: an entrant cannot be the first aid attendant, and the "
                    "attendant never enters.")
    elif form == forms.FORM_LOTO:
        if capacity not in forms.LOTO_ROLES:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                                f"'{capacity}' is not a name on the group LOTO permit")
        label = forms.LOTO_ROLES[capacity]
        await require_certs(db, user_id, forms.certs_for_loto_role(capacity), who=name,
                            role_label=label)
        if any(s.capacity == capacity for s in existing):
            raise HTTPException(status.HTTP_409_CONFLICT,
                                f"{label} is already signed. Remove it first to change it.")


async def roster_blockers(db: AsyncSession, permit: Permit) -> list[str]:
    form = forms.form_of(permit.details)
    sigs = await roster(db, permit.id)
    out: list[str] = []
    standing = await certificates(db, [s.user_id for s in sigs if s.user_id])
    if form == forms.FORM_CS:
        out += forms.cs_roster_problems([
            forms.RosterLine(s.capacity, str(s.user_id) if s.user_id else None,
                             s.person_name, bool(s.signature))
            for s in sigs if s.capacity in forms.ROSTER_ROLES])
        if not any(s.capacity == forms.GAS_TESTER for s in sigs):
            out.append("The pre-entry gas tester has not signed.")
        need_of = forms.certs_for_cs_role
        labels = {**{k: v[0] for k, v in forms.ROSTER_ROLES.items()},
                  forms.GAS_TESTER: "Gas tester"}
    else:
        for role, label in forms.LOTO_ROLES.items():
            if not any(s.capacity == role for s in sigs):
                out.append(f"{label}: not signed.")
        need_of = forms.certs_for_loto_role
        labels = dict(forms.LOTO_ROLES)
    # Re-checked here, not only when the name was added: a certificate can run
    # out between preparing the permit and making it live.
    for s in sigs:
        if s.capacity not in labels:
            continue
        if s.user_id is None:
            out.append(f"{s.person_name} ({labels[s.capacity]}) is not on the staff list, "
                       "so their certificates cannot be checked.")
            continue
        missing = standing[s.user_id].missing(need_of(s.capacity))
        if missing:
            out.append(f"{s.person_name} ({labels[s.capacity]}): no valid certificate for "
                       + ", ".join(missing) + ".")
    return out


# ── Confined space entries ───────────────────────────────────────────────────

async def entries(db: AsyncSession, permit_id: uuid.UUID) -> list[PermitEntry]:
    return list((await db.execute(
        select(PermitEntry).where(PermitEntry.permit_id == permit_id)
        .order_by(PermitEntry.time_in))).scalars())


async def inside_now(db: AsyncSession, permit_id: uuid.UUID) -> list[PermitEntry]:
    return [e for e in await entries(db, permit_id) if e.time_out is None]


def _when(at: datetime | None) -> datetime:
    now = _now()
    if at is None:
        return now
    if at.tzinfo is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "A time needs its time zone.")
    if at > now:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            "A time in or out cannot be in the future.")
    return at


async def enter(db: AsyncSession, permit: Permit, *, user_id: uuid.UUID, lock_applied: bool,
                at: datetime | None, recorder: uuid.UUID) -> PermitEntry:
    if forms.form_of(permit.details) != forms.FORM_CS:
        raise HTTPException(status.HTTP_409_CONFLICT, "Only a confined space permit logs entries")
    # ★ "No worker to enter space until permit completed and signed … Entry is
    # authorized only after all requirements of this permit are met."
    if _effective(permit) != "issued":
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"{permit.permit_no} is {_effective(permit)}: nobody may enter.")
    sigs = await roster(db, permit.id)
    workers = [s for s in sigs if s.capacity == "worker" and s.user_id == user_id]
    if not workers:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            "Only a worker named and signed on the permit may enter.")
    for s in sigs:
        if s.user_id == user_id and s.capacity in ("first_aid", "attendant"):
            raise HTTPException(status.HTTP_409_CONFLICT,
                                f"{s.person_name} is the {forms.ROSTER_ROLES[s.capacity][0]} "
                                "and does not enter the space.")
    if any(e.user_id == user_id for e in await inside_now(db, permit.id)):
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"{workers[0].person_name} is already inside.")
    await require_certs(db, user_id, forms.certs_for_cs_role("worker"),
                        who=workers[0].person_name, role_label="an entrant")
    row = PermitEntry(id=uuid.uuid4(), permit_id=permit.id, user_id=user_id,
                      person_name=workers[0].person_name, lock_applied=lock_applied,
                      time_in=_when(at), recorded_by_name=await _name(db, recorder))
    db.add(row)
    await db.flush()
    return row


async def leave(db: AsyncSession, permit: Permit, entry_id: uuid.UUID, *,
                at: datetime | None, recorder: uuid.UUID) -> PermitEntry:
    """Out is always allowed — whatever the permit's state, nothing may stand
    between somebody and getting out of the space being recorded."""
    row = await db.get(PermitEntry, entry_id)
    if row is None or row.permit_id != permit.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such entry on this permit")
    if row.time_out is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, f"{row.person_name} is already out.")
    when = _when(at)
    if when < row.time_in:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            "The time out is before the time in.")
    row.time_out = when
    row.out_recorded_by_name = await _name(db, recorder)
    await db.flush()
    return row


# ── LOTO isolation points ────────────────────────────────────────────────────

def _require_loto(permit: Permit) -> None:
    if forms.form_of(permit.details) != forms.FORM_LOTO:
        raise HTTPException(status.HTTP_409_CONFLICT, "Only a group LOTO permit has this")


def _not_finished(permit: Permit) -> None:
    if _effective(permit) in ("closed", "cancelled"):
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"{permit.permit_no} is {_effective(permit)}: it is part of the record now")


async def points(db: AsyncSession, permit_id: uuid.UUID) -> list[LotoPoint]:
    return list((await db.execute(
        select(LotoPoint).where(LotoPoint.permit_id == permit_id)
        .order_by(LotoPoint.seq))).scalars())


async def add_point(db: AsyncSession, permit: Permit, payload: dict) -> LotoPoint:
    _require_loto(permit)
    if _effective(permit) not in ("draft", "suspended"):
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "Isolation points are listed while the LOTO is being prepared. "
                            "For more, raise a continuation of this master document.")
    seq = ((await db.execute(select(func.max(LotoPoint.seq))
                             .where(LotoPoint.permit_id == permit.id))).scalar() or 0) + 1
    row = LotoPoint(id=uuid.uuid4(), permit_id=permit.id, seq=seq, device=payload["device"],
                    isolation_position=payload.get("isolation_position"),
                    lock_no=payload.get("lock_no"))
    db.add(row)
    await db.flush()
    return row


async def _point(db: AsyncSession, permit: Permit, point_id: uuid.UUID) -> LotoPoint:
    row = await db.get(LotoPoint, point_id)
    if row is None or row.permit_id != permit.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such isolation point on this permit")
    return row


async def edit_point(db: AsyncSession, permit: Permit, point_id: uuid.UUID, fields: dict) -> LotoPoint:
    _require_loto(permit)
    row = await _point(db, permit, point_id)
    if _effective(permit) not in ("draft", "suspended") or row.completed_initials:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "A point is changed only before its isolation is completed.")
    for key in ("device", "isolation_position", "lock_no"):
        if key in fields:
            setattr(row, key, fields[key])
    await db.flush()
    return row


async def delete_point(db: AsyncSession, permit: Permit, point_id: uuid.UUID) -> None:
    _require_loto(permit)
    row = await _point(db, permit, point_id)
    if _effective(permit) != "draft" or row.completed_initials:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "Only a point not yet isolated, on a LOTO being prepared, is removed "
                            "from the list.")
    await db.delete(row)
    await db.flush()
    # Renumbered, so "#" on screen and on paper stays 1, 2, 3 …
    for i, p in enumerate(await points(db, permit.id), start=1):
        p.seq = i
    await db.flush()


async def active_workers(db: AsyncSession, permit_id: uuid.UUID) -> list[LotoWorker]:
    return list((await db.execute(
        select(LotoWorker).where(LotoWorker.permit_id == permit_id,
                                 LotoWorker.signed_off_at.is_(None))
        .order_by(LotoWorker.signed_on_at))).scalars())


async def mark_point(db: AsyncSession, permit: Permit, point_id: uuid.UUID, *, step: str,
                     initials: str, user_id: uuid.UUID) -> LotoPoint:
    """Completed, verified or removed — each with the initials of whoever did it."""
    _require_loto(permit)
    _not_finished(permit)
    row = await _point(db, permit, point_id)
    initials = initials.strip()
    who = await _name(db, user_id)
    now = _now()
    if step == "completed":
        if row.completed_initials:
            raise HTTPException(status.HTTP_409_CONFLICT, f"Point {row.seq} is already completed.")
        if not row.lock_no:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                                f"Point {row.seq} has no lock number.")
        row.completed_initials, row.completed_at, row.completed_by_name = initials, now, who
    elif step == "verified":
        if not row.completed_initials:
            raise HTTPException(status.HTTP_409_CONFLICT,
                                f"Point {row.seq} is verified after its isolation is completed.")
        if row.verified_initials:
            raise HTTPException(status.HTTP_409_CONFLICT, f"Point {row.seq} is already verified.")
        row.verified_initials, row.verified_at, row.verified_by_name = initials, now, who
    elif step == "removed":
        if not row.completed_initials:
            raise HTTPException(status.HTTP_409_CONFLICT, f"Point {row.seq} was never isolated.")
        if row.removed_initials:
            raise HTTPException(status.HTTP_409_CONFLICT, f"Point {row.seq} is already removed.")
        # The locks come off only when nobody is working under them.
        on = await active_workers(db, permit.id)
        if on:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "Isolation is removed only after every authorized worker has signed off. "
                "Still signed on: " + ", ".join(w.person_name for w in on) + ".")
        # ★ ENG-F600.01: "Removal (Initial) (Reverse Order)".
        later = [p for p in await points(db, permit.id)
                 if p.seq > row.seq and p.completed_initials and not p.removed_initials]
        if later:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                f"Isolation is removed in reverse order: remove point "
                f"{max(p.seq for p in later)} before point {row.seq}.")
        row.removed_initials, row.removed_at, row.removed_by_name = initials, now, who
    else:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Unknown step")
    await db.flush()
    return row


# ── LOTO authorized workers ──────────────────────────────────────────────────

async def loto_workers(db: AsyncSession, permit_id: uuid.UUID) -> list[LotoWorker]:
    return list((await db.execute(
        select(LotoWorker).where(LotoWorker.permit_id == permit_id)
        .order_by(LotoWorker.signed_on_at))).scalars())


async def sign_on(db: AsyncSession, permit: Permit, payload: dict, *,
                  recorder: uuid.UUID) -> LotoWorker:
    _require_loto(permit)
    if _effective(permit) != "issued":
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"{permit.permit_no} is {_effective(permit)}: nobody signs on to it.")
    user_id = payload["user_id"]
    name = await _name(db, user_id)
    if name is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such person")
    await require_certs(db, user_id, [forms.CERT_LOTO.key], who=name,
                        role_label="an authorized worker")
    if any(w.user_id == user_id for w in await active_workers(db, permit.id)):
        raise HTTPException(status.HTTP_409_CONFLICT, f"{name} is already signed on.")
    row = LotoWorker(
        id=uuid.uuid4(), permit_id=permit.id, user_id=user_id, person_name=name,
        sign_on_signature=payload["signature"], signed_on_at=_now(),
        lock_no=payload["lock_no"].strip(), verified_initials=payload["verified_initials"].strip(),
        recorded_by_name=await _name(db, recorder))
    db.add(row)
    await db.flush()
    return row


async def sign_off(db: AsyncSession, permit: Permit, worker_id: uuid.UUID, *,
                   signature: str) -> LotoWorker:
    _require_loto(permit)
    row = await db.get(LotoWorker, worker_id)
    if row is None or row.permit_id != permit.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such sign-on on this permit")
    if row.signed_off_at is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, f"{row.person_name} has already signed off.")
    row.sign_off_signature, row.signed_off_at = signature, _now()
    await db.flush()
    return row


# ── The gate and the close ───────────────────────────────────────────────────

async def loto_point_problems(db: AsyncSession, permit: Permit) -> list[str]:
    rows = await points(db, permit.id)
    if not rows:
        return ["No isolation points listed."]
    out = []
    for p in rows:
        if not p.lock_no:
            out.append(f"Point {p.seq} ({p.device}): no lock number.")
        if not p.completed_initials:
            out.append(f"Point {p.seq} ({p.device}): isolation not completed.")
        elif not p.verified_initials:
            out.append(f"Point {p.seq} ({p.device}): isolation not verified.")
    return out


async def blockers(db: AsyncSession, permit: Permit) -> list[str]:
    """What the paper form still needs before the permit is issued."""
    form = forms.form_of(permit.details)
    if form == forms.FORM_CS:
        return forms.cs_detail_problems(permit.details) + await roster_blockers(db, permit)
    if form == forms.FORM_LOTO:
        out = []
        if not permit.document_no:
            out.append("No document number — enter the building number.")
        if permit.master_permit_id:
            master = await db.get(Permit, permit.master_permit_id)
            if master is None or _effective(master) in ("closed", "cancelled", "expired"):
                out.append("The master document is no longer open.")
        return out + await roster_blockers(db, permit) + await loto_point_problems(db, permit)
    return []


async def check_issuer(db: AsyncSession, permit: Permit, user_id: uuid.UUID) -> None:
    """★ HSE: "CS supervisor makes the permit live."""
    if forms.form_of(permit.details) != forms.FORM_CS:
        return
    sigs = await roster(db, permit.id)
    if not any(s.capacity == "cs_supervisor" and s.user_id == user_id for s in sigs):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Only the Confined Space Supervisor named and signed on this permit can make it live.")


async def check_close(db: AsyncSession, permit: Permit, *, signature: dict | None,
                      closing: dict | None) -> None:
    form = forms.form_of(permit.details)
    if form == forms.FORM_CS:
        inside = await inside_now(db, permit.id)
        if inside:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "Still inside the space: " + ", ".join(e.person_name for e in inside)
                + ". Record their time out before closing.")
        problems = forms.closing_problems(closing or {})
        if (closing or {}).get("gas_alarm") == "yes" and not (closing or {}).get("gas_alarm_note"):
            problems.append("The 4 gas alarm activated: say what happened.")
        if problems:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                                "This permit cannot be closed yet:\n• " + "\n• ".join(problems))
        # ★ "Confined Space Supervisor Signoff".
        sigs = await roster(db, permit.id)
        sup = [s for s in sigs if s.capacity == "cs_supervisor"]
        if not signature or signature.get("capacity") != "cs_supervisor" or not any(
                _same_person(s, signature.get("user_id"), signature.get("person_name", ""))
                for s in sup):
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "The close is signed off by a Confined Space Supervisor named on this permit.")
        details = dict(permit.details or {})
        details["closing"] = closing
        permit.details = details
    elif form == forms.FORM_LOTO:
        on = await active_workers(db, permit.id)
        if on:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "Still signed on: " + ", ".join(w.person_name for w in on)
                + ". Every authorized worker signs off before the LOTO is closed.")
        left = [p for p in await points(db, permit.id)
                if p.completed_initials and not p.removed_initials]
        if left:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "Isolation still applied at point " + ", ".join(str(p.seq) for p in left)
                + ". Remove it, in reverse order, before closing.")


# ── The paper's flat boxes ──────────────────────────────────────────────────

async def update_details(db: AsyncSession, permit: Permit, fields: dict) -> Permit:
    """Merge the boxes given into the permit's paper form, while it is being
    prepared (or stopped and being put right). The closing answers are not
    set here: they are given with the close."""
    form = forms.form_of(permit.details)
    if form is None:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"{permit.permit_no} does not follow a paper form")
    if _effective(permit) not in ("draft", "suspended"):
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"{permit.permit_no} is {_effective(permit)} and cannot be edited.")
    details = {**(permit.details or {}), **fields, "form": form}
    if form == forms.FORM_LOTO and "building_number" in fields and not permit.master_permit_id:
        building = (fields["building_number"] or "").strip()
        if building:
            from app.services.day_range import ONTARIO
            start = permit.valid_from or permit.created_at or _now()
            permit.document_no = forms.loto_document_number(
                building, start.astimezone(ONTARIO).date())
        else:
            permit.document_no = None
    permit.details = details
    await db.flush()
    return permit


# ── What the screen and the printout need in one read ───────────────────────

async def continuations(db: AsyncSession, permit_id: uuid.UUID) -> list[Permit]:
    return list((await db.execute(
        select(Permit).where(Permit.master_permit_id == permit_id)
        .order_by(Permit.created_at))).scalars())
