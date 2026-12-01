"""HSE's review of a record once every corrective action on it is closed.

Round 12, Q5 (INC-06): "when all capa's are verified and closed on all forms
that have a capa, put a task on the HSE role 'my actions' to review the form.
allow the task to be clicked on and open the record."

The record is whatever raised the actions — an incident, an inspection form, a
hazard, a JHSC recommendation, a drill, a permit, a piece of safety equipment.
Actions are grouped by their source, as `crud.cause.list_for_source` groups
them; a JHSC action's source is the meeting, so it is reviewed as the
recommendation that owns it.

The task is raised once, when the last open action on the record closes. It is
done when HSE presses Reviewed on it, or — for an incident — when HSE closes
the incident, which is the review. A further action raised afterwards and then
closed raises it again, because there is then something new to review.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.crud.action import OPEN_STATUSES
from app.models.action import Action
from app.models.mirrors import Task
from app.services import tasks as task_service

REVIEWER_ROLE = "ehs_manager"


@dataclass(frozen=True)
class Source:
    doc_type: str
    doc_id: uuid.UUID
    number: str
    noun: str


async def _source(db: AsyncSession, action: Action) -> Source | None:
    st, sid = action.source_type, action.source_id
    if sid is None:
        return None
    if st == "incident":
        from app.models.incident import Incident
        row = await db.get(Incident, sid)
        return row and Source(task_service.DOC_INCIDENT, row.id, row.incident_no, "incident")
    if st == "inspection":
        from app.models.form import FormSubmission
        row = await db.get(FormSubmission, sid)
        return row and Source(task_service.DOC_SUBMISSION, row.id, row.submission_no, "form")
    if st == "hazard":
        from app.models.hazard import Hazard
        row = await db.get(Hazard, sid)
        return row and Source(task_service.DOC_HAZARD, row.id, row.hazard_no, "hazard assessment")
    if st == "drill":
        from app.models.drill import Drill
        row = await db.get(Drill, sid)
        return row and Source(task_service.DOC_DRILL, row.id, row.drill_no, "drill")
    if st == "permit":
        from app.models.permit import Permit
        row = await db.get(Permit, sid)
        return row and Source(task_service.DOC_PERMIT, row.id, row.permit_no, "work permit")
    if st == "asset":
        from app.models.asset import SafetyAsset
        row = await db.get(SafetyAsset, sid)
        return row and Source(task_service.DOC_ASSET, row.id, row.asset_no, "safety equipment")
    if st == "jhsc":
        from app.models.jhsc import JhscMeeting, JhscRecommendation
        rec = (await db.execute(select(JhscRecommendation).where(
            JhscRecommendation.action_id == action.id))).scalar_one_or_none()
        meeting = await db.get(JhscMeeting, rec.meeting_id if rec else sid)
        if rec is not None:
            number = f"{meeting.meeting_no}-{rec.seq}" if meeting else f"Recommendation {rec.seq}"
            return Source(task_service.DOC_JHSC, rec.id, number, "JHSC recommendation")
        return None
    return None


async def _siblings_open(db: AsyncSession, action: Action) -> bool:
    """Whether anything raised from the same record is still open."""
    if action.source_type == "jhsc":
        # One action per recommendation: nothing else shares it.
        return False
    return (await db.execute(select(Action.id).where(
        Action.source_type == action.source_type, Action.source_id == action.source_id,
        Action.id != action.id, Action.status.in_(OPEN_STATUSES)).limit(1))).first() is not None


async def after_action_closed(db: AsyncSession, action: Action) -> Task | None:
    """Raise HSE's review when this was the last open action on its record."""
    if await _siblings_open(db, action):
        return None
    src = await _source(db, action)
    if src is None:
        return None
    already = (await db.execute(select(Task.id).where(
        Task.type == task_service.TASK_REVIEW_CAPAS, Task.document_type == src.doc_type,
        Task.document_id == src.doc_id, Task.is_completed.is_(False)).limit(1))).first()
    if already:
        return None
    return await task_service.open_task(
        db, task_type=task_service.TASK_REVIEW_CAPAS, doc_type=src.doc_type,
        doc_id=src.doc_id, doc_number=src.number,
        title=f"Review {src.number}: every corrective action is closed",
        assigned_role=REVIEWER_ROLE,
        description=f"All the corrective actions on this {src.noun} have been verified and "
                    "closed. Open it and review it.")


async def after_action_raised(db: AsyncSession, action: Action) -> None:
    """★ Review L3: a review asked for while nothing was open is withdrawn when
    another action is raised on the record — its title said every action was
    closed. It is asked for again when that one closes."""
    src = await _source(db, action)
    if src is None:
        return
    await task_service.close_tasks_for(
        db, doc_type=src.doc_type, doc_id=src.doc_id, task_type=task_service.TASK_REVIEW_CAPAS,
        completed_by=None,
        note=f"Withdrawn: {action.action_no} was raised on it. The review is asked for again "
             "when that is closed.")
    await db.flush()


async def close_for(db: AsyncSession, doc_type: str, doc_id: uuid.UUID,
                    user_id: uuid.UUID | None) -> None:
    await task_service.close_tasks_for(
        db, doc_type=doc_type, doc_id=doc_id, task_type=task_service.TASK_REVIEW_CAPAS,
        completed_by=user_id)


# ★ UAT 18: "on each safety equipment and hazard assessment form, create a
# checkbox indicating the HSE review has been completed which will remove it
# from the HSE my actions register." The two records that review is asked for
# on and that had no way to answer it there. The task row keeps who and when
# (completed_by, completed_at) as it does for the Reviewed button; the
# record's own History of changes says it too, so it reads on the record
# without the inbox — the change log is written directly, because the task
# table belongs to epms-api and is not logged here.
REVIEW_ON_RECORD: dict[str, str] = {
    task_service.DOC_HAZARD: "ehs_hazards",
    task_service.DOC_ASSET: "ehs_safety_assets",
}
REVIEW_LOG_FIELD = "HSE review"


