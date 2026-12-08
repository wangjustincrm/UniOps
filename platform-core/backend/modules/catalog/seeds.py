"""What module `catalog` seeds: roles (permission definitions arrive with PR 3a) and its constraint codes."""

from platform_core.data import ConstraintCode

from .contracts.permissions import MANAGE, READ

ROLES = {"catalog.admin": (READ, MANAGE), "catalog.viewer": (READ,)}
CONSTRAINT_CODES = (ConstraintCode("catalog.category.code_taken", "uq_catalog_category_code", field="code"),)
