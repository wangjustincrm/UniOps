"""What module `sales` hands to the composition root."""

from platform_core.wiring import ModuleDef

from . import SCHEMA
from .http import router
from .seeds import PERMISSIONS

MODULE = ModuleDef(name=SCHEMA, routers=(router,), permissions=PERMISSIONS)
