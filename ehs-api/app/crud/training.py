"""Training records, certifications, and the gap report.

The gap report is the one an inspector asks for first, so it is computed from
the same two sources the requirement actually has — courses that apply to
everyone, and courses a person's position requires — rather than from a list
someone maintains by hand and forgets.
"""
from __future__ import annotations

import re
import uuid
from datetime import date, datetime, timedelta, timezone

from fastapi import HTTPException, status
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.mirrors import Department, User
from app.models.training import Course, TrainingRecord, WorkerCertification
from app.crud import worker as worker_crud
from app.services import validity
from app.models.worker import PositionRequirement, WorkerPosition
from app.schemas.training import (
    CertificationIn, CourseGapSummary, GapReport, GapRow, TrainingRecordIn,
)
from app.services import deadlines as deadline_service
from app.services.day_range import plant_today


async def _name(db: AsyncSession, user_id: uuid.UUID | None) -> str | None:
    if user_id is None:
        return None
    return (await db.execute(select(User.full_name).where(User.id == user_id))).scalar()


async def list_courses(db: AsyncSession, *, statutory_only: bool = False) -> list[Course]:
    stmt = select(Course).where(Course.is_active.is_(True))
    if statutory_only:
        stmt = stmt.where(Course.is_statutory.is_(True))
    return list((await db.execute(stmt.order_by(Course.name))).scalars())


async def get_course(db: AsyncSession, course_id: uuid.UUID) -> Course:
    course = await db.get(Course, course_id)
    if course is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Course not found")
    return course


async def create_course(db: AsyncSession, payload) -> Course:
    """A course of the plant's own. The eight statutory ones are seeded."""
    # Courses are told apart by name now (round 8), so two of one name are
    # refused rather than told apart by a code nobody sees.
    same = (await db.execute(select(Course).where(
        func.lower(Course.name) == payload.name.strip().lower()))).scalars().first()
    if same is not None:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"A course called {same.name} already exists")
    code = (payload.code or "").strip().upper()
    if not code:
        base = re.sub(r"[^A-Z0-9]+", " ", payload.name.upper()).strip()[:36] or "COURSE"
        code, n = base, 2
        while (await db.execute(select(Course.id).where(Course.code == code))).first():
            code, n = f"{base} {n}", n + 1
    clash = (await db.execute(
        select(Course).where(Course.code == code))).scalar_one_or_none()
    if clash is not None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"A course with the code {code} already exists ({clash.name})")
    course = Course(
        id=uuid.uuid4(), code=code, name=payload.name.strip(),
        # Statutory is not something a course can be given here: it follows
        # from the regulation that requires it, and the eight that are come
        # seeded with their clause behind them.
        is_statutory=False,
        applies_to_all=payload.applies_to_all,
        validity_months=payload.validity_months,
    )
    db.add(course)
    await db.flush()
    return course


async def retire_course(db: AsyncSession, course: Course) -> Course:
    """★ UAT 22: "need a way to retire or archive old training courses."

    Off the course list, the session and record forms and the position
    checklist; nothing is deleted. Its records, certificates, past sessions,
    material and quiz results stay where they are, and Restore puts it back.

    Only once nothing still depends on it — the same rule as retiring a
    position (UAT 19). A course somebody still has to take would keep counting
    against them in the compliance report from a course nobody could schedule
    or see; a session still to be held would be run for a course that is gone.
    Each refusal says what to do first.
    """
    from app.models.course import CourseDelivery
    from app.models.worker import JobPosition
    if not course.is_active:
        return course
    if course.applies_to_all:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Every employee has to take {course.name}. Take it off what everybody "
            "takes first; a course can be retired once nobody has to take it.")
    positions = list((await db.execute(
        select(JobPosition.name)
        .join(PositionRequirement, PositionRequirement.position_id == JobPosition.id)
        .where(PositionRequirement.course_id == course.id,
               PositionRequirement.requirement_type == "training",
               JobPosition.is_active.is_(True))
        .order_by(JobPosition.name))).scalars().unique())
    if positions:
        named = ", ".join(positions[:5]) + (f" and {len(positions) - 5} more" if len(positions) > 5 else "")
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"{len(positions)} position{'s require' if len(positions) != 1 else ' requires'} "
            f"{course.name}: {named}. Take it off them under Settings → Positions first; "
            "a course can be retired once nobody has to take it.")
    pending = (await db.execute(
        select(func.count()).select_from(CourseDelivery).where(
            CourseDelivery.course_id == course.id,
            CourseDelivery.status == "scheduled"))).scalar() or 0
    if pending:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"{pending} session{'s' if pending != 1 else ''} of {course.name} "
            f"{'are' if pending != 1 else 'is'} still open. Close or cancel "
            f"{'them' if pending != 1 else 'it'} under Course sessions first.")
    course.is_active = False
    await db.flush()
    return course


