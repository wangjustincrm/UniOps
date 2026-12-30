"""ISS-0312: epms-api reads / deletes file-api files with a service token.

file-api now refuses a user's access token for download / meta / delete; the
module checks the user's permission first and then calls file-api with a
short-lived service token. Uploads still carry the user's own token.
Outgoing requests are captured with an httpx MockTransport.
"""
import time
import uuid

import httpx
import pytest
from jose import jwt
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.services import attachment_helper
from app.services.service_token import mint_service_token

USER_TOKEN = "user-access-token-for-test"
PDF = b"%PDF-1.4 stored po pdf"


def _assert_service_token(auth_header: str) -> None:
    """The header carries a service token whose payload is exactly the design."""
    assert auth_header.startswith("Bearer ")
    tok = auth_header[len("Bearer "):]
    assert tok != USER_TOKEN
    assert jwt.get_unverified_header(tok)["alg"] == settings.JWT_ALGORITHM
    payload = jwt.decode(tok, settings.JWT_SECRET_KEY, algorithms=[settings.JWT_ALGORITHM])
    assert set(payload) == {"sub", "type", "service", "iat", "exp"}
    assert payload["sub"] == "service:epms"
    assert payload["type"] == "service"
    assert payload["service"] == "epms"
    assert isinstance(payload["iat"], int) and isinstance(payload["exp"], int)
    assert payload["exp"] - payload["iat"] == 300
    assert abs(payload["iat"] - int(time.time())) <= 5


@pytest.fixture
def file_server(monkeypatch):
    """Route every httpx.AsyncClient made during the test through a fake
    file-api; anything not aimed at FILE_SERVER_URL fails to connect, as it
    does in the test environment anyway."""
    seen: list[httpx.Request] = []
    base = settings.FILE_SERVER_URL.rstrip("/")

    def handler(request: httpx.Request) -> httpx.Response:
        if not str(request.url).startswith(base):
            raise httpx.ConnectError("no network in tests", request=request)
        seen.append(request)
        if request.method == "GET":
            return httpx.Response(200, content=PDF, headers={
                "content-type": "application/pdf",
                "content-disposition": 'attachment; filename="x.pdf"'})
        if request.method == "DELETE":
            return httpx.Response(204)
        return httpx.Response(201, json={"id": str(uuid.uuid4())})

    real = httpx.AsyncClient

    class _Client(real):
        def __init__(self, *args, **kwargs):
            kwargs["transport"] = httpx.MockTransport(handler)
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", _Client)
    return seen


def test_mint_service_token_payload_exact():
    _assert_service_token(f"Bearer {mint_service_token()}")


@pytest.mark.asyncio
async def test_proxy_download_sends_service_token(file_server):
    key = uuid.uuid4()
    resp = await attachment_helper.proxy_download(key, USER_TOKEN)
    assert resp.body == PDF
    assert len(file_server) == 1
    req = file_server[0]
    assert req.method == "GET" and req.url.path.endswith(f"/files/{key}")
    _assert_service_token(req.headers["authorization"])


@pytest.mark.asyncio
async def test_delete_sends_service_token(file_server):
    key = uuid.uuid4()
    await attachment_helper.delete_from_file_server(key, USER_TOKEN)
    assert len(file_server) == 1
    req = file_server[0]
    assert req.method == "DELETE" and req.url.path.endswith(f"/files/{key}")
    _assert_service_token(req.headers["authorization"])


@pytest.mark.asyncio
async def test_upload_still_sends_user_token(file_server):
    doc_id = uuid.uuid4()
    await attachment_helper.upload_to_file_server(
        b"data", "a.pdf", "application/pdf", "po", doc_id, USER_TOKEN)
    assert len(file_server) == 1
    req = file_server[0]
    assert req.method == "POST"
    assert req.headers["authorization"] == f"Bearer {USER_TOKEN}"
    assert req.url.params["service"] == "epms" and req.url.params["doc_id"] == str(doc_id)


# ── end to end through the API ────────────────────────────────────────────────

async def _po_with_stored_pdf(client, engine, status: str):
    from app.models.po import PurchaseOrder
    from app.models.po_attachment import PoAttachment

    v = await client.post("/api/v1/vendors", json={
        "code": f"VND-ST-{uuid.uuid4().hex[:6]}", "name": "Token Vendor", "category": "Parts",
        "contact_name": "Alice", "contact_email": "alice@vendor.test",
        "payment_terms": "net30", "currency": "CAD",
    })
    v.raise_for_status()
    po = await client.post("/api/v1/po", json={
        "title": "Service token PO", "type": 3, "vendor_id": v.json()["id"],
        "currency": "CAD", "tax_rate": "0",
        "line_items": [{"description": "Pump", "qty": "1", "unit": "EA", "unit_price": "10.00"}],
    })
    po.raise_for_status()
    po_id = uuid.UUID(po.json()["id"])
    key = uuid.uuid4()
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as db:
        row = (await db.execute(select(PurchaseOrder).where(PurchaseOrder.id == po_id))).scalar_one()
        row.status = status
        att = PoAttachment(po_id=po_id, filename=f"{row.number}.pdf", content_type="application/pdf",
                           file_size=len(PDF), storage_key=key)
        db.add(att)
        await db.commit()
        return po_id, row.number, att.id, key


@pytest.mark.asyncio
async def test_po_attachment_download_and_delete_use_service_token(admin_client, test_engine, file_server):
    po_id, _number, att_id, key = await _po_with_stored_pdf(admin_client, test_engine, "draft")
    user_auth = admin_client.headers["authorization"]

    r = await admin_client.get(f"/api/v1/po/{po_id}/attachments/{att_id}/download")
    assert r.status_code == 200, r.text
    assert r.content == PDF
    r = await admin_client.delete(f"/api/v1/po/{po_id}/attachments/{att_id}")
    assert r.status_code == 204, r.text

    assert [q.method for q in file_server] == ["GET", "DELETE"]
    assert all(q.url.path.endswith(f"/files/{key}") for q in file_server)
    for q in file_server:
        assert q.headers["authorization"] != user_auth
        _assert_service_token(q.headers["authorization"])


@pytest.mark.asyncio
async def test_po_vendor_email_fetches_pdf_with_service_token(
        admin_client, test_engine, file_server, monkeypatch):
    """po.py place-order (method email): the PO PDF attached to the vendor email
    is fetched from file-api with the service token, and still attached."""
    sent = []

    async def _send(to, subject, html, **kwargs):
        sent.append(kwargs.get("attachments"))

    monkeypatch.setattr("app.services.email.send_email", _send)
    po_id, number, _att_id, key = await _po_with_stored_pdf(admin_client, test_engine, "approved")
    user_auth = admin_client.headers["authorization"]

    r = await admin_client.post(f"/api/v1/po/{po_id}/place-order", json={
        "method": "email", "to": "orders@vendor.test", "subject": "PO", "body": "Please supply"})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "issued"

    pdf_gets = [q for q in file_server if q.method == "GET" and q.url.path.endswith(f"/files/{key}")]
    assert len(pdf_gets) == 1
    assert pdf_gets[0].headers["authorization"] != user_auth
    _assert_service_token(pdf_gets[0].headers["authorization"])
    assert sent == [[(f"{number}.pdf", PDF, "application/pdf")]]
