"""ISS-0312: file-api serves / deletes files only for a module service token.

Design: download + meta need a valid service token (user access token -> 403,
refresh / MFA / expired / bad token -> 401); delete also needs the token's
service == the file's stored service (else 403); upload keeps accepting a
user access token and additionally a service token (uploaded_by = nil UUID).
"""
import time
import uuid

import pytest
from jose import jwt
from sqlalchemy import select

from app.core.config import settings
from app.models.file_meta import FileMetadata

pytestmark = pytest.mark.asyncio

USER_ID = str(uuid.uuid4())
NIL = uuid.UUID(int=0)
PDF = b"%PDF-1.4 test file body"


def _tok(payload: dict, secret: str | None = None) -> str:
    return jwt.encode(payload, secret or settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def user_token(type_: str = "access") -> str:
    return _tok({"sub": USER_ID, "role": "system_admin", "type": type_, "exp": int(time.time()) + 600})


def service_token(name: str = "epms", *, exp_in: int = 300, drop: tuple = (), **override) -> str:
    now = int(time.time())
    p = {"sub": f"service:{name}", "type": "service", "service": name, "iat": now, "exp": now + exp_in}
    p.update(override)
    for k in drop:
        p.pop(k, None)
    return _tok(p)


def H(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


async def _upload(client, token: str, service: str | None = "epms", ctype: str = "application/pdf",
                  name: str = "a.pdf", data: bytes = PDF):
    params = {"doc_type": "po", "doc_id": str(uuid.uuid4())}
    if service is not None:
        params["service"] = service
    return await client.post("/files/v1/files", params=params, files={"file": (name, data, ctype)},
                             headers=H(token))


async def _stored(client, service: str = "epms") -> str:
    r = await _upload(client, user_token(), service=service)
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def _row(session_maker, file_id: str) -> FileMetadata:
    async with session_maker() as s:
        q = select(FileMetadata).where(FileMetadata.id == uuid.UUID(file_id))
        return (await s.execute(q)).scalar_one()


# ── upload ───────────────────────────────────────────────────────────────────

async def test_upload_with_user_token_still_201(client, session_maker):
    r = await _upload(client, user_token())
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["service"] == "epms" and body["original_filename"] == "a.pdf"
    assert body["download_url"].endswith(f"/files/v1/files/{body['id']}")
    row = await _row(session_maker, body["id"])
    assert row.uploaded_by == uuid.UUID(USER_ID)
    assert row.file_size == len(PDF)


async def test_upload_default_service_is_epms(client, session_maker):
    r = await _upload(client, user_token(), service=None)
    assert r.status_code == 201, r.text
    assert (await _row(session_maker, r.json()["id"])).service == "epms"


async def test_upload_with_service_token_201_nil_uploader(client, session_maker):
    r = await _upload(client, service_token("oa"), service="oa")
    assert r.status_code == 201, r.text
    row = await _row(session_maker, r.json()["id"])
    assert row.uploaded_by == NIL and row.service == "oa"


async def test_upload_with_service_token_uses_the_token_service(client, session_maker):
    # A service token cannot tag a file for another module (ISS-0312).
    r = await _upload(client, service_token("vms"), service="epms")
    assert r.status_code == 201, r.text
    row = await _row(session_maker, r.json()["id"])
    assert row.service == "vms"


@pytest.mark.parametrize("kind", ["refresh", "mfa_challenge"])
async def test_upload_refresh_or_mfa_token_401(client, kind):
    r = await _upload(client, user_token(kind))
    assert r.status_code == 401 and r.json()["detail"] == "Invalid token type"


async def test_upload_expired_service_token_401(client):
    assert (await _upload(client, service_token(exp_in=-10))).status_code == 401


async def test_upload_content_type_and_size_rules_unchanged(client, monkeypatch):
    r = await _upload(client, user_token(), ctype="application/x-msdownload", name="x.exe")
    assert r.status_code == 415
    monkeypatch.setattr(settings, "MAX_FILE_SIZE", 10)
    r = await _upload(client, user_token())
    assert r.status_code == 413


# ── download / meta ──────────────────────────────────────────────────────────

async def test_download_with_user_token_403(client):
    fid = await _stored(client)
    r = await client.get(f"/files/v1/files/{fid}", headers=H(user_token()))
    assert r.status_code == 403


async def test_meta_with_user_token_403(client):
    fid = await _stored(client)
    r = await client.get(f"/files/v1/files/{fid}/meta", headers=H(user_token()))
    assert r.status_code == 403


@pytest.mark.parametrize("svc", ["epms", "oa", "vms", "finance", "booking"])
async def test_download_and_meta_with_service_token_200(client, svc):
    fid = await _stored(client)  # stored as "epms"; any known service may read
    r = await client.get(f"/files/v1/files/{fid}", headers=H(service_token(svc)))
    assert r.status_code == 200 and r.content == PDF
    assert r.headers["content-type"].startswith("application/pdf")
    m = await client.get(f"/files/v1/files/{fid}/meta", headers=H(service_token(svc)))
    assert m.status_code == 200
    assert m.json()["id"] == fid and m.json()["file_size"] == len(PDF)


@pytest.mark.parametrize("path", ["", "/meta"])
@pytest.mark.parametrize("kind", ["refresh", "mfa_challenge"])
async def test_download_meta_refresh_or_mfa_401(client, path, kind):
    fid = await _stored(client)
    r = await client.get(f"/files/v1/files/{fid}{path}", headers=H(user_token(kind)))
    assert r.status_code == 401


@pytest.mark.parametrize("path", ["", "/meta"])
async def test_download_meta_expired_service_token_401(client, path):
    fid = await _stored(client)
    r = await client.get(f"/files/v1/files/{fid}{path}", headers=H(service_token(exp_in=-10)))
    assert r.status_code == 401


@pytest.mark.parametrize("token_kind", ["unknown_service", "no_exp", "sub_mismatch", "wrong_secret"])
async def test_download_bad_service_tokens_401(client, token_kind):
    fid = await _stored(client)
    now = int(time.time())
    tok = {
        "unknown_service": lambda: service_token("hr"),
        "no_exp": lambda: service_token(drop=("exp",)),
        "sub_mismatch": lambda: service_token(sub="service:oa"),
        "wrong_secret": lambda: _tok({"sub": "service:epms", "type": "service", "service": "epms",
                                      "iat": now, "exp": now + 300}, secret="other-secret"),
    }[token_kind]()
    r = await client.get(f"/files/v1/files/{fid}", headers=H(tok))
    assert r.status_code == 401


async def test_download_unknown_file_404(client):
    r = await client.get(f"/files/v1/files/{uuid.uuid4()}", headers=H(service_token()))
    assert r.status_code == 404
    r = await client.get(f"/files/v1/files/{uuid.uuid4()}/meta", headers=H(service_token()))
    assert r.status_code == 404


# ── delete ───────────────────────────────────────────────────────────────────

async def test_delete_with_user_token_403_and_file_kept(client):
    fid = await _stored(client)
    r = await client.delete(f"/files/v1/files/{fid}", headers=H(user_token()))
    assert r.status_code == 403
    assert (await client.get(f"/files/v1/files/{fid}", headers=H(service_token()))).status_code == 200


async def test_delete_by_other_service_403_and_file_kept(client):
    fid = await _stored(client, service="epms")
    r = await client.delete(f"/files/v1/files/{fid}", headers=H(service_token("oa")))
    assert r.status_code == 403
    assert (await client.get(f"/files/v1/files/{fid}", headers=H(service_token()))).status_code == 200


async def test_delete_by_owning_service_204(client, session_maker):
    fid = await _stored(client, service="vms")
    r = await client.delete(f"/files/v1/files/{fid}", headers=H(service_token("vms")))
    assert r.status_code == 204
    assert (await _row(session_maker, fid)).is_deleted is True
    r = await client.get(f"/files/v1/files/{fid}", headers=H(service_token("vms")))
    assert r.status_code == 404


@pytest.mark.parametrize("kind", ["refresh", "mfa_challenge"])
async def test_delete_refresh_or_mfa_401(client, kind):
    fid = await _stored(client)
    r = await client.delete(f"/files/v1/files/{fid}", headers=H(user_token(kind)))
    assert r.status_code == 401


async def test_delete_expired_service_token_401(client):
    fid = await _stored(client)
    r = await client.delete(f"/files/v1/files/{fid}", headers=H(service_token(exp_in=-10)))
    assert r.status_code == 401


async def test_delete_unknown_file_404(client):
    r = await client.delete(f"/files/v1/files/{uuid.uuid4()}", headers=H(service_token()))
    assert r.status_code == 404