async def update_course(db: AsyncSession, course: Course, fields: dict) -> Course:
    """★ Round 12, TRN-08 / Q14: "certificates should stay once issued. a new
    valid for period should only affect new course sessions." A record keeps
    the course name and expiry it was made with (course_label, expires_on), so
    neither a rename nor a new period reaches anything already recorded."""
    if fields.get("name"):
        fields["name"] = fields["name"].strip()
        same = (await db.execute(select(Course).where(
            func.lower(Course.name) == fields["name"].lower(),
            Course.id != course.id))).scalars().first()
        if same is not None:
            raise HTTPException(status.HTTP_409_CONFLICT,
                                f"A course called {same.name} already exists")
    was_called = course.name
    for key, value in fields.items():
        setattr(course, key, value)
    if fields.get("name") and fields["name"] != was_called:
        # ★ Review C3: a spelling corrected now reaches the sessions not yet
        # held, whose certificates are still to be issued — and their title
        # where it was the course name. Sessions held, and records issued,
        # keep what they said (Q14).
        from sqlalchemy import update
        from app.models.course import CourseDelivery
        pending = (CourseDelivery.course_id == course.id) & (CourseDelivery.status == "scheduled")
        await db.execute(update(CourseDelivery).where(
            pending, CourseDelivery.title == CourseDelivery.course_label
        ).values(title=fields["name"]))
        await db.execute(update(CourseDelivery).where(pending).values(
            course_label=fields["name"]))
    await db.flush()
    return course


async def record_training(
    db: AsyncSession, payload: TrainingRecordIn, *, recorded_by: uuid.UUID
) -> TrainingRecord:
    course = (await db.execute(
        select(Course).where(Course.id == payload.course_id)
    )).scalar_one_or_none()
    if course is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Course not found")

    user_name = await _name(db, payload.user_id)
    if user_name is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Worker not found")

    expires_on = payload.expires_on
    if expires_on is None:
        # Round 9: the course's own period, less a day (services/validity.py).
        expires_on = validity.expires_on(payload.completed_on, course.validity_months)

    record = TrainingRecord(
        id=uuid.uuid4(),
        user_id=payload.user_id,
        user_name=user_name,
        course_id=course.id,
        course_label=course.name,
        completed_on=payload.completed_on,
        expires_on=expires_on,
        delivery=payload.delivery,
        provider=(payload.provider or "").strip() or None,
        certificate_file_id=payload.certificate_file_id,
        recorded_by=recorded_by,
        recorded_by_name=await _name(db, recorded_by),
    )
    db.add(record)
    await db.flush()
    return record


# ── Expiry (round 9) ─────────────────────────────────────────────────────────
# "on the compliance screen, create a dashboard listing the total number of
# trainings that are going to expire in the next year, in 6 months, in 30 days
# and expired. Use the course records as the data source." Counted the way the
# expiry emails count (services/expiry_notice.py): a record somebody has since
# renewed with a later one of the same course is not expiring, and nor is one
# held by somebody no longer here.

EXPIRY_WINDOWS = ("expired", "30d", "6m", "1y")


def current_record_conditions():
    """A record that is still the one that counts: not replaced by a later record
    of the same course for the same person, and not held by somebody inactive."""
    from sqlalchemy import and_, exists
    from sqlalchemy.orm import aliased
    later = aliased(TrainingRecord)
    return [
        or_(TrainingRecord.user_id.is_(None), exists().where(
            and_(User.id == TrainingRecord.user_id, User.is_active.is_(True)))),
        ~exists().where(and_(
            later.user_id == TrainingRecord.user_id,
            later.course_id == TrainingRecord.course_id,
            later.completed_on > TrainingRecord.completed_on)),
    ]


def expiry_window(window: str, today: date):
    """(from, to) for a window; `from` None means "before today"."""
    if window == "expired":
        return None, today - timedelta(days=1)
    if window == "30d":
        return today, today + timedelta(days=30)
    months = {"6m": 6, "1y": 12}[window]
    return today, validity.add_months(today, months)


def _in_window(window: str, today: date):
    start, end = expiry_window(window, today)
    conds = [TrainingRecord.expires_on.is_not(None), TrainingRecord.expires_on <= end]
    if start is not None:
        conds.append(TrainingRecord.expires_on >= start)
    return conds + current_record_conditions()


