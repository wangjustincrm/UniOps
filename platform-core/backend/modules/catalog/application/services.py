"""CategoryAppService (CLASS_STRUCTURE §4.2): nothing but policy names and list fields. A duplicate code hits
``uq_catalog_category_code`` and the constraint-code table answers 409 ``catalog.category.code_taken``."""

from __future__ import annotations

from uuid import UUID

from platform_core.query import QuerySpecIn
from platform_core.services import CrudAppService

from ..contracts import MANAGE, READ, CategoryDto, CreateCategoryIn, UpdateCategoryIn
from ..domain.entities import Category


class CategoryAppService(CrudAppService[Category, CategoryDto, CategoryDto, UUID, QuerySpecIn, CreateCategoryIn,
                                        UpdateCategoryIn]):
    get_policy_name = READ
    create_policy_name = MANAGE
    update_policy_name = MANAGE  # also deactivate and reactivate: the record's write key
    default_sort = (("code", False),)
    sortable = ("code", "name", "created_at", "updated_at")
    filterable = {"code": ("=", "!=", "in", "not_in"), "active": ("=",), "successor_id": ("=", "empty")}
    searchable = ("code", "name")
