"""Probation reviews end to end (PRD §5, §9; design §5).

Every state change goes through here, writes the activity log and recomputes the
review's Task Inbox tasks in the same transaction.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import clock
from app.forms import builtin
from app.models.external import Employee, User
from app.models.performance import HrForm, HrReview, HrReviewEvent, HrReviewNote, HrReviewRound
from app.services import org, tasks
from app.services.access import Viewer

REASONS = ("new_hire", "transfer", "promotion")
OUTCOMES = ("confirm", "extend", "not_confirmed")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _show(d: date) -> str:
    """The site's date format, YYYY-MMM-DD."""
    return f"{d.year}-{d.strftime('%b').upper()}-{d.day:02d}"


async def ack_grace_days(db: AsyncSession) -> int:
    """PR-RES-09 grace period after the due date (setting ack_grace_days, default 10)."""
    from app.models.performance import HrSetting
    row = await db.get(HrSetting, "ack_grace_days")
    return row.value if row and isinstance(row.value, int) and row.value >= 0 else 10


def not_acknowledged_after(rnd: HrReviewRound, grace_days: int) -> date:
    """The last day the employee still has to acknowledge; HR may close it as
    not acknowledged from the day after (PR-RES-09)."""
    return rnd.due_date + timedelta(days=grace_days)


def conflict(message: str) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, message)


def invalid(message: str) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, message)


def log(db: AsyncSession, review: HrReview, v: Viewer | None, action: str, rnd: HrReviewRound | None = None,
        **detail) -> None:
    db.add(HrReviewEvent(review_id=review.id, round_seq=rnd.seq if rnd else None,
                         actor_user_id=v.user_id if v else None, actor_name=v.name if v else "System",
                         action=action, detail=detail))


VIEW_LOG_MINUTES = 15


async def log_view(db: AsyncSession, review: HrReview, v: Viewer, **detail) -> None:
    """PR-PRV-03: who viewed a review, and when. A page refetch (focus, after an
    action) is the same view: one "viewed" per person and review per 15 minutes."""
    since = _now() - timedelta(minutes=VIEW_LOG_MINUTES)
    await db.flush()
    seen = (await db.execute(select(HrReviewEvent.id).where(
        HrReviewEvent.review_id == review.id, HrReviewEvent.actor_user_id == v.user_id,
        HrReviewEvent.action == "viewed", HrReviewEvent.at >= since).limit(1))).first()
    if seen is None:
        log(db, review, v, "viewed", **detail)


async def rounds_of(db: AsyncSession, review: HrReview) -> list[HrReviewRound]:
    return list((await db.execute(select(HrReviewRound).where(HrReviewRound.review_id == review.id)
                                  .order_by(HrReviewRound.seq))).scalars())


async def form_of(db: AsyncSession, review: HrReview) -> dict:
    return (await db.get(HrForm, review.form_id)).definition


async def history_of(db: AsyncSession, employee_id: uuid.UUID) -> list[HrReview]:
    """An employee's reviews, newest first (PR-TRK-08)."""
    return list((await db.execute(select(HrReview).where(HrReview.employee_id == employee_id)
                                  .order_by(HrReview.start_date.desc(), HrReview.created_at.desc()))).scalars())


def latest_of(history: list[HrReview]) -> HrReview | None:
    """The employee's latest review that was not withdrawn."""
    return next((r for r in history if r.status != "withdrawn"), None)


async def employee_user_id(db: AsyncSession, review: HrReview):
    user = await org.active_user_for(db, review.employee_number)
    return user.id if user else None


def stuck_on_reviewer(review: HrReview, rounds: list[HrReviewRound], reviewer_active: bool, employee_user) -> bool:
    """A step waits on a reviewer whose UniOps sign-in is no longer active, so
    nobody can do it. PR-ORG-06: HR reassigns it or takes it over, with a
    reason. The system does not reassign by itself; it shows HR (Overdue)."""
    if review.status != "open" or review.entered_by_hr or review.reviewer_user_id is None or reviewer_active:
        return False
    return tasks.waits_on_reviewer(review, rounds, employee_user)


