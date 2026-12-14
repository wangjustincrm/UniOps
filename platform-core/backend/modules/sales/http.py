"""Routes of module `sales`: ``/api/v1/sales.customer``, ``…/{id}``, ``…/{id}/history`` and ``…/{id}/reveal``."""

from platform_core.http import PlatformRouter, crud_routes

from .application.services import CustomerAppService

router = PlatformRouter()
crud_routes(router, CustomerAppService, ops=("list", "get", "history", "reveal"))
