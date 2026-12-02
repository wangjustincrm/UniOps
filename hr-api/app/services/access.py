"""Who may see and do what on a review (PRD §2, §10; design §3).

The shared uniops_authz gate admits system_admin to everything; PR-ROL-04 says
holding system_admin grants nothing here. So HR access is the permission held
through the user's roles, read with effective_permissions(), which has no
system_admin shortcut.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date

from fastapi import HTTPException, status
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from uniops_authz import effective_permissions

from app.core import clock
from app.models.external import User
from app.models.performance import HrReview, HrViewerGrant

HR_PERMISSION = "hr.performance.admin"
HR_ROLE = "hr_performance"


@dataclass
class Grant:
    department_ids: set[str]
    employee_ids: set[str]

    def covers(self, review: HrReview) -> bool:
        return (str(review.department_id) in self.department_ids if review.department_id else False) \
            or str(review.employee_id) in self.employee_ids


@dataclass
class Viewer:
    user_id: uuid.UUID
    name: str
    employee_number: str | None
    is_hr: bool
    grants: list[Grant] = field(default_factory=list)
    # True when this is the ONE active sign-in carrying employee_number
    # (org.active_user_for): only then does it get the employee view.
    is_linked: bool = False


def today() -> date:
    return clock.today()


async def active_grants(db: AsyncSession, user_id: uuid.UUID) -> list[Grant]:
    rows = (await db.execute(select(HrViewerGrant).where(
        HrViewerGrant.grantee_user_id == user_id, HrViewerGrant.revoked_at.is_(None),
        or_(HrViewerGrant.ends_on.is_(None), HrViewerGrant.ends_on >= today())))).scalars().all()
    return [Grant(set(g.department_ids or []), set(g.employee_ids or [])) for g in rows]


async def viewer(db: AsyncSession, payload: dict) -> Viewer:
    user_id = uuid.UUID(payload["sub"])
    user = await db.get(User, user_id)
    if user is None or not user.is_active:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Your account is not active")
    perms = await effective_permissions(db, user_id, payload.get("role", ""))
    linked = False
    if user.erp_person_code:
        same = (await db.execute(select(func.count()).select_from(User).where(
            User.erp_person_code == user.erp_person_code, User.is_active.is_(True)))).scalar_one()
        linked = same == 1
    return Viewer(user_id=user_id, name=user.full_name, employee_number=user.erp_person_code,
                  is_hr=bool(perms.get(HR_PERMISSION)), grants=await active_grants(db, user_id), is_linked=linked)


def require_hr(v: Viewer) -> None:
    if not v.is_hr:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This needs HR access to Performance Review")


@dataclass
class Access:
    roles: set[str] = field(default_factory=set)   # employee | reviewer | dept_manager | hr | viewer

    @property
    def as_employee(self) -> bool:
        """PR-ROL-01: your own review is seen only through the employee view,
        whatever other roles you hold."""
        return "employee" in self.roles

    @property
    def any(self) -> bool:
        return bool(self.roles)

    @property
    def full(self) -> bool:
        return not self.as_employee and bool(self.roles & {"reviewer", "dept_manager", "hr"})

    def can_assess(self, review: HrReview) -> bool:
        if self.as_employee:
            return False
        if review.entered_by_hr or review.reviewer_user_id is None:
            return "hr" in self.roles
        return "reviewer" in self.roles or "hr" in self.roles


def access_for(v: Viewer, review: HrReview) -> Access:
    a = Access()
    if v.employee_number and v.employee_number == review.employee_number:
        # PR-ROL-01: one's own review only through the employee view, and only
        # for the single active sign-in linked to the employee; a second sign-in
        # carrying the same number sees nothing of it.
        if v.is_linked:
            a.roles.add("employee")
        return a
    if review.reviewer_user_id == v.user_id:
        a.roles.add("reviewer")
    if review.dept_manager_user_id == v.user_id:
        a.roles.add("dept_manager")
    if v.is_hr:
        a.roles.add("hr")
    # PR-ROL-03: a viewer grant opens the CLOSED results it covers, read-only.
    if review.status in CLOSED and any(g.covers(review) for g in v.grants):
        a.roles.add("viewer")
    return a


CLOSED = ("closed", "closed_incomplete")


def history_allowed(v: Viewer, latest: HrReview | None) -> bool:
    """PR-TRK-08: HR, and the reviewer and department manager of the
    employee's latest review (a withdrawn one does not count)."""
    return v.is_hr or (latest is not None and v.user_id in (latest.reviewer_user_id, latest.dept_manager_user_id))


def logged_view(a: Access) -> bool:
    """PR-PRV-03: views by anyone but the employee, reviewer and department
    manager are written to the activity log."""
    return a.any and not (a.roles & {"employee", "reviewer", "dept_manager"})