async def reviewer_inactive(db: AsyncSession, review: HrReview, rounds: list[HrReviewRound] | None = None) -> bool:
    """stuck_on_reviewer() for one review."""
    if review.status != "open" or review.entered_by_hr or review.reviewer_user_id is None:
        return False
    user = await db.get(User, review.reviewer_user_id)
    if user is not None and user.is_active:
        return False
    rounds = rounds if rounds is not None else await rounds_of(db, review)
    return stuck_on_reviewer(review, rounds, False, await employee_user_id(db, review))


async def sign_ins(db: AsyncSession, reviews_: list[HrReview]) -> tuple[set[uuid.UUID], dict[str, uuid.UUID]]:
    """For a list of reviews, in two queries: the reviewers whose sign-in is
    active, and each employee number's single active linked sign-in (the rule
    of org.active_user_for)."""
    reviewer_ids = {r.reviewer_user_id for r in reviews_ if r.reviewer_user_id}
    active: set[uuid.UUID] = set()
    if reviewer_ids:
        active = set((await db.execute(select(User.id).where(
            User.id.in_(reviewer_ids), User.is_active.is_(True)))).scalars())
    numbers = {r.employee_number for r in reviews_ if r.employee_number}
    linked: dict[str, uuid.UUID] = {}
    if numbers:
        found: dict[str, list[uuid.UUID]] = {}
        for code, uid in (await db.execute(select(User.erp_person_code, User.id).where(
                User.erp_person_code.in_(numbers), User.is_active.is_(True)))).all():
            found.setdefault(code, []).append(uid)
        linked = {code: ids[0] for code, ids in found.items() if len(ids) == 1}
    return active, linked


async def stuck_on_inactive_reviewers(db: AsyncSession) -> set[uuid.UUID]:
    inactive = ~select(User.id).where(User.id == HrReview.reviewer_user_id, User.is_active.is_(True)).exists()
    rows = (await db.execute(select(HrReview).where(
        HrReview.status == "open", HrReview.entered_by_hr.is_(False), HrReview.reviewer_user_id.is_not(None),
        inactive))).scalars().all()
    return {r.id for r in rows if await reviewer_inactive(db, r)}


async def refresh_tasks(db: AsyncSession, review: HrReview, *, cycle_too: bool = True) -> None:
    """`cycle_too=False` when the caller syncs the cycle's tasks once itself
    (launch, the sweep, a whole-cycle change)."""
    await db.flush()
    await tasks.sync(db, review, await rounds_of(db, review), await employee_user_id(db, review), cycle_too=cycle_too)


async def current_form(db: AsyncSession, code: str) -> HrForm:
    form = (await db.execute(select(HrForm).where(HrForm.code == code, HrForm.is_current.is_(True)))).scalar_one_or_none()
    if form is None:
        raise conflict(f"The {code} form is not set up")
    return form


async def _next_number(db: AsyncSession, year: int) -> str:
    """Serialised per transaction, so two HR users starting at once never get the
    same number (the unique index would otherwise turn it into an error)."""
    from sqlalchemy import text
    await db.execute(text("select pg_advisory_xact_lock(hashtext('hr_review_number'))"))
    prefix = f"PRV-{year}-"
    last = (await db.execute(select(func.max(HrReview.number)).where(HrReview.number.like(f"{prefix}%")))).scalar()
    seq = int(last.rsplit("-", 1)[1]) + 1 if last else 1
    return f"{prefix}{seq:04d}"


# ── Start (PR-PRB-01, PR-PRB-07) ──────────────────────────────────────────────

