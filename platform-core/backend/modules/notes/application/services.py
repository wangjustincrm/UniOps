"""CategoryNoteAppService. A second note for one category hits ``uq_notes_category_note_category_id`` → 409;
a note for a category `catalog` does not know → 422."""

from __future__ import annotations

from uuid import UUID

from modules.catalog.contracts import CategoryLookup
from platform_core.kernel import BusinessError
from platform_core.query import QuerySpecIn
from platform_core.services import CrudAppService

from ..contracts import MANAGE, READ, CategoryNoteDto, CreateCategoryNoteIn, UpdateCategoryNoteIn
from ..domain.entities import CategoryNote


class CategoryNoteAppService(CrudAppService[CategoryNote, CategoryNoteDto, CategoryNoteDto, UUID, QuerySpecIn,
                                            CreateCategoryNoteIn, UpdateCategoryNoteIn]):
    get_policy_name = READ
    create_policy_name = MANAGE
    update_policy_name = MANAGE
    default_sort = (("created_at", False),)
    sortable = ("created_at",)
    filterable = {"category_id": ("=", "in")}

    async def on_creating(self, entity: CategoryNote, input: CreateCategoryNoteIn) -> None:
        if not await self.integration(CategoryLookup).get_many([entity.category_id]):
            raise BusinessError("notes.category_note.category_unknown", field="category_id")
