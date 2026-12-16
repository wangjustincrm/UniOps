"""BPLAN-003 / BCFG-001 (ISS-0420): a plan can only be created for one of
Budget Config's available fiscal years; with none configured, creation is
refused with a message to ask an administrator."""
import json
import uuid

import pytest
import sqlalchemy as sa
from fastapi import HTTPException

from app.crud import plan as plan_crud
from app.schemas.plan import PlanCreate

pytestmark = pytest.mark.asyncio


async def _config(db, budget_admin_config):
    """EPMS owns company_config in the shared database; a minimal stand-in."""
    await db.execute(sa.text(
        "CREATE TABLE IF NOT EXISTS company_config (id serial PRIMARY KEY, budget_admin_config json)"))
    await db.execute(sa.text("DELETE FROM company_config"))
    await db.execute(sa.text("INSERT INTO company_config (budget_admin_config) VALUES (:c)"),
                     {"c": json.dumps(budget_admin_config)})


async def _create(db, year):
    return await plan_crud.create_plan(
        db, PlanCreate(cost_center_id=uuid.uuid4(), fiscal_year=year), uuid.uuid4())


async def _refusal(db, year) -> str:
    with pytest.raises(HTTPException) as exc:
        await _create(db, year)
    assert exc.value.status_code == 422
    return exc.value.detail


async def test_configured_year_is_accepted(db_session):
    await _config(db_session, {"available_fiscal_years": [2026, 2027]})
    plan = await _create(db_session, 2027)
    assert plan.fiscal_year == 2027


async def test_year_outside_the_list_is_refused(db_session):
    await _config(db_session, {"available_fiscal_years": [2026, 2027]})
    assert await _refusal(db_session, 2024) == (
        "FY 2024 is not an available fiscal year. Ask your administrator to add it in Budget Config.")


@pytest.mark.parametrize("cfg", [{"available_fiscal_years": []}, {}, None])
async def test_no_year_configured_blocks_creation(db_session, cfg):
    await _config(db_session, cfg)
    assert await _refusal(db_session, 2026) == plan_crud.NO_FISCAL_YEAR


async def test_without_company_config_nothing_is_checked(db_session):
    # budget-api on its own (no EPMS table in the database): not refused.
    assert await plan_crud.configured_fiscal_years(db_session) is None
    plan = await _create(db_session, 2026)
    assert plan.fiscal_year == 2026
