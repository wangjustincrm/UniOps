"""ISS-0312: room images go through booking-api, which reads file-api with its
own service token. file-api itself is faked here (httpx.MockTransport); the
test asserts what booking-api sends to it.
"""
import time
import uuid

import httpx
import pytest
from jose import jwt

from app.core.config import settings
from app.models.room import MeetingRoom
from app.services.service_token import mint_service_token
from tests.conftest import authed_client, make_token, make_user

PNG = b"\x89PNG\r\n\x1a\nfake-image-bytes"


def _decode(auth_header: str) -> dict:
    assert auth_header.startswith("Bearer ")
    return jwt.decode(auth_header[len("Bearer "):], settings.JWT_SECRET_KEY,
                      algorithms=[settings.JWT_ALGORITHM])


def _assert_booking_service_token(auth_header: str) -> None:
    payload = _decode(auth_header)
    assert set(payload) == {"sub", "type", "service", "iat", "exp"}
    assert payload["sub"] == "service:booking"
    assert payload["type"] == "service"
    assert payload["service"] == "booking"
    assert payload["exp"] - payload["iat"] == 300
    assert abs(payload["iat"] - time.time()) < 60


@pytest.fixture
def fake_file_api(monkeypatch):
    """Route booking-api's outgoing httpx calls to a fake file-api.

    The test's own client passes its ASGI transport explicitly and is left alone.
    """
    calls: list[httpx.Request] = []
    state = {"status": 200, "content_type": "image/png", "body": PNG}

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(state["status"], content=state["body"],
                              headers={"content-type": state["content_type"]})

    real = httpx.AsyncClient

    def factory(*args, **kwargs):
        kwargs.setdefault("transport", httpx.MockTransport(handler))
        return real(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", factory)
    return calls, state


async def _room(db_session, image_ids: list[str]) -> MeetingRoom:
    room = MeetingRoom(id=uuid.uuid4(), name="Image Room", code=f"IMG-{uuid.uuid4().hex[:6]}",
                       capacity=4, image_file_ids=image_ids)
    db_session.add(room)
    await db_session.flush()
    return room


def test_mint_service_token_payload_is_exactly_the_design():
    _assert_booking_service_token(f"Bearer {mint_service_token()}")


async def test_room_image_streams_bytes_with_service_token(requester, db_session, fake_file_api):
    calls, _ = fake_file_api
    user, client = requester
    fid = str(uuid.uuid4())
    room = await _room(db_session, [fid])

    resp = await client.get(f"/api/v1/rooms/{room.id}/images/{fid}")

    assert resp.status_code == 200, resp.text
    assert resp.content == PNG
    assert resp.headers["content-type"] == "image/png"
    assert len(calls) == 1
    req = calls[0]
    assert req.method == "GET"
    assert str(req.url) == f"{settings.FILE_SERVER_URL}/files/{fid}"
    _assert_booking_service_token(req.headers["authorization"])
    # The user's own token is never forwarded to file-api.
    assert req.headers["authorization"] != client.headers["authorization"]
    assert _decode(req.headers["authorization"]).get("sub") != str(user.id)


async def test_room_image_not_listed_on_room_is_404_and_file_api_not_called(
        requester, db_session, fake_file_api):
    calls, _ = fake_file_api
    _, client = requester
    room = await _room(db_session, [str(uuid.uuid4())])
    other_room = await _room(db_session, [str(uuid.uuid4())])
    foreign = other_room.image_file_ids[0]

    assert (await client.get(f"/api/v1/rooms/{room.id}/images/{uuid.uuid4()}")).status_code == 404
    # An image of another room is not served through this room.
    assert (await client.get(f"/api/v1/rooms/{room.id}/images/{foreign}")).status_code == 404
    assert calls == []


async def test_room_image_unknown_room_is_404(requester, fake_file_api):
    calls, _ = fake_file_api
    _, client = requester
    assert (await client.get(f"/api/v1/rooms/{uuid.uuid4()}/images/{uuid.uuid4()}")).status_code == 404
    assert calls == []


async def test_room_image_missing_on_file_api_is_404(requester, db_session, fake_file_api):
    calls, state = fake_file_api
    state["status"] = 404
    _, client = requester
    fid = str(uuid.uuid4())
    room = await _room(db_session, [fid])
    assert (await client.get(f"/api/v1/rooms/{room.id}/images/{fid}")).status_code == 404
    assert len(calls) == 1


async def test_room_image_file_api_error_is_502(requester, db_session, fake_file_api):
    _, state = fake_file_api
    state["status"] = 403
    _, client = requester
    fid = str(uuid.uuid4())
    room = await _room(db_session, [fid])
    assert (await client.get(f"/api/v1/rooms/{room.id}/images/{fid}")).status_code == 502


async def test_room_image_needs_sign_in(client, db_session, fake_file_api):
    calls, _ = fake_file_api
    fid = str(uuid.uuid4())
    room = await _room(db_session, [fid])
    resp = await client.get(f"/api/v1/rooms/{room.id}/images/{fid}")
    assert resp.status_code in (401, 403)
    assert calls == []


async def test_room_image_needs_view_booking(test_engine, db_session, fake_file_api):
    calls, _ = fake_file_api
    fid = str(uuid.uuid4())
    room = await _room(db_session, [fid])
    # A role with no row in the matrix has no view_booking — same gate as room detail.
    user = await make_user(test_engine, role="no_booking_role")
    async with authed_client(make_token(user.id, user.role), session=db_session) as c:
        detail = await c.get(f"/api/v1/rooms/{room.id}")
        image = await c.get(f"/api/v1/rooms/{room.id}/images/{fid}")
    assert detail.status_code == 403
    assert image.status_code == 403
    assert calls == []
