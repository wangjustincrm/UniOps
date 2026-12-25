"""Record files (uniops_base/record_files/, docs/design/record-files.md): a person's files on any record. Who may read
and change them (the record's own keys and data rules, the `files` pseudo-field's levels); what may be attached (the
type from the bytes, the name cleaned, Office files read by their directory only, never inflated); the caps (the body
bounded as it arrives, with or without a Content-Length; the record's caps under a row lock); serving (attachment,
exact headers, one audit action per download); removing and replacing (a removed file is never downloaded, by anyone);
the record's History; the security log; Health. Each refusal has its admission beside it."""
from __future__ import annotations

import asyncio
import io
import struct
import zipfile
import zlib

import pytest
import pytest_asyncio
import starlette.datastructures
from httpx import ASGITransport, AsyncClient
from pydantic import ConfigDict
from sqlalchemy import String, select
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from uniops_base import identity, security
from uniops_base.actors import SYSTEM_ACTOR
from uniops_base.app import BaseApp, ModuleDef
from uniops_base.audit_log import SECURITY_ACTIONS, audit_log_module
from uniops_base.auditing import NullAuditingStore, use_store
from uniops_base.auditing.sql_store import SqlAuditingStore
from uniops_base.data_rules import DataRules, RuleField
from uniops_base.entities import Audited
from uniops_base.field_access import AccessField, FieldAccess
from uniops_base.health import health_module
from uniops_base.identity.data_rules import opt_in
from uniops_base.identity.models import FieldAccessLevel, IdentityBase, Role
from uniops_base.identity.seed import ensure_role, ensure_user
from uniops_base.permissions import PermissionDefinitionProvider
from uniops_base.record_files import RecordFileMixin, RecordFiles, clean_name, detect, use_scanner
from uniops_base.record_files.service import FilesOf
from uniops_base.record_files.types import Refused
from uniops_base.records import Record
from uniops_base.registry import Registry
from uniops_base.repository import Repository
from uniops_base.resource import Resource
from uniops_base.security import SecurityEvent
from uniops_base.security_log import describe
from uniops_base.sensitive import MaskedRead
from uniops_base.services import CrudService
from tests import test_data_rules as dr
from tests.test_audit_log import AlAction, AlChange, AlLog, al_tables  # noqa: F401 — the fixture
from tests.test_identity import identity_tables  # noqa: F401 — the fixture

P, who, T = dr.P, dr.who, "rf.case"
ENV: dict[str, str] = {}  # the server's caps, per test


class RFBase(DeclarativeBase):
    pass


class RF(Record):
    __record_registry__ = Registry("record files test types")


class Case(RF, DataRules, FieldAccess, Audited, RFBase, record_type=T, label="Case", read="rf.read",
           write="rf.write", access_fields={"files": AccessField("Files", pseudo=True)},
           rule_fields={"name": RuleField("Name", kind="text")}):
    __tablename__ = "rf_cases"
    name: Mapped[str] = mapped_column(String(50), index=True)


class CaseFile(RecordFileMixin, RFBase):
    __tablename__ = "rf_record_files"


class CaseRead(MaskedRead):
    model_config = ConfigDict(from_attributes=True)
    masks = Case
    id: int
    name: str


class CaseRepository(Repository[Case]):
    model = Case
    sortable = {"id": Case.id}
    default_sort = ("id",)


class CaseService(CrudService[Case, CaseRead, CaseRead, CaseRead]):
    repo_cls = CaseRepository
    read_schema = CaseRead
    create_schema = CaseRead
    update_schema = CaseRead
    read_permission = "rf.read"
    write_permission = "rf.write"
    resource = Resource(path="/cases", history=True, attachments=RecordFiles(model=CaseFile, prefix="RFT", environ=ENV))


class LockedService(CaseService):  # the same records, with a stricter key for the bytes
    resource = Resource(path="/locked", attachments=RecordFiles(model=CaseFile, prefix="RFT", environ=ENV,
                                                                 download_permission="rf.download"))


class Keys(PermissionDefinitionProvider):
    def define(self, ctx):
        g = ctx.group("rf", "Cases")
        g.add("rf.read", "View cases").child("rf.write", "Change cases")
        g.add("rf.download", "Download locked files")


def build() -> BaseApp:
    holder: dict[str, BaseApp] = {}

    async def current_actor(x_login: str = dr.Header(default="")):
        async with holder["app"].session_factory() as s:
            return await identity.principal_by_login(s, x_login)

    app = BaseApp(name="rf", database_url=dr.ASYNC_URL, audit_model=AlChange, actor=current_actor,
                  grants=identity.grants, network=dr.NETWORK, environ={},
                  modules=[identity.MODULE, ModuleDef(name="rf", permissions=Keys(), services=(CaseService, LockedService)),
                           health_module(environ={}, record_files=True),
                           audit_log_module(log_model=AlLog, action_model=AlAction, change_model=AlChange)])
    holder["app"] = app
    return app


WRITER = ["rf.read", "rf.write"]


