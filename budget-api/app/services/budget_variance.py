"""Budget against what was actually spent, per cost centre, with the variance.

Moved from epms-api/app/services/budget_variance.py (assistant split step 3.7,
2026-11-24). The question a controlled query cannot reach: the query layer answers
from one entity and the model may not subtract, so the subtraction happens here.

  plan    budget_plans + budget_plan_lines, approved AND current — the filter the
          dashboard applies.

  actual  finance-api, with the caller's own token. What counts as NC spending is
          its rule; a second copy here would be a second answer.

Who sees which cost centre is the Budget Dashboard's rule, app/core/budget_scope.py
(option A, BUDGET.md BSCOPE-001..003). Before the move the assistant used the
caller's own department only, inactive cost centres included.

`dropped` travels with the answer: an actual that is missing money reads as a cost
centre doing well.
"""
from __future__ import annotations

import uuid
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession
from uniops_assistant_query.ontology import may_view

from app.core.assistant_ontology import REGISTRY
from app.core.budget_scope import resolve_budget_scope
from app.crud import balance as balance_crud
from app.crud import catalog as catalog_crud
from app.models.plan import BudgetPlan, BudgetPlanLine
from app.services import finance_client

_ZERO = Decimal("0")

# Budget plans carry no currency of their own: they are entered against NC's
# local-currency actuals, which are CAD. Said in the answer — without it a Chinese
# reply wrote 元 and 万元 (ISS-0014).
BUDGET_CURRENCY = "CAD"

# The years /balance accepts; another one has no balance.
_BALANCE_YEARS = range(2020, 2101)


def _s(v: Decimal) -> str:
    return str(v.quantize(Decimal("0.01")))


def _refused(scope: dict) -> dict | None:
    """The gate is the budget entities' own keys: someone who cannot query a budget
    plan must not get the same numbers through a route that adds them up."""
    if may_view(REGISTRY["budget_plan"], scope.get("perms") or {}):
        return None
    return {"allowed": False,
            "why": "Seeing budget figures needs budget or finance access."}


async def _visible_cost_centres(db: AsyncSession, scope: dict) -> list[uuid.UUID] | None:
    """The cost centres this caller may see; None for the whole company, [] for none.

    Decided by the full-access flag: with full access the id list is empty too."""
    bs = await resolve_budget_scope(db, scope["user_id"], scope.get("role"))
    return None if bs.full_access else bs.cost_center_ids


async def _plan_by_cost_centre(db: AsyncSession, fiscal_year: int, through_month: int,
                               cc_ids: list | None) -> dict:
    """Planned amount per cost centre: the year's, and the part up to `through_month`.

    Both, because "how are we doing against the year" and "are we on track" are
    different questions, and reporting one invites the other to be read off it."""
    ytd = sa.case((BudgetPlanLine.month <= through_month, BudgetPlanLine.amount), else_=0)
    q = (sa.select(BudgetPlan.cost_center_id,
                   sa.func.coalesce(sa.func.sum(BudgetPlanLine.amount), 0),
                   sa.func.coalesce(sa.func.sum(ytd), 0))
         .select_from(BudgetPlanLine)
         .join(BudgetPlan, BudgetPlanLine.plan_id == BudgetPlan.id)
         .where(BudgetPlan.fiscal_year == fiscal_year,
                BudgetPlan.status == "approved",
                BudgetPlan.is_current.is_(True))
         .group_by(BudgetPlan.cost_center_id))
    if cc_ids is not None:
        q = q.where(BudgetPlan.cost_center_id.in_(cc_ids))
    return {str(cc): (Decimal(str(total)), Decimal(str(part)))
            for cc, total, part in (await db.execute(q)).all()}


async def _cost_centre_names(db: AsyncSession, ids: set) -> dict:
    if not ids:
        return {}
    cc = REGISTRY["cost_center"].model
    rows = (await db.execute(
        sa.select(cc.id, cc.code, cc.name).where(cc.id.in_(list(ids))))).all()
    return {str(i): (code, name) for i, code, name in rows}


