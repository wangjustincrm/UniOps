"""Review cycles and the HR review list (PRD §4, §6). HR only."""
from __future__ import annotations

import io
import uuid
from datetime import date
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, status
from fastapi.responses import Response
from openpyxl import Workbook
from pydantic import BaseModel, Field
from sqlalchemy import distinct, insert, or_, select

from app.core import clock
from app.core.deps import Db, Payload
from app.models.external import Department, Employee
from app.models.performance import HrCycle, HrForm, HrReview, HrReviewEvent
from app.services import access, cycles, reviews, views

router = APIRouter(prefix="/performance", tags=["performance-cycles"])


async def _hr(db, payload):
    v = await access.viewer(db, payload)
    access.require_hr(v)
    return v


async def _cycle(db, cycle_id: uuid.UUID, *, lock: bool = False) -> HrCycle:
    q = select(HrCycle).where(HrCycle.id == cycle_id)
    if lock:
        q = q.with_for_update()
    c = (await db.execute(q)).scalar_one_or_none()
    if c is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Cycle not found")
    return c


def _cycle_view(c: HrCycle) -> dict:
    return {
        "id": str(c.id), "name": c.name, "type": c.type, "status": c.status,
        "period_start": c.period_start.isoformat(), "period_end": c.period_end.isoformat(),
        "assessment_due": c.assessment_due.isoformat(), "share_due": c.share_due.isoformat(),
        "ack_due": c.ack_due.isoformat(), "population": c.population or {},
        "form_overrides": c.form_overrides or {}, "launched_at": c.launched_at, "closed_at": c.closed_at,
        "status_reason": c.status_reason, "created_at": c.created_at,
    }


_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def _text_only(cells) -> None:
    """Names, titles and departments come from ADP and the Org Chart, typed by
    people: a value starting like a formula must stay text in Excel, never run."""
    for cell in cells:
        if isinstance(cell.value, str) and cell.value.startswith(_FORMULA_START):
            cell.data_type = "s"


def _today() -> date:
    return clock.today()


# ── Lookups for the population rules ─────────────────────────────────────────

@router.get("/departments")
async def departments(db: Db, payload: Payload):
    await _hr(db, payload)
    rows = (await db.execute(select(Department).order_by(Department.name))).scalars().all()
    return {"items": [{"id": str(d.id), "name": d.name} for d in rows]}


@router.get("/job-titles")
async def job_titles(db: Db, payload: Payload):
    await _hr(db, payload)
    rows = (await db.execute(select(distinct(Employee.job_title)).where(
        Employee.status != "left", Employee.job_title.is_not(None)).order_by(Employee.job_title))).scalars().all()
    return {"items": list(rows)}


# ── Cycles ───────────────────────────────────────────────────────────────────

class Population(BaseModel):
    department_ids: list[uuid.UUID] = Field(default_factory=list)
    pay_types: list[Literal["hourly", "salaried"]] = Field(default_factory=list)
    sources: list[Literal["adp", "non_adp"]] = Field(default_factory=list)
    job_titles: list[str] = Field(default_factory=list)
    include_ids: list[uuid.UUID] = Field(default_factory=list)
    exclude_ids: list[uuid.UUID] = Field(default_factory=list)

    def as_json(self) -> dict:
        return {k: [str(x) for x in v] for k, v in self.model_dump().items() if v}


class CycleIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    type: Literal["semi_annual", "annual", "ad_hoc"]
    period_start: date
    period_end: date
    assessment_due: date
    share_due: date
    ack_due: date
    population: Population = Field(default_factory=Population)
    form_overrides: dict[uuid.UUID, Literal["manager", "salaried"]] = Field(default_factory=dict)


@router.get("/cycles")
async def list_cycles(db: Db, payload: Payload):
    await _hr(db, payload)
    rows = (await db.execute(select(HrCycle).order_by(HrCycle.period_end.desc(), HrCycle.created_at.desc()))).scalars().all()
    out = []
    for c in rows:
        item = _cycle_view(c)
        if c.status in ("launched", "closed"):
            d = await cycles.dashboard(db, c, _today())
            item |= {"reviews": d["total"], "completion": d["completion"], "overdue": d["overdue"]}
        out.append(item)
    return {"items": out}


@router.post("/cycles", status_code=status.HTTP_201_CREATED)
async def create_cycle(body: CycleIn, db: Db, payload: Payload):
    v = await _hr(db, payload)
    c = HrCycle(name=body.name.strip(), type=body.type, period_start=body.period_start, period_end=body.period_end,
                assessment_due=body.assessment_due, share_due=body.share_due, ack_due=body.ack_due,
                population=body.population.as_json(),
                form_overrides={str(k): val for k, val in body.form_overrides.items()}, created_by=v.user_id)
    cycles.check_dates(c)
    db.add(c)
    await db.flush()
    return {"id": str(c.id)}


