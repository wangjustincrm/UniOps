"""The Assistant's endpoints, answered by assistant-api (split step 3.9, 2026-11-25).

With ASSISTANT_API_URL set, what the panels call here (/assistant/chat, schema, query,
export, saved) is passed on, whole and under the caller's own token, and the answer passed
back. Without it nothing is registered and EPMS answers itself, as before: that is the way
back. /assistant/preflight stays here: it is EPMS's own check of an EPMS document.
"""
import httpx
from fastapi import APIRouter, HTTPException, Request, Response

from app.core.config import settings

# A question may take several calls to the model.
_TIMEOUT = httpx.Timeout(180.0, connect=3.0)
_PASSED_ON = ("authorization", "content-type", "accept", "accept-language")
_PASSED_BACK = ("content-type", "content-disposition", "access-control-expose-headers", "www-authenticate")
_PATHS = (("POST", "/chat"), ("GET", "/schema"), ("POST", "/query"), ("POST", "/export"),
          ("GET", "/saved"), ("POST", "/saved"), ("DELETE", "/saved/{saved_id}"))

_client: httpx.AsyncClient | None = None


def client() -> httpx.AsyncClient:
    global _client
    if _client is None or _client.is_closed:
        # Shorter than uvicorn's keep-alive (5 s): see assistant_port.
        _client = httpx.AsyncClient(timeout=_TIMEOUT, limits=httpx.Limits(
            max_keepalive_connections=20, keepalive_expiry=2))
    return _client


async def forward(request: Request) -> Response:
    path = request.url.path[request.url.path.index("/assistant/"):]
    try:
        r = await client().request(
            request.method, f"{settings.ASSISTANT_API_URL}/api/v1{path}",
            params=request.query_params, content=await request.body(),
            headers={k: request.headers[k] for k in _PASSED_ON if k in request.headers})
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=503, detail="The assistant could not be reached just now") from exc
    return Response(content=r.content, status_code=r.status_code,
                    headers={k: r.headers[k] for k in _PASSED_BACK if k in r.headers})


def routers() -> list[APIRouter]:
    """The forwarding routes, when assistant-api is in use."""
    if not settings.ASSISTANT_API_URL:
        return []
    router = APIRouter(prefix="/assistant", tags=["assistant"])
    for method, path in _PATHS:
        router.add_api_route(path, forward, methods=[method], include_in_schema=False)
    return [router]
