"""PUBLIC contract of module `catalog`: permission keys and wire DTOs; the IntegrationService protocol comes with
stage 3."""

from .dtos import CategoryDto, CreateCategoryIn, UpdateCategoryIn
from .permissions import MANAGE, READ

__all__ = ["CategoryDto", "CreateCategoryIn", "MANAGE", "READ", "UpdateCategoryIn"]
