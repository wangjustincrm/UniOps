"""ISS-0410 / PORTAL.md FILE-001: a file of an accepted type is stored when the
browser sends no usable type (.msg and .heic on Windows), judged by its
extension; nothing outside FILE-001 gets in."""
import pytest
from sqlalchemy import select

from app.models.file_meta import FileMetadata
from tests.test_service_token_access import _upload, user_token

pytestmark = pytest.mark.asyncio

OCTET = "application/octet-stream"


@pytest.mark.parametrize("name,ctype,stored", [
    ("mail.msg", OCTET, "application/vnd.ms-outlook"),
    ("photo.HEIC", OCTET, "image/heic"),
    ("mail.msg", "", "application/vnd.ms-outlook"),
    ("mail.eml", OCTET, "message/rfc822"),
    ("a.pdf", OCTET, "application/pdf"),
    ("a.xlsx", OCTET, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    ("a.csv", OCTET, "text/csv"),
])
async def test_accepted_extension_without_a_browser_type(client, session_maker, name, ctype, stored):
    r = await _upload(client, user_token(), name=name, ctype=ctype)
    assert r.status_code == 201, r.text
    assert r.json()["content_type"] == stored
    async with session_maker() as db:
        assert (await db.execute(select(FileMetadata.content_type))).scalar_one() == stored


@pytest.mark.parametrize("name,ctype", [
    ("run.exe", OCTET), ("run.exe", ""), ("page.html", OCTET), ("noextension", OCTET),
    ("mail.msg.exe", OCTET),
    # a declared type outside the list is refused whatever the name says
    ("mail.msg", "application/x-msdownload"), ("a.pdf", "text/html"),
])
async def test_other_files_stay_refused(client, name, ctype):
    r = await _upload(client, user_token(), name=name, ctype=ctype)
    assert r.status_code == 415
    assert "Allowed:" in r.json()["detail"]


async def test_declared_type_is_kept_as_before(client):
    r = await _upload(client, user_token(), name="notes", ctype="text/plain; charset=utf-8")
    assert r.status_code == 201
    assert r.json()["content_type"] == "text/plain; charset=utf-8"
