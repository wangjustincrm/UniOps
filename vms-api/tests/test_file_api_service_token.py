"""ISS-0312: vms-api reads attachments from file-api with its own service token
("vms"); uploads still carry the user's token. file-api is faked with
httpx.MockTransport and the outgoing requests are inspected.
"""
import time
import uuid

import httpx
import pytest
from jose import jwt

from app.core.config import settings
from app.services import attachments as attachments_svc
from app.services.service_token import mint_service_token

USER_TOKEN = "user-access-token-not-a-service-token"


def _decode(auth_header: str) -> dict:
    assert auth_header.startswith("Bearer ")
    return jwt.decode(auth_header[len("Bearer "):], settings.JWT_SECRET_KEY,
                      algorithms=[settings.JWT_ALGORITHM])


def _assert_vms_service_token(auth_header: str) -> None:
    payload = _decode(auth_header)
    assert set(payload) == {"sub", "type", "service", "iat", "exp"}
    assert payload["sub"] == "service:vms"
    assert payload["type"] == "service"
    assert payload["service"] == "vms"
    assert payload["exp"] - payload["iat"] == 300
    assert abs(payload["iat"] - time.time()) < 60


@pytest.fixture
def fake_file_api(monkeypatch):
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.method == "POST":
            return httpx.Response(201, json={"id": str(uuid.uuid4())})
        return httpx.Response(200, content=b"%PDF-1.4 fake",
                              headers={"content-type": "application/pdf"})

    real = httpx.AsyncClient

    def factory(*args, **kwargs):
        kwargs.setdefault("transport", httpx.MockTransport(handler))
        return real(*args, **kwargs)

    monkeypatch.setattr(attachments_svc.httpx, "AsyncClient", factory)
    return calls


class _FakeDb:
    """Answers fetch_attachment's file_metadata lookup with one row (or none)."""

    def __init__(self, row):
        self._row = row

    async def execute(self, *_a, **_k):
        row = self._row

        class _Result:
            def first(self):
                return row
        return _Result()


def test_mint_service_token_payload_is_exactly_the_design():
    _assert_vms_service_token(f"Bearer {mint_service_token()}")


async def test_fetch_attachment_sends_service_token_not_user_token(fake_file_api):
    fid = uuid.uuid4()
    got = await attachments_svc.fetch_attachment(
        _FakeDb(("permit.pdf", "application/pdf")),
        visit_id=uuid.uuid4(), file_id=fid, bearer_token=USER_TOKEN)
    assert got == (b"%PDF-1.4 fake", "application/pdf", "permit.pdf")
    assert len(fake_file_api) == 1
    req = fake_file_api[0]
    assert req.method == "GET"
    assert str(req.url) == f"{settings.FILE_SERVER_URL}/files/{fid}"
    assert USER_TOKEN not in req.headers["authorization"]
    _assert_vms_service_token(req.headers["authorization"])


async def test_fetch_attachment_not_on_visit_does_not_call_file_api(fake_file_api):
    got = await attachments_svc.fetch_attachment(
        _FakeDb(None), visit_id=uuid.uuid4(), file_id=uuid.uuid4(), bearer_token=USER_TOKEN)
    assert got is None
    assert fake_file_api == []


async def test_upload_still_sends_the_user_token(fake_file_api):
    await attachments_svc.upload_attachment(
        visit_id=uuid.uuid4(), bearer_token=USER_TOKEN,
        filename="a.pdf", content_type="application/pdf", data=b"x")
    assert len(fake_file_api) == 1
    req = fake_file_api[0]
    assert req.method == "POST"
    assert req.headers["authorization"] == f"Bearer {USER_TOKEN}"
    assert req.url.params["service"] == "vms"
