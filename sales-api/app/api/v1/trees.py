"""Sales' trees (app/services/trees.py, the platform's tree API) and an order's filing by a person (user 2026-12-01)."""
from typing import Annotated, Any

from fastapi import Depends
from pydantic import BaseModel, ConfigDict

from app.core.deps import get_uow
from app.platform.routes import Router
from app.platform.tree_api import tree_router
from app.services.config.trees import CustomerGroupService, OrderFiling, PlaceService

UoW = Annotated[Any, Depends(get_uow)]

customer_groups = tree_router(CustomerGroupService, uow=get_uow, prefix="/trees/customer-groups")
places = tree_router(PlaceService, uow=get_uow, prefix="/trees/places")

filing = Router(prefix="/orders", tags=["orders"])


class FilingIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    customer_node_id: int | None = None
    place_id: int | None = None


def _filed(o) -> dict[str, Any]:
    return {"id": o.id, "version": o.version, "customer_node_id": o.customer_node_id, "place_id": o.place_id,
            "classified_by": o.classified_by}


@filing.post("/{id}/filing")
async def set_filing(u: UoW, id: int, data: FilingIn, version: int | None = None):
    """The customer group and the place, set by a person (the derivation leaves them from then on)."""
    return _filed(await OrderFiling(u).set(id, version, data.customer_node_id, data.place_id))


@filing.post("/{id}/filing/automatic")
async def automatic_filing(u: UoW, id: int, version: int | None = None):
    """Given back to the derivation: filed again from the order."""
    return _filed(await OrderFiling(u).automatic(id, version))
