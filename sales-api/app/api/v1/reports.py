"""Reports (read only; each service checks its permission): sales by customer group / place (app/services/rollup.py)
and the Sales overview of Home (app/services/system/sales_overview.py)."""
from datetime import date
from typing import Annotated, Any

from fastapi import Depends, Query

from app.core.deps import get_uow
from app.platform.routes import Router
from app.services.system.rollup import SalesRollup, Tree
from app.services.system.overview_sections import Section, SalesSections
from app.services.system.sales_overview import Period, SalesOverview

UoW = Annotated[Any, Depends(get_uow)]

router = Router(prefix="/reports", tags=["reports"])


@router.get("/rollup")
async def rollup(u: UoW, tree: Tree, first: Annotated[date | None, Query(alias="from")] = None,
                 last: Annotated[date | None, Query(alias="to")] = None, parent: int | None = None):
    """One level of a tree (the children of `parent`, or the roots) with the orders received in the range filed at each
    node or below it, their net shipped EA and goods value; the parent's total, what is filed at it, and the orders
    filed nowhere. Without from / to: this year to today (the business day, Toronto)."""
    return await SalesRollup(u).level(tree, first, last, parent)


@router.get("/sales-overview")
async def sales_overview(u: UoW, period: Period = "ytd", first: Annotated[date | None, Query(alias="from")] = None,
                         last: Annotated[date | None, Query(alias="to")] = None):
    """Sales → Home: the period's sell-in (value, orders, EA ordered, cases) against the previous period and the same
    period last year, by channel and product, the weeks around it by channel, and the online store's week (orders,
    value, AOV, buyers and new buyers, products, order sizes, top cities). The definitions and the day an order counts
    on: app/services/system/sales_overview.py. period: this_week, last_week, last_4_weeks, this_month, ytd (default) or
    custom (from, to)."""
    return await SalesOverview(u).read(period, first, last)


@router.get("/sales-sections")
async def sales_sections(u: UoW, section: Section = "all", period: Period = "ytd",
                                 first: Annotated[date | None, Query(alias="from")] = None,
                                 last: Annotated[date | None, Query(alias="to")] = None):
    """Sales → Home by section (user 2026-12-29): all (value and cans of every sale, by section and brand, the weeks,
    what is not a sale), retail (purchase orders: PO and shipped value, by retailer and DC, products) or online
    (Shopify and Amazon: sales, paid orders, AOV, pending and cancelled, Shopify buyers, products, marketing items).
    Definitions: app/services/system/overview_sections.py."""
    return await SalesSections(u).read(section, period, first, last)
