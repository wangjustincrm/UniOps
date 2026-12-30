"""Submit checks only the PR form makes — told to the assistant, enforced by nobody here.

The Submit for Approval button on the PR form refuses a PR before any request
is sent, for reasons the API never looks at. "Why can't I submit this PR?" ran
the server's gates alone, so it said nothing was in the way of a PR the button
refuses (ISS-0269).

Kept apart from doc_preflight on purpose: the submit route raises on every check
listed there, and OBG-007 says this one is enforced by the form while the API
stores whatever is sent. Read by the preflight only; nothing here stops a submit.
"""
from sqlalchemy import select

from app.crud import pr as pr_crud
from app.models.config import CompanyConfig
from app.services.doc_preflight import Check

# Word for word what the form shows (epms PrEditPage / PrCreatePage).
MSG_PR_JUSTIFICATION_REQUIRED = "Justification is required for over-budget PRs"


async def pr_form_checks(db, pr, user: dict, token: str | None) -> list[Check]:
    """The form's own checks this PR would fail.

    Only a check that fails is listed, so a PR it does not apply to (within
    budget, hard_block, justification given) says nothing about it.
    """
    # The form opens for these two only; on any other status the engine's
    # status gate is the whole answer.
    if pr.status not in ("draft", "returned"):
        return []
    if (pr.over_budget_justification or "").strip():
        return []
    # hard_block has no justification field: the engine's own budget gate
    # refuses the PR (OBG-009). Read the way the form reads it, default included.
    cfg = (await db.execute(select(CompanyConfig).limit(1))).scalar_one_or_none()
    mode = ((cfg.budget_admin_config if cfg else None) or {}).get("over_budget_mode")
    if (mode or "fm_gm_opm") == "hard_block":
        return []
    if not await _over_budget(pr, token):
        return []
    # The same people the edit endpoint lets in (api/v1/pr.update_pr).
    mine = str(pr.created_by) == str(user.get("sub")) or user.get("role") == "system_admin"
    return [Check(
        id="over_budget_justification_required", layer="field", passed=False,
        message=MSG_PR_JUSTIFICATION_REQUIRED, fixable_by_user=mine, owner="requester",
        fix_route=f"/pr/{pr.id}/edit#justification-edit" if mine else None,
    )]


async def _over_budget(pr, token: str | None) -> bool:
    """Over budget as the form would find it now; as saved on the PR when the
    budget service has no answer (OBG-001: every save stores the result, and the
    form asks again with the same computation before saving)."""
    over, available = await pr_crud.compute_budget_check(
        pr.budget_code, pr.cost_center_id, pr.amount, bearer_token=token)
    return bool(pr.over_budget) if available is None else over