async def expiry_summary(db: AsyncSession, *, today: date | None = None) -> dict[str, int]:
    today = today or plant_today()
    out = {}
    for w in EXPIRY_WINDOWS:
        out[w] = (await db.execute(
            select(func.count()).select_from(TrainingRecord).where(*_in_window(w, today))
        )).scalar() or 0
    return out


async def list_training(
    db: AsyncSession, *,
    user_id: uuid.UUID | None = None,
    course_id: uuid.UUID | None = None,
    search: str | None = None,
    completed_from: date | None = None,
    completed_to: date | None = None,
    order: str = "date",
    expiry: str | None = None,
    today: date | None = None,
    delivery: str | None = None,
) -> list[TrainingRecord]:
    """The register, narrowed and ordered the way somebody is reading it.

    "Who has done this course", "what has this person done", "what happened in
    March" are three different questions asked of the same list, and the list
    only ever answered the first two and only by exact id. A name typed into a
    search box is how the third gets asked on the floor.
    """
    stmt = select(TrainingRecord)
    if user_id:
        stmt = stmt.where(TrainingRecord.user_id == user_id)
    if course_id:
        stmt = stmt.where(TrainingRecord.course_id == course_id)
    if search:
        like = f"%{search.strip()}%"
        stmt = stmt.where(or_(
            TrainingRecord.user_name.ilike(like),
            TrainingRecord.course_label.ilike(like),
        ))
    if completed_from:
        stmt = stmt.where(TrainingRecord.completed_on >= completed_from)
    if completed_to:
        stmt = stmt.where(TrainingRecord.completed_on <= completed_to)
    if expiry == "valid":
        # ★ Round 12, TRN-03: "… first aid training that is not expired." The
        # latest record of each course per person still here, and in date —
        # including those that never expire.
        stmt = stmt.where(or_(TrainingRecord.expires_on.is_(None),
                              TrainingRecord.expires_on >= (today or plant_today())),
                          *current_record_conditions())
    elif expiry:
        stmt = stmt.where(*_in_window(expiry, today or plant_today()))
    if delivery:
        # Round 12, D10: "Type" on My Training is internal or external.
        stmt = stmt.where(TrainingRecord.delivery == delivery)

    # Grouping on a list this size is ordering: the rows sit under the heading
    # the reader is scanning for, without a second shape to build and test.
    if order == "person":
        stmt = stmt.order_by(TrainingRecord.user_name,
                             TrainingRecord.completed_on.desc())
    elif order == "topic":
        stmt = stmt.order_by(TrainingRecord.course_label,
                             TrainingRecord.completed_on.desc())
    else:
        stmt = stmt.order_by(TrainingRecord.completed_on.desc())
    return list((await db.execute(stmt)).scalars())


async def who_ran_them(
    db: AsyncSession, records: list[TrainingRecord]
) -> dict[uuid.UUID, tuple[str | None, str | None, int | None]]:
    """(run by, instructor, length) for each record that came from a session.

    Round 5, TC-08: the report has to name both, and both live on the session.

    ★ Read through the link rather than copied onto the record when it was
    created. The instructor is typed in by hand and gets corrected; a snapshot
    would print the old spelling forever while the session showed the new one.

    One query for the lot rather than one per row — this is called from a print
    of the whole register.
    """
    from app.models.course import CourseDelivery

    from app.crud.course import length_minutes

    ids = {r.delivery_id for r in records if r.delivery_id}
    if not ids:
        return {}
    rows = (await db.execute(
        select(CourseDelivery).where(CourseDelivery.id.in_(ids)))).scalars().all()
    # (run by, instructor, length in minutes) — the length since round 6.
    by_delivery = {d.id: (d.coordinator_name, d.instructor_name, length_minutes(d))
                   for d in rows}
    return {r.id: by_delivery.get(r.delivery_id, (None, None, None))
            for r in records if r.delivery_id}


async def add_certification(
    db: AsyncSession, payload: CertificationIn
) -> WorkerCertification:
    user_name = await _name(db, payload.user_id)
    if user_name is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Worker not found")

    cert = WorkerCertification(
        id=uuid.uuid4(),
        user_id=payload.user_id,
        user_name=user_name,
        cert_type_id=payload.cert_type_id,
        cert_type_label=payload.cert_type_label,
        cert_no=payload.cert_no,
        issuer=payload.issuer,
        issued_on=payload.issued_on,
        expires_on=payload.expires_on,
        file_id=payload.file_id,
        is_blocking=payload.is_blocking,
    )
    db.add(cert)
    await db.flush()
    # Its expiry joins the same clock table as the statutory deadlines.
    await deadline_service.ensure_certification_deadline(db, cert)
    return cert


