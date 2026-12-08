"""PR 1: /health answers 200 with a reachable database and 503 without one."""

from __future__ import annotations

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import pool

from platform_core.data import make_engine
from platform_core.http import HEALTH_PATH, health_router


pytestmark = pytest.mark.db


def app_for(engine) -> FastAPI:
    app = FastAPI()
    app.include_router(health_router(lambda: engine, timeout=2.0))
    return app


async def get(app: FastAPI) -> httpx.Response:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        return await client.get(HEALTH_PATH)


async def test_health_ok(engine) -> None:
    res = await get(app_for(engine))
    assert res.status_code == 200
    assert res.json() == {"status": "ok", "database": "ok"}
    assert res.headers["cache-control"] == "no-store"


async def test_health_database_unreachable() -> None:
    bad = make_engine("postgresql+asyncpg://nobody:x@127.0.0.1:1/none", poolclass=pool.NullPool)
    try:
        res = await get(app_for(bad))
    finally:
        await bad.dispose()
    assert res.status_code == 503
    assert res.json() == {"status": "unavailable", "database": "unreachable"}
    assert "127.0.0.1" not in res.text and "nobody" not in res.text
