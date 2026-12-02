"""What each person may see of a review (PR-PRV-01: the server filters, not the screen)."""
from __future__ import annotations

from datetime import timedelta

from app.forms import builtin
from app.models.performance import HrReview, HrReviewNote, HrReviewRound
from app.services.access import Access
from app.services.tasks import current_round

STAGE_LABEL = {
    "waiting": "Not started", "assessment": "Assessment", "ready_to_share": "Ready to share",
    "acknowledgement": "Acknowledgement", "closed": "Closed", "withdrawn": "Withdrawn",
}


def _assessor(review: HrReview) -> str | None:
    return "HR" if review.entered_by_hr or review.reviewer_user_id is None else review.reviewer_name


def waiting_on(review: HrReview, rnd: HrReviewRound | None, *, as_employee: bool = False) -> str | None:
    if review.status == "awaiting_hr":
        # PR-PRB-06: to the employee an Extend / Do not confirm waiting for HR
        # looks like the outcome not recorded yet, i.e. still the assessor's step.
        return _assessor(review) if as_employee else "HR"
    if review.status != "open":
        return None
    assessor = _assessor(review)
    if rnd is None:
        return assessor                         # probation outcome
    if rnd.stage in ("assessment", "ready_to_share"):
        return assessor
    if rnd.stage == "acknowledgement":
        return review.employee_name if rnd.ack_mode == "system" else assessor
    return None


def hidden_outcome(review: HrReview, a: Access | None) -> bool:
    """PR-PRB-06: an outcome waiting for HR is not the employee's to see yet,
    so the employee sees the review as still open."""
    return bool(a and a.as_employee and review.status == "awaiting_hr")


def outcome_visible(review: HrReview, a: Access | None) -> bool:
    """The employee sees an outcome only once the review is closed: a review
    withdrawn while its outcome waited for HR never had that outcome."""
    return not (a and a.as_employee) or review.status == "closed"


def summary(review: HrReview, rounds: list[HrReviewRound], a: Access | None = None) -> dict:
    """A list row: no content, only where the review stands (PR-WF-01)."""
    rnd = current_round(rounds)
    return {
        "id": str(review.id), "number": review.number, "type": review.type, "reason": review.reason,
        "employee_id": str(review.employee_id), "employee_number": review.employee_number,
        "employee_name": review.employee_name, "job_title": review.job_title,
        "department_name": review.department_name, "reviewer_name": review.reviewer_name,
        "entered_by_hr": review.entered_by_hr, "start_date": review.start_date.isoformat(),
        "cycle_id": review.cycle_id and str(review.cycle_id),
        "period_end": review.period_end and review.period_end.isoformat(),
        # PR-PRB-06: an Extend / Do not confirm waiting for HR is not the employee's to see yet.
        "status": "open" if hidden_outcome(review, a) else review.status,
        "outcome": review.outcome if outcome_visible(review, a) else None,
        "current_round": rnd.label if rnd else None,
        "stage": rnd.stage if rnd else None, "stage_label": STAGE_LABEL.get(rnd.stage) if rnd else None,
        "due_date": rnd.due_date.isoformat() if rnd else None,
        "waiting_on": waiting_on(review, rnd, as_employee=bool(a and a.as_employee)),
        "rounds": [{"seq": r.seq, "label": r.label, "due_date": r.due_date.isoformat(), "stage": r.stage,
                    "closed_how": r.closed_how} for r in rounds],
    }


def _round(r: HrReviewRound, definition: dict, a: Access, grace_days: int) -> dict:
    visible = not a.as_employee or r.stage in ("acknowledgement", "closed")   # PR-WF-02
    out = {
        "seq": r.seq, "key": r.key, "label": r.label, "due_date": r.due_date.isoformat(), "stage": r.stage,
        "stage_label": STAGE_LABEL.get(r.stage), "closed_how": r.closed_how,
        "meeting_date": r.meeting_date and r.meeting_date.isoformat(), "shared_at": r.shared_at,
        "ack_mode": r.ack_mode, "acknowledged_at": r.acknowledged_at, "signed_on": r.signed_on and r.signed_on.isoformat(),
        "refused": r.refused, "witness": r.witness, "submitted_at": r.submitted_at,
        "employee_comments": r.employee_comments if visible else None, "disagree": r.disagree if visible else False,
        # PR-RES-09: HR may close it as not acknowledged after this day.
        "not_acknowledged_after": (r.due_date + timedelta(days=grace_days)).isoformat()
        if a.full and r.stage == "acknowledgement" else None,
    }
    if visible:
        answers = r.answers or {}
        out["answers"] = answers
        out["overall_label"] = builtin.scale_label(definition, answers.get("overall"))
        out["score"] = builtin.score(definition, answers)
        if not a.as_employee and r.stage == "assessment":
            out["missing"] = builtin.missing(definition, answers, r.key)
    else:
        out["answers"] = None
    return out


def detail(review: HrReview, rounds: list[HrReviewRound], definition: dict, a: Access,
           notes: list[HrReviewNote], events: list, files: list, *, ack_grace_days: int = 10) -> dict:
    out = summary(review, rounds, a)
    out |= {
        "form": definition, "hire_date": review.hire_date and review.hire_date.isoformat(),
        "reviewer_title": review.reviewer_title, "outcome_note": review.outcome_note if a.full else None,
        "extended_to": (review.extended_to and review.extended_to.isoformat()) if outcome_visible(review, a) else None,
        "withdrawn_reason": review.withdrawn_reason, "my_roles": sorted(a.roles),
        "can_assess": a.can_assess(review),
        "rounds": [_round(r, definition, a, ack_grace_days) for r in rounds],
        # PR-EXE-04: private notes never reach the employee.
        "notes": [{"id": str(n.id), "author": n.author_name, "shared": n.shared, "body": n.body,
                   "created_at": n.created_at} for n in notes if a.full or n.shared],
        "files": [{"id": str(f.id), "round_seq": f.round_seq, "file_name": f.file_name, "size": f.size,
                   "uploaded_at": f.uploaded_at} for f in files] if a.full else [],
        "events": [{"action": e.action, "round_seq": e.round_seq, "actor": e.actor_name, "detail": e.detail,
                    "at": e.at} for e in events] if a.full else [],
    }
    return out
