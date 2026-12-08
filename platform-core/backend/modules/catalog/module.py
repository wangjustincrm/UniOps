"""What module `catalog` hands to the composition root."""

from platform_core.wiring import ModuleDef

from . import SCHEMA
from .http import router
from .seeds import CONSTRAINT_CODES, PERMISSIONS

MODULE = ModuleDef(name=SCHEMA, routers=(router,), constraint_codes=CONSTRAINT_CODES, permissions=PERMISSIONS)
