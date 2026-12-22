"""BPREV-004 in budget-api's own approve path (ISS-0363): the parent stops being
current before the revision becomes current, whatever their ids — the real
unique index uq_budget_plan_current allows only one current plan at any moment."""
import uuid

import pytest

from app.crud import plan as plan_crud
from app.models.plan import BudgetPlan

LOW = uuid.UUID("00000000-0000-4000-8000-000000000001")
HIGH = uuid.UUID("ffffffff-ffff-4fff-bfff-ffffffffffff")


@pytest.mark.asyncio
@pytest.mark.parametrize("parent_id,revision_id", [(HIGH, LOW), (LOW, HIGH)],
                         ids=["revision_id_sorts_first", "parent_id_sorts_first"])
async def test_approve_swaps_current_plan(db_session, parent_id, revision_id):
    db, cc = db_session, uuid.uuid4()
    parent = BudgetPlan(id=parent_id, cost_center_id=cc, fiscal_year=2026, status="approved",
                        is_current=True, version=1, created_by=uuid.uuid4())
    db.add(parent)
    await db.flush()
    revision = BudgetPlan(id=revision_id, cost_center_id=cc, fiscal_year=2026, status="submitted",
                          is_current=False, version=2, parent_plan_id=parent_id,
                          created_by=uuid.uuid4())
    db.add(revision)
    await db.flush()

    await plan_crud.transition_plan(db, revision, "approve", uuid.uuid4())

    await db.refresh(parent)
    assert (parent.is_current, revision.is_current, revision.status) == (False, True, "approved")
