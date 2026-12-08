"""The dev-stack API process: ``uvicorn devstack.app:app`` (started by scripts/dev.sh).

PR 1 serves only ``/health``. Sign-in, sessions and the catalog API arrive in PR 3a/3b.
Configuration comes only from the environment that dev.sh passes; the host ``.env`` files are never read.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncEngine

from platform_core.data import make_engine
from platform_core.http import health_router


def create_dev_app() -> FastAPI:
    engines: dict[str, AsyncEngine] = {}

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        engines["main"] = make_engine(os.environ["PLATFORM_DATABASE_URL"], pool_pre_ping=True)
        try:
            yield
        finally:
            await engines.pop("main").dispose()

    app = FastAPI(title="platform dev stack", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.include_router(health_router(lambda: engines["main"]))
    return app


app = create_dev_app()
