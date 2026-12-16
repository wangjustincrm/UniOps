"""Who may submit a draft / returned document (ISS-0228, ISS-0245).

PRD EPMS §3.3.3: `submit` — Who: Creator. Cassie decided on 2026-12-04 that a
System Admin may submit as well, as for recall and cancel. Anyone else who can
open and edit the draft (a Department Manager, an agreement's Owner) is refused.

Checked here in epms-api, before the action is passed to approval-api: the
approval engine is shared with OA, whose submit rules are not part of this
decision.
"""
from fastapi import HTTPException


def assert_creator_submits(created_by, user: dict, what: str) -> None:
    """Refuse a submit by anyone other than the creator or a System Admin.

    `what` names the document in the message ("payment application",
    "agreement"). A document with no recorded creator is left to System Admin.
    """
    if user.get("role") == "system_admin":
        return
    if created_by is not None and str(created_by) == str(user.get("sub")):
        return
    raise HTTPException(
        status_code=403,
        detail=f"Only the person who created this {what} can submit it "
               f"(or a System Admin). Ask them to submit it.",
    )