async def start_probation(db: AsyncSession, v: Viewer, *, employee_id: uuid.UUID, start_date: date, reason: str,
                          reviewer_employee_id: uuid.UUID | None = None) -> HrReview:
    if reason not in REASONS:
        raise invalid("Choose new hire, transfer or promotion")
    employee = await db.get(Employee, employee_id)
    if employee is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Employee not found")
    if employee.status == "left":
        raise conflict(f"{employee.display_name} has left")
    already = (await db.execute(select(HrReview.number).where(
        HrReview.employee_id == employee.id, HrReview.type == "probation",
        HrReview.status.in_(("open", "awaiting_hr"))))).scalar()
    if already:
        raise conflict(f"{employee.display_name} already has an open probation review ({already})")

    resolution = await org.resolve(db, employee)
    reviewer = resolution.reviewer
    if reviewer_employee_id is not None:          # HR picked the reviewer by hand
        chosen = await db.get(Employee, reviewer_employee_id)
        if chosen is None or chosen.id == employee.id:
            raise invalid("Choose another employee as the reviewer")
        reviewer = await org.person(db, chosen)
    if reviewer is None:
        raise conflict(f"{resolution.problem} Choose the reviewer by hand.")

    form = await current_form(db, "probation")
    review = HrReview(
        id=uuid.uuid4(), number=await _next_number(db, start_date.year), type="probation", reason=reason,
        form_id=form.id, start_date=start_date, employee_id=employee.id,
        employee_number=employee.employee_number, employee_name=employee.display_name,
        job_title=employee.job_title, department_id=employee.department_id,
        department_name=await org.department_name(db, employee.department_id), hire_date=employee.hire_date,
        reviewer_employee_id=reviewer.employee_id, reviewer_user_id=reviewer.user_id,
        reviewer_name=reviewer.name, reviewer_title=reviewer.title,
        dept_manager_employee_id=resolution.dept_manager.employee_id if resolution.dept_manager else None,
        dept_manager_user_id=resolution.dept_manager.user_id if resolution.dept_manager else None,
        entered_by_hr=reviewer.user_id is None, created_by=v.user_id)
    db.add(review)
    for seq, r in enumerate(form.definition["rounds"], start=1):
        db.add(HrReviewRound(review_id=review.id, seq=seq, key=r["key"], label=r["label"],
                             due_date=start_date + timedelta(weeks=r["weeks"]),
                             stage="assessment" if seq == 1 else "waiting", answers={}))
    log(db, review, v, "started", reason=reason, start_date=start_date.isoformat(),
        reviewer=reviewer.name, entered_by_hr=review.entered_by_hr)
    await refresh_tasks(db, review)
    return review


# ── A round ──────────────────────────────────────────────────────────────────

def _stage(rnd: HrReviewRound, *stages: str) -> None:
    if rnd.stage not in stages:
        raise conflict(f"The {rnd.label} review is {rnd.stage.replace('_', ' ')}")


def _open(review: HrReview) -> None:
    if review.status != "open":
        raise conflict(f"This review is {review.status.replace('_', ' ')}")


_ANSWER_KEYS = {"ratings", "item_comments", "comments", "overall", "kpis", "goals"}


def _text(value, limit: int) -> str:
    return "" if value is None or isinstance(value, (dict, list)) else str(value)[:limit]


def _weight(value) -> int | float | None:
    """A KPI weight in percent, 0 to 100, two decimals; anything else is dropped."""
    if value is None or isinstance(value, bool) or value == "":
        return None
    try:
        w = Decimal(str(value))
    except InvalidOperation:
        return None
    if not w.is_finite() or w < 0 or w > 100:
        return None
    w = w.quantize(Decimal("0.01"))
    return int(w) if w == w.to_integral_value() else float(w)


def _table(definition: dict, answers: dict, kind: str, default: int) -> list[dict]:
    """The rows of the form's KPI or goal table. A form without that table
    stores none; more rows than the form has is refused, not cut (422)."""
    section = next((s for s in definition["sections"] if s["type"] == kind), None)
    rows = answers.get(kind)
    if section is None or not isinstance(rows, list):
        return []
    rows = [r for r in rows if isinstance(r, dict)]
    limit = int(section.get("max_items", default))
    if len(rows) > limit:
        raise invalid(f"{section['title']} has at most {limit} lines")
    return rows


