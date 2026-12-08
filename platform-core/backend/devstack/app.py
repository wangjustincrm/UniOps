"""The dev-stack API process: ``uvicorn --factory devstack.app:create_dev_app`` (started by scripts/dev.sh).

The application is ``platform_core.wiring.create_app`` with the deployment's modules (``apps.modules()``): health,
sign-in, Problem Details and the catalog API. The dev stack adds a home page, a stand-in for the SPA's
``/auth/failed`` route, ``GET /api/v1/me`` and one CSRF probe. Configuration comes only from the environment that
dev.sh passes; the host ``.env`` files are never read. Tests build the same app with injected engines, clock, IdP.
"""

import html
import os
from datetime import timedelta
from typing import Annotated

import httpx
from fastapi import Depends, FastAPI
from fastapi.responses import HTMLResponse
from sqlalchemy.ext.asyncio import AsyncEngine

import apps
import platform_core.access  # noqa: F401  (maps the access tables on the platform metadata)
from platform_core.identity import OidcSettings, SessionConfig
from platform_core.kernel import Clock, ExecutionContext
from platform_core.wiring import AppSettings, create_app

HOME_PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Platform dev stack</title></head>
<body><main><h1>Platform dev stack</h1><p><a id="sign-in" href="/auth/login?return_to=/">Sign in</a></p></main>
</body></html>"""


def settings_from_env() -> AppSettings:
    env = os.environ
    base = env["PLATFORM_BASE_URL"].rstrip("/")
    oidc = OidcSettings(issuer=env["PLATFORM_OIDC_ISSUER"], client_id=env["PLATFORM_OIDC_CLIENT_ID"],
                        client_secret=env["PLATFORM_OIDC_CLIENT_SECRET"], redirect_uri=f"{base}/auth/callback",
                        ca_file=env.get("PLATFORM_OIDC_CA_FILE") or None)
    sessions = SessionConfig(idle=timedelta(seconds=int(env.get("PLATFORM_SESSION_IDLE_SECONDS", 1800))),
                             absolute=timedelta(seconds=int(env.get("PLATFORM_SESSION_ABSOLUTE_SECONDS", 43200))))
    return AppSettings(database_url=env["PLATFORM_DATABASE_URL"], base_url=base, service_name="platform_dev",
                       oidc=oidc, sessions=sessions)


def create_dev_app(settings: AppSettings | None = None, *, engine: AsyncEngine | None = None,
                   clock: Clock | None = None, idp_transport: httpx.AsyncBaseTransport | None = None) -> FastAPI:
    settings = settings or settings_from_env()
    modules = apps.modules()
    engines = {"platform": engine, **{m.name: engine for m in modules}} if engine is not None else None
    app = create_app(settings, modules, engines=engines, clock=clock, idp_transport=idp_transport)
    wiring = app.state.wiring
    # No `from __future__ import annotations` in this file: FastAPI must see this local alias, not its name.
    Ctx = Annotated[ExecutionContext, Depends(wiring.principal.dependency())]

    @app.get("/", include_in_schema=False)
    async def home() -> HTMLResponse:
        return HTMLResponse(HOME_PAGE, headers={"Cache-Control": "no-store"})

    @app.get("/auth/failed", include_in_schema=False)
    async def failed(cid: str = "") -> HTMLResponse:
        """Stand-in for the SPA route of the same name (PR 4)."""
        body = f"<!doctype html><title>Sign-in failed</title><p>Sign-in failed. Reference: {html.escape(cid)}</p>"
        return HTMLResponse(body, headers={"Cache-Control": "no-store"})

    @app.get("/api/v1/me", include_in_schema=False)
    async def me(ctx: Ctx) -> dict:
        held = await wiring.checker.permissions.of(ctx.actor)
        return {"id": ctx.actor.id, "display_name": ctx.actor.name, "permissions": sorted(held)}

    @app.post("/api/v1/dev/echo", include_in_schema=False)
    async def echo(ctx: Ctx) -> dict:
        """An unsafe method with no other effect: for the CSRF checks."""
        return {"ok": True, "actor": ctx.actor.id}

    return app
