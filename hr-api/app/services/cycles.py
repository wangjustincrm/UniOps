"""Semi-annual / annual / ad hoc review cycles (PRD §4; design §9 slice 2).

Calibration and the weighted form come with P2: until then a cycle review goes
from Submit straight to Ready to share, and the weighted form cannot be used
(no department has an approved KPI set yet, PR-CYC-03 would block it anyway).
"""
from __future__ import annotations

import uuid
from calendar import monthrange
from dataclasses import dataclass, field
from datetime import date, datetime, timezone

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.external import Employee
from app.models.performance import HrCycle, HrReview, HrReviewRound
from app.services import org, reviews, tasks
from app.services.access import Viewer

TYPES = ("semi_annual", "annual", "ad_hoc")
NAME_MAX = 120                              # hr_cycles.name
ROUND_LABEL_MAX = 40                        # hr_review_rounds.label
COPY_SUFFIX = " (copy)"
CYCLE_FORMS = ("manager", "salaried")       # weighted: P2, once KPI sets exist


def _now() -> datetime:
    return datetime.now(timezone.utc)


def conflict(msg: str) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, msg)


def invalid(msg: str) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, msg)


def check_dates(c: HrCycle) -> None:
    """PR-CYC-04: dates in order."""
    if c.period_end < c.period_start:
        raise invalid("The review period ends before it starts")
    if not (c.assessment_due <= c.share_due <= c.ack_due):
        raise invalid("Due dates must be in order: assessment, then sharing, then acknowledgement")


# ── Who is in the cycle, on which form (PR-CYC-02, PR-CFG-06) ────────────────

def form_for(employee: Employee, overrides: dict) -> str:
    """By hand > Manager tick in Staff > everyone else (salaried and hourly)."""
    chosen = overrides.get(str(employee.id))
    if chosen:
        return chosen
    return "manager" if employee.is_manager else "salaried"


async def population(db: AsyncSession, c: HrCycle) -> list[Employee]:
    rules = c.population or {}
    q = select(Employee).where(Employee.status.in_(("active", "on_leave")))
    if rules.get("department_ids"):
        q = q.where(Employee.department_id.in_([uuid.UUID(d) for d in rules["department_ids"]]))
    if rules.get("pay_types"):
        q = q.where(Employee.pay_type.in_(rules["pay_types"]))
    if rules.get("sources"):
        q = q.where(Employee.source.in_(rules["sources"]))
    if rules.get("job_titles"):
        q = q.where(Employee.job_title.in_(rules["job_titles"]))
    chosen = {e.id: e for e in (await db.execute(q)).scalars()}
    for eid in rules.get("include_ids") or []:
        e = await db.get(Employee, uuid.UUID(eid))
        if e is not None and e.status != "left":
            chosen[e.id] = e
    for eid in rules.get("exclude_ids") or []:
        chosen.pop(uuid.UUID(eid), None)
    return sorted(chosen.values(), key=lambda e: e.display_name.lower())


@dataclass
class Candidate:
    employee: Employee
    form: str
    reviewer: org.Person | None
    dept_manager: org.Person | None
    has_sign_in: bool
    blocks: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def row(self, department: str | None) -> dict:
        e = self.employee
        return {
            "employee_id": str(e.id), "employee_number": e.employee_number, "name": e.display_name,
            "job_title": e.job_title, "department": department, "status": e.status, "pay_type": e.pay_type,
            "is_manager": e.is_manager, "form": self.form,
            "reviewer": self.reviewer.name if self.reviewer else None,
            "reviewer_has_sign_in": bool(self.reviewer and self.reviewer.user_id),
            "paper": not self.has_sign_in, "blocks": self.blocks, "warnings": self.warnings,
        }


