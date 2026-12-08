"""``GET {prefix}/app-config`` (contract §10), stage-1 subset: the bootstrap answer of the session issuer service.

The client reads it on first load and after an actor change (``cache: "no-store"``), and takes its actor tag from
the answer's ``X-Actor`` header. ``Cache-Control: private, no-cache`` with an ``ETag`` over the build's document
hash, the actor and its permission set, the locale and the enabled features; a matching ``If-None-Match`` → 304,
which carries ``X-Actor`` like every answer after the principal. Before their build steps: ``features`` is
empty, ``displayZone`` equals ``businessZone``, ``preferences`` is ``{}`` with ``preferencesVersion`` 0,
``onBehalfOf`` is null and ``currencies`` is empty.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Awaitable, Callable, Mapping
from typing import Any, Literal

from fastapi import Request
from fastapi.responses import Response

from platform_core.kernel import Actor
from platform_core.records import WireModel

from .problems import json_bytes
from .routes import JSON, PlatformRouter, RouteMeta, runtime_of

PATH = "/app-config"
OPERATION_ID = "platform__app_config__get"


class OnBehalfOfOut(WireModel):
    id: str
    display_name: str


class AppConfigActorOut(WireModel):
    kind: Literal["user", "service"]
    id: str
    display_name: str
    on_behalf_of: OnBehalfOfOut | None


class CurrencyOut(WireModel):
    minor: int


class AppConfigOut(WireModel):
    actor: AppConfigActorOut
    permissions: list[str]
    features: list[str]
    locale: str
    display_zone: str
    business_zone: str
    currencies: dict[str, CurrencyOut]
    preferences: dict[str, Any]
    preferences_version: int
    settings: dict[str, str | int | float | bool | None]


def app_config_router(*, permissions_of: Callable[[Actor], Awaitable[frozenset[str]]], business_zone: str,
                      document_hash: Callable[[], str], settings: Mapping[str, Any]) -> PlatformRouter:
    """``document_hash`` is the hash of this build's OpenAPI document (computed once by the composition root)."""
    router = PlatformRouter()

    async def endpoint(request: Request) -> Response:
        ctx = await runtime_of(request).principal.dependency()(request)
        actor = ctx.actor
        held = sorted(await permissions_of(actor))
        out = AppConfigOut(
            actor=AppConfigActorOut(kind=actor.kind.value, id=str(actor.id), display_name=actor.name,
                                    on_behalf_of=None),
            permissions=held, features=[], locale=ctx.locale.language, display_zone=business_zone,
            business_zone=business_zone, currencies={}, preferences={}, preferences_version=0,
            settings=dict(settings))
        etag_src = json.dumps([document_hash(), 0, actor.kind.value, actor.id, held, 0, out.locale, out.features],
                              separators=(",", ":"))
        etag = '"' + hashlib.sha256(etag_src.encode()).hexdigest()[:32] + '"'
        headers = {"ETag": etag, "Cache-Control": "private, no-cache"}
        if etag in [t.strip() for t in request.headers.get("if-none-match", "").split(",")]:
            return Response(status_code=304, headers=headers)
        return Response(json_bytes(out.model_dump(mode="json", by_alias=True)), media_type=JSON, headers=headers)

    router.add_api_route(PATH, endpoint, methods=["GET"], operation_id=OPERATION_ID, response_model=None)
    router.metas.append(RouteMeta(resource="platform.app_config", op="app_config", name="get", permission=None,
                                  allowed_key=None, uow="read", body=None, service=None, path=PATH, method="get",
                                  answer=AppConfigOut, operation_id=OPERATION_ID, problems=(401,)))
    return router


__all__ = ["AppConfigOut", "app_config_router"]