def _variance(plan: Decimal, actual: Decimal) -> tuple[Decimal, str | None]:
    """Plan minus actual, and that as a share of the plan.

    Positive is under budget. The percentage is absent rather than zero when there
    is no plan: "100% over" against a budget of nothing has no meaning."""
    var = plan - actual
    if plan == _ZERO:
        return var, None
    return var, str((var / plan * 100).quantize(Decimal("0.1")))


async def build(db: AsyncSession, scope: dict, *, fiscal_year: int,
                through_month: int, token: str | None) -> dict:
    """Plan, actual and variance per cost centre for one year."""
    refused = _refused(scope)
    if refused:
        return refused

    cc_ids = await _visible_cost_centres(db, scope)
    if cc_ids is not None and not cc_ids:
        return {"allowed": True, "fiscal_year": fiscal_year,
                "through_month": through_month, "rows": [],
                "nothing_visible": (
                    "No active cost centre is in this person's budget scope: "
                    "their own department (their account may have none on it), "
                    "any department they direct and, for the OPM, the "
                    "departments routed to the OPM. That is the reason for the "
                    "empty answer — not that there are no budgets.")}

    plan = await _plan_by_cost_centre(db, fiscal_year, through_month, cc_ids)
    actual_side = await finance_client.nc_actuals_by_cost_center(
        bearer_token=token, fiscal_year=fiscal_year, through_month=through_month,
        include_unposted=True)
    if actual_side is None:
        return {"allowed": True, "fiscal_year": fiscal_year,
                "through_month": through_month, "rows": [],
                "actual_unavailable": (
                    "finance-api could not be reached, so there is no actual to "
                    "compare the plan with. Do not present the plan alone as an "
                    "answer to a question about variance.")}

    actual = {r["cost_center_id"]: (Decimal(r["actual"]), r["cost_center_code"],
                                    r["cost_center_name"])
              for r in actual_side.get("cost_centers", [])}
    if cc_ids is not None:
        # finance-api clamps by the same rule; not relied on.
        allowed = {str(c) for c in cc_ids}
        actual = {k: v for k, v in actual.items() if k in allowed}

    names = await _cost_centre_names(db, set(plan) | set(actual))
    rows = []
    for cc_id in set(plan) | set(actual):
        annual, ytd_plan = plan.get(cc_id, (_ZERO, _ZERO))
        spent, code, name = actual.get(cc_id, (_ZERO, None, None))
        code = code or (names.get(cc_id) or (None, None))[0]
        name = name or (names.get(cc_id) or (None, None))[1]
        var, pct = _variance(annual, spent)
        ytd_var, ytd_pct = _variance(ytd_plan, spent)
        rows.append({
            "cost_center_code": code, "cost_center_name": name,
            "annual_plan": _s(annual),
            "plan_to_date": _s(ytd_plan),
            "actual_to_date": _s(spent),
            "variance_vs_annual": _s(var),
            "variance_pct_vs_annual": pct,
            "variance_vs_plan_to_date": _s(ytd_var),
            "variance_pct_vs_plan_to_date": ytd_pct,
            # Said per row rather than left to be noticed: a cost centre with
            # spending and no approved plan is not "100% under budget".
            "no_approved_plan": annual == _ZERO,
        })
    rows.sort(key=lambda r: r["cost_center_code"] or "￿")

    total_plan = sum((Decimal(r["annual_plan"]) for r in rows), _ZERO)
    total_ytd_plan = sum((Decimal(r["plan_to_date"]) for r in rows), _ZERO)
    total_actual = sum((Decimal(r["actual_to_date"]) for r in rows), _ZERO)
    t_var, t_pct = _variance(total_plan, total_actual)
    return {
        "allowed": True,
        "fiscal_year": fiscal_year,
        "through_month": through_month,
        "currency": BUDGET_CURRENCY,
        "rows": rows,
        "totals": {
            "annual_plan": _s(total_plan),
            "plan_to_date": _s(total_ytd_plan),
            "actual_to_date": _s(total_actual),
            "variance_vs_annual": _s(t_var),
            "variance_pct_vs_annual": t_pct,
        },
        "scope_was": ("every cost centre" if cc_ids is None
                      else "the active cost centres of this person's own department, "
                           "of any department they direct and, for the OPM, of the "
                           "departments routed to the OPM"),
        "not_in_the_actual": actual_side.get("dropped"),
        "not_in_the_actual_means": actual_side.get("dropped_means"),
        "how_it_was_worked_out": (
            "Plan is the approved, current budget for the year. Actual is NC "
            "spending including vouchers entered in NC but not yet tallied "
            "(discarded and deleted ones never count) — the Budget Dashboard's "
            "default (\"Include unposted vouchers\" ticked) and the PR budget "
            f"widget's basis — for months 1 to {through_month}. Amounts are in "
            f"{BUDGET_CURRENCY}. Variance is plan minus actual, so a positive "
            "number is under budget. Both comparisons are given: against the "
            "whole year's plan, and against the same months of it."
        ),
    }


