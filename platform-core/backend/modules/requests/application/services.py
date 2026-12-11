"""RequestAppService: who may try (permission keys), what `catalog` must confirm, and the actions. Whether the record
allows it is decided in the root (``domain.entities.Request``)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any
from uuid import UUID

from modules.catalog.contracts import CategoryLookup
from platform_core.query import QuerySpecIn
from platform_core.services import CrudAppService, record_action

from ..contracts import APPROVE, READ, WRITE, CreateRequestIn, RequestDto, UpdateRequestIn
from ..domain.entities import Request


class RequestAppService(CrudAppService[Request, RequestDto, RequestDto, UUID, QuerySpecIn, CreateRequestIn,
                                       UpdateRequestIn]):
    get_policy_name = READ
    create_policy_name = WRITE
    update_policy_name = WRITE
    default_sort = (("created_at", True),)
    sortable = ("title", "status", "created_at", "submitted_at")
    filterable = {"status": ("=", "in"), "category_id": ("=", "in"), "created_by": ("=",)}
    searchable = ("title",)

    def refusal_of(self, entity: Request, op: str) -> str | None:
        return entity.refusal(op, self.current_actor)

    async def on_creating(self, entity: Request, input: CreateRequestIn) -> None:
        await self._category_is_active(entity)

    async def on_updating(self, entity: Request, input: UpdateRequestIn) -> None:
        entity.require("update", self.current_actor)
        if "category_id" in input.model_fields_set:
            await self._category_is_active(entity)

    @record_action("submit", permission=WRITE)
    async def on_submit(self, entity: Request, reason: str | None) -> None:
        await self._category_is_active(entity)
        entity.submit(self.uow)

    @record_action("approve", permission=APPROVE)
    async def on_approve(self, entity: Request, reason: str | None) -> None:
        await self._category_is_active(entity)  # true at this instant; a later deactivation undoes nothing
        entity.approve(self.uow, reason)

    @record_action("reject", permission=APPROVE, reason="required")
    async def on_reject(self, entity: Request, reason: str) -> None:
        entity.reject(self.uow, reason)

    @record_action("return_for_edit", permission=APPROVE, reason="required")
    async def on_return_for_edit(self, entity: Request, reason: str) -> None:
        entity.return_for_edit(self.uow, reason)

    async def ref_labels(self, rows: Sequence[Request]) -> Mapping[str, Mapping[Any, str]]:
        found = await self.integration(CategoryLookup).get_many([r.category_id for r in rows])
        return {"category_id": {key: category.name for key, category in found.items()}}

    async def _category_is_active(self, entity: Request) -> None:
        await self.integration(CategoryLookup).require_active([entity.category_id], field="category_id")
