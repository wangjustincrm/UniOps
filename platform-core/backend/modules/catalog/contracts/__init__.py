"""PUBLIC contract of module `catalog`: permission keys, wire DTOs and what other modules may ask it."""

from .dtos import CategoryDto, CreateCategoryIn, UpdateCategoryIn
from .integration import CategoryLookup, CategoryRefDto
from .permissions import MANAGE, READ

CATEGORY = "catalog.category"  # the record type key other modules refer to

__all__ = ["CATEGORY", "CategoryDto", "CategoryLookup", "CategoryRefDto", "CreateCategoryIn", "MANAGE", "READ",
           "UpdateCategoryIn"]