async def seed(a: BaseApp) -> dict[str, int]:
    async with a.engine.begin() as c:
        await c.run_sync(lambda sc: RFBase.metadata.drop_all(sc))
        await c.run_sync(lambda sc: RFBase.metadata.create_all(sc))
        for t in reversed(IdentityBase.metadata.sorted_tables):
            await c.execute(t.delete())
    async with a.uow_factory(SYSTEM_ACTOR) as uow:
        s, d = uow.session, a.permissions
        await ensure_role(s, d, "admin", [k for k in d.keys() if k != dr.IMPERSONATE], system=True)
        roles = {k: await ensure_role(s, d, k, keys) for k, keys in {
            "reader": ["rf.read"], "writer": WRITER, "ro_writer": WRITER, "masked_writer": WRITER,
            "hidden_writer": WRITER, "downloader": [*WRITER, "rf.download"]}.items()}
        for login, name, role in (("ava", "Ava Admin", "admin"), ("ray", "Ray Reader", "reader"),
                                  ("wes", "Wes Writer", "writer"), ("opi", "Opi Read-only", "ro_writer"),
                                  ("mia", "Mia Masked", "masked_writer"), ("hal", "Hal Hidden", "hidden_writer"),
                                  ("dee", "Dee Downloader", "downloader")):
            await ensure_user(s, login, name, roles=[role])
        await s.flush()
        s.add_all(FieldAccessLevel(role_ref=roles[r].id, record_type=T, field="files", level=lv)
                  for r, lv in (("ro_writer", "read_only"), ("masked_writer", "masked"), ("hidden_writer", "hidden")))
        ids = {}
        for name in ("Open case", "Other case"):
            row = Case(name=name)
            s.add(row)
            await s.flush()
            ids[name] = row.id
        assert await opt_in(s, T) is True
        await uow.commit()
    return ids


@pytest_asyncio.fixture
async def app(identity_tables, clean, al_tables):  # noqa: F811
    ENV.clear()
    a = build()
    a.ids = await seed(a)
    yield a
    ENV.clear()
    use_scanner(None)
    use_store(NullAuditingStore())
    await a.engine.dispose()
    dr.df.use_scope_policy(dr.df.Unrestricted())


@pytest_asyncio.fixture
async def http(app):
    async with AsyncClient(transport=ASGITransport(app=app.create(), raise_app_exceptions=False),
                           base_url="http://t") as c:
        yield c


@pytest.fixture
def events():
    seen: list[SecurityEvent] = []
    before = security.current_sink()

    async def sink(e, level):  # noqa: ARG001
        seen.append(e)

    security.use_sink(sink)
    yield seen
    security.use_sink(before)


def code(r) -> str:
    return r.json()["error"]["code"]


def words(r) -> str:
    return r.json()["error"]["message"]


# ── samples ─────────────────────────────────────────────────────────────────
PDF = b"%PDF-1.4\n1 0 obj << >> endobj\ntrailer << >>\n%%EOF\n"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 20
GIF = b"GIF89a" + b"\x00" * 10
WEBP = b"RIFF\x10\x00\x00\x00WEBPVP8 " + b"\x00" * 8
TIFF = b"II*\x00" + b"\x00" * 10
HEIC = b"\x00\x00\x00\x18ftypheic" + b"\x00" * 12
EXE = b"MZ\x90\x00" + b"\x00" * 60
EML = b"From: a@example.com\r\nTo: b@example.com\r\nSubject: hi\r\n\r\nhello\r\n"


def office(main: str, *extra: str, compress: int = zipfile.ZIP_DEFLATED) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compress) as z:
        z.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types/>')
        z.writestr(main, "<doc>hello</doc>")
        for name in extra:
            z.writestr(name, "x")
    return buf.getvalue()


def declared(data: bytes, entry: str, size: int) -> bytes:
    """The zip with `entry`'s declared uncompressed size changed in its central directory (a zip bomb's shape)."""
    out = bytearray(data)
    i = out.find(b"PK\x01\x02")
    while i >= 0:
        nlen = struct.unpack("<H", out[i + 28:i + 30])[0]
        if out[i + 46:i + 46 + nlen].decode() == entry:
            out[i + 24:i + 28] = struct.pack("<I", size)
        i = out.find(b"PK\x01\x02", i + 4)
    return bytes(out)


def ole2(*streams: str) -> bytes:
    """A minimal OLE2 file: the header, one FAT sector, one directory sector (the root and up to three streams)."""
    head = bytearray(512)
    head[0:8] = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
    struct.pack_into("<HHHHH", head, 0x18, 0x3E, 3, 0xFFFE, 9, 6)
    struct.pack_into("<IIIIIIIII", head, 0x28, 0, 1, 1, 0, 4096, 0xFFFFFFFE, 0, 0xFFFFFFFE, 0)
    struct.pack_into("<109I", head, 0x4C, 0, *([0xFFFFFFFF] * 108))
    fat = struct.pack("<128I", 0xFFFFFFFD, 0xFFFFFFFE, *([0xFFFFFFFF] * 126))
    entries = b""
    for i, (name, kind) in enumerate([("Root Entry", 5)] + [(s, 2) for s in streams]):
        raw = name.encode("utf-16-le")
        e = bytearray(128)
        e[:len(raw)] = raw
        struct.pack_into("<H", e, 64, len(raw) + 2)
        e[66] = kind
        entries += bytes(e)
    return bytes(head) + fat + entries.ljust(512, b"\x00")


DOCX = office("word/document.xml")
XLSX = office("xl/workbook.xml")
PPTX = office("ppt/presentation.xml")


