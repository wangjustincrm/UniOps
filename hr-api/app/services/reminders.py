"""Reminders (PRD §12, PR-CYC-23, PR-TRK-03; UAT round 1, answers A and B).

hr-api sends no e-mail itself: a task whose notified_at is set back to NULL is
e-mailed again by epms's task notifier, with the same recipient rules,
delegation and personal opt-out as the first time. Each reminder of a task is
recorded in hr_reminders, so it goes out once.

Reminders go out on Mondays only: at the first sweep at or after SEND_TIME
(07:00 company time, America/Toronto; the sweep runs every HR_SWEEP_SECONDS).
Each Monday:

- every open step task that is overdue or due within the next 7 days is
  reminded, at most once that Monday (kind "monday:<date>"). A task created in
  the 12 hours before the send, or on that Monday (before or after 07:00), has
  just been e-mailed and is skipped. A task already reminded at any time that
  Monday, 00:00 to the send (HR's Remind, or a row written by the schedule this
  replaced), is not reminded again. Rows of that old schedule
  ("before", "overdue", "before:<date>", "week:<week>") neither block nor
  trigger a Monday reminder;
- HR's one task counting every overdue review (or one stuck on an inactive
  reviewer, PR-ORG-06) is re-sent while there are any;
- each department manager with overdue reviews in their department has one
  task counting them (no names), re-sent while there are any and completed when
  there are none.
Both summary tasks are created without an e-mail on other days and on Monday
before 07:00 (in the Task Inbox only), so their e-mail is the Monday summary.
A manager without an active sign-in gets none; HR's task counts those reviews
and names the departments (UAT round 2, answer C).

The hr_settings row reminder_days is no longer read (nothing is sent "N days
before" any more); the row is left in place.
"""
from __future__ import annotations

import uuid
from collections import Counter
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import clock
from app.models.external import Employee, OrgUnit, Task, User
from app.models.performance import HrReminder, HrReview, HrReviewRound
from app.services.access import HR_ROLE
from app.services.tasks import PERSONAL_ROLE

HR_DOC_TYPES = ("hr_review", "hr_cycle")
OVERDUE_DOC_TYPE = "hr_overdue"
OVERDUE_TYPE = "chase_overdue_hr_reviews"
# The one HR task counting overdue reviews hangs on a fixed document id.
OVERDUE_DOC_ID = uuid.UUID("5f1b2c3d-0000-4000-8000-0000000000a1")
# A department manager's weekly count (tasks.document_type is 10 characters).
DEPT_DOC_TYPE = "hr_deptdue"
DEPT_TYPE = "chase_dept_overdue_hr_reviews"
WINDOW_DAYS = 7
SEND_TIME = time(7, 0)                     # Monday, company time (America/Toronto)


def sending(today: date) -> bool:
    """Monday, and the send time has come (clock.now(), not just the date)."""
    return today.weekday() == 0 and clock.now() >= clock.local_at(today, SEND_TIME)


def _monday(d: date) -> str:
    return f"monday:{d.isoformat()}"


async def _once(db: AsyncSession, task: Task, kind: str) -> bool:
    """Record the reminder; True only the first time, then re-send the e-mail."""
    done = await db.execute(insert(HrReminder).values(task_id=task.id, kind=kind, sent_at=clock.now())
                            .on_conflict_do_nothing().returning(HrReminder.task_id))
    if done.first() is None:
        return False
    task.notified_at = None
    return True


async def _monday_once(db: AsyncSession, task: Task, today: date) -> bool:
    """This Monday's reminder, once. A reminder recorded earlier the same day
    (HR's Remind, or the schedule this replaced) counts as this Monday's."""
    earlier = (await db.execute(select(HrReminder.task_id).where(
        HrReminder.task_id == task.id, HrReminder.sent_at >= clock.day_start(today),
        HrReminder.sent_at < clock.day_start(today + timedelta(days=1))).limit(1))).first()
    if earlier is not None:
        await db.execute(insert(HrReminder).values(task_id=task.id, kind=_monday(today), sent_at=clock.now())
                         .on_conflict_do_nothing())
        return False
    return await _once(db, task, _monday(today))


