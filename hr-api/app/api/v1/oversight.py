"""Viewer grants, reminders, the overdue view and employee history
(PRD PR-ROL-03, PR-CFG-09, PR-CYC-23, PR-TRK-03, PR-TRK-05, PR-TRK-08)."""
from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import or_, select

from app.core import clock
from app.core.deps import Db, Payload
from app.forms import builtin
from app.models.external import Employee, User
from app.models.performance import HrReview, HrViewerGrant
from app.services import access, reminders, reviews, views
from app.services.access import CLOSED

router = APIRouter(prefix="/performance", tags=["performance-oversight"])


async def _hr(db, payload):
    v = await access.viewer(db, payload)
    access.require_hr(v)
    return v


# ── Viewer grants (HR) ───────────────────────────────────────────────────────

def _grant_view(g: HrViewerGrant, today: date) -> dict:
    active = g.revoked_at is None and (g.ends_on is None or g.ends_on >= today)
    return {"id": str(g.id), "grantee_user_id": str(g.grantee_user_id), "grantee_name": g.grantee_name,
            "department_ids": g.department_ids, "employee_ids": g.employee_ids, "ends_on": g.ends_on and g.ends_on.isoformat(),
            "note": g.note, "granted_by_name": g.granted_by_name, "created_at": g.created_at,
            "revoked_at": g.revoked_at, "revoked_by_name": g.revoked_by_name, "active": active}


@router.get("/users")
async def search_users(db: Db, payload: Payload, search: str = Query(min_length=1)):
    """Someone to grant access to (HR)."""
    await _hr(db, payload)
    like = f"%{search.strip()}%"
    rows = (await db.execute(select(User).where(User.is_active.is_(True), or_(User.full_name.ilike(like), User.email.ilike(like)))
                             .order_by(User.full_name).limit(20))).scalars().all()
    return {"items": [{"id": str(u.id), "name": u.full_name, "email": u.email} for u in rows]}


@router.get("/grants")
async def list_grants(db: Db, payload: Payload):
    await _hr(db, payload)
    rows = (await db.execute(select(HrViewerGrant).order_by(HrViewerGrant.created_at.desc()))).scalars().all()
    today = access.today()
    return {"items": [_grant_view(g, today) for g in rows]}


class GrantIn(BaseModel):
    grantee_user_id: uuid.UUID
    department_ids: list[uuid.UUID] = Field(default_factory=list)
    employee_ids: list[uuid.UUID] = Field(default_factory=list)
    ends_on: date | None = None
    note: str | None = Field(default=None, max_length=1000)


@router.post("/grants", status_code=status.HTTP_201_CREATED)
async def create_grant(body: GrantIn, db: Db, payload: Payload):
    """Every grant is recorded: who, to whom, the scope, the end date (PR-ROL-03)."""
    v = await _hr(db, payload)
    user = await db.get(User, body.grantee_user_id)
    if user is None or not user.is_active:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Choose an active user")
    if not body.department_ids and not body.employee_ids:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Choose departments or employees")
    if body.ends_on and body.ends_on < access.today():
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "The end date is in the past")
    g = HrViewerGrant(grantee_user_id=user.id, grantee_name=user.full_name,
                      department_ids=[str(x) for x in body.department_ids], employee_ids=[str(x) for x in body.employee_ids],
                      ends_on=body.ends_on, note=(body.note or "").strip() or None, granted_by=v.user_id, granted_by_name=v.name)
    db.add(g)
    await db.flush()
    return {"id": str(g.id)}


@router.post("/grants/{grant_id}/revoke")
async def revoke_grant(grant_id: uuid.UUID, db: Db, payload: Payload):
    v = await _hr(db, payload)
    g = await db.get(HrViewerGrant, grant_id)
    if g is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Grant not found")
    if g.revoked_at is None:
        g.revoked_at, g.revoked_by_name = datetime.now(timezone.utc), v.name
    return {"ok": True}


