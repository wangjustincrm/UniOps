"""The dev-stack API process: ``uvicorn --factory devstack.app:create_dev_app`` (started by scripts/dev.sh).

The application is ``platform_core.wiring.create_app`` with the deployment's modules (``apps.modules()``): health,
sign-in, Problem Details, ``/app-config`` and the catalog API. The dev stack adds one CSRF probe and serves the SPA
(``platform-web/dist``) when ``PLATFORM_WEB_DIR`` names it: every non-API GET answers ``index.html``, assets come
from ``dist/assets``, and both carry the deployment CSP built from ``platform-web/csp.json`` (DECISIONS row 58).
Without a build it falls back to a plain home page and a stand-in for the SPA's ``/auth/failed`` route. Configuration comes only from the environment that
dev.sh passes; the host ``.env`` files are never read. Tests build the same app with injected engines, clock, IdP.
"""

import html
import json
import os
from pathlib import Path
from datetime import timedelta
from typing import Annotated

import httpx
from fastapi import Depends, FastAPI
from fastapi.responses import FileResponse, HTMLResponse, Response
from starlette.exceptions import HTTPException as StarletteHTTPException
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
    tag_key = env.get("PLATFORM_ACTOR_TAG_KEY")  # hex; dev.sh makes one per stack
    return AppSettings(database_url=env["PLATFORM_DATABASE_URL"], base_url=base, service_name="platform_dev",
                       oidc=oidc, sessions=sessions, actor_tag_key=bytes.fromhex(tag_key) if tag_key else None)


def csp_header(csp_file: Path) -> str:
    """The policy of csp.json: its directives, with the React Aria style hashes added to ``style-src``."""
    spec = json.loads(csp_file.read_text())
    directives = {k: list(v) for k, v in spec["directives"].items()}
    directives["style-src"] += [f"'{h}'" for h in spec["styleHashes"].values()]
    return "; ".join(f"{k} {' '.join(v)}" for k, v in directives.items())


SPA_EXCLUDED = ("/api/", "/auth/login", "/auth/callback", "/auth/logout", "/health")


def mount_spa(app: FastAPI, web_dir: Path) -> None:
    dist, policy = web_dir / "dist", csp_header(web_dir / "csp.json")
    headers = {"Content-Security-Policy": policy, "X-Content-Type-Options": "nosniff",
               "Referrer-Policy": "same-origin"}

    @app.get("/assets/{name}", include_in_schema=False)
    async def asset(name: str) -> Response:
        path = (dist / "assets" / name).resolve()
        if path.parent != (dist / "assets").resolve() or not path.is_file():
            return Response(status_code=404, headers=headers)
        return FileResponse(path, headers={**headers, "Cache-Control": "public, max-age=31536000, immutable"})

    @app.get("/{path:path}", include_in_schema=False)
    async def spa(path: str) -> Response:
        if ("/" + path).startswith(SPA_EXCLUDED):
            raise StarletteHTTPException(404)  # the one Problem shape (route.not_found)
        return FileResponse(dist / "index.html", media_type="text/html",
                            headers={**headers, "Cache-Control": "no-store"})


def create_dev_app(settings: AppSettings | None = None, *, engine: AsyncEngine | None = None,
                   clock: Clock | None = None, idp_transport: httpx.AsyncBaseTransport | None = None) -> FastAPI:
    settings = settings or settings_from_env()
    modules = apps.modules()
    engines = {"platform": engine, **{m.name: engine for m in modules}} if engine is not None else None
    app = create_app(settings, modules, engines=engines, clock=clock, idp_transport=idp_transport)
    wiring = app.state.wiring
    # No `from __future__ import annotations` in this file: FastAPI must see this local alias, not its name.
    Ctx = Annotated[ExecutionContext, Depends(wiring.principal.dependency())]

    @app.post("/api/v1/dev/echo", include_in_schema=False)
    async def echo(ctx: Ctx) -> dict:
        """An unsafe method with no other effect: for the CSRF checks."""
        return {"ok": True, "actor": ctx.actor.id}

    web_dir = os.environ.get("PLATFORM_WEB_DIR")
    if web_dir and (Path(web_dir) / "dist" / "index.html").is_file():
        mount_spa(app, Path(web_dir))
        return app

    @app.get("/", include_in_schema=False)
    async def home() -> HTMLResponse:
        return HTMLResponse(HOME_PAGE, headers={"Cache-Control": "no-store"})

    @app.get("/auth/failed", include_in_schema=False)
    async def failed(cid: str = "") -> HTMLResponse:
        """Stand-in for the SPA route of the same name (PR 4)."""
        body = f"<!doctype html><title>Sign-in failed</title><p>Sign-in failed. Reference: {html.escape(cid)}</p>"
        return HTMLResponse(body, headers={"Cache-Control": "no-store"})

    return app
