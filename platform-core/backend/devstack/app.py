"""The dev-stack API process: ``uvicorn --factory devstack.app:create_dev_app`` (started by scripts/dev.sh).

PR 1: ``/health``. PR 3a: sign-in (``/auth/*``), ``GET /api/v1/me`` and two probes that the browser test and the
HTTP tests use. The catalog API arrives in PR 3b. Configuration comes only from the environment that dev.sh
passes; the host ``.env`` files are never read. Tests build the same app with an injected engine, clock and IdP.
"""

import html
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Annotated

import httpx
from fastapi import Depends, FastAPI
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncEngine

import platform_core.access  # noqa: F401  (maps the access tables on the platform metadata)
from modules.catalog.contracts import MANAGE
from modules.catalog.domain.entities import Category
from platform_core.access import EffectivePermissions, PermissionChecker
from platform_core.auditing import AuditSink
from platform_core.data import UnitOfWorkFactory, default_data_hooks, make_engine, make_sessionmaker
from platform_core.http import (AuthSettings, Principal, RequestContexts, auth_router, health_router,
                                install_problem_handler)
from platform_core.identity import Csrf, OidcClient, OidcSettings, SessionConfig, Sessions
from platform_core.kernel import Clock, ExecutionContext, Locale, SystemClock

HOME_PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Platform dev stack</title></head>
<body><main><h1>Platform dev stack</h1><p><a id="sign-in" href="/auth/login?return_to=/">Sign in</a></p></main>
</body></html>"""


@dataclass(frozen=True)
class DevSettings:
    database_url: str = field(repr=False)
    base_url: str
    oidc: OidcSettings
    sessions: SessionConfig = SessionConfig()
    business_zone: str = "America/Toronto"

    @classmethod
    def from_env(cls) -> "DevSettings":
        env = os.environ
        base = env["PLATFORM_BASE_URL"].rstrip("/")
        oidc = OidcSettings(issuer=env["PLATFORM_OIDC_ISSUER"], client_id=env["PLATFORM_OIDC_CLIENT_ID"],
                            client_secret=env["PLATFORM_OIDC_CLIENT_SECRET"], redirect_uri=f"{base}/auth/callback",
                            ca_file=env.get("PLATFORM_OIDC_CA_FILE") or None)
        sessions = SessionConfig(idle=timedelta(seconds=int(env.get("PLATFORM_SESSION_IDLE_SECONDS", 1800))),
                                 absolute=timedelta(seconds=int(env.get("PLATFORM_SESSION_ABSOLUTE_SECONDS", 43200))))
        return cls(database_url=env["PLATFORM_DATABASE_URL"], base_url=base, oidc=oidc, sessions=sessions)


class ProbeIn(BaseModel):
    code: str
    name: str


def create_dev_app(settings: DevSettings | None = None, *, engine: AsyncEngine | None = None,
                   clock: Clock | None = None, idp_transport: httpx.AsyncBaseTransport | None = None) -> FastAPI:
    settings = settings or DevSettings.from_env()
    owned = engine is None
    engine = engine or make_engine(settings.database_url, pool_pre_ping=True)
    clock = clock or SystemClock(settings.business_zone)
    contexts = RequestContexts(clock, Locale("en", settings.business_zone))
    sink = AuditSink(engine)
    principal = Principal(Sessions(engine, sink, settings.sessions), Csrf(settings.base_url), contexts)
    checker = PermissionChecker(EffectivePermissions(engine), sink)
    uows = UnitOfWorkFactory(make_sessionmaker(engine), default_data_hooks())
    # No `from __future__ import annotations` in this file: FastAPI must see this local alias, not its name.
    Ctx = Annotated[ExecutionContext, Depends(principal.dependency())]

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            if owned:
                await engine.dispose()

    app = FastAPI(title="platform dev stack", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    install_problem_handler(app, contexts)
    app.include_router(health_router(lambda: engine))
    app.include_router(auth_router(oidc=OidcClient(settings.oidc, transport=idp_transport), principal=principal,
                                   sink=sink, engine=engine, settings=AuthSettings(base_url=settings.base_url)))

    @app.get("/", include_in_schema=False)
    async def home() -> HTMLResponse:
        return HTMLResponse(HOME_PAGE, headers={"Cache-Control": "no-store"})

    @app.get("/auth/failed", include_in_schema=False)
    async def failed(cid: str = "") -> HTMLResponse:
        """Stand-in for the SPA route of the same name (PR 4)."""
        body = f"<!doctype html><title>Sign-in failed</title><p>Sign-in failed. Reference: {html.escape(cid)}</p>"
        return HTMLResponse(body, headers={"Cache-Control": "no-store"})

    @app.get("/api/v1/me")
    async def me(ctx: Ctx) -> dict:
        held = await checker.permissions.of(ctx.actor)
        return {"id": ctx.actor.id, "display_name": ctx.actor.name, "permissions": sorted(held)}

    @app.post("/api/v1/dev/echo")
    async def echo(ctx: Ctx) -> dict:
        """An unsafe method with no other effect: for the CSRF checks."""
        return {"ok": True, "actor": ctx.actor.id}

    @app.post("/api/v1/dev/probe-write", status_code=201)
    async def probe_write(body: ProbeIn, ctx: Ctx) -> dict:
        """Writes FIRST and authorizes after, on purpose: a refusal must roll the write back and still leave
        exactly one ``denied`` AuditLog row (owner's PR 3a test). Real services authorize before writing."""
        async with uows(ctx) as uow:
            row = Category(code=body.code, name=body.name)
            uow.session.add(row)
            await uow.flush()
            new_id = row.id
            await checker.authorize(ctx, MANAGE, ref_type="catalog.category")
            await uow.commit()
        return {"id": new_id}

    return app
