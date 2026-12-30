"""Budget plan approval (ISS-0389 point 1, ISS-0403 point 2).

BPAPR-002: the Department Manager step goes to the manager of the user who
SUBMITS the plan, not of the user who created it.
BPAPR-004: the approve / revise task names the cost center as "CODE — Name".
"""
import uuid

import pytest
from sqlalchemy import select, text

from app.crud.engine import execute_action, preflight_submit
from app.models.budget_plan import BudgetPlan
from app.models.config import CompanyConfig
from app.models.task import Task
from app.models.user import User

_WORKFLOW = [
    {"id": "dept_mgr", "role": "dept_manager", "label": "Department Manager"},
    {"id": "finance_mgr", "role": "finance_manager", "label": "Finance Manager"},
]


async def _tables(db):
    conn = await db.connection()
    await conn.execute(text("DROP TABLE IF EXISTS budget_plans CASCADE"))
    await conn.run_sync(BudgetPlan.__table__.create)
    await conn.execute(text("DROP TABLE IF EXISTS cost_centers CASCADE"))
    await conn.execute(text(
        "CREATE TABLE cost_centers (id uuid PRIMARY KEY, code text, name text, department_id uuid)"))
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


async def _world(db):
    it, fin = uuid.uuid4(), uuid.uuid4()
    p = {
        "creator": User(id=uuid.uuid4(), full_name="IT staff", role="requester",
                        department_id=it, is_active=True),
        "bp": User(id=uuid.uuid4(), full_name="Finance BP", role="finance_bp",
                   department_id=fin, is_active=True),
        "it_mgr": User(id=uuid.uuid4(), full_name="IT manager", role="dept_manager",
                       department_id=it, is_active=True),
        "fin_mgr": User(id=uuid.uuid4(), full_name="Finance dept manager", role="dept_manager",
                        department_id=fin, is_active=True),
    }
    db.add_all(p.values())
    await db.flush()
    cc = uuid.uuid4()
    await db.execute(text(
        "INSERT INTO cost_centers (id, code, name, department_id) "
        "VALUES (:id, 'CC-OPS-01', 'Operations', :d)"), {"id": cc, "d": it})
    plan = BudgetPlan(id=uuid.uuid4(), cost_center_id=cc, fiscal_year=2024, status="draft",
                      created_by=p["creator"].id, version=1, is_current=True)
    db.add(plan)
    await db.commit()
    return p, plan


async def _open_approve_tasks(db, plan_id):
    return (await db.execute(
        select(Task).where(Task.document_id == plan_id, Task.is_completed.is_(False),
                           Task.type == "approve_budget_plan")
        .execution_options(populate_existing=True))).scalars().all()


async def test_dept_manager_step_goes_to_the_submitters_manager(plan_db):
    db = plan_db
    p, plan = await _world(db)

    await execute_action(db, "budget_plan", plan.id, "submit", p["bp"].id, "finance_bp")
    await db.commit()

    tasks = await _open_approve_tasks(db, plan.id)
    assert [t.assigned_user_id for t in tasks] == [p["fin_mgr"].id]

    # The same routing holds on the next action: the creator's manager may not
    # approve, the submitter's manager may.
    plan_id, it_mgr_id, fin_mgr_id = plan.id, p["it_mgr"].id, p["fin_mgr"].id  # rollback expires the objects
    with pytest.raises(Exception):
        await execute_action(db, "budget_plan", plan_id, "approve", it_mgr_id, "dept_manager")
    await db.rollback()
    result = await execute_action(db, "budget_plan", plan_id, "approve",
                                  fin_mgr_id, "dept_manager")
    await db.commit()
    assert result.approval_step_idx == 1


async def test_creator_who_submits_keeps_their_own_manager(plan_db):
    db = plan_db
    p, plan = await _world(db)
    await execute_action(db, "budget_plan", plan.id, "submit", p["creator"].id, "requester")
    await db.commit()
    tasks = await _open_approve_tasks(db, plan.id)
    assert [t.assigned_user_id for t in tasks] == [p["it_mgr"].id]


async def test_preflight_checks_the_would_be_submitters_department(plan_db):
    db = plan_db
    p, plan = await _world(db)
    # The submitter's department has no manager: preflight must say so even
    # though the creator's department has one.
    p["fin_mgr"].is_active = False
    await db.commit()
    checks = await preflight_submit(db, "budget_plan", plan.id, submitter_id=p["bp"].id)
    routing = next(c for c in checks if c.id == "approver_routing")
    assert routing.passed is False


async def test_task_names_the_cost_center(plan_db):
    db = plan_db
    p, plan = await _world(db)
    await execute_action(db, "budget_plan", plan.id, "submit", p["creator"].id, "requester")
    await db.commit()
    (task,) = await _open_approve_tasks(db, plan.id)
    assert task.title == "Approve Budget Plan: BP-FY2024 — CC-OPS-01 — Operations"
    assert task.vendor == "CC-OPS-01 — Operations"

    await execute_action(db, "budget_plan", plan.id, "return", p["it_mgr"].id, "dept_manager",
                         comment="fix it")
    await db.commit()
    revise = (await db.execute(
        select(Task).where(Task.document_id == plan.id, Task.type == "revise_budget_plan")
    )).scalars().one()
    assert revise.title == "Revise Budget Plan: BP-FY2024 — CC-OPS-01 — Operations"
