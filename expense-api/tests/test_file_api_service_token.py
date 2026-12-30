"""ISS-0312: expense-api calls file-api with its own service token ("oa") for
download and delete; uploads still carry the user's token. file-api is faked
with httpx.MockTransport and the outgoing requests are inspected.
"""
import time
import uuid

import httpx
import pytest
from jose import jwt

from app.core.config import settings
from app.services import attachment_helper
from app.services.service_token import mint_service_token

USER_TOKEN = "user-access-token-not-a-service-token"


def _decode(auth_header: str) -> dict:
    assert auth_header.startswith("Bearer ")
    return jwt.decode(auth_header[len("Bearer "):], settings.jwt_secret_key,
                      algorithms=[settings.jwt_algorithm])


def _assert_oa_service_token(auth_header: str) -> None:
    payload = _decode(auth_header)
    assert set(payload) == {"sub", "type", "service", "iat", "exp"}
    assert payload["sub"] == "service:oa"
    assert payload["type"] == "service"
    assert payload["service"] == "oa"
    assert payload["exp"] - payload["iat"] == 300
    assert abs(payload["iat"] - time.time()) < 60


@pytest.fixture
def fake_file_api(monkeypatch):
    calls: list[httpx.Request] = []
    state = {"status": 200}

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.method == "POST":
            return httpx.Response(201, json={"id": str(uuid.uuid4())})
        return httpx.Response(state["status"], content=b"%PDF-1.4 fake",
                              headers={"content-type": "application/pdf",
                                       "content-disposition": 'attachment; filename="a.pdf"'})

    real = httpx.AsyncClient

    def factory(*args, **kwargs):
        kwargs.setdefault("transport", httpx.MockTransport(handler))
        return real(*args, **kwargs)

    monkeypatch.setattr(attachment_helper.httpx, "AsyncClient", factory)
    return calls, state


def test_mint_service_token_payload_is_exactly_the_design():
    _assert_oa_service_token(f"Bearer {mint_service_token()}")


async def test_proxy_download_sends_service_token_not_user_token(fake_file_api):
    calls, _ = fake_file_api
    key = uuid.uuid4()
    resp = await attachment_helper.proxy_download(key, USER_TOKEN)
    assert resp.status_code == 200
    assert resp.body == b"%PDF-1.4 fake"
    assert resp.media_type == "application/pdf"
    assert len(calls) == 1
    req = calls[0]
    assert req.method == "GET"
    assert str(req.url) == f"{settings.file_server_url}/files/{key}"
    assert USER_TOKEN not in req.headers["authorization"]
    _assert_oa_service_token(req.headers["authorization"])


async def test_proxy_download_still_maps_404_and_errors(fake_file_api):
    from fastapi import HTTPException
    _, state = fake_file_api
    state["status"] = 404
    with pytest.raises(HTTPException) as e404:
        await attachment_helper.proxy_download(uuid.uuid4(), USER_TOKEN)
    assert e404.value.status_code == 404
    state["status"] = 403
    with pytest.raises(HTTPException) as e502:
        await attachment_helper.proxy_download(uuid.uuid4(), USER_TOKEN)
    assert e502.value.status_code == 502


async def test_delete_sends_service_token_not_user_token(fake_file_api):
    calls, _ = fake_file_api
    key = uuid.uuid4()
    await attachment_helper.delete_from_file_server(key, USER_TOKEN)
    assert len(calls) == 1
    req = calls[0]
    assert req.method == "DELETE"
    assert str(req.url) == f"{settings.file_server_url}/files/{key}"
    assert USER_TOKEN not in req.headers["authorization"]
    _assert_oa_service_token(req.headers["authorization"])


async def test_upload_still_sends_the_user_token(fake_file_api):
    calls, _ = fake_file_api
    doc_id = uuid.uuid4()
    await attachment_helper.upload_to_file_server(
        b"data", "a.pdf", "application/pdf", "exp", doc_id, USER_TOKEN)
    assert len(calls) == 1
    req = calls[0]
    assert req.method == "POST"
    assert req.headers["authorization"] == f"Bearer {USER_TOKEN}"
    assert req.url.params["service"] == "oa"