@router.get("/shared")
async def shared_with_me(db: Db, payload: Payload):
    """The closed reviews my viewer grants cover (PR-ROL-03)."""
    v = await access.viewer(db, payload)
    if not v.grants:
        return {"items": [], "has_grants": False}
    depts = {d for g in v.grants for d in g.department_ids}
    emps = {e for g in v.grants for e in g.employee_ids}
    cond = []
    if depts:
        cond.append(HrReview.department_id.in_([uuid.UUID(d) for d in depts]))
    if emps:
        cond.append(HrReview.employee_id.in_([uuid.UUID(e) for e in emps]))
    rows = (await db.execute(select(HrReview).where(HrReview.status.in_(CLOSED), or_(*cond),
                                                    HrReview.employee_number != (v.employee_number or ""))
                             .order_by(HrReview.closed_at.desc()))).scalars().all()
    return {"items": [views.summary(r, await reviews.rounds_of(db, r)) for r in rows], "has_grants": True}


# ── Employee history (PR-TRK-08) ─────────────────────────────────────────────

def _final(definition: dict, rounds) -> dict:
    """The review's result: the last checkpoint's overall rating, or the
    weighted form's calculated level."""
    for r in sorted(rounds, key=lambda r: r.seq, reverse=True):
        answers = r.answers or {}
        sc = builtin.score(definition, answers)
        if sc:
            return {"label": sc["level"], "score": sc["total"], "checkpoint": r.label}
        label = builtin.scale_label(definition, answers.get("overall"))
        if label:
            return {"label": label, "score": answers.get("overall"), "checkpoint": r.label}
    return {"label": None, "score": None, "checkpoint": None}


@router.get("/employees/{employee_id}/history")
async def employee_history(employee_id: uuid.UUID, db: Db, payload: Payload):
    """HR, the department manager and the current reviewer (the people on the
    employee's most recent review), and viewers whose grant covers them."""
    v = await access.viewer(db, payload)
    employee = await db.get(Employee, employee_id)
    if employee is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Employee not found")
    rows = await reviews.history_of(db, employee_id)
    if v.employee_number == employee.employee_number:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Employee not found")    # own reviews: My reviews
    allowed = access.history_allowed(v, reviews.latest_of(rows))
    visible = [r for r in rows if allowed or "viewer" in access.access_for(v, r).roles]
    if not visible:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Employee not found")
    out = []
    for r in visible:
        rounds = await reviews.rounds_of(db, r)
        row = views.summary(r, rounds)
        # Only a finished review has a result; an open one's ratings may be a draft.
        row["result"] = _final(await reviews.form_of(db, r), rounds) if r.status in CLOSED else None
        out.append(row)
        if not (v.user_id in (r.reviewer_user_id, r.dept_manager_user_id)):
            reviews.log(db, r, v, "history_viewed")
    return {"employee": {"id": str(employee.id), "name": employee.display_name, "employee_number": employee.employee_number,
                         "job_title": employee.job_title, "hire_date": employee.hire_date and employee.hire_date.isoformat(),
                         "status": employee.status},
            "items": out}


# ── Overdue and reminders (PR-TRK-03, PR-CYC-23) ─────────────────────────────

@router.get("/overdue")
async def overdue(db: Db, payload: Payload):
    """Every open review past its step's due date, with who it waits on, and the
    departments whose late reviews no department manager is told about."""
    await _hr(db, payload)
    from app.api.v1.cycles import _list
    rows = await _list(db, cycle_id=None, type_=None, stage=None, department_id=None, form=None, reviewer=None,
                       overdue=True, paper=None, search=None, status_="active")
    no_manager = await reminders.departments_without_manager(db, clock.today())
    return {"items": rows, "no_manager": [{"department": name, "reviews": n} for name, n in no_manager]}


class RemindIn(BaseModel):
    review_ids: list[uuid.UUID] = Field(min_length=1, max_length=500)


@router.post("/remind")
async def remind(body: RemindIn, db: Db, payload: Payload):
    v = await _hr(db, payload)
    rows = (await db.execute(select(HrReview).where(HrReview.id.in_(body.review_ids),
                                                    HrReview.status.in_(("open", "awaiting_hr"))))).scalars().all()
    n = await reminders.remind(db, list(rows))
    for r in rows:
        reviews.log(db, r, v, "reminder_sent")
    return {"tasks": n, "reviews": len(rows)}
