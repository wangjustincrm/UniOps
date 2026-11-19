"""hr-api: the HR module's backend (Performance Review first)."""
import asyncio
import logging
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.v1 import api_router
from app.api.v1.health import router as health_router
from app.core.config import settings
from app.db.session import engine

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):  # noqa: ARG001
    sweep_task = None
    if settings.HR_SWEEP_ENABLED:
        from app.services import sweep
        sweep_task = asyncio.create_task(sweep.loop())   # held and cancelled below
    yield
    if sweep_task is not None:
        sweep_task.cancel()
        with suppress(asyncio.CancelledError):
            await sweep_task
    await engine.dispose()


def create_app() -> FastAPI:
    app = FastAPI(title=settings.APP_NAME, version=settings.APP_VERSION,
                  docs_url="/docs" if settings.DEBUG else None, redoc_url=None,
                  openapi_url="/openapi.json" if settings.DEBUG else None, lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware, allow_origins=settings.ALLOWED_ORIGINS, allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "Accept", "Origin", "X-Requested-With"],
        expose_headers=["Content-Disposition"],
    )

    @app.exception_handler(Exception)
    async def unhandled(request: Request, exc: Exception):  # noqa: ARG001
        logger.exception("Unhandled error on %s %s", request.method, request.url.path)
        return JSONResponse(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, content={"detail": "Internal server error"})

    app.include_router(api_router, prefix=settings.API_V1_PREFIX)
    app.include_router(health_router)
    return app


app = create_app()