async def check(db: AsyncSession, c: HrCycle, employee: Employee) -> Candidate:
    """PR-CYC-03: what blocks a launch, and what is only a warning."""
    code = form_for(employee, c.form_overrides or {})
    res = await org.resolve(db, employee)
    user = await org.active_user_for(db, employee.employee_number)
    cand = Candidate(employee, code, res.reviewer, res.dept_manager, user is not None)
    if code not in CYCLE_FORMS:
        cand.blocks.append("The weighted form needs an approved KPI set for the position (coming with KPIs)")
    if res.reviewer is None:
        cand.blocks.append(res.problem or "No reviewer on the Org Chart")
    elif res.reviewer.user_id is None:
        cand.warnings.append(f"{res.reviewer.name} has no UniOps sign-in: HR will enter this review")
    if employee.status == "on_leave":
        cand.warnings.append("On leave")
    other = (await db.execute(select(HrReview.number).join(HrCycle, HrCycle.id == HrReview.cycle_id).where(
        HrReview.employee_id == employee.id, HrReview.type == c.type, HrCycle.id != c.id,
        HrReview.status.in_(("open", "awaiting_hr"))))).scalar()
    if other:
        cand.warnings.append(f"Already in another open {c.type.replace('_', '-')} review ({other})")
    probation = (await db.execute(select(HrReview.number).where(
        HrReview.employee_id == employee.id, HrReview.type == "probation",
        HrReview.status.in_(("open", "awaiting_hr"))))).scalar()
    if probation:
        cand.warnings.append(f"Probation review still open ({probation})")
    return cand


async def preview(db: AsyncSession, c: HrCycle) -> dict:
    rows = []
    for e in await population(db, c):
        cand = await check(db, c, e)
        rows.append(cand.row(await org.department_name(db, e.department_id)))
    counts = {
        "total": len(rows),
        "by_form": {code: sum(1 for r in rows if r["form"] == code) for code in sorted({r["form"] for r in rows})},
        "in_system": sum(1 for r in rows if not r["paper"]),
        "paper": sum(1 for r in rows if r["paper"]),
        "entered_by_hr": sum(1 for r in rows if r["reviewer"] and not r["reviewer_has_sign_in"]),
        "blocked": sum(1 for r in rows if r["blocks"]),
        "warnings": sum(1 for r in rows if r["warnings"]),
    }
    return {"items": rows, "counts": counts}


# ── Launch and changes ───────────────────────────────────────────────────────

async def _create_review(db: AsyncSession, v: Viewer, c: HrCycle, cand: Candidate) -> HrReview:
    e = cand.employee
    form = await reviews.current_form(db, cand.form)
    review = HrReview(
        id=uuid.uuid4(), number=await reviews._next_number(db, c.period_end.year), type=c.type, form_id=form.id,
        cycle_id=c.id, start_date=c.period_start, period_end=c.period_end, employee_id=e.id,
        employee_number=e.employee_number, employee_name=e.display_name, job_title=e.job_title,
        department_id=e.department_id, department_name=await org.department_name(db, e.department_id),
        hire_date=e.hire_date,
        reviewer_employee_id=cand.reviewer.employee_id, reviewer_user_id=cand.reviewer.user_id,
        reviewer_name=cand.reviewer.name, reviewer_title=cand.reviewer.title,
        dept_manager_employee_id=cand.dept_manager.employee_id if cand.dept_manager else None,
        dept_manager_user_id=cand.dept_manager.user_id if cand.dept_manager else None,
        entered_by_hr=cand.reviewer.user_id is None, created_by=v.user_id)
    db.add(review)
    # The round's label is the cycle name, cut to fit its column (a cycle name may be longer).
    db.add(HrReviewRound(review_id=review.id, seq=1, key=None, label=c.name[:ROUND_LABEL_MAX].rstrip(),
                         due_date=c.assessment_due,
                         stage="assessment", answers={}))
    reviews.log(db, review, v, "started", cycle=c.name, form=cand.form, reviewer=cand.reviewer.name,
                entered_by_hr=review.entered_by_hr)
    await reviews.refresh_tasks(db, review, cycle_too=False)
    return review


