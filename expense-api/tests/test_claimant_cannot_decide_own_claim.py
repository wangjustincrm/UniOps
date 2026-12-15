"""ISS-0417 / ISS-0423: the claimant never approves, returns or rejects their
own claim (OA.md §7.3 Approve / Return / Reject: "never the claimant").

The page hid the buttons, but a claimant who also holds a shared step (a
Finance BP pool, WF-SELF-002) could decide their own claim by calling
POST /expenses/{id}/action. The endpoint now refuses it before anything is
forwarded to approval-api; anyone else is still forwarded as before.
"""
import uuid
from datetime import date
from unittest.mock import AsyncMock, patch

import pytest

from app.models.expense import ExpenseClaim
from tests.conftest import _client, _make_token


async def _in_review(db_session, claim_type="EXP") -> ExpenseClaim:
    owner = uuid.uuid4()
    claim = ExpenseClaim(
        claim_number=f"{claim_type}-T417-{uuid.uuid4().hex[:6]}", claim_type=claim_type,
        employee_id=owner, employee_name="TEST BP Approver", department_name="Finance",
        submission_date=date(2026, 12, 10), status="in_review", approval_step_idx=1,
        created_by=owner,
    )
    db_session.add(claim)
    await db_session.commit()
    return claim


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["approve", "return", "reject"])
@pytest.mark.parametrize("role", ["finance_bp", "system_admin", "requester"])
@pytest.mark.parametrize("claim_type", ["EXP", "MIL", "TRV", "TRA"])
async def test_claimant_is_refused(db_session, action, role, claim_type):
    claim = await _in_review(db_session, claim_type)
    with patch("app.api.v1.expenses.delegate_action", new=AsyncMock()) as fwd:
        async with _client(_make_token(role, str(claim.employee_id))) as c:
            r = await c.post(f"/api/v1/expenses/{claim.id}/action",
                             json={"action": action, "comment": "self"})
    assert r.status_code == 403, r.text
    assert "claimant" in r.json()["detail"]
    fwd.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["approve", "return", "reject"])
async def test_another_holder_is_still_forwarded(db_session, action):
    claim = await _in_review(db_session)
    with patch("app.api.v1.expenses.delegate_action", new=AsyncMock()) as fwd:
        async with _client(_make_token("finance_bp", str(uuid.uuid4()))) as c:
            r = await c.post(f"/api/v1/expenses/{claim.id}/action", json={"action": action})
    assert r.status_code == 200, r.text
    fwd.assert_awaited_once()
    assert fwd.await_args.args[2] == action


@pytest.mark.asyncio
async def test_claimant_recall_is_not_blocked(db_session):
    """Only the three approval-step decisions are refused; the claimant's own
    actions (recall, cancel) still go to the engine, which owns their rules."""
    claim = await _in_review(db_session)
    with patch("app.api.v1.expenses.delegate_action", new=AsyncMock()) as fwd:
        async with _client(_make_token("requester", str(claim.employee_id))) as c:
            r = await c.post(f"/api/v1/expenses/{claim.id}/action", json={"action": "recall"})
    assert r.status_code == 200, r.text
    fwd.assert_awaited_once()
