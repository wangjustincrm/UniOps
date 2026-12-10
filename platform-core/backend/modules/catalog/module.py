"""What module `catalog` hands to the composition root."""

from platform_core.wiring import ModuleDef

from . import SCHEMA
from .application.lookup import CategoryLookupService
from .contracts import CategoryLookup
from .http import router
from .seeds import CONSTRAINT_CODES, PERMISSIONS

MODULE = ModuleDef(name=SCHEMA, routers=(router,), constraint_codes=CONSTRAINT_CODES, permissions=PERMISSIONS,
                   provides={CategoryLookup: CategoryLookupService})
