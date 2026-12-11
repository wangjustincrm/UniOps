"""Routes of module `requests`: ``/api/v1/requests.request/…`` and ``…/{id}/actions/{submit|approve|reject}``."""

from platform_core.http import PlatformRouter, crud_routes

from .application.services import RequestAppService

router = PlatformRouter()
crud_routes(router, RequestAppService, ops=("list", "get", "history", "create", "update"))