@router.get("/cycles/{cycle_id}")
async def get_cycle(cycle_id: uuid.UUID, db: Db, payload: Payload):
    await _hr(db, payload)
    c = await _cycle(db, cycle_id)
    out = _cycle_view(c)
    if c.status == "draft":
        out["preview"] = await cycles.preview(db, c)
    else:
        out["dashboard"] = await cycles.dashboard(db, c, _today())
    return out


@router.put("/cycles/{cycle_id}")
async def update_cycle(cycle_id: uuid.UUID, body: CycleIn, db: Db, payload: Payload):
    """PR-CYC-06: only a draft is edited freely; a launched cycle changes its dates
    through /extend and its people through /employees."""
    await _hr(db, payload)
    c = await _cycle(db, cycle_id, lock=True)
    if c.status != "draft":
        raise HTTPException(status.HTTP_409_CONFLICT, "Only a draft cycle can be edited")
    c.name, c.type = body.name.strip(), body.type
    c.period_start, c.period_end = body.period_start, body.period_end
    c.assessment_due, c.share_due, c.ack_due = body.assessment_due, body.share_due, body.ack_due
    c.population = body.population.as_json()
    c.form_overrides = {str(k): val for k, val in body.form_overrides.items()}
    cycles.check_dates(c)
    return {"ok": True}


@router.post("/cycles/{cycle_id}/launch")
async def launch(cycle_id: uuid.UUID, db: Db, payload: Payload):
    v = await _hr(db, payload)
    n = await cycles.launch(db, v, await _cycle(db, cycle_id, lock=True))
    return {"reviews": n}


@router.post("/cycles/{cycle_id}/copy", status_code=status.HTTP_201_CREATED)
async def copy_cycle(cycle_id: uuid.UUID, db: Db, payload: Payload):
    v = await _hr(db, payload)
    new = cycles.copy(await _cycle(db, cycle_id), v)
    db.add(new)
    await db.flush()
    return {"id": str(new.id)}


class AddEmployee(BaseModel):
    employee_id: uuid.UUID
    form: Literal["manager", "salaried"] | None = None


@router.post("/cycles/{cycle_id}/employees", status_code=status.HTTP_201_CREATED)
async def add_employee(cycle_id: uuid.UUID, body: AddEmployee, db: Db, payload: Payload):
    v = await _hr(db, payload)
    review = await cycles.add_employee(db, v, await _cycle(db, cycle_id, lock=True), body.employee_id, body.form)
    return {"id": str(review.id)}


class Extend(BaseModel):
    assessment_due: date | None = None
    share_due: date | None = None
    ack_due: date | None = None


@router.post("/cycles/{cycle_id}/extend")
async def extend(cycle_id: uuid.UUID, body: Extend, db: Db, payload: Payload):
    v = await _hr(db, payload)
    await cycles.extend(db, v, await _cycle(db, cycle_id, lock=True), assessment_due=body.assessment_due,
                        share_due=body.share_due, ack_due=body.ack_due)
    return {"ok": True}


class CloseIn(BaseModel):
    force: bool = False
    reason: str | None = Field(default=None, max_length=2000)


@router.post("/cycles/{cycle_id}/close")
async def close(cycle_id: uuid.UUID, body: CloseIn, db: Db, payload: Payload):
    v = await _hr(db, payload)
    n = await cycles.close(db, v, await _cycle(db, cycle_id, lock=True), force=body.force, reason=body.reason)
    return {"closed_incomplete": n}


class Reason(BaseModel):
    reason: str = Field(min_length=1, max_length=2000)


@router.post("/cycles/{cycle_id}/cancel")
async def cancel(cycle_id: uuid.UUID, body: Reason, db: Db, payload: Payload):
    v = await _hr(db, payload)
    await cycles.cancel(db, v, await _cycle(db, cycle_id, lock=True), body.reason)
    return {"ok": True}


# ── HR review list (PR-TRK-02) ───────────────────────────────────────────────

