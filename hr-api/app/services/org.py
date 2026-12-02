"""Who reviews whom, from Staff and the Org Chart (PRD §11, design §6).

users.supervisor_id is never read: it is left empty on purpose so purchasing
approvals stay simple. The reporting lines are the Org Chart's org_nodes.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.external import Department, Employee, OrgNode, OrgUnit, User
from app.models.performance import HrSetting

DEFAULT_NO_REVIEW = ["Lead Hand"]


@dataclass
class Person:
    employee_id: uuid.UUID | None
    name: str
    title: str | None
    user_id: uuid.UUID | None      # an ACTIVE linked sign-in, or None


@dataclass
class Resolution:
    reviewer: Person | None
    dept_manager: Person | None
    problem: str | None = None     # why no reviewer was found


async def no_review_titles(db: AsyncSession) -> list[str]:
    row = await db.get(HrSetting, "no_review_titles")
    return list(row.value) if row and isinstance(row.value, list) else DEFAULT_NO_REVIEW


async def active_user_for(db: AsyncSession, employee_number: str | None) -> User | None:
    """The sign-in linked to an employee (users.erp_person_code = employee number).
    users.erp_person_code is not unique: when two active sign-ins carry the same
    number, neither is taken as the employee's (no task, no employee view)."""
    if not employee_number:
        return None
    rows = (await db.execute(select(User).where(
        User.erp_person_code == employee_number, User.is_active.is_(True)).limit(2))).scalars().all()
    return rows[0] if len(rows) == 1 else None


async def employee_for_user(db: AsyncSession, user_id: uuid.UUID) -> Employee | None:
    user = await db.get(User, user_id)
    if user is None or not user.erp_person_code:
        return None
    return (await db.execute(select(Employee).where(
        Employee.employee_number == user.erp_person_code))).scalar_one_or_none()


async def person(db: AsyncSession, employee: Employee | None, *, name: str | None = None,
                 title: str | None = None) -> Person:
    user = await active_user_for(db, employee.employee_number) if employee else None
    return Person(employee_id=employee.id if employee else None,
                  name=employee.display_name if employee else (name or "—"),
                  title=title or (employee.job_title if employee else None),
                  user_id=user.id if user else None)


def _skipped(title: str | None, no_review: list[str]) -> bool:
    t = (title or "").lower()
    return any(word.strip().lower() in t for word in no_review if word.strip())


async def resolve(db: AsyncSession, employee: Employee) -> Resolution:
    """PR-ORG-02: the nearest box above the employee whose title is not on the
    "does not review" list. A box without a sign-in means HR enters the review."""
    no_review = await no_review_titles(db)
    dept_manager = None
    if employee.department_id:
        unit = (await db.execute(select(OrgUnit).where(OrgUnit.department_id == employee.department_id))).scalar_one_or_none()
        if unit and unit.head_employee_id and unit.head_employee_id != employee.id:
            dept_manager = await person(db, await db.get(Employee, unit.head_employee_id))

    node = (await db.execute(select(OrgNode).where(OrgNode.employee_id == employee.id))).scalar_one_or_none()
    if node is None:
        return Resolution(None, dept_manager, "The employee is not on the Org Chart's reporting lines.")
    seen = {node.id}
    current = node
    while current.parent_id:
        parent = await db.get(OrgNode, current.parent_id)
        if parent is None or parent.id in seen:
            break
        seen.add(parent.id)
        boss = await db.get(Employee, parent.employee_id) if parent.employee_id else None
        title = parent.title or (boss.job_title if boss else None)
        if not _skipped(title, no_review):
            if boss is not None and boss.status == "left":
                current = parent
                continue
            return Resolution(await person(db, boss, name=parent.name, title=title), dept_manager)
        current = parent
    return Resolution(None, dept_manager, "Nobody suitable is above the employee on the Org Chart.")


async def department_name(db: AsyncSession, department_id: uuid.UUID | None) -> str | None:
    dept = await db.get(Department, department_id) if department_id else None
    return dept.name if dept else None