async def launch(db: AsyncSession, v: Viewer, c: HrCycle) -> int:
    """PR-CYC-10: one review per employee; reviewer and department manager
    recorded now (PR-ORG-01)."""
    if c.status != "draft":
        raise conflict(f"This cycle is {c.status}")
    check_dates(c)
    cands = [await check(db, c, e) for e in await population(db, c)]
    if not cands:
        raise conflict("Nobody is in this cycle")
    blocked = [x for x in cands if x.blocks]
    if blocked:
        raise conflict(f"{len(blocked)} employee(s) cannot be launched yet: "
                       + "; ".join(f"{x.employee.display_name}: {x.blocks[0]}" for x in blocked[:5]))
    for cand in cands:
        await _create_review(db, v, c, cand)
    c.status, c.launched_at = "launched", _now()
    await tasks.sync_cycle(db, c.id)
    return len(cands)


async def reviews_of(db: AsyncSession, c: HrCycle) -> list[HrReview]:
    return list((await db.execute(select(HrReview).where(HrReview.cycle_id == c.id)
                                  .order_by(HrReview.employee_name))).scalars())


async def add_employee(db: AsyncSession, v: Viewer, c: HrCycle, employee_id: uuid.UUID, form: str | None) -> HrReview:
    """PR-CYC-20: someone joins a launched cycle."""
    if c.status != "launched":
        raise conflict("Employees are added to a launched cycle; in a draft, change the population")
    e = await db.get(Employee, employee_id)
    if e is None or e.status == "left":
        raise invalid("Choose an employee who has not left")
    if any(r.employee_id == e.id and r.status != "withdrawn" for r in await reviews_of(db, c)):
        raise conflict(f"{e.display_name} is already in this cycle")
    if form:
        c.form_overrides = {**(c.form_overrides or {}), str(e.id): form}
    cand = await check(db, c, e)
    if cand.blocks:
        raise conflict(f"{e.display_name}: {cand.blocks[0]}")
    review = await _create_review(db, v, c, cand)
    await tasks.sync_cycle(db, c.id)
    return review


async def extend(db: AsyncSession, v: Viewer, c: HrCycle, *, assessment_due: date | None, share_due: date | None,
                 ack_due: date | None) -> None:
    """PR-CYC-21 for the whole cycle: open rounds follow the new date of their stage."""
    if c.status not in ("draft", "launched"):
        raise conflict(f"This cycle is {c.status}")
    c.assessment_due = assessment_due or c.assessment_due
    c.share_due = share_due or c.share_due
    c.ack_due = ack_due or c.ack_due
    check_dates(c)
    for review in await reviews_of(db, c):
        if review.status != "open":
            continue
        for rnd in await reviews.rounds_of(db, review):
            new = stage_due(c, rnd.stage)
            if new and new != rnd.due_date:
                rnd.due_date = new
        reviews.log(db, review, v, "due_dates_changed", assessment=c.assessment_due.isoformat(),
                    share=c.share_due.isoformat(), acknowledge=c.ack_due.isoformat())
        await reviews.refresh_tasks(db, review, cycle_too=False)
    await tasks.sync_cycle(db, c.id)


def stage_due(c: HrCycle, stage: str) -> date | None:
    return {"assessment": c.assessment_due, "ready_to_share": c.share_due, "acknowledgement": c.ack_due}.get(stage)


async def close(db: AsyncSession, v: Viewer, c: HrCycle, *, force: bool, reason: str | None) -> int:
    """PR-CYC-24: closes when every review is closed or withdrawn, or by HR force
    with a reason (the rest become Closed — incomplete, at the stage reached)."""
    if c.status != "launched":
        raise conflict(f"This cycle is {c.status}")
    open_ = [r for r in await reviews_of(db, c) if r.status in ("open", "awaiting_hr")]
    if open_ and not force:
        raise conflict(f"{len(open_)} review(s) are not finished. Close anyway with a reason, or finish them first.")
    if open_ and not (reason or "").strip():
        raise invalid("Give the reason for closing with reviews unfinished")
    for review in open_:
        rounds = await reviews.rounds_of(db, review)
        reached = next((r.stage for r in rounds if r.stage not in ("closed", "withdrawn")), None)
        for rnd in rounds:
            if rnd.stage not in ("closed", "withdrawn"):
                rnd.stage, rnd.closed_how = "closed", "incomplete"
        review.status, review.closed_at = "closed_incomplete", _now()
        reviews.log(db, review, v, "closed_incomplete", stage_reached=reached, reason=reason.strip())
        await reviews.refresh_tasks(db, review, cycle_too=False)
    c.status, c.closed_at, c.status_reason = "closed", _now(), (reason or "").strip() or None
    await tasks.sync_cycle(db, c.id)
    return len(open_)