async def _list(db, *, cycle_id, type_, stage, department_id, form, reviewer, overdue, paper, search, status_):
    q = select(HrReview, HrForm.code).join(HrForm, HrForm.id == HrReview.form_id)
    if cycle_id:
        q = q.where(HrReview.cycle_id == cycle_id)
    if type_:
        q = q.where(HrReview.type == type_)
    if status_ == "active":
        q = q.where(HrReview.status.in_(("open", "awaiting_hr")))
    elif status_:
        q = q.where(HrReview.status == status_)
    if department_id:
        q = q.where(HrReview.department_id == department_id)
    if form:
        q = q.where(HrForm.code == form)
    if reviewer:
        q = q.where(HrReview.reviewer_name.ilike(f"%{reviewer.strip()}%"))
    if search:
        like = f"%{search.strip()}%"
        q = q.where(or_(HrReview.employee_name.ilike(like), HrReview.employee_number.ilike(like), HrReview.number.ilike(like)))
    rows = (await db.execute(q.order_by(HrReview.employee_name))).all()
    today = _today()
    active_reviewers, linked = await reviews.sign_ins(db, [review for review, _ in rows])
    out = []
    for review, code in rows:
        rounds = await reviews.rounds_of(db, review)
        row = views.summary(review, rounds)
        rnd = next((r for r in rounds if r.stage not in ("closed", "withdrawn", "waiting")), None)
        row["form"] = code
        row["overdue_days"] = (today - rnd.due_date).days if review.status == "open" and rnd and rnd.due_date < today else 0
        employee_user = linked.get(review.employee_number)
        row["paper"] = employee_user is None
        row["last_activity"] = review.updated_at
        row["reviewer_inactive"] = reviews.stuck_on_reviewer(
            review, rounds, review.reviewer_user_id in active_reviewers, employee_user)
        # The dashboard's buckets (services/cycles.py dashboard): an open review by
        # its stage, any other by its status (closed, closed_incomplete, withdrawn…).
        if stage and (row["stage"] if review.status == "open" else review.status) != stage:
            continue
        # Overdue (PR-TRK-03) also lists what is stuck on an inactive reviewer (PR-ORG-06).
        if overdue and not (row["overdue_days"] or row["reviewer_inactive"]):
            continue
        if paper is not None and row["paper"] != paper:
            continue
        out.append(row)
    return out


@router.get("/reviews")
async def list_reviews(db: Db, payload: Payload, cycle_id: uuid.UUID | None = None,
                       type: str | None = None, stage: str | None = None, department_id: uuid.UUID | None = None,
                       form: str | None = None, reviewer: str | None = None, overdue: bool = False,
                       paper: bool | None = None, search: str | None = None,
                       status_: str | None = Query(default="active", alias="status")):
    await _hr(db, payload)
    return {"items": await _list(db, cycle_id=cycle_id, type_=type, stage=stage, department_id=department_id,
                                 form=form, reviewer=reviewer, overdue=overdue, paper=paper, search=search,
                                 status_=status_)}


@router.get("/reviews-export")
async def export_reviews(db: Db, payload: Payload, cycle_id: uuid.UUID | None = None,
                         type: str | None = None, stage: str | None = None, department_id: uuid.UUID | None = None,
                         form: str | None = None, reviewer: str | None = None, overdue: bool = False,
                         paper: bool | None = None, search: str | None = None,
                         status_: str | None = Query(default="active", alias="status")):
    """Where every review stands, no content (PR-TRK-02); the export is logged (PR-PRV-03)."""
    v = await _hr(db, payload)
    rows = await _list(db, cycle_id=cycle_id, type_=type, stage=stage, department_id=department_id, form=form,
                       reviewer=reviewer, overdue=overdue, paper=paper, search=search, status_=status_)
    wb = Workbook()
    ws = wb.active
    ws.title = "Reviews"
    ws.append(["Review", "Employee", "Employee No.", "Department", "Job Title", "Form", "Reviewer", "Paper",
               "Status", "Stage", "Waiting On", "Due", "Days Overdue"])
    for r in rows:
        ws.append([r["number"], r["employee_name"], r["employee_number"], r["department_name"], r["job_title"],
                   r["form"], r["reviewer_name"], "Yes" if r["paper"] else "No", r["status"], r["stage_label"],
                   r["waiting_on"], date.fromisoformat(r["due_date"]) if r["due_date"] else None, r["overdue_days"] or None])
        _text_only(ws[ws.max_row])
    # One insert for the whole export (PR-PRV-03), not a query per row.
    if rows:
        await db.execute(insert(HrReviewEvent), [
            {"id": uuid.uuid4(), "review_id": uuid.UUID(r["id"]), "actor_user_id": v.user_id, "actor_name": v.name,
             "action": "exported", "detail": {}} for r in rows])
    buf = io.BytesIO()
    wb.save(buf)
    return Response(buf.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="reviews-{_today().isoformat()}.xlsx"',
                             "Access-Control-Expose-Headers": "Content-Disposition"})
