"""ISS-0417 / ISS-0423: the claimant never decides their own OA claim.

WF-SELF-001 skips a step whose ONLY holder is the claimant. A step someone
else also holds (a Finance BP pool, a post with two holders) is not skipped —
the other holder approves it (WF-SELF-002). The claimant still holds that step,
so _actor_can_approve let them approve / return / reject their own claim by
calling the engine directly. OA.md §7.3: "never the claimant" — System Admin
included. EPMS documents keep their own rule (EPMS.md §3.3.5).
"""
import uuid
from decimal import Decimal

import pytest
import sqlalchemy as sa

from app.crud.engine import MSG_CLAIMANT_CANNOT_DECIDE, execute_action
from app.models.config import CompanyConfig
from app.models.expense import ExpenseClaim
from app.models.pa import PaymentApplication
from app.models.user import User

_EXP_CHAIN = [
    {"id": "dept_manager", "role": "dept_manager", "label": "Department Manager"},
    {"id": "finance_bp", "role": "finance_bp", "label": "Finance BP"},
]


async def _seed(db):
    dept = uuid.uuid4()
    users = {
        "employee": User(full_name="Employee", id=uuid.uuid4(), role="requester",
                         department_id=dept, is_active=True),
        "dm": User(full_name="Dept Manager", id=uuid.uuid4(), role="dept_manager",
                   department_id=dept, is_active=True),
        # Two Finance BP holders: the pool is shared, so no claimant skip.
        "bp1": User(full_name="BP One", id=uuid.uuid4(), role="finance_bp",
                    department_id=dept, is_active=True),
        "bp2": User(full_name="BP Two", id=uuid.uuid4(), role="finance_bp",
                    department_id=dept, is_active=True),
        "gm": User(full_name="GM", id=uuid.uuid4(), role="gm", is_active=True),
    }
    db.add_all(users.values())
    db.add(CompanyConfig(id=uuid.uuid4(), workflow_defs={
        "exp": _EXP_CHAIN,
        "pa": [{"id": "dept_manager", "role": "dept_manager", "label": "Department Manager"},
               {"id": "gm", "role": "gm", "label": "General Manager"}],
    }))
    await db.flush()
    # Finance BP approvers come from user_roles only (workflow._post_holders).
    for k in ("bp1", "bp2"):
        await db.execute(sa.text(
            "INSERT INTO user_roles (user_id, role_code) VALUES (:u, 'finance_bp')"),
            {"u": users[k].id})
    await db.flush()
    return users


async def _bp_claim_at_finance_bp(db, u):
    """BP One's own claim, approved by the Department Manager, now at Finance BP."""
    c = ExpenseClaim(id=uuid.uuid4(), claim_number=f"EXP-T-{uuid.uuid4().hex[:6]}",
                     claim_type="EXP", status="draft", approval_step_idx=0,
                     total_amount=Decimal("10"), employee_name="BP One",
                     created_by=u["bp1"].id)
    db.add(c)
    await db.flush()
    await execute_action(db, "exp", c.id, "submit", u["bp1"].id, "finance_bp")
    await execute_action(db, "exp", c.id, "approve", u["dm"].id, "dept_manager")
    assert c.status == "in_review" and c.approval_step_idx == 1
    return c


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["approve", "return", "reject"])
@pytest.mark.parametrize("role", ["finance_bp", "system_admin"])
async def test_claimant_holding_shared_step_is_refused(engine_db_session, action, role):
    db = engine_db_session
    u = await _seed(db)
    c = await _bp_claim_at_finance_bp(db, u)

    with pytest.raises(ValueError) as exc:
        await execute_action(db, "exp", c.id, action, u["bp1"].id, role)
    assert str(exc.value) == MSG_CLAIMANT_CANNOT_DECIDE
    assert c.status == "in_review" and c.approval_step_idx == 1


@pytest.mark.asyncio
async def test_other_finance_bp_approves(engine_db_session):
    db = engine_db_session
    u = await _seed(db)
    c = await _bp_claim_at_finance_bp(db, u)

    await execute_action(db, "exp", c.id, "approve", u["bp2"].id, "finance_bp")
    assert c.status == "approved"


@pytest.mark.asyncio
async def test_other_finance_bp_may_return(engine_db_session):
    db = engine_db_session
    u = await _seed(db)
    c = await _bp_claim_at_finance_bp(db, u)

    await execute_action(db, "exp", c.id, "return", u["bp2"].id, "finance_bp")
    assert c.status == "returned"


@pytest.mark.asyncio
async def test_claimant_may_still_recall(engine_db_session):
    db = engine_db_session
    u = await _seed(db)
    c = await _bp_claim_at_finance_bp(db, u)

    await execute_action(db, "exp", c.id, "recall", u["bp1"].id, "finance_bp")
    assert c.status == "draft"


@pytest.mark.asyncio
async def test_epms_submitter_still_approves_own_step(engine_db_session):
    """EPMS.md §3.3.5: a submitter who holds step 1 approves it themselves.
    The new refusal is for OA claims only."""
    db = engine_db_session
    u = await _seed(db)
    pa = PaymentApplication(
        id=uuid.uuid4(), pa_number=f"PA-T-{uuid.uuid4().hex[:4]}", title="DM's own PA",
        status="draft", approval_step_idx=0, payment_amount=Decimal("10"),
        vendor_name="V", currency="CAD", invoice_ids=[], po_id=None, created_by=u["dm"].id)
    db.add(pa)
    await db.flush()

    await execute_action(db, "pa", pa.id, "submit", u["dm"].id, "dept_manager")
    await execute_action(db, "pa", pa.id, "approve", u["dm"].id, "dept_manager")
    assert pa.approval_step_idx == 1