async def overdue_reviews(db: AsyncSession, today: date, among: set[uuid.UUID] | None = None) -> set[uuid.UUID]:
    """Open reviews whose current step is past its due date (of `among`, if given)."""
    if among is not None and not among:
        return set()
    q = (select(HrReview.id).join(HrReviewRound, HrReviewRound.review_id == HrReview.id)
         .where(HrReview.status == "open", HrReviewRound.stage.in_(("assessment", "ready_to_share", "acknowledgement")),
                HrReviewRound.due_date < today).distinct())
    if among is not None:
        q = q.where(HrReview.id.in_(among))
    return set((await db.execute(q)).scalars().all())


def overdue_title(late: set, stuck: set) -> str:
    """Each count says what it counts: late reviews, and reviews waiting on a
    reviewer whose sign-in is inactive (late or not). One review can be both."""
    if late and stuck:
        return f"Overdue performance reviews: {len(late)}; waiting on an inactive reviewer: {len(stuck)}"
    if stuck:
        return f"Performance reviews waiting on an inactive reviewer: {len(stuck)}"
    return f"Overdue performance reviews: {len(late)}"


def dept_overdue_title(n: int) -> str:
    return f"Overdue performance reviews in your department: {n}"


async def departments_without_manager(db: AsyncSession, today: date) -> list[tuple[str, int]]:
    """Departments with overdue reviews that no department manager is told about
    (nobody heads the department, or the head has no active sign-in), with how
    many (UAT round 2, answer C). The head's own review is not in it: it has no
    department manager by design."""
    late = await overdue_reviews(db, today)
    if not late:
        return []
    told = select(User.id).where(User.id == HrReview.dept_manager_user_id, User.is_active.is_(True)).exists()
    heads = (select(OrgUnit.id).join(Employee, Employee.id == OrgUnit.head_employee_id)
             .where(OrgUnit.department_id == HrReview.department_id,
                    Employee.employee_number == HrReview.employee_number).exists())
    names = (await db.execute(select(HrReview.department_name).where(
        HrReview.id.in_(late), ~told, ~heads))).scalars().all()
    return sorted(Counter(n or "No department" for n in names).items())


def overdue_description(no_manager: list[tuple[str, int]]) -> str:
    text = "Open Overdue in HR → Performance to see who they are waiting on and send reminders."
    if no_manager:
        text += (" Departments with no manager to receive the weekly summary: "
                 + ", ".join(f"{name} ({n})" for name, n in no_manager) + ".")
    return text


async def sync_overdue_task(db: AsyncSession, today: date) -> int:
    """HR's one task while any review is overdue, or stuck on a reviewer whose
    sign-in is inactive (PR-ORG-06), so HR sees those before they are late.
    Returns how many reviews it is about."""
    from app.services.reviews import stuck_on_inactive_reviewers
    stuck = await stuck_on_inactive_reviewers(db)
    late = await overdue_reviews(db, today)
    n = len(late | stuck)
    send = sending(today)
    task = (await db.execute(select(Task).where(
        Task.document_type == OVERDUE_DOC_TYPE, Task.is_completed.is_(False)))).scalars().first()
    if n == 0:
        if task is not None:
            task.is_completed, task.completed_at = True, datetime.now(timezone.utc)
        return 0
    title = overdue_title(late, stuck)
    description = overdue_description(await departments_without_manager(db, today))
    if task is None:
        task = Task(type=OVERDUE_TYPE, document_type=OVERDUE_DOC_TYPE, document_id=OVERDUE_DOC_ID,
                    document_number="Overdue reviews", assigned_role=HR_ROLE, assigned_user_id=None,
                    title=title, priority="urgent",
                    description=description,
                    # Other days: in the Task Inbox now, e-mailed on Monday.
                    notified_at=None if send else clock.now())
        db.add(task)
        await db.flush()
    else:
        task.title, task.description = title, description
    if send:
        await _monday_once(db, task, today)
    return n


