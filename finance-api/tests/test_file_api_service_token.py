"""ISS-0312: finance-api reads bank documents from file-api with its own service
token ("finance"); storing them still carries the user's token. file-api is
faked with httpx.MockTransport and the outgoing requests are inspected.
"""
import time
import uuid

import httpx
import pytest
from jose import jwt

from app.core.config import settings
from app.services import bank_files
from app.services.service_token import mint_service_token

USER_TOKEN = "user-access-token-not-a-service-token"


def _decode(auth_header: str) -> dict:
    assert auth_header.startswith("Bearer ")
    return jwt.decode(auth_header[len("Bearer "):], settings.jwt_secret_key,
                      algorithms=[settings.jwt_algorithm])


def _assert_finance_service_token(auth_header: str) -> None:
    payload = _decode(auth_header)
    assert set(payload) == {"sub", "type", "service", "iat", "exp"}
    assert payload["sub"] == "service:finance"
    assert payload["type"] == "service"
    assert payload["service"] == "finance"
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
        return httpx.Response(state["status"], content=b"%PDF-1.4 statement",
                              headers={"content-type": "application/pdf"})

    real = httpx.AsyncClient

    def factory(*args, **kwargs):
        kwargs.setdefault("transport", httpx.MockTransport(handler))
        return real(*args, **kwargs)

    monkeypatch.setattr(bank_files.httpx, "AsyncClient", factory)
    monkeypatch.setattr(settings, "file_server_url", "http://file-api.test/files/v1")
    return calls, state


def test_mint_service_token_payload_is_exactly_the_design():
    _assert_finance_service_token(f"Bearer {mint_service_token()}")


async def test_fetch_sends_service_token_not_user_token(fake_file_api):
    calls, _ = fake_file_api
    key = uuid.uuid4()
    resp = await bank_files.fetch(key, USER_TOKEN)
    assert resp.content == b"%PDF-1.4 statement"
    assert len(calls) == 1
    req = calls[0]
    assert req.method == "GET"
    assert str(req.url) == f"http://file-api.test/files/v1/files/{key}"
    assert USER_TOKEN not in req.headers["authorization"]
    _assert_finance_service_token(req.headers["authorization"])


async def test_fetch_still_raises_on_file_server_error(fake_file_api):
    _, state = fake_file_api
    state["status"] = 403
    with pytest.raises(RuntimeError):
        await bank_files.fetch(uuid.uuid4(), USER_TOKEN)


async def test_store_still_sends_the_user_token(fake_file_api):
    calls, _ = fake_file_api
    key, warning = await bank_files.store(b"x", "s.pdf", "application/pdf",
                                          bank_files.DOC_STATEMENT, uuid.uuid4(), USER_TOKEN)
    assert key is not None and warning is None
    assert len(calls) == 1
    req = calls[0]
    assert req.method == "POST"
    assert req.headers["authorization"] == f"Bearer {USER_TOKEN}"
    assert req.url.params["service"] == "finance"
