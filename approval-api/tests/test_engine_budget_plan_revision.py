"""Final approval of a budget plan revision (BPREV-004, ISS-0363).

The revision becomes current and its parent stops being current in one
transaction. `uq_budget_plan_current` allows one current plan per cost center
and year at any moment, and both updates used to go out in one flush, ordered
by id: whenever the revision's random id sorted before its parent's, two plans
were current for a moment and the approval failed with a 500.
"""
import uuid

import pytest
from sqlalchemy import select, text

from app.crud.engine import execute_action
from app.models.budget_plan import BudgetPlan
from app.models.config import CompanyConfig
from app.models.user import User

_WORKFLOW = [{"id": "finance_mgr", "role": "finance_manager", "label": "Finance Manager"}]

LOW = uuid.UUID("00000000-0000-4000-8000-000000000001")
HIGH = uuid.UUID("ffffffff-ffff-4fff-bfff-ffffffffffff")


async def _tables(db):
    """budget-api owns budget_plans; built here with its real partial unique
    index (budget-api alembic 20260518_0002)."""
    conn = await db.connection()
    await conn.execute(text("DROP TABLE IF EXISTS budget_plans CASCADE"))
    await conn.run_sync(BudgetPlan.__table__.create)
    await conn.execute(text(
        "CREATE UNIQUE INDEX uq_budget_plan_current ON budget_plans "
        "(cost_center_id, fiscal_year) WHERE is_current = true"))
    await conn.execute(text("DROP TABLE IF EXISTS cost_centers CASCADE"))
    await conn.execute(text(
        "CREATE TABLE cost_centers (id uuid PRIMARY KEY, code text, name text, department_id uuid)"))
    # The physical columns are varchar(20) (epms-api t0o1p2q3r4s5); the thin
    # mirrors still say 10 and "budget_plan" has 11 characters.
    for table in ("tasks", "approval_events"):
        await conn.execute(text(
            f"ALTER TABLE {table} ALTER COLUMN document_type TYPE varchar(20)"))


@pytest.fixture
async def plan_db(engine_db_session):
    db = engine_db_session
    await _tables(db)
    db.add(CompanyConfig(id=uuid.uuid4(), workflow_defs={"budget_plan": _WORKFLOW},
                         budget_admin_config={}))
    await db.commit()
    yield db
    await db.rollback()
    await db.execute(text("DROP TABLE IF EXISTS budget_plans CASCADE"))
    await db.execute(text("DROP TABLE IF EXISTS cost_centers CASCADE"))
    await db.commit()


async def _people(db):
    owner = User(id=uuid.uuid4(), full_name="Owner", role="requester", is_active=True)
    fm = User(id=uuid.uuid4(), full_name="FM", role="finance_manager", is_active=True)
    db.add_all([owner, fm])
    await db.flush()
    return owner, fm


@pytest.mark.parametrize("parent_id,revision_id", [(HIGH, LOW), (LOW, HIGH)],
                         ids=["revision_id_sorts_first", "parent_id_sorts_first"])
async def test_final_approval_swaps_current_plan(plan_db, parent_id, revision_id):
    db = plan_db
    owner, fm = await _people(db)
    cc = uuid.uuid4()
    db.add(BudgetPlan(id=parent_id, cost_center_id=cc, fiscal_year=2026, status="approved",
                      created_by=owner.id, version=1, is_current=True))
    db.add(BudgetPlan(id=revision_id, cost_center_id=cc, fiscal_year=2026, status="draft",
                      created_by=owner.id, version=2, is_current=False, parent_plan_id=parent_id))
    await db.commit()

    await execute_action(db, "budget_plan", revision_id, "submit", owner.id, "requester")
    result = await execute_action(db, "budget_plan", revision_id, "approve", fm.id, "finance_manager")
    await db.commit()

    assert result.new_status == "approved"
    rows = (await db.execute(select(BudgetPlan).order_by(BudgetPlan.version)
                             .execution_options(populate_existing=True))).scalars().all()
    assert [(r.version, r.status, r.is_current) for r in rows] == [
        (1, "approved", False), (2, "approved", True)]


async def test_first_version_approval_stays_current(plan_db):
    db = plan_db
    owner, fm = await _people(db)
    plan = BudgetPlan(id=uuid.uuid4(), cost_center_id=uuid.uuid4(), fiscal_year=2026,
                      status="draft", created_by=owner.id, version=1, is_current=True)
    db.add(plan)
    await db.commit()
    await execute_action(db, "budget_plan", plan.id, "submit", owner.id, "requester")
    await execute_action(db, "budget_plan", plan.id, "approve", fm.id, "finance_manager")
    await db.commit()
    await db.refresh(plan)
    assert (plan.status, plan.is_current) == ("approved", True)