def clean_answers(definition: dict, answers: dict) -> dict:
    """Keep only what the form has, so a client cannot store arbitrary keys."""
    out = {k: answers[k] for k in _ANSWER_KEYS if k in answers}
    items = {i["key"] for s in definition["sections"] if s["type"] == "competencies" for i in s["items"]}
    boxes = {s["key"] for s in definition["sections"] if s["type"] == "comment"}
    values = {s["value"] for s in definition["scale"]}
    out["ratings"] = {k: v for k, v in (out.get("ratings") or {}).items() if k in items and v in values}
    out["item_comments"] = {k: str(v)[:5000] for k, v in (out.get("item_comments") or {}).items() if k in items}
    out["comments"] = {k: str(v)[:10000] for k, v in (out.get("comments") or {}).items() if k in boxes}
    if out.get("overall") not in values:
        out["overall"] = None
    # KPI and goal rows: the form's columns only, bounded text, a weight that is
    # a number, a rating on the scale, so score(), missing() and the PDF never fail.
    if "kpis" in out:
        out["kpis"] = [{"name": _text(k.get("name"), 200), "target": _text(k.get("target"), 500),
                        "weight": _weight(k.get("weight")), "actual": _text(k.get("actual"), 500),
                        "rating": k.get("rating") if k.get("rating") in values else None}
                       for k in _table(definition, out, "kpis", 5)]
    if "goals" in out:
        out["goals"] = [{"goal": _text(g.get("goal"), 500), "measure": _text(g.get("measure"), 500),
                         "target_date": _text(g.get("target_date"), 20)}
                        for g in _table(definition, out, "goals", 3)]
    return out


async def save_draft(db: AsyncSession, v: Viewer, review: HrReview, rnd: HrReviewRound, answers: dict) -> None:
    """PR-WF-06: drafts save as the reviewer types; nothing is validated yet."""
    _open(review)
    _stage(rnd, "assessment")
    rnd.answers = clean_answers(await form_of(db, review), answers)


async def submit(db: AsyncSession, v: Viewer, review: HrReview, rnd: HrReviewRound) -> None:
    _open(review)
    _stage(rnd, "assessment")
    definition = await form_of(db, review)
    problems = builtin.missing(definition, rnd.answers or {}, rnd.key)
    if problems:
        raise invalid("; ".join(problems))
    rnd.submitted_at, rnd.submitted_by = _now(), v.user_id
    # Probation has no calibration (PR-PRB-05), and cycles get it with P2: for
    # now straight to Ready to share.
    rnd.stage = "ready_to_share"
    await _follow_cycle_due(db, review, rnd)
    log(db, review, v, "submitted", rnd, overall=(rnd.answers or {}).get("overall"),
        entered_for=review.reviewer_name if review.entered_by_hr else None)
    await refresh_tasks(db, review)


async def share(db: AsyncSession, v: Viewer, review: HrReview, rnd: HrReviewRound, *, meeting_date: date,
                mode: str) -> None:
    """PR-RES-07: Share in the system, or Print for signature (paper)."""
    _open(review)
    _stage(rnd, "ready_to_share")
    if mode not in ("system", "paper"):
        raise invalid("Choose Share or Print for signature")
    if mode == "system" and await employee_user_id(db, review) is None:
        raise conflict(f"{review.employee_name} has no UniOps sign-in: print the review for signature instead")
    rnd.meeting_date, rnd.shared_at, rnd.ack_mode = meeting_date, _now(), mode
    rnd.stage = "acknowledgement"
    await _follow_cycle_due(db, review, rnd)
    await _open_next(db, review, rnd)
    log(db, review, v, "shared" if mode == "system" else "printed_for_signature", rnd,
        meeting_date=meeting_date.isoformat())
    await refresh_tasks(db, review)


async def _open_next(db: AsyncSession, review: HrReview, rnd: HrReviewRound) -> None:
    """The next checkpoint opens once this one is shared or printed, so a signed
    copy that takes days to come back never holds up the next review."""
    following = (await db.execute(select(HrReviewRound).where(
        HrReviewRound.review_id == review.id, HrReviewRound.seq == rnd.seq + 1))).scalar_one_or_none()
    if following is not None and following.stage == "waiting":
        following.stage = "assessment"


async def _follow_cycle_due(db: AsyncSession, review: HrReview, rnd: HrReviewRound) -> None:
    """A cycle review's due date is the cycle's date for the stage it is in."""
    if review.cycle_id is None:
        return
    from app.models.performance import HrCycle
    cycle = await db.get(HrCycle, review.cycle_id)
    due = {"assessment": cycle.assessment_due, "ready_to_share": cycle.share_due,
           "acknowledgement": cycle.ack_due}.get(rnd.stage)
    if due:
        rnd.due_date = due


