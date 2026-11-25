"""/assistant/* passed on to assistant-api when ASSISTANT_API_URL is set."""
import json

import httpx
import pytest
from fastapi import FastAPI
from httpx import ASGITransport

from app.api.v1 import assistant_forward
from app.core.config import settings


@pytest.fixture
def there(monkeypatch):
    """assistant-api, as the forwarding sees it."""
    seen = []
    answers = {}

    def handler(request):
        seen.append((request.method, str(request.url), request.headers.get("authorization"), request.content))
        return answers.get("next") or httpx.Response(200, json={"answer": "from assistant-api"})
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(assistant_forward, "client", lambda: http)
    monkeypatch.setattr(settings, "ASSISTANT_API_URL", "http://assistant-api:8014")
    seen_and = type("T", (), {"seen": seen, "answers": answers})
    return seen_and


@pytest.fixture
async def app_client(there):
    app = FastAPI()
    for router in assistant_forward.routers():
        app.include_router(router, prefix="/api/v1")
    async with httpx.AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


def test_without_an_address_nothing_is_forwarded():
    assert settings.ASSISTANT_API_URL == "" and assistant_forward.routers() == []


@pytest.mark.parametrize("method,path", [
    ("POST", "/chat"), ("GET", "/schema?app=epms"), ("POST", "/query"), ("POST", "/export"), ("GET", "/saved"),
    ("POST", "/saved"), ("DELETE", "/saved/8f14e45f-0000-0000-0000-000000000000")])
async def test_what_the_panels_call_is_passed_on_whole(app_client, there, method, path):
    body = {"message": "how many POs? 采购单"} if method == "POST" else None
    r = await app_client.request(method, f"/api/v1/assistant{path}", json=body, headers={"Authorization": "Bearer t"})
    assert r.status_code == 200 and r.json() == {"answer": "from assistant-api"}
    (got_method, url, token, content), = there.seen
    assert (got_method, url, token) == (method, f"http://assistant-api:8014/api/v1/assistant{path}", "Bearer t")
    assert (json.loads(content) if content else None) == body


@pytest.mark.parametrize("path", ["/preflight/pr/x", "/other", "/chat/x"])
async def test_nothing_else_is(app_client, there, path):
    assert (await app_client.get(f"/api/v1/assistant{path}")).status_code in (404, 405)
    assert there.seen == []


async def test_the_answer_comes_back_as_it_is(app_client, there):
    there.answers["next"] = httpx.Response(200, content=b"PK\x03\x04", headers={
        "content-type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "content-disposition": 'attachment; filename="po.xlsx"', "access-control-expose-headers": "Content-Disposition",
        "x-internal": "no"})
    r = await app_client.post("/api/v1/assistant/export", json={})
    assert r.content == b"PK\x03\x04" and r.headers["content-disposition"] == 'attachment; filename="po.xlsx"'
    assert "x-internal" not in r.headers
    for status in (401, 409, 422, 503):
        there.answers["next"] = httpx.Response(status, json={"detail": "why"})
        r = await app_client.post("/api/v1/assistant/chat", json={})
        assert (r.status_code, r.json()) == (status, {"detail": "why"})


async def test_assistant_api_being_down_is_said(app_client, monkeypatch):
    def down(request):
        raise httpx.ConnectError("refused")
    http = httpx.AsyncClient(transport=httpx.MockTransport(down))
    monkeypatch.setattr(assistant_forward, "client", lambda: http)
    r = await app_client.post("/api/v1/assistant/chat", json={})
    assert r.status_code == 503 and "assistant" in r.json()["detail"]
