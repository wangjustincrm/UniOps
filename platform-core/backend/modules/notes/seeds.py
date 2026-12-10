"""What module `notes` seeds: permission definitions, roles, and its constraint codes."""

from platform_core.access import permission_defs
from platform_core.data import ConstraintCode

from .contracts.permissions import MANAGE, READ

PERMISSIONS = permission_defs(READ, MANAGE, group="notes")
ROLES = {"notes.editor": (READ, MANAGE), "notes.viewer": (READ,)}
CONSTRAINT_CODES = (
    ConstraintCode("notes.category_note.exists", "uq_notes_category_note_category_id", field="category_id"),)
