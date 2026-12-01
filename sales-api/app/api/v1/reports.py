"""Reports (read only; each service checks its permission): sales by customer group / place (app/services/rollup.py)."""
from datetime import date
from typing import Annotated, Any

from fastapi import Depends, Query

from app.core.deps import get_uow
from app.platform.routes import Router
from app.services.rollup import SalesRollup, Tree

UoW = Annotated[Any, Depends(get_uow)]

router = Router(prefix="/reports", tags=["reports"])


@router.get("/rollup")
async def rollup(u: UoW, tree: Tree, first: Annotated[date, Query(alias="from")], last: Annotated[date, Query(alias="to")],
                 parent: int | None = None):
    """One level of a tree (the children of `parent`, or the roots) with the orders received in the range filed at each
    node or below it, their shipped EA and value; the parent's total, what is filed at it, and the orders filed nowhere."""
    return await SalesRollup(u).level(tree, first, last, parent)