async def dept_overdue_counts(db: AsyncSession, today: date) -> Counter:
    """Overdue reviews per department manager with an active sign-in, as My
    team counts them: the manager's own review is not in it."""
    late = await overdue_reviews(db, today)
    if not late:
        return Counter()
    rows = (await db.execute(
        select(HrReview.dept_manager_user_id).join(User, User.id == HrReview.dept_manager_user_id)
        .where(HrReview.id.in_(late), User.is_active.is_(True),
               HrReview.employee_number != func.coalesce(User.erp_person_code, "")))).scalars().all()
    return Counter(rows)


async def sync_dept_overdue_tasks(db: AsyncSession, today: date) -> int:
    """One task per department manager while their department has overdue
    reviews (UAT round 1, answer A). Returns how many managers have one."""
    counts = await dept_overdue_counts(db, today)
    open_tasks = (await db.execute(select(Task).where(
        Task.document_type == DEPT_DOC_TYPE, Task.is_completed.is_(False)))).scalars().all()
    by_user: dict[uuid.UUID, Task] = {}
    for task in open_tasks:
        if task.assigned_user_id in counts and task.assigned_user_id not in by_user:
            by_user[task.assigned_user_id] = task
        else:
            task.is_completed, task.completed_at = True, datetime.now(timezone.utc)
    monday = sending(today)
    for user_id, n in counts.items():
        task = by_user.get(user_id)
        if task is None:
            task = Task(type=DEPT_TYPE, document_type=DEPT_DOC_TYPE, document_id=user_id,
                        document_number="Department overdue", assigned_role=PERSONAL_ROLE, assigned_user_id=user_id,
                        title=dept_overdue_title(n), priority="normal",
                        description="Open My team → Overdue in my department in HR → Performance to see which reviews are late.",
                        # Other days: in the Task Inbox now, e-mailed on Monday.
                        notified_at=None if monday else clock.now())
            db.add(task)
            await db.flush()
        else:
            task.title = dept_overdue_title(n)
        if monday:
            await _monday_once(db, task, today)
    return len(counts)


async def run(db: AsyncSession, today: date | None = None) -> dict:
    today = today or clock.today()
    sent = {"monday": 0}
    if sending(today):
        tasks = (await db.execute(select(Task).where(
            Task.document_type.in_(HR_DOC_TYPES), Task.is_completed.is_(False), Task.due_date.is_not(None),
            Task.due_date <= today + timedelta(days=WINDOW_DAYS)))).scalars().all()
        # A task created in the last half day, or today, has just been e-mailed.
        fresh = clock.now() - timedelta(hours=12)
        for task in tasks:
            created = task.created_at if task.created_at.tzinfo else task.created_at.replace(tzinfo=timezone.utc)
            if created > fresh or clock.local_date(created) >= today:
                continue
            sent["monday"] += await _monday_once(db, task, today)
    sent["overdue_reviews"] = await sync_overdue_task(db, today)
    sent["dept_managers"] = await sync_dept_overdue_tasks(db, today)
    return sent


async def remind(db: AsyncSession, reviews: list[HrReview]) -> int:
    """PR-CYC-23: HR re-sends the open tasks of these reviews now. A cycle
    review's reviewer task is the reviewer's one task for the cycle."""
    now = datetime.now(timezone.utc).strftime("%Y%m%d%H%M")
    seen: set[uuid.UUID] = set()
    for review in reviews:
        q = select(Task).where(Task.is_completed.is_(False), Task.document_type == "hr_review",
                               Task.document_id == review.id)
        found = list((await db.execute(q)).scalars())
        if review.cycle_id is not None:
            cq = select(Task).where(Task.is_completed.is_(False), Task.document_type == "hr_cycle",
                                    Task.document_id == review.cycle_id)
            cq = cq.where(Task.assigned_user_id == review.reviewer_user_id) if review.reviewer_user_id and not review.entered_by_hr \
                else cq.where(Task.assigned_user_id.is_(None))
            found += list((await db.execute(cq)).scalars())
        for task in found:
            if task.id not in seen:
                seen.add(task.id)
                await _once(db, task, f"manual:{now}")
    return len(seen)
