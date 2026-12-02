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


def needs_upload(ack_mode: str | None, employee_has_sign_in: bool) -> bool:
    """A shared checkpoint waits for a signed copy when it was printed, or when the
    employee has no active sign-in any more (they cannot acknowledge in UniOps).
    One rule for the per-review tasks and the cycle's per-reviewer ones."""
    return ack_mode != "system" or not employee_has_sign_in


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
            if not needs_upload(rnd.ack_mode, bool(employee_user_id)):
                out.append({"type": "acknowledge_hr_review", "role": PERSONAL_ROLE, "user": employee_user_id,
                            "due": None, "title": f"Acknowledge your {kind} ({who}{label})", "seq": rnd.seq})
            else:
                out.append({"type": "upload_signed_hr_review", "role": role, "user": user, "due": None,
                            "title": f"Upload the signed {kind} ({who}{label})", "seq": rnd.seq})
    return out


def waits_on_reviewer(review: HrReview, rounds: list[HrReviewRound], employee_user_id) -> bool:
    """Whether a step of this review is the reviewer's own (a personal task)."""
    return any(d["role"] == PERSONAL_ROLE and d["user"] == review.reviewer_user_id
               for d in desired(review, rounds, employee_user_id))


def _seq(task: Task) -> int | None:
    """The round a task is about. Kept in notify_vars, not parsed from text, so
    rewording a description never re-creates tasks."""
    return (task.notify_vars or {}).get("hr_round")


def _description(seq: int | None) -> str:
    if seq:
        return f"Open checkpoint {seq} of the review in HR → Performance."
    return "Open the review in HR → Performance."


CYCLE_DOC_TYPE = "hr_cycle"
# A cycle review's reviewer steps are one task per reviewer and step for the
# whole cycle (PR-CYC-12), counting the employees; the employee's own
# acknowledgement stays one task per review.
PER_REVIEWER = ("complete_hr_review", "share_hr_review", "upload_signed_hr_review")


async def _apply(db: AsyncSession, *, doc_type: str, doc_id, number: str, want: dict) -> None:
    """Make the open tasks of one document match `want`, keyed without the
    title: a reworded title or a new count updates the task in place instead
    of closing and re-creating it (which would e-mail the person again)."""
    existing = (await db.execute(select(Task).where(
        Task.document_type == doc_type, Task.document_id == doc_id, Task.is_completed.is_(False)))).scalars().all()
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
            db.add(Task(type=d["type"], document_type=doc_type, document_id=doc_id,
                        document_number=number[:40], assigned_role=d["role"], assigned_user_id=d["user"],
                        title=d["title"][:255], due_date=d["due"],
                        description=d.get("description") or _description(d.get("seq")),
                        notify_vars={"hr_round": d["seq"]} if d.get("seq") else None))


async def sync(db: AsyncSession, review: HrReview, rounds: list[HrReviewRound], employee_user_id,
               *, cycle_too: bool = True) -> None:
    items = desired(review, rounds, employee_user_id)
    if review.cycle_id is not None:
        items = [d for d in items if d["type"] not in PER_REVIEWER]
    want = {(d["type"], d["role"], str(d["user"]) if d["user"] else None, d.get("seq")): d for d in items}
    await _apply(db, doc_type=DOC_TYPE, doc_id=review.id, number=review.number, want=want)
    if review.cycle_id is not None and cycle_too:
        await sync_cycle(db, review.cycle_id)


_CYCLE_TITLES = {
    "complete_hr_review": "Complete performance reviews: {name} ({n})",
    "share_hr_review": "Share performance reviews with employees: {name} ({n})",
    "upload_signed_hr_review": "Upload signed performance reviews: {name} ({n})",
}


async def sync_cycle(db: AsyncSession, cycle_id) -> None:
    """One task per reviewer and step for a cycle (PR-CYC-12), from one query.
    It closes by itself when the last of that reviewer's reviews moves on."""
    from app.models.external import User
    from app.models.performance import HrCycle
    await db.flush()
    # The cycle row is locked first, so two recomputes of one cycle (a reviewer's
    # request and the sweep, or two reviewers) run one after the other; the rows
    # read below then include what the previous one committed (READ COMMITTED).
    # Without it both could insert the same task, or write back an old count.
    cycle = (await db.execute(select(HrCycle).where(HrCycle.id == cycle_id).with_for_update())).scalar_one_or_none()
    if cycle is None:
        return
    from sqlalchemy import func
    # One active linked sign-in, as org.active_user_for decides it.
    has_sign_in = select(func.count(User.id)).where(User.erp_person_code == HrReview.employee_number,
                                                    User.is_active.is_(True)).scalar_subquery() == 1
    rows = (await db.execute(
        select(HrReview.entered_by_hr, HrReview.reviewer_user_id, HrReviewRound.stage, HrReviewRound.ack_mode,
               HrReviewRound.due_date, has_sign_in)
        .join(HrReviewRound, HrReviewRound.review_id == HrReview.id)
        .where(HrReview.cycle_id == cycle_id, HrReview.status == "open"))).all()
    groups: dict[tuple, dict] = {}
    for entered_by_hr, reviewer, stage, ack_mode, due, employee_has_sign_in in rows:
        if stage == "assessment":
            kind = "complete_hr_review"
        elif stage == "ready_to_share":
            kind = "share_hr_review"
        elif stage == "acknowledgement" and needs_upload(ack_mode, employee_has_sign_in):
            kind = "upload_signed_hr_review"
        else:
            continue
        role, user = (HR_ROLE, None) if entered_by_hr or reviewer is None else (PERSONAL_ROLE, reviewer)
        g = groups.setdefault((kind, role, str(user) if user else None, None),
                              {"type": kind, "role": role, "user": user, "n": 0, "due": due})
        g["n"] += 1
        if kind != "upload_signed_hr_review" and due and (g["due"] is None or due < g["due"]):
            g["due"] = due
    for g in groups.values():
        g["title"] = _CYCLE_TITLES[g["type"]].format(name=cycle.name, n=g["n"])
        g["description"] = "Open To do in HR → Performance."
        if g["type"] == "upload_signed_hr_review":
            g["due"] = None
    if cycle.status != "launched":
        groups = {}
    await _apply(db, doc_type=CYCLE_DOC_TYPE, doc_id=cycle.id, number=cycle.name, want=groups)
