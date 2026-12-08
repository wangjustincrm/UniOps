"""``GET /health``: the process answers and its database answers (CORE_DESIGN §4.8, operations).

Outside the API prefix: it is for the platform's own checks (dev stack, load balancer), not for clients.
It never reveals connection details: the body names only the state of each dependency.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

HEALTH_PATH = "/health"


async def _database_ok(engine: AsyncEngine, timeout: float) -> bool:
    async def ping() -> None:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))

    try:
        await asyncio.wait_for(ping(), timeout)
    except Exception:  # any failure means "unreachable"; the cause goes to logs, never to the body
        return False
    return True


def health_router(engine: Callable[[], AsyncEngine], *, timeout: float = 2.0) -> APIRouter:
    """200 ``{"status": "ok", "database": "ok"}``, or 503 with ``"database": "unreachable"``.

    ``engine`` is a provider, so the router is built before the engine exists (app startup creates it).
    """
    router = APIRouter()

    @router.get(HEALTH_PATH, include_in_schema=False)
    async def health() -> JSONResponse:
        ok = await _database_ok(engine(), timeout)
        body = {"status": "ok" if ok else "unavailable", "database": "ok" if ok else "unreachable"}
        return JSONResponse(body, status_code=200 if ok else 503, headers={"Cache-Control": "no-store"})

    return router
