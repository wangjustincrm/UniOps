"""CategoryNoteAppService. A second note for one category hits ``uq_notes_category_note_category_id`` → 409.

The service does not check that the category exists: that needs ``catalog.contracts.CategoryLookup`` (stage 3)."""

from __future__ import annotations

from uuid import UUID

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