# ── the type from the bytes ─────────────────────────────────────────────────
@pytest.mark.parametrize(("data", "name", "media"), [
    (PDF, "a.pdf", "application/pdf"), (PNG, "a.png", "image/png"), (JPEG, "a.jpeg", "image/jpeg"),
    (GIF, "a.gif", "image/gif"), (WEBP, "a.webp", "image/webp"), (TIFF, "a.tif", "image/tiff"),
    (HEIC, "a.heic", "image/heic"),
    (DOCX, "a.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    (XLSX, "a.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    (PPTX, "a.pptx", "application/vnd.openxmlformats-officedocument.presentationml.presentation"),
    (ole2("WordDocument"), "a.doc", "application/msword"), (ole2("Workbook"), "a.xls", "application/vnd.ms-excel"),
    (ole2("__substg1.0_0037001F"), "a.msg", "application/vnd.ms-outlook"),
    (b"plain words\n", "a.txt", "text/plain"), (b"ISA*00*~", "a.edi", "text/plain"), (b"a,b\n1,2\n", "a.csv", "text/csv"),
    (b'{"a": 1}', "a.json", "application/json"), (b"<?xml version='1.0'?><order/>", "a.xml", "application/xml"),
    (EML, "a.eml", "message/rfc822"), ("é\n".encode("utf-16"), "a.txt", "text/plain"),
    (b"no extension at all", "README", "text/plain"),
])
def test_each_type_in_the_table_is_known_from_its_bytes(data, name, media):
    assert detect(data, name).media_type == media


@pytest.mark.parametrize(("data", "name", "code_", "found"), [
    (EXE, "setup.exe", "record_file.type", "program"),
    (EXE, "invoice.pdf", "record_file.type", "program"),                 # an .exe renamed .pdf
    (b"\x7fELF\x02\x01", "run.txt", "record_file.type", "program"),
    (b"#!/bin/sh\nrm -rf /\n", "notes.txt", "record_file.type", "program"),
    (b"\xca\xfe\xba\xbe\x00\x00\x00\x34", "A.class", "record_file.type", "program"),
    (b"\x00asm\x01\x00\x00\x00", "a.wasm", "record_file.type", "program"),
    (b"<!DOCTYPE html><p>hi", "page.txt", "record_file.markup", "markup"),  # HTML renamed .txt
    (b"  <html><body>x</body></html>", "page.txt", "record_file.markup", "markup"),
    (b"<script>alert(1)</script>", "a.txt", "record_file.markup", "markup"),
    (b'<svg xmlns="http://www.w3.org/2000/svg"></svg>', "photo.png", "record_file.markup", "markup"),  # SVG as .png
    (b'<?xml version="1.0"?><root xmlns="http://www.w3.org/1999/xhtml"/>', "a.xml", "record_file.markup", "markup"),
    (office("xl/workbook.xml", "xl/vbaProject.bin"), "budget.xlsx", "record_file.macros", "macros"),  # .xlsm → .xlsx
    (ole2("WordDocument", "Macros"), "old.doc", "record_file.macros", "macros"),
    (office("other.txt"), "a.zip", "record_file.type", "other"),       # an archive that is not Office
    (b"\x1f\x8b\x08\x00", "a.gz", "record_file.type", "other"),
    (b"Rar!\x1a\x07\x00", "a.rar", "record_file.type", "other"),
    (b"7z\xbc\xaf\x27\x1c\x00", "a.7z", "record_file.type", "other"),
    (b"bin\x00ary", "a.txt", "record_file.type", "other"),
    (b"\xff\xfe\xfd not utf-8", "a.txt", "record_file.type", "other"),
    (ole2("Something"), "a.doc", "record_file.type", "other"),
    (PNG, "photo.pdf", "record_file.mismatch", "png"),
    (b"just text", "a.pdf", "record_file.mismatch", "text"),
    (b"just text", "a.eml", "record_file.mismatch", "text"),            # an .eml without mail headers
    (b"", "notes.pdf", "record_file.empty", None),
])
def test_what_is_not_in_the_table_or_disagrees_with_its_name_is_refused(data, name, code_, found):
    with pytest.raises(Refused) as e:
        detect(data, name)
    assert (e.value.code, e.value.found) == (code_, found)


def test_the_refusals_say_the_file_what_it_is_and_what_to_do():
    def said(data, name):
        with pytest.raises(Refused) as e:
            detect(data, name)
        return e.value.words
    allowed = "Allowed: PDF, pictures, Office files without macros, mail, text, CSV."
    assert said(EXE, "setup.exe") == f"setup.exe is a program: programs cannot be attached. {allowed}"
    assert said(PNG, "photo.pdf") == "photo.pdf is a PNG picture, not a PDF: rename it .png."
    assert said(b"<html>", "page.txt") == "page.txt holds a web page (HTML or SVG): web pages cannot be attached."
    assert said(office("xl/workbook.xml", "xl/vbaProject.bin"), "budget.xlsm").startswith("budget.xlsm holds macros")
    assert said(b"", "notes.pdf") == "notes.pdf is empty."
    assert detect(PDF, "a.pdf", ("pdf",)).key == "pdf"                 # admit: a narrowed list keeps its own
    with pytest.raises(Refused) as e:
        detect(PNG, "a.png", ("pdf",))                                 # deny: a picture where only PDF is taken
    assert e.value.words == "a.png is a PNG picture: this record takes only PDF."


# ── Office files: the directory only, never inflated (§12.1) ────────────────
@pytest.fixture
def no_inflating(monkeypatch):
    """Anything that would unpack an entry fails the test."""
    def boom(*a, **k):
        raise AssertionError("an entry was inflated")
    monkeypatch.setattr(zlib, "decompress", boom)
    monkeypatch.setattr(zlib, "decompressobj", boom)
    monkeypatch.setattr(zipfile.ZipFile, "open", boom)
    monkeypatch.setattr(zipfile.ZipFile, "read", boom)


def test_a_zip_bomb_shape_is_refused_from_its_directory_and_nothing_is_inflated(no_inflating):
    bomb = declared(DOCX, "word/document.xml", 0x7FFF0000)            # ~2 GB declared, a few hundred bytes sent
    with pytest.raises(Refused) as e:
        detect(bomb, "big.docx")
    assert e.value.code == "record_file.type" and "would unpack to" in e.value.words
    ratio = declared(DOCX, "word/document.xml", 5 * 1024 * 1024)      # 5 MB from a few bytes: ratio far past 100
    with pytest.raises(Refused) as e:
        detect(ratio, "ratio.docx")
    assert e.value.code == "record_file.type" and "unpacks far larger" in e.value.words
    assert detect(DOCX, "real.docx").key == "docx"                     # admit: a real .docx, also uninflated


MANY = office("word/document.xml", *[f"p/{i}" for i in range(1998)], compress=zipfile.ZIP_STORED)  # 2,000 entries
MORE = office("word/document.xml", *[f"p/{i}" for i in range(1999)], compress=zipfile.ZIP_STORED)  # 2,001


def test_a_zip_of_more_than_2000_entries_is_refused_and_2000_pass(no_inflating):
    assert detect(MANY, "many.docx").key == "docx"
    with pytest.raises(Refused) as e:
        detect(MORE, "more.docx")
    assert e.value.code == "record_file.type" and "2001 parts" in e.value.words


def test_a_damaged_zip_or_office_file_is_refused_not_an_error():
    for data, name in ((DOCX[:-30], "cut.docx"), (b"PK\x03\x04" + b"\x00" * 30, "cut.docx"),
                       (ole2("WordDocument")[:600], "cut.doc")):
        with pytest.raises(Refused) as e:
            detect(data, name)
        assert e.value.code == "record_file.type"


# ── names ───────────────────────────────────────────────────────────────────
def test_a_name_is_cleaned_before_it_is_kept():
    assert clean_name("invoice\u202efdp.exe") == "invoicefdp.exe"   # the override that made it read "…exe.pdf"
    assert clean_name("a\u200bb\u2066c\ufeff.pdf") == "abc.pdf"
    assert clean_name("../../etc/passwd.txt") == "passwd.txt"
    assert clean_name("C:\\Users\\x\\report.pdf") == "report.pdf"
    assert clean_name(" ..notes.pdf. ") == "notes.pdf"
    assert clean_name("a\r\nb\x00c\x85.pdf") == "abc.pdf"
    assert clean_name("e\u0301.pdf") == "\u00e9.pdf"                  # NFC
    long = clean_name("x" * 300 + ".pdf")
    assert len(long) == 200 and long.endswith(".pdf")
    assert clean_name("", "pdf") == "file.pdf" and clean_name(None, "png") == "file.png" and clean_name("...", "") == "file"
    assert clean_name("plain report.pdf") == "plain report.pdf"       # admit: an ordinary name is kept as it is


# ── HTTP helpers ────────────────────────────────────────────────────────────
def files_url(app, case: str = "Open case", path: str = "/cases") -> str:
    return f"{P}{path}/{app.ids[case]}/files"


async def upload(http, app, login: str, name: str, data: bytes, case: str = "Open case", note: str | None = None,
                 path: str = "/cases"):
    return await http.post(files_url(app, case, path), files={"file": (name, data, "application/octet-stream")},
                           data={"note": note} if note is not None else None, headers=who(login))


async def listed(http, app, login: str = "wes", case: str = "Open case") -> list[dict]:
    r = await http.get(files_url(app, case), headers=who(login))
    assert r.status_code == 200, r.text
    return r.json()


async def stored(app) -> list[tuple]:
    async with app.session_factory() as s:
        return (await s.execute(select(CaseFile.name, CaseFile.record_key, CaseFile.removed_at.is_not(None))
                                .order_by(CaseFile.id))).all()


# ── reading and changing: the record's own keys and rules ───────────────────
async def test_a_writer_attaches_lists_and_downloads_with_the_exact_headers(app, http):
    r = await upload(http, app, "wes", "notes.pdf", PDF, note="the signed copy")
    assert r.status_code == 201, r.text
    f = r.json()
    assert (f["name"], f["note"], f["size"], f["media_type"], f["created_by_name"]) == (
        "notes.pdf", "the signed copy", len(PDF), "application/pdf", "Wes Writer")
    assert [x["id"] for x in await listed(http, app, "ray")] == [f["id"]]     # a reader sees the list
    r = await http.get(f"{files_url(app)}/{f['id']}/content", headers=who("ray"))
    assert r.status_code == 200 and r.content == PDF
    h = r.headers
    assert (h["content-type"], h["content-disposition"], h["x-content-type-options"], h["content-security-policy"],
            h["cache-control"]) == ("application/octet-stream", 'attachment; filename="notes.pdf"', "nosniff",
                                    "default-src 'none'; sandbox", "private, no-store")


async def test_a_reader_may_not_change_the_files_and_a_writer_may(app, http):
    r = await upload(http, app, "ray", "a.pdf", PDF)
    assert r.status_code == 403 and code(r) == "auth.forbidden"
    assert await stored(app) == []
    assert (await upload(http, app, "wes", "a.pdf", PDF)).status_code == 201


async def test_a_record_the_person_may_not_see_has_no_files_for_them_404_and_no_bytes(app, http):
    fid = (await upload(http, app, "wes", "a.pdf", PDF, case="Other case")).json()["id"]
    r = await http.put(f"{P}/identity/roles/{await dr.role_id(app, 'reader')}/data-rules/{T}/read",
                       json={"mode": "conditions", "condition": {"field": "name", "op": "eq", "value": "Open case"},
                             "reason": "test"}, headers=who("ava"))
    assert r.status_code == 200, r.text
    # the reader's Read cell names "Open case" only: "Other case" is as missing
    for url in (files_url(app, "Other case"), f"{files_url(app, 'Other case')}/{fid}/content"):
        r = await http.get(url, headers=who("ray"))
        assert r.status_code == 404 and code(r) == "entity.not_found" and PDF not in r.content
    assert (await http.get(f"{files_url(app, 'Other case')}/{fid}/content", headers=who("wes"))).content == PDF
    # a file asked for under another record (one the person sees) is not found either
    r = await http.get(f"{files_url(app, 'Open case')}/{fid}/content", headers=who("ray"))
    assert r.status_code == 404 and PDF not in r.content
    assert await listed(http, app, "ray", "Open case") == []


async def test_a_record_outside_the_edit_rule_takes_no_upload_and_says_why(app, http):
    r = await http.put(f"{P}/identity/roles/{await dr.role_id(app, 'writer')}/data-rules/{T}/write",
                       json={"mode": "conditions", "condition": {"field": "name", "op": "eq", "value": "Open case"},
                             "reason": "test"}, headers=who("ava"))
    assert r.status_code == 200, r.text
    r = await upload(http, app, "wes", "a.pdf", PDF, case="Other case")
    assert r.status_code == 403 and code(r) == "record_file.not_allowed", r.text
    allowed = (await http.get(f"{P}/cases/{app.ids['Other case']}/allowed", headers=who("wes"))).json()
    assert allowed["files"] == {"allowed": False, "code": "data_rule.write_denied", "reason": words(r)}
    assert words(r) == allowed["write"]["reason"]                     # the allowed engine's own words
    assert await stored(app) == []
    assert (await upload(http, app, "wes", "a.pdf", PDF, case="Open case")).status_code == 201   # admit: inside
    ok = (await http.get(f"{P}/cases/{app.ids['Open case']}/allowed", headers=who("wes"))).json()
    assert ok["files"] == {"allowed": True, "code": None, "reason": None}


async def test_the_files_field_levels_hidden_masked_and_read_only(app, http):
    fid = (await upload(http, app, "wes", "a.pdf", PDF)).json()["id"]
    content = f"{files_url(app)}/{fid}/content"
    # hidden: nothing, everywhere; no tab in /meta
    for r in (await http.get(files_url(app), headers=who("hal")), await http.get(content, headers=who("hal")),
              await upload(http, app, "hal", "b.pdf", PDF + b"b")):
        assert r.status_code == 403 and code(r) == "field_access.denied" and PDF not in r.content
    meta = (await http.get(f"{P}/cases/meta", headers=who("hal"))).json()
    assert meta["capabilities"]["attachments"] is None
    history = (await http.get(f"{P}/cases/{app.ids['Open case']}/audit", headers=who("hal"))).json()
    assert all("file" not in (e["reason"] or "") for e in history)    # nor in the record's History
    # masked: the names, never the bytes
    assert [x["name"] for x in await listed(http, app, "mia")] == ["a.pdf"]
    r = await http.get(content, headers=who("mia"))
    assert r.status_code == 403 and code(r) == "field_access.denied" and PDF not in r.content
    assert (await http.get(f"{P}/cases/meta", headers=who("mia"))).json()["capabilities"]["attachments"]["download"] is False
    # read-only: list and download, no change
    assert (await http.get(content, headers=who("opi"))).content == PDF
    r = await upload(http, app, "opi", "b.pdf", PDF + b"b")
    assert r.status_code == 403 and code(r) == "field_access.denied" and r.json()["error"]["details"]["level"] == "read_only"
    r = await http.post(f"{files_url(app)}/{fid}/remove", json={"reason": "x"}, headers=who("opi"))
    assert r.status_code == 403 and code(r) == "field_access.denied"
    allowed = (await http.get(f"{P}/cases/{app.ids['Open case']}/allowed", headers=who("opi"))).json()["files"]
    assert allowed["allowed"] is False and allowed["code"] == "field_access.denied"
    assert [n for n, *_ in await stored(app)] == ["a.pdf"]
    # admit: the plain writer does all three
    assert (await upload(http, app, "wes", "b.pdf", PDF + b"b")).status_code == 201


async def test_meta_says_the_caps_the_types_and_whether_this_person_may_attach(app, http):
    ENV["RFT_RECORD_FILES_MAX_BYTES"] = "5000"
    wes = (await http.get(f"{P}/cases/meta", headers=who("wes"))).json()["capabilities"]["attachments"]
    assert {k: wes[k] for k in ("allowed", "download", "max_bytes", "max_record_bytes", "max_count")} == {
        "allowed": True, "download": True, "max_bytes": 5000, "max_record_bytes": 200 * 1024 * 1024, "max_count": 100}
    assert {"label": "PDF", "extensions": ["pdf"]} in wes["types"]
    ray = (await http.get(f"{P}/cases/meta", headers=who("ray"))).json()["capabilities"]["attachments"]
    assert ray["allowed"] is False and ray["download"] is True


async def test_a_stricter_download_key_is_asked_for_the_bytes_only(app, http):
    fid = (await upload(http, app, "wes", "a.pdf", PDF, path="/locked")).json()["id"]
    url = f"{files_url(app, path='/locked')}/{fid}/content"
    r = await http.get(url, headers=who("wes"))
    assert r.status_code == 403 and code(r) == "auth.forbidden" and PDF not in r.content
    assert (await http.get(files_url(app, path="/locked"), headers=who("wes"))).status_code == 200   # the list: yes
    assert (await http.get(url, headers=who("dee"))).content == PDF


async def test_each_download_is_one_audit_action_naming_the_record_and_the_file(app, http):
    use_store(SqlAuditingStore(app.session_factory, AlLog, AlAction))
    fid = (await upload(http, app, "wes", "a.pdf", PDF)).json()["id"]
    for _ in range(2):
        assert (await http.get(f"{files_url(app)}/{fid}/content", headers=who("ray"))).status_code == 200
    await http.get(files_url(app), headers=who("ray"))                 # a list is not a download
    async with app.session_factory() as s:
        rows = (await s.execute(select(AlLog.user_name, AlLog.extra, AlAction.method_name)
                                .join(AlAction, AlAction.audit_log_id == AlLog.id)
                                .where(AlAction.method_name == "file_download"))).all()
    assert len(rows) == 2
    assert rows[0][0] == "Ray Reader" and rows[0][1]["record_file"] == {
        "record_type": T, "id": app.ids["Open case"], "file_id": fid, "name": "a.pdf", "size": len(PDF)}


# ── the refusals over HTTP, each with its admission ─────────────────────────
async def test_each_refusal_code_and_its_status_nothing_is_stored(app, http, events):
    ENV["RFT_RECORD_FILES_MAX_BYTES"] = "2000"
    cases = [
        (("big.pdf", PDF + b"0" * 2100), 413, "record_file.too_large"),
        (("empty.pdf", b""), 422, "record_file.empty"),
        (("setup.pdf", EXE), 422, "record_file.type"),
        (("page.txt", b"<html><script>x</script></html>"), 422, "record_file.markup"),
        (("budget.xlsx", office("xl/workbook.xml", "xl/vbaProject.bin")), 422, "record_file.macros"),
        (("photo.pdf", PNG), 422, "record_file.mismatch"),
        (("invoice\u202efdp.exe", PDF), 422, "record_file.mismatch"),  # the bidi name, cleaned, no longer reads .pdf
    ]
    for (name, data), status, c in cases:
        r = await upload(http, app, "wes", name, data)
        assert (r.status_code, code(r)) == (status, c), (name, r.text)
    assert words(await upload(http, app, "wes", "invoice\u202efdp.exe", PDF)) == \
        "invoicefdp.exe is a PDF, not a .exe file: rename it .pdf."
    assert await stored(app) == []
    ok = await upload(http, app, "wes", "notes.pdf", PDF)              # admit beside them
    assert ok.status_code == 201
    r = await upload(http, app, "wes", "notes-v2.pdf", PDF)
    assert (r.status_code, code(r), words(r)) == (409, "record_file.already",
                                                  "This file is already on this record, as notes.pdf.")
    assert (await upload(http, app, "wes", "notes.pdf", PDF, case="Other case")).status_code == 201  # Q2: its own copy
    logged = [(e.action, e.detail["found"], e.detail["name"]) for e in events]
    assert logged == [("record_file_refused", "program", "setup.pdf"), ("record_file_refused", "markup", "page.txt"),
                      ("record_file_refused", "macros", "budget.xlsx")]  # Q7: these three only, never size or name
    e = events[0]
    assert e.user_name == "Wes Writer" and e.detail["record_type"] == T and e.detail["id"] == app.ids["Open case"]
    assert describe(e).startswith('refused: Wes Writer (') and 'a program, "setup.pdf", to rf.case' in describe(e)
    assert "record_file_refused" in SECURITY_ACTIONS


async def test_a_record_full_by_count_or_by_bytes_refuses_one_more(app, http):
    ENV["RFT_RECORD_FILES_MAX_COUNT"] = "2"
    assert (await upload(http, app, "wes", "1.txt", b"one")).status_code == 201
    assert (await upload(http, app, "wes", "2.txt", b"two")).status_code == 201
    r = await upload(http, app, "wes", "3.txt", b"three")
    assert (r.status_code, code(r)) == (422, "record_file.record_full")
    assert words(r) == "This record already holds 2 files; at most 2. Remove a file first."
    assert (await upload(http, app, "wes", "3.txt", b"three", case="Other case")).status_code == 201  # per record
    ENV["RFT_RECORD_FILES_MAX_COUNT"] = "100"
    ENV["RFT_RECORD_FILES_MAX_PER_RECORD_BYTES"] = "10"
    r = await upload(http, app, "wes", "4.txt", b"four4")
    assert (r.status_code, code(r)) == (422, "record_file.record_full")
    assert words(r) == "This record already holds 6 bytes in 2 files; at most 10 bytes. Remove a file first."
    assert (await upload(http, app, "wes", "4.txt", b"four")).status_code == 201       # 6 + 4 = 10: fits


async def test_two_uploads_at_once_that_fit_alone_but_not_together_one_passes(app, http, monkeypatch):
    ENV["RFT_RECORD_FILES_MAX_PER_RECORD_BYTES"] = str(len(PDF) + 10)
    fits = FilesOf._fits

    async def slow(self, *a, **k):  # each request waits after its check: without the row lock, both would pass
        await fits(self, *a, **k)
        await asyncio.sleep(0.3)
    monkeypatch.setattr(FilesOf, "_fits", slow)
    a, b = await asyncio.gather(upload(http, app, "wes", "a.pdf", PDF), upload(http, app, "wes", "b.pdf", PDF + b"b"))
    assert sorted([a.status_code, b.status_code]) == [201, 422], (a.text, b.text)
    assert code(a if a.status_code == 422 else b) == "record_file.record_full"
    assert len(await stored(app)) == 1
    alone = await upload(http, app, "wes", "c.txt", b"small", case="Other case")   # admit: one alone
    assert alone.status_code == 201


@pytest.fixture
def spool(monkeypatch):
    """What the form parser writes to its temporary files, counted."""
    seen = {"bytes": 0}
    write = starlette.datastructures.UploadFile.write

    async def counting(self, data):
        seen["bytes"] += len(data)
        return await write(self, data)
    monkeypatch.setattr(starlette.datastructures.UploadFile, "write", counting)
    return seen


def multipart(name: str, data: bytes) -> tuple[bytes, str]:
    b = "rfboundary7"
    return (f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\n'
            f"Content-Type: application/pdf\r\n\r\n".encode() + data + f"\r\n--{b}--\r\n".encode(),
            f"multipart/form-data; boundary={b}")


async def chunked(http, app, body: bytes, kind: str):
    async def parts():
        for i in range(0, len(body), 64 * 1024):
            yield body[i:i + 64 * 1024]
    return await http.post(files_url(app), content=parts(), headers={"content-type": kind, **who("wes")})


async def test_a_body_past_the_bound_is_refused_before_it_is_parsed_with_or_without_a_length(app, http, spool):
    ENV["RFT_RECORD_FILES_MAX_BYTES"] = "100000"
    bound = 100000 + 64 * 1024
    body, kind = multipart("big.pdf", PDF + b"0" * (2 * bound))
    r = await http.post(files_url(app), content=body, headers={"content-type": kind, **who("wes")})
    assert (r.status_code, code(r)) == (413, "record_file.too_large")  # its Content-Length: refused at once
    assert spool["bytes"] == 0
    r = await http.post(files_url(app), content=body, headers={"content-type": kind, **who("ray")})
    assert r.status_code == 413                                        # from the header alone, before anything else
    r = await chunked(http, app, body, kind)                           # no Content-Length: counted as it arrives
    assert (r.status_code, code(r)) == (413, "record_file.too_large"), r.text
    assert 0 < spool["bytes"] <= bound                                 # the spool never held more than the bound
    assert await stored(app) == []
    spool["bytes"] = 0
    small, kind = multipart("ok.pdf", PDF + b"0" * 90000)
    r = await chunked(http, app, small, kind)                          # admit: a chunked body under the bound
    assert r.status_code == 201, r.text
    assert spool["bytes"] == len(PDF) + 90000


async def test_who_may_not_change_the_record_sends_nothing_to_the_parser(app, http, spool):
    body, kind = multipart("a.pdf", PDF)
    r = await http.post(files_url(app), content=body, headers={"content-type": kind, **who("ray")})
    assert r.status_code == 403 and spool["bytes"] == 0


async def test_a_form_with_two_files_or_no_file_is_refused(app, http):
    r = await http.post(files_url(app), files=[("file", ("a.pdf", PDF)), ("file", ("b.pdf", PDF + b"b"))],
                        headers=who("wes"))
    assert (r.status_code, code(r)) == (422, "record_file.form")
    r = await http.post(files_url(app), data={"note": "no file"}, files={"x": ("x", b"")}, headers=who("wes"))
    assert r.status_code == 422
    r = await upload(http, app, "wes", "a.pdf", PDF, note="n" * 3000)  # a note part past 2 KB
    assert (r.status_code, code(r)) == (422, "record_file.form")
    assert (await upload(http, app, "wes", "a.pdf", PDF, note="fine")).status_code == 201


# ── remove, replace, History ────────────────────────────────────────────────
async def test_a_removed_file_is_kept_but_never_listed_or_downloaded_and_the_history_says_it(app, http):
    fid = (await upload(http, app, "wes", "notes.pdf", PDF)).json()["id"]
    r = await http.post(f"{files_url(app)}/{fid}/remove", json={"reason": "  "}, headers=who("wes"))
    assert (r.status_code, code(r)) == (422, "record_file.reason")     # a reason is required
    r = await http.post(f"{files_url(app)}/{fid}/remove", json={"reason": "attached by mistake"}, headers=who("wes"))
    assert r.status_code == 200, r.text
    assert await listed(http, app) == []
    for login in ("wes", "ray", "ava"):                                # §12.5: nobody downloads it in v1
        r = await http.get(f"{files_url(app)}/{fid}/content", headers=who(login))
        assert r.status_code == 404 and PDF not in r.content
    async with app.session_factory() as s:
        row = await s.get(CaseFile, fid)
        assert (row.removed_by_name, row.remove_reason) == ("Wes Writer", "attached by mistake")
        assert (await s.scalar(select(CaseFile.content).where(CaseFile.id == fid))) == PDF  # Q3: the bytes are kept
    history = (await http.get(f"{P}/cases/{app.ids['Open case']}/audit", headers=who("ray"))).json()
    reasons = [e["reason"] for e in history]
    assert reasons[:2] == [f"file removed: notes.pdf ({len(PDF)} bytes) — attached by mistake",
                           f"file attached: notes.pdf ({len(PDF)} bytes)"]
    assert history[1]["after"]["content"] == f"<{len(PDF)} bytes>"   # never the bytes themselves
    r = await http.post(f"{files_url(app)}/{fid}/remove", json={"reason": "again"}, headers=who("wes"))
    assert r.status_code == 404                                        # once
    assert (await upload(http, app, "wes", "notes.pdf", PDF)).status_code == 201  # the same bytes may come back


async def test_a_replace_is_one_unit_the_old_removed_and_linked_to_the_new(app, http):
    old = (await upload(http, app, "wes", "v1.pdf", PDF, note="first")).json()["id"]
    url = f"{files_url(app)}/{old}/replace"
    r = await http.post(url, files={"file": ("v2.pdf", PDF)}, data={"reason": "signed"}, headers=who("wes"))
    assert (r.status_code, code(r)) == (409, "record_file.already")    # the same bytes are no replacement
    r = await http.post(url, files={"file": ("v2.pdf", PDF + b"2")}, headers=who("wes"))
    assert (r.status_code, code(r)) == (422, "record_file.reason")
    r = await http.post(url, files={"file": ("v2.png", PNG)}, data={"reason": "signed"}, headers=who("wes"))
    assert r.status_code == 200, r.text
    new = r.json()
    assert (new["name"], new["note"]) == ("v2.png", "first")
    assert [x["id"] for x in await listed(http, app)] == [new["id"]]
    async with app.session_factory() as s:
        row = await s.get(CaseFile, old)
        assert row.replaced_by_id == new["id"] and row.remove_reason == "replaced by v2.png — signed"
    reasons = [e["reason"] for e in (await http.get(f"{P}/cases/{app.ids['Open case']}/audit", headers=who("wes"))).json()]
    assert reasons[0] == f"file replaced: v1.pdf by v2.png ({len(PNG)} bytes) — signed"
    r = await http.post(url, files={"file": ("v3.pdf", PDF + b"3")}, data={"reason": "x"}, headers=who("wes"))
    assert r.status_code == 404                                        # a removed file is replaced no more


async def test_a_replace_under_the_count_cap_counts_the_old_file_out(app, http):
    ENV["RFT_RECORD_FILES_MAX_COUNT"] = "1"
    old = (await upload(http, app, "wes", "v1.pdf", PDF)).json()["id"]
    assert code(await upload(http, app, "wes", "v2.pdf", PDF + b"2")) == "record_file.record_full"
    r = await http.post(f"{files_url(app)}/{old}/replace", files={"file": ("v2.pdf", PDF + b"2")},
                        data={"reason": "newer"}, headers=who("wes"))
    assert r.status_code == 200, r.text


# ── Health and the scanner hook (§12.6) ─────────────────────────────────────
async def test_health_warns_while_no_virus_scanner_is_set(app, http):
    r = await http.get(f"{P}/system/health", headers=who("ava"))
    assert r.status_code == 200, r.text
    [check] = [c for c in r.json()["checks"] if c["key"] == "record_files"]
    assert (check["result"], check["detail"]) == ("WARNING", "no virus scanner is set: uploaded files are not scanned")
    assert r.json()["result"] == "WARNING"                     # deny: never "every check passed" while not scanned

    async def scan(data, name):
        return f"{name} holds a virus." if b"EICAR" in data else None
    use_scanner(scan)
    body = (await http.get(f"{P}/system/health", headers=who("ava"))).json()
    [check] = [c for c in body["checks"] if c["key"] == "record_files"]
    assert check["result"] == "PASSED"                        # admit: a scanner set
    rank = {"PASSED": 0, "WARNING": 1, "FAILED": 2}
    others = [c["result"] for c in body["checks"] if c["result"] in rank and c["key"] != "record_files"]
    assert body["result"] == max(others, key=rank.__getitem__, default="PASSED")  # the other checks decide again
    r = await upload(http, app, "wes", "bad.txt", b"EICAR test")
    assert (r.status_code, code(r), words(r)) == (422, "record_file.scan_refused", "bad.txt holds a virus.")
    assert (await upload(http, app, "wes", "good.txt", b"clean")).status_code == 201


def test_a_declaration_that_cannot_work_is_refused():
    with pytest.raises(TypeError, match="not a RecordFileMixin"):
        RecordFiles(model=Case)
    with pytest.raises(TypeError, match="not in the base's table"):
        RecordFiles(model=CaseFile, types=("pdf", "exe"))
    caps = RecordFiles(model=CaseFile, max_bytes=10, environ={"X_RECORD_FILES_MAX_BYTES": "5"}, prefix="X").caps()
    assert caps.file == 5                                             # a module lowers, never raises, the server's
    assert RecordFiles(model=CaseFile, max_bytes=10, environ={}).caps().file == 10
