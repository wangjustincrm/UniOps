"""PUBLIC contract of module `notes`: permission keys and wire DTOs."""

from .dtos import CategoryNoteDto, CreateCategoryNoteIn, UpdateCategoryNoteIn
from .permissions import MANAGE, READ

__all__ = ["CategoryNoteDto", "CreateCategoryNoteIn", "MANAGE", "READ", "UpdateCategoryNoteIn"]