async def _balance(db: AsyncSession, cost_center_id: uuid.UUID, fiscal_year: int,
                   account_code: str, token: str | None) -> tuple[Decimal, Decimal, Decimal] | None:
    """(annual, committed, actual): /balance's own answer, fallback included.

    None where /balance has none (no such account, or a year it does not accept)."""
    if fiscal_year not in _BALANCE_YEARS:
        return None
    acct = await catalog_crud.get_account_by_code(db, account_code)
    if acct is None:
        return None
    b = await balance_crud.get_balance(db, cost_center_id, acct.id, fiscal_year, bearer_token=token)
    return b.annual_budget, b.committed, b.actual_spent


async def account_balance(db: AsyncSession, scope: dict, *, fiscal_year: int,
                          cost_center: str, account_code: str,
                          token: str | None) -> dict:
    """One cost centre × budget account: the PR budget widget's own figure.

    "How much is left on MOH-ENG / CRM0090202" was answered with the whole cost
    centre, posted vouchers only (ISS-0014). This is /balance's figure (annual −
    committed − actual, unposted included), which the PR form shows and the
    over-budget check uses."""
    refused = _refused(scope)
    if refused:
        return refused
    wanted = cost_center.strip().lower()
    cc = REGISTRY["cost_center"].model
    q = sa.select(cc.id, cc.code, cc.name).where(
        sa.or_(sa.func.lower(cc.code) == wanted, sa.func.lower(cc.name) == wanted))
    visible = await _visible_cost_centres(db, scope)
    if visible is not None:
        # In the lookup, so an inactive or other department's cost centre of the
        # same name cannot hide the one they may see.
        q = q.where(cc.id.in_(visible))
    found = None if visible == [] else (await db.execute(q)).first()
    if found is None:
        # Not found and not visible read the same: no leak of what exists.
        return {"allowed": True, "found": False, "cost_center": cost_center,
                "account_code": account_code, "fiscal_year": fiscal_year}
    cc_id, code, name = found
    figures = await _balance(db, cc_id, fiscal_year, account_code.strip(), token)
    if figures is None:
        return {"allowed": True, "found": True, "balance_unavailable": (
            "The budget service could not answer for this cost centre and "
            "account (unreachable, or the account has no budget there)."),
            "cost_center_code": code, "cost_center_name": name,
            "account_code": account_code, "fiscal_year": fiscal_year}
    annual, committed, actual = figures
    available = annual - committed - actual
    return {
        "allowed": True, "found": True, "fiscal_year": fiscal_year,
        "cost_center_code": code, "cost_center_name": name,
        "account_code": account_code, "currency": BUDGET_CURRENCY,
        "annual_budget": _s(annual), "committed": _s(committed),
        "actual_spent": _s(actual), "available": _s(available),
        "over_budget_by": _s(-available) if available < _ZERO else None,
        "how_it_was_worked_out": (
            "From the budget service, exactly as the PR form's Budget Balance "
            "widget and the PR over-budget check: available = annual budget − "
            "committed − actual, where actual is NC spending for this cost "
            "centre and account including vouchers entered but not yet "
            "tallied. Committed is as the budget service reports it (nothing "
            "books commitments today, so it is normally 0). A negative "
            "available is over budget."),
    }
