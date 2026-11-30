"""Every record type and whether this person may read it (the user, 2026-11-27): what a link in any table of the app
may point at, asked once for the tables that have no /meta of their own (a record's lines, a count's rows). Built from
the one registry (app/platform/records.py RECORD_TYPES): its key, its label, and its read permission. sales.read to ask."""
from typing import Annotated, Any

from fastapi import Depends

from app.core.deps import get_uow
from app.platform.authorization import may, requires
from app.platform.records import RECORD_TYPES
from app.platform.routes import Router

UoW = Annotated[Any, Depends(get_uow)]

router = Router(prefix="/record-types", tags=["records"])


class RecordTypesService:
    def __init__(self, uow: Any) -> None:
        self.uow = uow

    @requires("sales.read")
    async def readable(self) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for key in sorted(RECORD_TYPES):
            rt = RECORD_TYPES.get(key)
            out[key] = {"label": rt.label, "readable": await may(self.uow, rt.read)}
        return out


@router.get("")
async def record_types_(u: UoW) -> dict[str, dict[str, Any]]:
    """Per record type: its label, and whether this person may read it (a link is offered only then)."""
    return await RecordTypesService(u).readable()
