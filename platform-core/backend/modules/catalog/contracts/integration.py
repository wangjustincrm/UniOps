"""What other modules may ask `catalog` (CLASS_STRUCTURE §3). The implementation is private to the module."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Protocol
from uuid import UUID

from platform_core.records import WireModel


class CategoryRefDto(WireModel):
    id: UUID
    code: str
    name: str
    active: bool


class CategoryLookup(Protocol):
    async def get_many(self, ids: Sequence[UUID]) -> Mapping[UUID, CategoryRefDto]:
        """The categories of ``ids``, inactive ones too; an id that names none is absent."""

    async def require_active(self, ids: Sequence[UUID], *, field: str) -> None:
        """422 ``catalog.category.inactive`` unless every id names an active category. ``field`` is the caller's
        field the error belongs to. True at the instant of the call only: a later deactivation undoes nothing."""
