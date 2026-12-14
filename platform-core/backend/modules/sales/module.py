"""What module `sales` hands to the composition root."""

from platform_core.wiring import ModuleDef

from . import SCHEMA
from .http import router
from .seeds import PERMISSIONS
from .domain.entities import Base

MODULE = ModuleDef(name=SCHEMA, base=Base, routers=(router,), permissions=PERMISSIONS)