@dataclass(frozen=True)
class ReviewState:
    open_task_id: uuid.UUID | None
    reviewed_at: object | None
    reviewed_by_name: str | None


async def review_state(db: AsyncSession, doc_type: str, doc_id: uuid.UUID) -> ReviewState:
    """Whether HSE's review is asked for on this record, and the last one done.

    A review withdrawn because another action was raised (`completed_by` empty)
    is not a review anybody did, so it is not "the last one done"."""
    from app.models.mirrors import User
    open_id = (await db.execute(select(Task.id).where(
        Task.type == task_service.TASK_REVIEW_CAPAS, Task.document_type == doc_type,
        Task.document_id == doc_id, Task.is_completed.is_(False))
        .order_by(Task.created_at.desc()).limit(1))).scalar()
    last = (await db.execute(select(Task.completed_at, User.full_name)
        .outerjoin(User, User.id == Task.completed_by)
        .where(Task.type == task_service.TASK_REVIEW_CAPAS, Task.document_type == doc_type,
               Task.document_id == doc_id, Task.is_completed.is_(True),
               Task.completed_by.is_not(None))
        .order_by(Task.completed_at.desc()).limit(1))).first()
    return ReviewState(open_id, last[0] if last else None, last[1] if last else None)


async def mark_reviewed(db: AsyncSession, task: Task, *, user_id: uuid.UUID,
                        asked: bool = True) -> bool:
    """HSE has reviewed the record — from My Actions (Reviewed) or, ★ UAT 18,
    on the hazard or the safety equipment item itself. Returns whether it was
    still open. `asked` is False for a review HSE recorded with none asked for
    (`record_review`), and the History of changes says so."""
    from datetime import datetime, timezone

    from app.models.change_log import ChangeLogEntry
    from app.models.mirrors import User
    if task.is_completed:
        return False
    now = datetime.now(timezone.utc)
    task.is_completed, task.completed_at, task.completed_by = True, now, user_id
    table = REVIEW_ON_RECORD.get(task.document_type or "")
    if table and task.document_id:
        name = (await db.execute(select(User.full_name).where(User.id == user_id))).scalar()
        db.add(ChangeLogEntry(
            id=uuid.uuid4(), table_name=table, row_id=str(task.document_id),
            row_ref=(task.document_number or None) and task.document_number[:40],
            action="update", field=REVIEW_LOG_FIELD,
            old_value="Asked for" if asked else "Not asked for",
            new_value="Completed", changed_by=user_id, changed_by_name=name, changed_at=now))
    # ★ UAT 19 (round 19 answer): hazards — "mark this item closed." HSE's
    # review of a hazard whose corrective actions are all done closes it.
    if task.document_type == task_service.DOC_HAZARD and task.document_id:
        await close_hazard_if_done(db, task.document_id)
    await db.flush()
    return True


async def _record_number(db: AsyncSession, doc_type: str, doc_id: uuid.UUID) -> str | None:
    if doc_type == task_service.DOC_HAZARD:
        from app.models.hazard import Hazard
        row = await db.get(Hazard, doc_id)
        return row.hazard_no if row else None
    if doc_type == task_service.DOC_ASSET:
        from app.models.asset import SafetyAsset
        row = await db.get(SafetyAsset, doc_id)
        return row.asset_no if row else None
    return None


async def record_review(db: AsyncSession, doc_type: str, doc_id: uuid.UUID, *,
                        user_id: uuid.UUID) -> bool:
    """★ UAT 19, TC-09: "while not a checkbox, the reviewed button on the my
    actions does the same thing." The box on a hazard or a safety equipment
    item is there for HSE whether or not a review is asked for, and ticking it
    records one the same way: the open review closes; with none open, a review
    task is written already done — who and when, as the Reviewed button
    leaves it — so the record reads "HSE review completed" and its History of
    changes says it was not asked for. Returns False when the record does not
    exist."""
    state = await review_state(db, doc_type, doc_id)
    if state.open_task_id is not None:
        await mark_reviewed(db, await db.get(Task, state.open_task_id), user_id=user_id)
        return True
    number = await _record_number(db, doc_type, doc_id)
    if number is None:
        return False
    task = await task_service.open_task(
        db, task_type=task_service.TASK_REVIEW_CAPAS, doc_type=doc_type, doc_id=doc_id,
        doc_number=number, title=f"Review {number}", assigned_role=REVIEWER_ROLE,
        description="Reviewed by HSE on the record; no review had been asked for.")
    await mark_reviewed(db, task, user_id=user_id, asked=False)
    return True


# ★ Round 19 answer, hazards: "mark this item closed." `controlled` and
# `eliminated` are HSE's own judgments of the hazard and are left as they are;
# an open one whose corrective actions are all done, and which HSE has
# reviewed, is closed. Reopened by HSE with a reason (crud.hazard.reopen).
HAZARD_CLOSED = "closed"


async def close_hazard_if_done(db: AsyncSession, hazard_id: uuid.UUID) -> bool:
    from app.models.hazard import Hazard
    hazard = await db.get(Hazard, hazard_id)
    if hazard is None or hazard.status != "open":
        return False
    still = (await db.execute(select(Action.id).where(
        Action.source_type == "hazard", Action.source_id == hazard_id,
        Action.status.in_(OPEN_STATUSES)).limit(1))).first()
    if still:
        return False
    hazard.status = HAZARD_CLOSED
    return True

