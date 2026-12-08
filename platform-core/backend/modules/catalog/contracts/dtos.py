"""Wire DTOs of `catalog.category` (CLASS_STRUCTURE §4.2): what other modules and the client see."""

from __future__ import annotations

from uuid import UUID

from platform_core.records import WireIn
from platform_core.services import AuditedEntityDto, HasVersionDto


class CategoryDto(AuditedEntityDto[UUID], HasVersionDto):
    code: str
    name: str
    active: bool
    successor_id: UUID | None = None


class CreateCategoryIn(WireIn):
    code: str
    name: str


class UpdateCategoryIn(WireIn):
    """PATCH: only the members sent are applied; ``version`` travels beside them (contract §7.2)."""

    code: str | None = None
    name: str | None = None
