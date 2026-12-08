"""What module `catalog` seeds: permission definitions, roles, and its constraint codes."""

from platform_core.access import permission_defs
from platform_core.data import ConstraintCode

from .contracts.permissions import MANAGE, READ

PERMISSIONS = permission_defs(READ, MANAGE, group="catalog")
ROLES = {"catalog.admin": (READ, MANAGE), "catalog.viewer": (READ,)}
CONSTRAINT_CODES = (ConstraintCode("catalog.category.code_taken", "uq_catalog_category_code", field="code"),)