async def _close_round(db: AsyncSession, review: HrReview, rnd: HrReviewRound, how: str) -> None:
    rnd.stage, rnd.closed_how = "closed", how
    await _open_next(db, review, rnd)
    # A cycle review has one round: acknowledging it closes the review. A
    # probation review closes with its outcome instead (PR-PRB-06).
    if review.type != "probation" and tasks.current_round(await rounds_of(db, review)) is None:
        review.status, review.closed_at = "closed", _now()


async def acknowledge(db: AsyncSession, v: Viewer, review: HrReview, rnd: HrReviewRound, *,
                      comments: str | None, disagree: bool) -> None:
    """PR-RES-08: the employee confirms the review was discussed; disagreement
    needs a comment. It closes the round whether or not they agree."""
    _open(review)
    _stage(rnd, "acknowledgement")
    if rnd.ack_mode != "system":
        raise conflict("This review was printed for signature; the signed copy is uploaded instead")
    if disagree and not (comments or "").strip():
        raise invalid("Say why you disagree")
    rnd.employee_comments = (comments or "").strip() or None
    rnd.disagree, rnd.acknowledged_at, rnd.acknowledged_by = disagree, _now(), v.user_id
    await _close_round(db, review, rnd, "acknowledged")
    log(db, review, v, "acknowledged", rnd, disagree=disagree)
    await refresh_tasks(db, review)


async def record_paper(db: AsyncSession, v: Viewer, review: HrReview, rnd: HrReviewRound, *, signed_on: date | None,
                       comments: str | None, disagree: bool, refused: bool, witness: str | None,
                       has_file: bool) -> None:
    """PR-PAP-03 / PR-PAP-04: the signed scan is uploaded, or a refusal recorded."""
    _open(review)
    _stage(rnd, "acknowledgement")
    if refused:
        rnd.refused, rnd.witness = True, (witness or "").strip() or None
        await _close_round(db, review, rnd, "refused")
        log(db, review, v, "refused_to_sign", rnd, witness=rnd.witness)
    else:
        if not has_file:
            raise invalid("Upload the signed copy")
        if signed_on is None:
            raise invalid("Enter the date it was signed")
        rnd.ack_mode, rnd.signed_on = "paper", signed_on
        rnd.employee_comments, rnd.disagree = (comments or "").strip() or None, disagree
        rnd.acknowledged_at, rnd.acknowledged_by = _now(), v.user_id
        await _close_round(db, review, rnd, "paper")
        log(db, review, v, "signed_copy_uploaded", rnd, signed_on=signed_on.isoformat(), disagree=disagree)
    await refresh_tasks(db, review)


# ── The review ───────────────────────────────────────────────────────────────

async def close_not_acknowledged(db: AsyncSession, v: Viewer, review: HrReview, rnd: HrReviewRound, note: str) -> None:
    """PR-RES-09: HR closes a checkpoint the employee did not acknowledge, with a note."""
    _open(review)
    _stage(rnd, "acknowledgement")
    last_day = not_acknowledged_after(rnd, await ack_grace_days(db))
    if clock.today() <= last_day:
        raise conflict(f"{review.employee_name} has until {_show(last_day)} to acknowledge it "
                       "(the due date plus the grace period). It can be closed as not acknowledged after that.")
    if not (note or "").strip():
        raise invalid("Write what happened, e.g. the employee refused to sign")
    await _close_round(db, review, rnd, "not_acknowledged")
    log(db, review, v, "closed_not_acknowledged", rnd, note=note.strip())
    await refresh_tasks(db, review)


async def record_outcome(db: AsyncSession, v: Viewer, review: HrReview, *, outcome: str, note: str | None,
                         extended_to: date | None = None) -> None:
    """PR-PRB-06: Confirm closes the review; Extend and Do not confirm go to HR."""
    _open(review)
    if outcome not in OUTCOMES:
        raise invalid("Choose Confirm, Extend or Do not confirm")
    rounds = await rounds_of(db, review)
    if tasks.current_round(rounds) is not None:
        raise conflict("Finish the 16-week review first")
    if outcome != "confirm" and not (note or "").strip():
        raise invalid("Give the reason")
    if outcome == "extend":
        last = max(rounds, key=lambda r: r.seq)
        if extended_to is None:
            raise invalid("Enter the new end date of the probation")
        if extended_to <= last.due_date:
            raise invalid(f"The new end date must be after the {last.label} date ({_show(last.due_date)})")
    review.outcome, review.outcome_note = outcome, (note or "").strip() or None
    review.extended_to = extended_to if outcome == "extend" else None
    if outcome == "confirm":
        review.status, review.closed_at = "closed", _now()
    else:
        review.status = "awaiting_hr"
    log(db, review, v, "outcome_recorded", outcome=outcome,
        extended_to=review.extended_to.isoformat() if review.extended_to else None)
    await refresh_tasks(db, review)


