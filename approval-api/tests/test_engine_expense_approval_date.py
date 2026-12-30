"""Two things the engine left undone on OA claims.

ISS-0390: the engine stamps approved_at on every document that has it, but the
claim mirror did not map the column, so 27 approved claims had no approval date
and AP Cash Flow fell back to the creation date (FINANCE.md FIN-CF-09).

ISS-0404: submit was the one action that closed no task, so the claimant kept
"Revise General Expense" after sending the claim back.
"""
import uuid
from decimal import Decimal

import sqlalchemy as sa

from app.crud.engine import execute_action
from app.models.config import CompanyConfig
from app.models.expense import ExpenseClaim
from app.models.task import Task
from app.models.user import User


async def _seed(db, claim_type="EXP"):
    dept = uuid.uuid4()
    claimant = User(full_name="Claimant", id=uuid.uuid4(), role="requester",
                    department_id=dept, is_active=True)
    fm = User(full_name="Finance Manager", id=uuid.uuid4(), role="finance_manager", is_active=True)
    gm = User(full_name="GM", id=uuid.uuid4(), role="gm", is_active=True)
    db.add_all([claimant, fm, gm])
    key = claim_type.lower()
    db.add(CompanyConfig(id=uuid.uuid4(), workflow_defs={key: [
        {"id": "fm", "role": "finance_manager", "label": "Finance Manager"},
        {"id": "gm", "role": "gm", "label": "General Manager"}]}))
    claim = ExpenseClaim(
        id=uuid.uuid4(), claim_number=f"{claim_type}-T-{uuid.uuid4().hex[:6]}",
        claim_type=claim_type, status="draft", approval_step_idx=0,
        total_amount=Decimal("10"), employee_name="Claimant", created_by=claimant.id)
    db.add(claim)
    await db.flush()
    return key, claim, claimant, fm, gm


async def _open_types(db, claim):
    return sorted((await db.execute(sa.select(Task.type).where(
        Task.document_id == claim.id, Task.is_completed.is_(False)))).scalars().all())


async def test_the_last_approval_stamps_the_claim(engine_db_session):
    db = engine_db_session
    key, claim, claimant, fm, gm = await _seed(db)
    await execute_action(db, key, claim.id, "submit", claimant.id, "requester")
    await execute_action(db, key, claim.id, "approve", fm.id, "finance_manager")
    stored = sa.text("SELECT approved_at FROM expense_claims WHERE id = :i")
    assert (await db.execute(stored, {"i": claim.id})).scalar_one() is None
    await execute_action(db, key, claim.id, "approve", gm.id, "gm")
    assert claim.status == "approved"
    assert (await db.execute(stored, {"i": claim.id})).scalar_one() is not None


async def test_resubmitting_closes_the_revise_task(engine_db_session):
    for claim_type in ("EXP", "CFM_TRIP"):
        db = engine_db_session
        key, claim, claimant, fm, _gm = await _seed(db, claim_type)
        await execute_action(db, key, claim.id, "submit", claimant.id, "requester")
        await execute_action(db, key, claim.id, "return", fm.id, "finance_manager", comment="x")
        assert await _open_types(db, claim) == [f"revise_{key}"]

        await execute_action(db, key, claim.id, "submit", claimant.id, "requester")

        assert await _open_types(db, claim) == [f"approve_{key}"]
        await db.rollback()
