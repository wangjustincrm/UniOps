"""What module `requests` hands to the composition root."""

from modules.catalog.contracts import CategoryLookup
from platform_core.wiring import ModuleDef

from . import SCHEMA
from .http import router
from .seeds import PERMISSIONS
from .domain.entities import Base

MODULE = ModuleDef(name=SCHEMA, base=Base, routers=(router,), permissions=PERMISSIONS,
                   uses={CategoryLookup: ("get_many", "require_active")})
