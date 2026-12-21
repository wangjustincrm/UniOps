"""ISS-0404 point 5: a refused upload is explained to the employee, not to a
developer. Accepted types: PORTAL.md FILE-001, decided by file-api."""
import uuid

import httpx
import pytest

from app.services import attachment_helper
from tests.conftest import _client, _make_token


@pytest.fixture
def file_api(monkeypatch):
    """file-api answering every upload with the given status."""
    answer = {"status": 415, "json": {"detail": "Unsupported file type 'application/zip'. Allowed: PDF."}}

    def _handler(request):
        return httpx.Response(answer["status"], json=answer["json"])

    real = httpx.AsyncClient
    monkeypatch.setattr(attachment_helper.httpx, "AsyncClient",
                        lambda **kw: real(transport=httpx.MockTransport(_handler)))
    return answer


async def _upload(name="all.zip", mime="application/zip"):
    # The app client is built before httpx is asked for a file-api client.
    from httpx import ASGITransport
    from app.main import create_app
    token = _make_token("requester", str(uuid.uuid4()))
    async with httpx._client.AsyncClient(
            transport=ASGITransport(app=create_app()), base_url="http://test",
            headers={"Authorization": f"Bearer {token}"}) as c:
        r = await c.post("/api/v1/expenses", json={
            "claim_type": "MIL", "submission_date": "2026-12-10", "trip_items": []})
        assert r.status_code == 201, r.text
        return await c.post(f"/api/v1/expenses/{r.json()['id']}/attachments",
                            files={"file": (name, b"data", mime)})


async def test_a_refused_type_names_what_is_accepted(test_engine, file_api):
    r = await _upload()
    assert r.status_code == 415, r.text
    assert r.json()["detail"] == (
        "This file type is not accepted. Accepted: PDF; images (PNG, JPEG, GIF, WebP, HEIC); "
        "Excel (XLSX, XLS); Word (DOCX, DOC); CSV; plain text; saved emails (.msg, .eml).")


async def test_another_file_server_failure_is_plain_english(test_engine, file_api):
    file_api.update(status=500, json={"detail": "boom"})
    r = await _upload("a.pdf", "application/pdf")
    assert r.status_code == 502, r.text
    assert r.json()["detail"] == (
        "The file could not be stored on the file server. Please try again, "
        "or contact IT if it keeps happening.")