async def decide_outcome(db: AsyncSession, v: Viewer, review: HrReview, *, approve: bool, note: str | None) -> None:
    if review.status != "awaiting_hr":
        raise conflict("No outcome is waiting for HR")
    if approve:
        review.status, review.closed_at = "closed", _now()
    else:
        if not (note or "").strip():
            raise invalid("Say why the outcome is returned")
        review.status, review.outcome, review.extended_to = "open", None, None
    log(db, review, v, "outcome_approved" if approve else "outcome_returned", note=(note or "").strip() or None)
    await refresh_tasks(db, review)


async def withdraw(db: AsyncSession, v: Viewer | None, review: HrReview, reason: str) -> None:
    """PR-CYC-20 / PR-ORG-05: content is kept; open rounds stop."""
    if review.status in ("closed", "withdrawn", "closed_incomplete"):
        raise conflict(f"This review is already {review.status.replace('_', ' ')}")
    if not (reason or "").strip():
        raise invalid("Give the reason")
    for rnd in await rounds_of(db, review):
        if rnd.stage not in ("closed",):
            rnd.stage, rnd.closed_how = "withdrawn", "withdrawn"
    review.status, review.withdrawn_reason, review.closed_at = "withdrawn", reason.strip(), _now()
    log(db, review, v, "withdrawn", reason=reason.strip())
    await refresh_tasks(db, review)


async def reassign(db: AsyncSession, v: Viewer, review: HrReview, reviewer_employee_id: uuid.UUID, reason: str) -> None:
    """PR-CYC-22 / PR-ORG-06. Content already written stays as it is."""
    _open(review)
    if not (reason or "").strip():
        raise invalid("Give the reason")
    chosen = await db.get(Employee, reviewer_employee_id)
    if chosen is None or chosen.id == review.employee_id:
        raise invalid("Choose another employee as the reviewer")
    p = await org.person(db, chosen)
    old = review.reviewer_name
    review.reviewer_employee_id, review.reviewer_user_id = p.employee_id, p.user_id
    review.reviewer_name, review.reviewer_title, review.entered_by_hr = p.name, p.title, p.user_id is None
    log(db, review, v, "reviewer_changed", old=old, new=p.name, reason=reason.strip())
    await refresh_tasks(db, review)


async def add_note(db: AsyncSession, v: Viewer, review: HrReview, body: str, shared: bool) -> HrReviewNote:
    if not (body or "").strip():
        raise invalid("Write the note")
    note = HrReviewNote(review_id=review.id, author_user_id=v.user_id, author_name=v.name,
                        shared=shared, body=body.strip()[:10000])
    db.add(note)
    log(db, review, v, "note_added", shared=shared)
    return note


async def withdraw_leavers(db: AsyncSession) -> int:
    """PR-ORG-05: open reviews of employees marked Left are withdrawn."""
    from app.models.performance import HrCycle
    rows = (await db.execute(select(HrReview.id, HrReview.cycle_id).join(Employee, Employee.id == HrReview.employee_id)
                             .where(HrReview.status.in_(("open", "awaiting_hr")), Employee.status == "left"))).all()
    done = 0
    for review_id, cycle_id in rows:
        # Same lock order as the endpoints: the cycle, then the review. The
        # status is checked again under the lock: HR may just have withdrawn it.
        if cycle_id is not None:
            await db.execute(select(HrCycle.id).where(HrCycle.id == cycle_id).with_for_update())
        review = (await db.execute(select(HrReview).where(HrReview.id == review_id).with_for_update())).scalar_one()
        if review.status in ("open", "awaiting_hr"):
            await withdraw(db, None, review, "Left the company")
            done += 1
    return done
