"""Who may see and do what on a review (PRD §2, §10; design §3).

The shared uniops_authz gate admits system_admin to everything; PR-ROL-04 says
holding system_admin grants nothing here. So HR access is the permission held
through the user's roles, read with effective_permissions(), which has no
system_admin shortcut.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from uniops_authz import effective_permissions

from app.models.external import User
from app.models.performance import HrReview

HR_PERMISSION = "hr.performance.admin"
HR_ROLE = "hr_performance"


@dataclass
class Viewer:
    user_id: uuid.UUID
    name: str
    employee_number: str | None
    is_hr: bool


async def viewer(db: AsyncSession, payload: dict) -> Viewer:
    user_id = uuid.UUID(payload["sub"])
    user = await db.get(User, user_id)
    if user is None or not user.is_active:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Your account is not active")
    perms = await effective_permissions(db, user_id, payload.get("role", ""))
    return Viewer(user_id=user_id, name=user.full_name, employee_number=user.erp_person_code,
                  is_hr=bool(perms.get(HR_PERMISSION)))


def require_hr(v: Viewer) -> None:
    if not v.is_hr:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This needs HR access to Performance Review")


@dataclass
class Access:
    roles: set[str] = field(default_factory=set)   # employee | reviewer | dept_manager | hr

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
        a.roles.add("employee")
        return a
    if review.reviewer_user_id == v.user_id:
        a.roles.add("reviewer")
    if review.dept_manager_user_id == v.user_id:
        a.roles.add("dept_manager")
    if v.is_hr:
        a.roles.add("hr")
    return a


def logged_view(a: Access) -> bool:
    """PR-PRV-03: views by anyone but the employee, reviewer and department
    manager are written to the activity log."""
    return a.any and not (a.roles & {"employee", "reviewer", "dept_manager"})