async def cancel(db: AsyncSession, v: Viewer, c: HrCycle, reason: str) -> None:
    """PR-CYC-06: from Draft or Launched, with a reason; open reviews are withdrawn."""
    if c.status not in ("draft", "launched"):
        raise conflict(f"This cycle is {c.status}")
    if not (reason or "").strip():
        raise invalid("Give the reason")
    for review in await reviews_of(db, c):
        if review.status in ("open", "awaiting_hr"):
            await reviews.withdraw(db, v, review, f"Cycle cancelled: {reason.strip()}")
    c.status, c.closed_at, c.status_reason = "cancelled", _now(), reason.strip()
    await tasks.sync_cycle(db, c.id)


def _shift(d: date, months: int) -> date:
    """By whole months; a month's last day stays the last day (06-30 -> 12-31)."""
    y, m = divmod(d.month - 1 + months, 12)
    year, month = d.year + y, m + 1
    last = monthrange(year, month)[1]
    if d.day == monthrange(d.year, d.month)[1]:
        return date(year, month, last)
    return date(year, month, min(d.day, last))


def copy(c: HrCycle, v: Viewer) -> HrCycle:
    """PR-CYC-05: same rules and forms, dates shifted by one period."""
    months = {"semi_annual": 6, "annual": 12}.get(c.type, 0) or max(
        1, (c.period_end.year - c.period_start.year) * 12 + c.period_end.month - c.period_start.month + 1)
    return HrCycle(
        name=c.name[:NAME_MAX - len(COPY_SUFFIX)].rstrip() + COPY_SUFFIX, type=c.type, period_start=_shift(c.period_start, months),
        period_end=_shift(c.period_end, months), assessment_due=_shift(c.assessment_due, months),
        share_due=_shift(c.share_due, months), ack_due=_shift(c.ack_due, months), status="draft",
        population=dict(c.population or {}), form_overrides=dict(c.form_overrides or {}),
        copied_from=c.id, created_by=v.user_id)


# ── Dashboard (PR-TRK-01) ────────────────────────────────────────────────────

async def dashboard(db: AsyncSession, c: HrCycle, today: date) -> dict:
    rows = await reviews_of(db, c)
    stages: dict[str, int] = {}
    by_dept: dict[str, dict] = {}
    overdue = paper_waiting = entered_by_hr = done = 0
    for r in rows:
        rnd = (await reviews.rounds_of(db, r))[0]
        key = r.status if r.status != "open" else rnd.stage
        stages[key] = stages.get(key, 0) + 1
        finished = r.status in ("closed", "closed_incomplete")
        d = by_dept.setdefault(r.department_name or "No department", {"total": 0, "done": 0})
        d["total"] += 1
        if r.status != "withdrawn":
            done += finished
            d["done"] += finished
        if r.status == "open" and rnd.due_date < today:
            overdue += 1
        if r.status == "open" and rnd.stage == "acknowledgement" and rnd.ack_mode == "paper":
            paper_waiting += 1
        entered_by_hr += r.entered_by_hr
    counted = sum(1 for r in rows if r.status != "withdrawn")
    return {
        "total": len(rows), "stages": stages, "overdue": overdue, "paper_waiting": paper_waiting,
        "entered_by_hr": entered_by_hr, "done": done,
        "completion": round(100 * done / counted) if counted else 0,
        "by_department": [{"department": k, **val, "completion": round(100 * val["done"] / val["total"]) if val["total"] else 0}
                          for k, val in sorted(by_dept.items())],
    }
