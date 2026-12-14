"""Reminders (PRD §12, PR-CYC-23, PR-TRK-03; UAT round 1, answer B).

hr-api sends no e-mail itself: a task whose notified_at is set back to NULL is
e-mailed again by epms's task notifier, with the same recipient rules,
delegation and personal opt-out as the first time. Each reminder of a task is
recorded in hr_reminders, so it goes out once.

Reminders go out on Mondays only (plant day, America/Toronto; the first sweep
after midnight). Each Monday:

- every open step task that is overdue or due within the next 7 days is
  reminded, at most once that Monday (kind "monday:<date>"). A task created in
  the last 12 hours or on that Monday has just been e-mailed and is skipped. A
  task already reminded earlier that day (HR's Remind, or a row written by the
  schedule this replaced) is not reminded again. Rows of that old schedule
  ("before", "overdue", "before:<date>", "week:<week>") neither block nor
  trigger a Monday reminder;
- HR's one task counting every overdue review (or one stuck on an inactive
  reviewer, PR-ORG-06) is re-sent while there are any.

The hr_settings row reminder_days is no longer read (nothing is sent "N days
before" any more); the row is left in place.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import clock
from app.models.external import Task
from app.models.performance import HrReminder, HrReview, HrReviewRound
from app.services.access import HR_ROLE

HR_DOC_TYPES = ("hr_review", "hr_cycle")
OVERDUE_DOC_TYPE = "hr_overdue"
OVERDUE_TYPE = "chase_overdue_hr_reviews"
# The one HR task counting overdue reviews hangs on a fixed document id.
OVERDUE_DOC_ID = uuid.UUID("5f1b2c3d-0000-4000-8000-0000000000a1")
WINDOW_DAYS = 7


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


async def sync_overdue_task(db: AsyncSession, today: date) -> int:
    """HR's one task while any review is overdue, or stuck on a reviewer whose
    sign-in is inactive (PR-ORG-06), so HR sees those before they are late.
    Returns how many reviews it is about."""
    from app.services.reviews import stuck_on_inactive_reviewers
    stuck = await stuck_on_inactive_reviewers(db)
    late = await overdue_reviews(db, today)
    n = len(late | stuck)
    task = (await db.execute(select(Task).where(
        Task.document_type == OVERDUE_DOC_TYPE, Task.is_completed.is_(False)))).scalars().first()
    if n == 0:
        if task is not None:
            task.is_completed, task.completed_at = True, datetime.now(timezone.utc)
        return 0
    title = overdue_title(late, stuck)
    if task is None:
        task = Task(type=OVERDUE_TYPE, document_type=OVERDUE_DOC_TYPE, document_id=OVERDUE_DOC_ID,
                    document_number="Overdue reviews", assigned_role=HR_ROLE, assigned_user_id=None,
                    title=title, priority="urgent",
                    description="Open Overdue in HR → Performance to see who they are waiting on and send reminders.")
        db.add(task)
        await db.flush()
    else:
        task.title = title
    if today.weekday() == 0:
        await _monday_once(db, task, today)
    return n


async def run(db: AsyncSession, today: date | None = None) -> dict:
    today = today or clock.today()
    sent = {"monday": 0}
    if today.weekday() == 0:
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
