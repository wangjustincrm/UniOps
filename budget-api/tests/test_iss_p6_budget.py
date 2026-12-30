"""Batch p6 (Finance / Budget):

* ISS-0389 point 3 — Copy FY n-1 copies the factor breakdowns with the amounts
  (BPLAN-004: a decomposed line is always the sum of its breakdowns).
* ISS-0314 — "% used" is blank (None), not 0%, when the annual budget is 0
  (BBVA-002).
* ISS-0403 point 3 — the monthly summary says whether an approved plan exists
  for the year in scope (BDASH-007).
* ISS-0403 point 4 — the browser may read the export's file name
  (Content-Disposition is an exposed CORS header; BPIE-001).
"""
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.crud import balance as balance_crud
from app.crud import plan as plan_crud
from app.models.catalog import BudgetAccount, BudgetL1
from app.models.plan import BudgetPlan, BudgetPlanBreakdown, BudgetPlanLine

pytestmark = pytest.mark.asyncio


async def _account(db, code="CRM-P6", decomposed=True):
    l1 = BudgetL1(code=f"L1-{code}", name="P6", sort_order=0)
    db.add(l1)
    await db.flush()
    acct = BudgetAccount(code=code, name="P6 account", l1_id=l1.id, sort_order=0,
                         decomposition_enabled=decomposed)
    db.add(acct)
    await db.flush()
    return acct


async def test_copy_from_prev_year_copies_breakdowns(db_session):
    db, cc = db_session, uuid.uuid4()
    acct = await _account(db)
    prev = BudgetPlan(cost_center_id=cc, fiscal_year=2023, status="approved",
                      is_current=True, version=1, created_by=uuid.uuid4())
    target = BudgetPlan(cost_center_id=cc, fiscal_year=2024, status="draft",
                        is_current=True, version=1, created_by=uuid.uuid4())
    db.add_all([prev, target])
    await db.flush()
    prev_line = BudgetPlanLine(plan_id=prev.id, account_id=acct.id, month=1,
                               amount=Decimal("1000.00"))
    target_line = BudgetPlanLine(plan_id=target.id, account_id=acct.id, month=1,
                                 amount=Decimal("0"))
    db.add_all([prev_line, target_line])
    await db.flush()
    db.add_all([
        BudgetPlanBreakdown(plan_line_id=prev_line.id, factor_combo={"brand": "A"},
                            amount=Decimal("600.00")),
        BudgetPlanBreakdown(plan_line_id=prev_line.id, factor_combo={"brand": "B"},
                            amount=Decimal("400.00"), notes="kept"),
    ])
    await db.flush()

    assert await plan_crud.copy_from_prev_year(db, target, uuid.uuid4()) == 1

    await db.refresh(target_line)
    copied = (await db.execute(
        select(BudgetPlanBreakdown).where(BudgetPlanBreakdown.plan_line_id == target_line.id)
    )).scalars().all()
    assert target_line.amount == Decimal("1000.00")
    assert sorted((b.factor_combo["brand"], b.amount, b.notes) for b in copied) == [
        ("A", Decimal("600.00"), None), ("B", Decimal("400.00"), "kept")]
    assert sum(b.amount for b in copied) == target_line.amount
    # The source keeps its own rows.
    src = (await db.execute(
        select(BudgetPlanBreakdown).where(BudgetPlanBreakdown.plan_line_id == prev_line.id)
    )).scalars().all()
    assert len(src) == 2


async def test_used_pct_is_blank_with_a_zero_budget(db_session, monkeypatch):
    db, cc = db_session, uuid.uuid4()
    acct = await _account(db, code="CRM-ZERO", decomposed=False)

    async def _nc(**_kw):
        return {str(acct.id): Decimal("250")}
    monkeypatch.setattr(balance_crud.finance_client, "nc_actuals_by_account", _nc)

    res = await balance_crud.get_actuals_summary(db, cost_center_id=cc, fiscal_year=2026)
    row = next(a for a in res.accounts if a.account_id == acct.id)
    assert row.annual_budget == Decimal("0")
    assert row.actual_spent == Decimal("250")
    assert row.utilisation_pct is None


async def test_used_pct_with_a_budget_is_unchanged(db_session, monkeypatch):
    db, cc = db_session, uuid.uuid4()
    acct = await _account(db, code="CRM-HALF", decomposed=False)
    plan = BudgetPlan(cost_center_id=cc, fiscal_year=2026, status="approved",
                      is_current=True, version=1, created_by=uuid.uuid4())
    db.add(plan)
    await db.flush()
    db.add(BudgetPlanLine(plan_id=plan.id, account_id=acct.id, month=1, amount=Decimal("400")))
    await db.flush()

    async def _nc(**_kw):
        return {str(acct.id): Decimal("100")}
    monkeypatch.setattr(balance_crud.finance_client, "nc_actuals_by_account", _nc)

    res = await balance_crud.get_actuals_summary(db, cost_center_id=cc, fiscal_year=2026)
    row = next(a for a in res.accounts if a.account_id == acct.id)
    assert row.utilisation_pct == 25.0


async def test_monthly_summary_says_when_no_plan_is_approved(db_session):
    db, cc = db_session, uuid.uuid4()
    acct = await _account(db, code="CRM-NOPLAN", decomposed=False)
    res = await balance_crud.get_monthly_actuals_summary(db, cost_center_id=cc, fiscal_year=2031)
    assert res.has_approved_plan is False

    draft = BudgetPlan(cost_center_id=cc, fiscal_year=2031, status="draft",
                       is_current=True, version=1, created_by=uuid.uuid4())
    db.add(draft)
    await db.flush()
    res = await balance_crud.get_monthly_actuals_summary(db, cost_center_id=cc, fiscal_year=2031)
    assert res.has_approved_plan is False

    draft.status = "approved"
    db.add(BudgetPlanLine(plan_id=draft.id, account_id=acct.id, month=2, amount=Decimal("5")))
    await db.flush()
    res = await balance_crud.get_monthly_actuals_summary(db, cost_center_id=cc, fiscal_year=2031)
    assert res.has_approved_plan is True
    # Another cost center's plan does not count for this scope.
    res = await balance_crud.get_monthly_actuals_summary(
        db, fiscal_year=2031, cc_ids=[uuid.uuid4()])
    assert res.has_approved_plan is False


async def test_export_file_name_is_readable_by_the_page(client):
    r = await client.get("/api/v1/health",
                         headers={"Origin": "http://localhost:5173"})
    exposed = r.headers.get("access-control-expose-headers", "").lower()
    assert "content-disposition" in exposed
