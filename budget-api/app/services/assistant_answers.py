"""budget-api's own answers for the assistant (split step 3.7, 2026-11-24).

Moved from epms-api, which answered them until this service did: the same names,
arguments and returned keys. `remote=True`: any signed-in user can ask them over
HTTP (POST /assistant-data/answer/{name}), so each checks what the caller may see.
"""
from typing import Annotated, Literal

from pydantic import Field
from uniops_assistant_query.answers import Answers, Caller, Text

from app.services import budget_variance, report_lineage

ANSWERS = Answers()
serves = ANSWERS.serves

# Only wide enough to be a year or a month: what finance-api or the balance does
# not accept (month 13, year 2101) is answered as unavailable, not refused.
Year = Annotated[int, Field(ge=0, le=9999)]
Month = Annotated[int, Field(ge=0, le=99)]


@serves("budget_variance", remote=True)
async def _budget_variance(c: Caller, fiscal_year: Year, through_month: Month):
    return await budget_variance.build(c.db, c.scope, fiscal_year=fiscal_year,
                                       through_month=through_month, token=c.token)


@serves("account_balance", remote=True)
async def _account_balance(c: Caller, fiscal_year: Year, cost_center: Text, account_code: Text):
    return await budget_variance.account_balance(
        c.db, c.scope, fiscal_year=fiscal_year, cost_center=cost_center,
        account_code=account_code, token=c.token)


@serves("report_lineage", remote=True)
async def _report_lineage(c: Caller, report: Literal["budget_plan_vs_actual"]):
    return await report_lineage.build(c.db, report, c.scope.get("perms") or {}, c.token)
