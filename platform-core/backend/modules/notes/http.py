"""Routes of module `notes`: ``/api/v1/notes.category_note/…``."""

from platform_core.http import PlatformRouter, crud_routes

from .application.services import CategoryNoteAppService

router = PlatformRouter()
crud_routes(router, CategoryNoteAppService, ops=("list", "get", "create", "update"))
