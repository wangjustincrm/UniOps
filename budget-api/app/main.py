"""budget-api FastAPI application factory."""
import asyncio
import logging
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import select

from app.api.v1 import api_router
from app.core.config import settings
from app.db.session import AsyncSessionLocal, engine
from app.models.settings import BudgetSettings
from uniops_assistant_query.plant_time import plant_tz_refresh_loop, refresh_plant_tz

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):  # noqa: ARG001
    logger.info(
        "Starting up %s v%s [%s]",
        settings.APP_NAME, settings.APP_VERSION, settings.ENVIRONMENT,
    )
    # Ensure single-row settings exists
    async with AsyncSessionLocal() as session:
        existing = await session.execute(select(BudgetSettings).limit(1))
        if existing.scalar_one_or_none() is None:
            session.add(BudgetSettings())
            await session.commit()
            logger.info("Seeded default BudgetSettings row")
    # The plant's time zone (company_config.timezone) for the assistant's period
    # words ("this month"), kept fresh the way the other services keep theirs.
    await refresh_plant_tz(engine)
    plant_tz_task = asyncio.create_task(plant_tz_refresh_loop(engine))
    yield
    plant_tz_task.cancel()
    logger.info("Shutting down — closing engine")
    await engine.dispose()


def create_app() -> FastAPI:
    app = FastAPI(
        title=settings.APP_NAME,
        version=settings.APP_VERSION,
        docs_url="/docs" if settings.DEBUG else None,
        redoc_url="/redoc" if settings.DEBUG else None,
        openapi_url="/openapi.json" if settings.DEBUG else None,
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.ALLOWED_ORIGINS,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "Accept", "Origin", "X-Requested-With"],
        # The plan CSV export names its file (BPIE-001); the browser only lets
        # the page read that header when it is exposed (ISS-0403).
        expose_headers=["Content-Disposition"],
    )

    # Pure ASGI request logger (avoids BaseHTTPMiddleware task spawn)
    from starlette.types import ASGIApp, Receive, Scope, Send

    class _LoggingMiddleware:
        def __init__(self, app: ASGIApp) -> None:
            self.app = app

        async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
            if scope["type"] != "http":
                await self.app(scope, receive, send)
                return
            request = Request(scope)
            start = time.perf_counter()
            status_code = 500

            async def _send_wrapper(message):
                nonlocal status_code
                if message["type"] == "http.response.start":
                    status_code = message["status"]
                await send(message)

            try:
                await self.app(scope, receive, _send_wrapper)
            finally:
                duration_ms = (time.perf_counter() - start) * 1000
                logger.info(
                    "%s %s %d %.1fms",
                    request.method, request.url.path, status_code, duration_ms,
                )

    app.add_middleware(_LoggingMiddleware)

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception):  # noqa: ARG001
        logger.exception("Unhandled error on %s %s", request.method, request.url.path)
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"detail": "Internal server error"},
        )

    app.include_router(api_router, prefix=settings.API_V1_PREFIX)

    # Also expose health checks at root so docker-compose healthchecks
    # and check-health.sh (`/health`) work without the /api/v1 prefix.
    from app.api.v1.health import router as health_router
    app.include_router(health_router)

    return app


app = create_app()
