"""assistant-api: the AI Assistant of every UniOps module (split step 3.8, 2026-11-25).

Answers questions from data the modules serve (/assistant-data) under the asker's own
token; holds no data of theirs and no permission rule.
"""
import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from uniops_assistant_query.plant_time import plant_tz_refresh_loop, refresh_plant_tz

from app.api.v1 import api_router
from app.core.config import settings
from app.db.session import engine
from app.services import assistant_port

logging.basicConfig(level=logging.INFO)
# One line per question is enough; httpx adds one per request to a module.
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):  # noqa: ARG001
    await refresh_plant_tz(engine)
    plant_tz_task = asyncio.create_task(plant_tz_refresh_loop(engine))
    yield
    plant_tz_task.cancel()
    await assistant_port.client().aclose()
    await engine.dispose()


class _CatchAll:
    """Inside CORS, so a 500 carries its headers: without them the browser hides it and
    the panel can only say "Failed to fetch" (ISS-0052; epms-api has the same)."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = False

        async def sent(message):
            nonlocal started
            started = started or message["type"] == "http.response.start"
            await send(message)
        try:
            await self.app(scope, receive, sent)
        except Exception:
            if started:
                raise
            request = Request(scope)
            log.exception("Unhandled error on %s %s", request.method, request.url.path)
            await JSONResponse(status_code=500, content={"detail": "Internal server error"})(scope, receive, send)


def create_app() -> FastAPI:
    app = FastAPI(title=settings.APP_NAME, version=settings.APP_VERSION, lifespan=lifespan,
                  docs_url="/docs" if settings.DEBUG else None, redoc_url=None,
                  openapi_url="/openapi.json" if settings.DEBUG else None)
    app.add_middleware(_CatchAll)
    app.add_middleware(
        CORSMiddleware, allow_origins=settings.ALLOWED_ORIGINS, allow_credentials=True,
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "Accept", "Origin", "X-Requested-With"])
    app.include_router(api_router, prefix=settings.API_V1_PREFIX)

    @app.get("/health", tags=["health"])
    async def health() -> dict:
        return {"status": "ok"}

    return app


app = create_app()