async def get_certification(db: AsyncSession, cert_id: uuid.UUID) -> WorkerCertification:
    cert = (await db.execute(
        select(WorkerCertification).where(WorkerCertification.id == cert_id)
    )).scalar_one_or_none()
    if cert is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Certification not found")
    return cert


async def renew_certification(
    db: AsyncSession, cert: WorkerCertification, *, issued_on: date | None, expires_on: date,
) -> WorkerCertification:
    """Push the expiry out and reset the clock that was chasing it."""
    if issued_on:
        cert.issued_on = issued_on
    cert.expires_on = expires_on
    await db.flush()
    await deadline_service.ensure_certification_deadline(db, cert)
    return cert


async def list_certifications(
    db: AsyncSession, *, user_id: uuid.UUID | None = None, expiring_within_days: int | None = None,
    today: date | None = None,
) -> list[WorkerCertification]:
    stmt = select(WorkerCertification)
    if user_id:
        stmt = stmt.where(WorkerCertification.user_id == user_id)
    if expiring_within_days is not None:
        cutoff = (today or plant_today()) + timedelta(days=expiring_within_days)
        stmt = stmt.where(
            WorkerCertification.expires_on.is_not(None),
            WorkerCertification.expires_on <= cutoff,
        )
    return list((await db.execute(stmt.order_by(WorkerCertification.expires_on))).scalars())


async def training_gaps(db: AsyncSession, *, today: date | None = None) -> GapReport:
    """Who is missing which required training.

    Required means either the course applies to everyone, or the person holds a
    position that requires it. A record counts only while it is still valid —
    an expired certificate is a gap, and is reported as a different reason from
    never having taken the course, because the two need different action.
    """
    today = today or plant_today()

    workers = list((await db.execute(
        select(User).where(User.is_active.is_(True)).order_by(User.full_name)
    )).scalars())
    departments = {
        d.id: d.name for d in (await db.execute(select(Department))).scalars()
    }
    courses = {c.id: c for c in await list_courses(db)}
    universal = [c for c in courses.values() if c.applies_to_all]

    # position -> required course ids
    required_by_position: dict[uuid.UUID, set[uuid.UUID]] = {}
    for req in (await db.execute(
        select(PositionRequirement).where(
            PositionRequirement.requirement_type == "training",
            PositionRequirement.course_id.is_not(None),
        )
    )).scalars():
        required_by_position.setdefault(req.position_id, set()).add(req.course_id)

    # user -> positions currently held
    positions_by_user: dict[uuid.UUID, set[uuid.UUID]] = {}
    for held in (await db.execute(select(WorkerPosition))).scalars():
        # One definition of "holds this position", shared with the roster
        # screens — an assignment ended today is no longer in force today, so
        # somebody taken off lift trucks this morning stops needing the licence
        # now rather than at midnight.
        if not worker_crud.holds_on(held, today):
            continue
        positions_by_user.setdefault(held.user_id, set()).add(held.position_id)

    # user -> {course_id: latest expiry (None = never expires)}
    held_by_user: dict[uuid.UUID, dict[uuid.UUID, date | None]] = {}
    for rec in (await db.execute(
        select(TrainingRecord).order_by(TrainingRecord.completed_on)
    )).scalars():
        if rec.user_id is None or rec.course_id is None:
            continue
        held_by_user.setdefault(rec.user_id, {})[rec.course_id] = rec.expires_on

    gaps: list[GapRow] = []
    compliant = 0
    # course -> [required_of, missing, expired]. Counted alongside the rows
    # rather than from them, so a course everybody is up to date on still
    # appears — at nought outstanding, which is the answer.
    tally: dict[uuid.UUID, list[int]] = {}
    for worker in workers:
        required = {c.id for c in universal}
        for position_id in positions_by_user.get(worker.id, set()):
            required |= required_by_position.get(position_id, set())

        department = departments.get(worker.department_id) if worker.department_id else None
        held = held_by_user.get(worker.id, {})
        worker_gaps: list[GapRow] = []
        for course_id in sorted(required, key=lambda c: courses[c].name if c in courses else ""):
            course = courses.get(course_id)
            if course is None:
                continue  # a retired course is no longer required of anyone
            counts = tally.setdefault(course_id, [0, 0, 0])
            counts[0] += 1
            if course_id not in held:
                counts[1] += 1
                worker_gaps.append(GapRow(
                    user_id=worker.id, user_name=worker.full_name, course_id=course_id,
                    course_code=course.code, course_name=course.name, reason="missing",
                    department_name=department))
                continue
            expiry = held[course_id]
            if expiry is not None and expiry < today:
                counts[2] += 1
                worker_gaps.append(GapRow(
                    user_id=worker.id, user_name=worker.full_name, course_id=course_id,
                    course_code=course.code, course_name=course.name,
                    reason="expired", expired_on=expiry, department_name=department))
        if worker_gaps:
            gaps.extend(worker_gaps)
        else:
            compliant += 1

    considered = len(workers)
    return GapReport(
        as_of=today,
        workers_considered=considered,
        workers_compliant=compliant,
        compliance_rate=round(compliant / considered, 4) if considered else 1.0,
        gaps=gaps,
        # Worst first: the course the plant is furthest behind on is the one to
        # book a room for.
        courses=sorted(
            (
                CourseGapSummary(
                    course_id=cid, course_code=courses[cid].code,
                    course_name=courses[cid].name,
                    required_of=n[0], missing=n[1], expired=n[2],
                )
                for cid, n in tally.items() if cid in courses
            ),
            key=lambda c: (-(c.missing + c.expired), c.course_name),
        ),
    )


