"""The budget entities budget-api serves to the assistant, and who sees which rows.

Built with the shared engine's loader (packages/assistant-query) from
app/ontology/*.yaml. The row scopes below do not decide visibility themselves:
they ask app/core/budget_scope.py — the Budget Dashboard's rule — and apply its
answer. One rule for the dashboard and the assistant (ISS-0279; assistant split
step 2, option A, 2026-11-23).
"""
from pathlib import Path

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import Select

from uniops_assistant_query.ontology import _TABLE_MODELS, Entity, build, install

from app.core.budget_scope import BudgetScope, resolve_budget_scope

_ONTOLOGY_DIR = Path(__file__).resolve().parent.parent / "ontology"
# budget.yaml is what budget-api serves; reference.yaml only lets its links
# reach a cost centre's code and name.
OWN_FILES = ("budget.yaml",)
ONTOLOGY_FILES = (_ONTOLOGY_DIR / "budget.yaml", _ONTOLOGY_DIR / "reference.yaml")


async def _budget_scope(scope: dict, db: AsyncSession) -> BudgetScope:
    """resolve_budget_scope once per request (a query may scope several
    entities: a plan line through its plan, a link to the ledger)."""
    if "_budget_scope" not in scope:
        scope["_budget_scope"] = await resolve_budget_scope(
            db, scope["user_id"], scope.get("role"))
    return scope["_budget_scope"]


async def _cost_centre_filter(q: Select, column, scope: dict, db: AsyncSession) -> Select:
    bs = await _budget_scope(scope, db)
    if bs.full_access:
        return q
    # An empty list is "nothing" (fail closed), never "everything".
    return q.where(column.in_(bs.cost_center_ids))


async def scope_budget_by_cost_centre(q: Select, scope: dict, db: AsyncSession) -> Select:
    return await _cost_centre_filter(q, _TABLE_MODELS["budget_plans"].cost_center_id, scope, db)


async def scope_budget_ledger_by_cost_centre(q: Select, scope: dict, db: AsyncSession) -> Select:
    return await _cost_centre_filter(q, _TABLE_MODELS["budget_ledger"].cost_center_id, scope, db)


async def scope_budget_line_by_plan(q: Select, scope: dict, db: AsyncSession) -> Select:
    """Lines carry no cost centre; they inherit their plan's. Through plan_id
    rather than a join, so the restriction holds whatever the query joins."""
    bs = await _budget_scope(scope, db)
    if bs.full_access:
        return q
    plans = _TABLE_MODELS["budget_plans"]
    visible = sa.select(plans.id).where(plans.cost_center_id.in_(bs.cost_center_ids))
    return q.where(_TABLE_MODELS["budget_plan_lines"].plan_id.in_(visible))


async def scope_permission_only(q: Select, scope: dict, db: AsyncSession) -> Select:
    """No row filter: the entity's permission key is the whole decision."""
    return q


SCOPES = {
    "budget_by_cost_centre": scope_budget_by_cost_centre,
    "budget_ledger_by_cost_centre": scope_budget_ledger_by_cost_centre,
    "budget_line_by_plan": scope_budget_line_by_plan,
    "permission_only": scope_permission_only,
}


def load() -> dict[str, Entity]:
    # Every entity here is a `table:` entity, so no ORM classes are needed.
    return build(ONTOLOGY_FILES, {}, SCOPES)


REGISTRY = install(load())
