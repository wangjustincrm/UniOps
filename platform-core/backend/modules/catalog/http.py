"""Routes of module `catalog`: paths = the API prefix + the resource key (``/api/v1/catalog.category/…``)."""

from platform_core.http import PlatformRouter, crud_routes

from .application.services import CategoryAppService

router = PlatformRouter()
crud_routes(router, CategoryAppService, ops=("list", "get", "history", "create", "update", "deactivate", "reactivate"))
