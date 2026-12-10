"""Wire DTOs of `notes.category_note`."""

from __future__ import annotations

from uuid import UUID

from platform_core.records import WireIn
from platform_core.services import AuditedEntityDto, HasVersionDto


class CategoryNoteDto(AuditedEntityDto[UUID], HasVersionDto):
    category_id: UUID
    text: str | None = None


class CreateCategoryNoteIn(WireIn):
    category_id: UUID
    text: str | None = None


class UpdateCategoryNoteIn(WireIn):
    """The category a note belongs to never changes, so it is not a member here."""

    text: str | None = None