async def needs_by_position(
    db: AsyncSession, course_id: uuid.UUID, *, today: date | None = None,
) -> list[dict]:
    """Each position's people, and whether they still need this course.

    ★ Round 18 (SF-18, "a session scheduled for everybody in a position") and
    UAT 19: "build the schedule a course session by position as documented
    from the last round." HSE's round 18 answer: no scheduling by department;
    the coordinator picks a position and the people in it who still need the
    training are shown. Needing it means what the compliance report means by
    it (training_gaps): no record of the course, or the latest one expired.
    Everybody in the position is listed, so somebody up to date can still be
    added on purpose; only the ones who need it are offered ticked.

    Positions in force today, active people only, retired positions left out —
    the same "holds" and "who counts" as the compliance report.
    """
    from app.models.worker import JobPosition
    today = today or plant_today()
    positions = {p.id: p for p in (await db.execute(
        select(JobPosition).where(JobPosition.is_active.is_(True)))).scalars()}
    requires = set((await db.execute(
        select(PositionRequirement.position_id).where(
            PositionRequirement.requirement_type == "training",
            PositionRequirement.course_id == course_id))).scalars())
    members: dict[uuid.UUID, set[uuid.UUID]] = {}
    for held in (await db.execute(select(WorkerPosition).where(
            WorkerPosition.position_id.in_(list(positions) or [uuid.uuid4()])))).scalars():
        if worker_crud.holds_on(held, today):
            members.setdefault(held.position_id, set()).add(held.user_id)
    user_ids = {u for us in members.values() for u in us}
    users = {u.id: u for u in (await db.execute(select(User).where(
        User.id.in_(list(user_ids) or [uuid.uuid4()]), User.is_active.is_(True)))).scalars()}
    departments = {d.id: d.name for d in (await db.execute(select(Department))).scalars()}
    # The latest record of this course for each of them: its expiry decides.
    latest: dict[uuid.UUID, date | None] = {}
    for rec in (await db.execute(select(TrainingRecord).where(
            TrainingRecord.course_id == course_id,
            TrainingRecord.user_id.in_(list(users) or [uuid.uuid4()]))
            .order_by(TrainingRecord.completed_on))).scalars():
        latest[rec.user_id] = rec.expires_on

    out = []
    for pid, position in positions.items():
        people = []
        for uid in members.get(pid, ()):
            user = users.get(uid)
            if user is None:
                continue
            if uid not in latest:
                need, expires = "missing", None
            else:
                expires = latest[uid]
                need = "expired" if expires is not None and expires < today else "current"
            people.append({
                "user_id": uid, "name": user.full_name,
                "department_name": departments.get(user.department_id) if user.department_id else None,
                "need": need, "expires_on": expires})
        if not people:
            continue
        people.sort(key=lambda r: (r["need"] == "current", r["name"] or ""))
        out.append({"position_id": pid, "code": position.code, "name": position.name,
                    "requires": pid in requires, "people": people})
    # The positions that require this course first, then by name.
    out.sort(key=lambda r: (not r["requires"], r["name"]))
    return out


async def get_training_record(db: AsyncSession, record_id: uuid.UUID) -> TrainingRecord:
    record = (await db.execute(
        select(TrainingRecord).where(TrainingRecord.id == record_id)
    )).scalar_one_or_none()
    if record is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such training record")
    return record
