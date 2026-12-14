"""What module `notes` hands to the composition root."""

from platform_core.wiring import ModuleDef

from modules.catalog.contracts import CategoryLookup

from . import SCHEMA
from .http import router
from .seeds import CONSTRAINT_CODES, PERMISSIONS
from .domain.entities import Base

MODULE = ModuleDef(name=SCHEMA, base=Base, routers=(router,), constraint_codes=CONSTRAINT_CODES, permissions=PERMISSIONS,
                   uses={CategoryLookup: ("get_many",)})
