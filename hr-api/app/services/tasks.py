"""Task Inbox tasks of a review (PRD §12). hr-api owns these task types and
recomputes them from the review's state after every change, so a task closes
itself as soon as its reason goes away (and the sweep re-runs it)."""
from __future__ import annotations


from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.external import Task
from app.models.performance import HrReview, HrReviewRound
from app.services.access import HR_ROLE

DOC_TYPE = "hr_review"
# A personal task needs a role column; this one is held by nobody, so a personal
# task can never turn into a broadcast.
PERSONAL_ROLE = "hr_review_person"
TYPES = ("complete_hr_review", "share_hr_review", "acknowledge_hr_review", "upload_signed_hr_review",
         "record_probation_outcome", "decide_probation_outcome")


def current_round(rounds: list[HrReviewRound]) -> HrReviewRound | None:
    """The earliest round still open. Rounds overlap: once a round is shared
    or printed, the next opens, so a slow signed copy never holds up the
    10-week review."""
    for r in sorted(rounds, key=lambda r: r.seq):
        if r.stage not in ("closed", "withdrawn"):
            return r
    return None


def open_rounds(rounds: list[HrReviewRound]) -> list[HrReviewRound]:
    return [r for r in sorted(rounds, key=lambda r: r.seq) if r.stage not in ("closed", "withdrawn", "waiting")]


def _assessor(review: HrReview) -> tuple[str, object]:
    if review.entered_by_hr or review.reviewer_user_id is None:
        return HR_ROLE, None
    return PERSONAL_ROLE, review.reviewer_user_id


def desired(review: HrReview, rounds: list[HrReviewRound], employee_user_id) -> list[dict]:
    if review.status not in ("open", "awaiting_hr"):
        return []
    # No name in a title: approval delegates can see a delegator's task titles,
    # and the review itself is only shown to people hr-api lets in.
    who = review.number
    kind = "probation review" if review.type == "probation" else "performance review"
    if review.status == "awaiting_hr":
        return [{"type": "decide_probation_outcome", "role": HR_ROLE, "user": None, "due": None,
                 "title": f"Approve a probation outcome ({who})"}]
    live = open_rounds(rounds)
    if not live:
        if current_round(rounds) is not None or review.type != "probation":
            return []
        role, user = _assessor(review)
        return [{"type": "record_probation_outcome", "role": role, "user": user, "due": None,
                 "title": f"Record a probation outcome ({who})"}]
    out = []
    role, user = _assessor(review)
    for rnd in live:
        label = f", {rnd.label}" if review.type == "probation" else ""
        if rnd.stage == "assessment":
            out.append({"type": "complete_hr_review", "role": role, "user": user, "due": rnd.due_date,
                        "title": f"Complete a {kind} ({who}{label})", "seq": rnd.seq})
        elif rnd.stage == "ready_to_share":
            out.append({"type": "share_hr_review", "role": role, "user": user, "due": rnd.due_date,
                        "title": f"Share a {kind} with the employee ({who}{label})", "seq": rnd.seq})
        elif rnd.stage == "acknowledgement":
            if rnd.ack_mode == "system" and employee_user_id:
                out.append({"type": "acknowledge_hr_review", "role": PERSONAL_ROLE, "user": employee_user_id,
                            "due": None, "title": f"Acknowledge your {kind} ({who}{label})", "seq": rnd.seq})
            else:
                out.append({"type": "upload_signed_hr_review", "role": role, "user": user, "due": None,
                            "title": f"Upload the signed {kind} ({who}{label})", "seq": rnd.seq})
    return out


def _seq(task: Task) -> int | None:
    """The round a task is about. Kept in notify_vars, not parsed from text, so
    rewording a description never re-creates tasks."""
    return (task.notify_vars or {}).get("hr_round")


def _description(seq: int | None) -> str:
    if seq:
        return f"Open checkpoint {seq} of the review in HR → Performance."
    return "Open the review in HR → Performance."


async def sync(db: AsyncSession, review: HrReview, rounds: list[HrReviewRound], employee_user_id) -> None:
    # Matched without the title, so rewording a title updates tasks in place
    # instead of closing and re-creating them (which would e-mail everyone again).
    want = {(d["type"], d["role"], str(d["user"]) if d["user"] else None, d.get("seq")): d
            for d in desired(review, rounds, employee_user_id)}
    existing = (await db.execute(select(Task).where(
        Task.document_type == DOC_TYPE, Task.document_id == review.id, Task.is_completed.is_(False)))).scalars().all()
    now = datetime.now(timezone.utc)
    have = set()
    for task in existing:
        key = (task.type, task.assigned_role, str(task.assigned_user_id) if task.assigned_user_id else None,
               _seq(task))
        if key in want and key not in have:
            d = want[key]
            task.title, task.due_date = d["title"][:255], d["due"]
            have.add(key)
        else:
            task.is_completed, task.completed_at = True, now
    for key, d in want.items():
        if key not in have:
            db.add(Task(type=d["type"], document_type=DOC_TYPE, document_id=review.id,
                        document_number=review.number, assigned_role=d["role"], assigned_user_id=d["user"],
                        title=d["title"][:255], due_date=d["due"],
                        description=_description(d.get("seq")),
                        notify_vars={"hr_round": d["seq"]} if d.get("seq") else None))
