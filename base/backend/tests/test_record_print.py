"""Printing a record (uniops_base/documents/, docs/design/record-pdf.md): "Print / PDF" on any resource that declares
it. What is printed is the record as the person may see it (hidden fields absent, sensitive and masked fields masked,
for a reveal-key holder too); who may print (the record's read and data rules, a stricter key); the limits (counted
before any drawing; the drawing's time and slots, a slot held until its thread really ends); the file name, the
headers, the PDF's document information; one audit action and one History line per print, never a value; the real
ReportLab adapter drawing every value as text; reportlab imported only by the adapter. Each refusal has its admission
beside it."""
from __future__ import annotations

import ast
import asyncio
import json
import pathlib
import re
import threading
import time

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from pydantic import ConfigDict
from sqlalchemy import String, func, select
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from uniops_base import documents, identity, security
from uniops_base.actors import SYSTEM_ACTOR
from uniops_base.app import BaseApp, ModuleDef
from uniops_base.audit_log import SECURITY_ACTIONS, audit_log_module
from uniops_base.auditing import NullAuditingStore, use_store
from uniops_base.auditing.sql_store import SqlAuditingStore
from uniops_base.data_rules import DataRules, RuleField
from uniops_base.documents import (Card, Cards, Col, Company, Document, DocumentTooLarge, Note, RenderLimits, Section,
                                   table, texts)
from uniops_base.documents import printing
from uniops_base.documents.fake import FakeRenderer
from uniops_base.documents.port import DEFAULT_LIMITS, check, shape
from uniops_base.documents.printing import PrintView, RecordPrint, check_printing
from uniops_base.documents.reportlab_renderer import ReportLabRenderer
from uniops_base.entities import Audited
from uniops_base.field_access import AccessField, FieldAccess
from uniops_base.identity.data_rules import opt_in
from uniops_base.identity.models import FieldAccessLevel, IdentityBase
from uniops_base.identity.seed import ensure_role, ensure_user
from uniops_base.permissions import PermissionDefinitionProvider
from uniops_base.record_files import RecordFileMixin, RecordFiles
from uniops_base.records import Record
from uniops_base.registry import Registry
from uniops_base.repository import Repository
from uniops_base.resource import Resource
from uniops_base.security import SecurityEvent
from uniops_base.security_log import describe
from uniops_base.sensitive import MaskedRead, declare
from uniops_base.services import CrudService
from tests import test_data_rules as dr
from tests.test_audit_log import AlAction, AlChange, AlLog, al_tables  # noqa: F401 — the fixture
from tests.test_identity import identity_tables  # noqa: F401 — the fixture
from tests.test_pdf import drawn

P, who, T = dr.P, dr.who, "pr.case"
NAME, PHONE, CODE = "Lena Park", "416-555-0199", "ZX-9911-SECRET"
SHAPE: dict[str, int] = {}   # extra blocks / rows / characters the builder adds, per test


class PRBase(DeclarativeBase):
    pass


class PR(Record):
    __record_registry__ = Registry("record print test types")


class Case(PR, DataRules, FieldAccess, Audited, PRBase, record_type=T, label="Case", read="pr.read", write="pr.write",
           title="name", access_fields={"name": AccessField("Name"), "phone": AccessField("Phone"),
                                        "city": AccessField("City"), "files": AccessField("Files", pseudo=True)},
           rule_fields={"name": RuleField("Name", kind="text")}):
    __tablename__ = "pr_cases"
    name: Mapped[str] = mapped_column(String(200), index=True)
    phone: Mapped[str | None] = mapped_column(String(40), nullable=True)
    code: Mapped[str | None] = mapped_column(String(40), nullable=True)
    city: Mapped[str | None] = mapped_column(String(40), nullable=True)


declare(Case, {"phone": "phone", "code": "text"}, reveal="pr.reveal")


class CaseFile(RecordFileMixin, PRBase):
    __tablename__ = "pr_record_files"


class CaseRead(MaskedRead):
    model_config = ConfigDict(from_attributes=True)
    masks = Case
    id: int
    name: str
    phone: str | None
    code: str | None
    city: str | None


class CaseRepository(Repository[Case]):
    model = Case
    sortable = {"id": Case.id}
    default_sort = ("id",)


class CaseService(CrudService[Case, CaseRead, CaseRead, CaseRead]):
    repo_cls = CaseRepository
    read_schema = CaseRead
    create_schema = CaseRead
    update_schema = CaseRead
    read_permission = "pr.read"
    write_permission = "pr.write"
    resource = Resource(path="/cases", history=True, attachments=RecordFiles(model=CaseFile, prefix="PRT", environ={}),
                        print=RecordPrint(name=("name", "phone", "code")))

    async def print_document(self, view: PrintView) -> Document:
        facts = [(label, view.get(f)) for f, label in (("phone", "Phone"), ("code", "Code"), ("city", "City"))
                 if view.shown(f)]
        blocks: list = [Cards((Card("Case", name=view.get("name"), facts=facts),))]
        if files := await view.files():
            blocks += [Section("Files"), table([Col("Name", 4), Col("Size", 1, "RIGHT")],
                                               [[f["name"], str(f["size"])] for f in files], cap=500)]
        blocks += [Section("Recent changes"), table([Col("Who", 2), Col("What", 2)],
                                                    [[h.user_name, h.action] for h in await view.history()], cap=500)]
        blocks += [Note(f"note {i}") for i in range(SHAPE.get("blocks", 0))]
        if SHAPE.get("rows"):
            blocks.append(table([Col("N", 1)], [[str(i)] for i in range(SHAPE["rows"])], cap=10_000))
        if SHAPE.get("chars"):
            blocks.append(Note("x" * SHAPE["chars"]))
        return Document("Case", str(view.id), facts=(("Printed by", view.printed_by),), blocks=tuple(blocks))


SMALL = RenderLimits(rows_per_table=4, blocks=8, rows=12, chars=1500, pages=3, bytes=1000, seconds=0.4, wait=0.3)


class SmallService(CaseService):   # the same records, lower limits
    resource = Resource(path="/small", print=RecordPrint(limits=SMALL))


class QueueService(CaseService):   # a long time to draw, a short wait for a slot
    resource = Resource(path="/queue", print=RecordPrint(limits=RenderLimits(seconds=10, wait=0.3)))


class LockedService(CaseService):  # a key beyond reading
    resource = Resource(path="/locked", print=RecordPrint(permission="pr.print"))


class Keys(PermissionDefinitionProvider):
    def define(self, ctx):
        g = ctx.group("pr", "Cases")
        read = g.add("pr.read", "View cases")
        read.child("pr.write", "Change cases")
        read.child("pr.reveal", "Reveal phones")
        read.child("pr.print", "Print locked cases")


def build() -> BaseApp:
    holder: dict[str, BaseApp] = {}

    async def current_actor(x_login: str = dr.Header(default="")):
        async with holder["app"].session_factory() as s:
            return await identity.principal_by_login(s, x_login)

    app = BaseApp(name="pr", database_url=dr.ASYNC_URL, audit_model=AlChange, actor=current_actor,
                  grants=identity.grants, network=dr.NETWORK, environ={},
                  modules=[identity.MODULE, ModuleDef(name="pr", permissions=Keys(),
                                                      services=(CaseService, SmallService, QueueService, LockedService)),
                           audit_log_module(log_model=AlLog, action_model=AlAction, change_model=AlChange)])
    holder["app"] = app
    return app


async def seed(a: BaseApp) -> dict[str, int]:
    async with a.engine.begin() as c:
        await c.run_sync(lambda sc: PRBase.metadata.drop_all(sc))
        await c.run_sync(lambda sc: PRBase.metadata.create_all(sc))
        for t in reversed(IdentityBase.metadata.sorted_tables):
            await c.execute(t.delete())
    async with a.uow_factory(SYSTEM_ACTOR) as uow:
        s, d = uow.session, a.permissions
        await ensure_role(s, d, "admin", [k for k in d.keys() if k != dr.IMPERSONATE], system=True)
        roles = {k: await ensure_role(s, d, k, keys) for k, keys in {
            "reader": ["pr.read"], "revealer": ["pr.read", "pr.reveal"], "hider": ["pr.read"],
            "masker": ["pr.read", "pr.reveal"], "printer": ["pr.read", "pr.print"], "writer": ["pr.read", "pr.write"],
            "nofiles": ["pr.read"], "nobody": []}.items()}
        for login, name, role in (("ava", "Ava Admin", "admin"), ("ray", "Ray Reader", "reader"),
                                  ("rex", "Rex Revealer", "revealer"), ("hal", "Hal Hidden", "hider"),
                                  ("mia", "Mia Masked", "masker"), ("pam", "Pam Printer", "printer"),
                                  ("wes", "Wes Writer", "writer"), ("nef", "Nef No-files", "nofiles"),
                                  ("nob", "Nob Nobody", "nobody")):
            await ensure_user(s, login, name, roles=[role])
        await s.flush()
        s.add_all(FieldAccessLevel(role_ref=roles[r].id, record_type=T, field=f, level=lv)
                  for r, f, lv in (("hider", "name", "hidden"), ("hider", "phone", "hidden"),
                                   ("hider", "city", "hidden"), ("masker", "phone", "masked"),
                                   ("nofiles", "files", "hidden")))
        ids = {}
        for name, phone, code, city in ((NAME, PHONE, CODE, "Ottawa"), ("Other case", "613-555-0100", None, None)):
            row = Case(name=name, phone=phone, code=code, city=city)
            s.add(row)
            await s.flush()
            ids[name] = row.id
        assert await opt_in(s, T) is True
        await uow.commit()
    return ids


@pytest.fixture
def fake():
    r = FakeRenderer()
    documents.use_renderer(r)
    yield r
    documents.use_renderer(None)


@pytest_asyncio.fixture
async def app(identity_tables, clean, al_tables, fake):  # noqa: F811
    SHAPE.clear()
    a = build()
    a.ids = await seed(a)
    yield a
    SHAPE.clear()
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


def url(app, case: str = NAME, path: str = "/cases") -> str:
    return f"{P}{path}/{app.ids[case]}/print.pdf"


async def printed(http, app, login: str, case: str = NAME, path: str = "/cases"):
    return await http.post(url(app, case, path), headers=who(login))


def everything(doc: Document) -> str:
    return "\n".join(texts(doc))


def disposition_name(r) -> str:
    return re.search(r'filename="([^"]*)"', r.headers["content-disposition"]).group(1)


# ── who may print, and what they get ────────────────────────────────────────
async def test_a_reader_prints_an_attachment_with_the_download_headers_and_the_name_they_see(app, http, fake):
    r = await printed(http, app, "ray")
    assert r.status_code == 200, r.text
    assert r.content == fake.data
    id_ = app.ids[NAME]
    assert r.headers["content-type"] == "application/pdf"
    assert r.headers["content-disposition"].startswith("attachment;")             # never inline (§6)
    assert disposition_name(r) == f"Case-{id_}-Lena_Park.pdf"
    assert r.headers["content-security-policy"] == "default-src 'none'; sandbox"
    assert r.headers["cache-control"] == "private, no-store" and r.headers["x-content-type-options"] == "nosniff"
    doc = fake.last
    assert doc.title == "Case" and doc.number == str(id_) and ("Printed by", "Ray Reader") in doc.facts
    text = everything(doc)
    assert NAME in text and "Ottawa" in text
    assert PHONE not in text and "••• ••• 0199" in text                           # sensitive: masked
    assert CODE not in text and "Z•••" in text


async def test_without_the_read_key_403_and_nothing_is_drawn(app, http, fake):
    r = await printed(http, app, "nob")
    assert r.status_code == 403 and code(r) == "auth.forbidden" and fake.documents == []
    assert (await printed(http, app, "ray")).status_code == 200                   # admit beside it


async def test_a_record_outside_the_read_rule_is_404_nothing_drawn_and_no_history_line(app, http, fake):
    r = await http.put(f"{P}/identity/roles/{await dr.role_id(app, 'reader')}/data-rules/{T}/read",
                       json={"mode": "conditions", "condition": {"field": "name", "op": "eq", "value": NAME},
                             "reason": "test"}, headers=who("ava"))
    assert r.status_code == 200, r.text
    r = await printed(http, app, "ray", "Other case")
    assert r.status_code == 404 and code(r) == "entity.not_found" and fake.documents == []
    assert (await http.post(f"{P}/cases/999999/print.pdf", headers=who("ray"))).status_code == 404
    assert (await printed(http, app, "ray", NAME)).status_code == 200            # the one they may see
    assert (await printed(http, app, "wes", "Other case")).status_code == 200    # another role: no rule
    async with app.session_factory() as s:
        lines = (await s.execute(select(AlChange.user_name, AlChange.entity_id)
                                 .where(AlChange.action == "print"))).all()
    assert sorted(lines) == sorted([("Ray Reader", str(app.ids[NAME])), ("Wes Writer", str(app.ids["Other case"]))])


async def test_a_stricter_key_is_403_without_it_and_meta_says_so(app, http, fake):
    r = await printed(http, app, "ray", path="/locked")
    assert r.status_code == 403 and code(r) == "auth.forbidden" and fake.documents == []
    assert (await printed(http, app, "pam", path="/locked")).status_code == 200
    meta = lambda login, path: http.get(f"{P}{path}/meta", headers=who(login))  # noqa: E731
    assert (await meta("ray", "/locked")).json()["capabilities"]["print"] == {
        "path": "print.pdf", "media_type": "application/pdf", "allowed": False}
    assert (await meta("pam", "/locked")).json()["capabilities"]["print"]["allowed"] is True
    assert (await meta("ray", "/cases")).json()["capabilities"]["print"]["allowed"] is True


async def test_hidden_fields_are_absent_from_the_document_the_name_and_the_audit(app, http, fake):
    use_store(SqlAuditingStore(app.session_factory, AlLog, AlAction))
    r = await printed(http, app, "hal")
    assert r.status_code == 200
    doc = fake.last
    text = everything(doc)
    for stored in (NAME, "Lena", "Park", PHONE, "0199", "Ottawa"):
        assert stored not in text, stored
    labels = [k for k, _ in doc.blocks[0].cards[0].facts]
    assert "Phone" not in labels and "City" not in labels                         # no empty label left behind
    assert disposition_name(r) == f"Case-{app.ids[NAME]}.pdf"
    assert "Lena" not in r.headers["content-disposition"]
    assert (await printed(http, app, "ray")).status_code == 200                   # admit: a reader sees them
    assert NAME in everything(fake.last) and "Ottawa" in everything(fake.last)
    async with app.session_factory() as s:
        logs = (await s.execute(select(AlLog).where(AlLog.user_name == "Hal Hidden"))).scalars().all()
    assert len(logs) == 1
    for stored in ("Lena", "0199", "Ottawa", "ZX-9911"):
        assert stored not in json.dumps([logs[0].extra, logs[0].url, logs[0].comments], default=str)


async def test_a_masked_or_sensitive_field_prints_masked_even_for_a_reveal_key_holder(app, http, fake):
    use_store(SqlAuditingStore(app.session_factory, AlLog, AlAction))
    for login in ("rex", "mia"):                                                   # the reveal key; the phone masked
        r = await printed(http, app, login)
        assert r.status_code == 200
        text = everything(fake.last)
        assert PHONE not in text and "••• ••• 0199" in text and CODE not in text
        name = disposition_name(r)
        assert name == f"Case-{app.ids[NAME]}-Lena_Park.pdf"                     # the name: whole for them; no phone
        for part in ("0199", "416", "ZX", "Z_", "•"):
            assert part not in r.headers["content-disposition"], part
    # as the record's own read shows it to them: the same masks (the whole value only through the audited reveal)
    rd = (await http.get(f"{P}/cases/{app.ids[NAME]}", headers=who("rex"))).json()
    assert rd["phone"] == "••• ••• 0199" and rd["name"] == NAME
    async with app.session_factory() as s:
        extras = (await s.execute(select(AlLog.extra).join(AlAction, AlAction.audit_log_id == AlLog.id)
                                  .where(AlAction.method_name == "record_printed"))).scalars().all()
    assert len(extras) == 2
    assert all("0199" not in json.dumps(e) and "ZX" not in json.dumps(e) for e in extras)


async def test_each_print_is_one_audit_action_and_one_history_line_naming_the_document_never_a_value(app, http):
    use_store(SqlAuditingStore(app.session_factory, AlLog, AlAction))
    for _ in range(2):
        assert (await printed(http, app, "ray")).status_code == 200
    await http.get(f"{P}/cases/{app.ids[NAME]}", headers=who("ray"))              # a read is not a print
    async with app.session_factory() as s:
        rows = (await s.execute(select(AlLog.user_name, AlLog.extra, AlAction.method_name)
                                .join(AlAction, AlAction.audit_log_id == AlLog.id)
                                .where(AlAction.method_name == "record_printed"))).all()
    assert len(rows) == 2
    user, extra, _ = rows[0]
    assert user == "Ray Reader" and extra["record_print"] == {
        "record_type": T, "id": app.ids[NAME], "document": "Case", "pages": 1, "bytes": len(FakeRenderer().data),
        "renderer": "Fake"}
    assert "Lena" not in json.dumps(extra) and "file_name" not in extra["record_print"]
    h = await http.get(f"{P}/cases/{app.ids[NAME]}/audit", headers=who("ray"))
    prints = [e for e in h.json() if e["action"] == "print"]
    assert len(prints) == 2
    assert prints[0]["user_name"] == "Ray Reader" and prints[0]["after"] == {"document": "Case"}
    assert prints[0]["before"] is None and prints[0]["reason"] is None
    assert "Lena" not in json.dumps(prints)


async def test_the_files_and_history_printed_are_the_ones_the_person_may_see(app, http, fake):
    form = {"file": ("form.pdf", b"%PDF-1.4\n1 0 obj << >> endobj\ntrailer << >>\n%%EOF\n", "application/pdf")}
    assert (await http.post(f"{P}/cases/{app.ids[NAME]}/files", files=form, headers=who("wes"))).status_code == 201
    await printed(http, app, "ray")
    assert "form.pdf" in everything(fake.last) and "Wes Writer" in everything(fake.last)
    await printed(http, app, "hal")                                               # files are not hidden from hal
    assert "form.pdf" in everything(fake.last)
    await printed(http, app, "nef")                                               # files hidden from nef
    assert "form.pdf" not in everything(fake.last) and all(
        not (isinstance(b, Section) and b.title == "Files") for b in fake.last.blocks)


# ── limits ──────────────────────────────────────────────────────────────────
@pytest.mark.parametrize(("knob", "over", "under", "what"), [("blocks", 6, 2, "blocks"), ("chars", 1800, 1000, "chars")])
async def test_too_many_blocks_or_characters_are_refused_before_any_drawing(app, http, fake, events, knob, over, under,
                                                                             what):
    SHAPE[knob] = over
    r = await printed(http, app, "ray", path="/small")
    assert (r.status_code, code(r), r.json()["error"]["details"]["what"]) == (422, "print.too_large", what)
    assert fake.documents == []                                                    # refused before the thread
    assert [e.action for e in events] == ["record_print_refused"]
    e = events[0]
    assert e.detail["what"] == what and e.detail["code"] == "print.too_large" and "Lena" not in json.dumps(e.detail)
    assert describe(e).startswith("refused: Ray Reader (") and f"too large ({what})" in describe(e)
    assert "record_print_refused" in SECURITY_ACTIONS
    SHAPE[knob] = under
    assert (await printed(http, app, "ray", path="/small")).status_code == 200


async def test_a_table_is_cut_and_counted_and_too_many_rows_together_are_refused(app, http, fake):
    SHAPE["rows"] = 7                                                              # one table: cut at 4, 3 counted
    assert (await printed(http, app, "ray", path="/small")).status_code == 200
    t = fake.last.blocks[-1]
    assert len(t.rows) == 4 and t.more == 3
    n = len(fake.documents)
    SMALL_ROWS = [table([Col("N", 1)], [[str(i)] for i in range(4)], cap=4) for _ in range(4)]   # 16 rows > 12
    with pytest.raises(DocumentTooLarge) as e:
        check(shape(Document("x", "1", blocks=tuple(SMALL_ROWS)), SMALL), SMALL)
    assert e.value.what == "rows" and len(fake.documents) == n
    check(shape(Document("x", "1", blocks=tuple(SMALL_ROWS[:3])), SMALL), SMALL)  # 12: admitted


async def test_too_many_pages_or_bytes_are_refused_after_drawing_and_said(app, http, fake):
    fake.pages = 4
    r = await printed(http, app, "ray", path="/small")
    assert (r.status_code, code(r), r.json()["error"]["details"]) == (422, "print.too_large", {"what": "pages", "limit": 3})
    fake.pages = 3
    assert (await printed(http, app, "ray", path="/small")).status_code == 200
    fake.data = b"%PDF-" + b"0" * 1000
    r = await printed(http, app, "ray", path="/small")
    assert (r.status_code, r.json()["error"]["details"]["what"]) == (422, "bytes")
    fake.data = b"%PDF-" + b"0" * 990
    assert (await printed(http, app, "ray", path="/small")).status_code == 200


async def test_a_drawing_past_its_time_is_503_and_its_slot_is_held_until_the_thread_really_ends(app, http, fake,
                                                                                               monkeypatch):
    gate = printing.Gate(2)
    monkeypatch.setattr(printing, "GATE", gate)
    fake.hold = threading.Event()
    t0 = time.monotonic()
    r = await printed(http, app, "ray", path="/small")                            # 0.4 s
    assert (r.status_code, code(r), r.json()["error"]["details"]) == (503, "print.busy", {"reason": "timeout"})
    assert 0.35 < time.monotonic() - t0 < 5
    assert gate.busy == 1                                                          # the thread still draws
    fake.hold.set()
    for _ in range(200):
        if gate.busy == 0:
            break
        await asyncio.sleep(0.01)
    assert gate.busy == 0                                                          # given back by the thread itself
    assert (await printed(http, app, "ray", path="/small")).status_code == 200    # admit: in time


async def test_a_third_print_while_two_draw_waits_then_is_busy(app, http, fake, monkeypatch):
    gate = printing.Gate(2)
    monkeypatch.setattr(printing, "GATE", gate)
    fake.hold = threading.Event()
    first = [asyncio.create_task(printed(http, app, "ray", path="/queue")) for _ in range(2)]
    for _ in range(2):
        assert await asyncio.to_thread(fake.started.acquire, True, 10)            # both are drawing
    assert gate.busy == 2
    t0 = time.monotonic()
    r = await printed(http, app, "ray", path="/queue")
    waited = time.monotonic() - t0
    assert (r.status_code, code(r), r.json()["error"]["details"]) == (503, "print.busy", {"reason": "slots"})
    assert waited >= 0.3                                                           # it waited for a slot first
    assert len(fake.documents) == 2                                                # the third never drew
    fake.hold.set()
    assert [x.status_code for x in await asyncio.gather(*first)] == [200, 200]
    fake.hold = None
    assert (await printed(http, app, "ray", path="/queue")).status_code == 200    # admit: a slot is free


def test_a_declaration_may_lower_the_limits_never_raise_them():
    RecordPrint(limits=RenderLimits(pages=10))
    with pytest.raises(ValueError, match="pages"):
        RecordPrint(limits=RenderLimits(pages=DEFAULT_LIMITS.pages + 1))


def test_shape_cuts_a_long_value_and_counts_the_rest():
    doc = shape(Document("T", "1", blocks=(Note("y" * 50),
                                           table([Col("A", 1)], [["z" * 50]] * 9, cap=100))),
                RenderLimits(value_chars=10, rows_per_table=5))
    assert doc.blocks[0].text == "y" * 9 + "…" and doc.blocks[1].rows[0][0] == "z" * 9 + "…"
    assert len(doc.blocks[1].rows) == 5 and doc.blocks[1].more == 4


def test_start_up_says_a_printable_resource_without_a_renderer_or_its_builder():
    documents.use_renderer(None)
    assert check_printing([CaseService]) == [
        "CaseService: prints, but no document renderer is bound (documents.use_renderer)"]

    class NoBuilder(CaseService):
        resource = Resource(path="/nb", print=RecordPrint(method="nope"))
    documents.use_renderer(FakeRenderer())
    try:
        assert check_printing([CaseService]) == []
        assert check_printing([NoBuilder]) == ["NoBuilder: prints with 'nope', which it does not have"]
    finally:
        documents.use_renderer(None)


# ── the real ReportLab adapter ──────────────────────────────────────────────
EVIL = '<img src="/etc/passwd"/> <a href="javascript:x">go</a> <font size=200>big</font> &amp; ) Tj ET'


def tj_text(data: bytes) -> str:
    """Every drawn string, unescaped and joined (what a reader sees, in drawing order)."""
    out = []
    for line in drawn(data).split(b"\n"):
        for m in re.finditer(rb"\(((?:[^()\\]|\\.)*)\) Tj", line):
            out.append(re.sub(rb"\\(.)", rb"\1", m.group(1)).decode("latin-1"))
    return "".join(out)


async def rename(app, name: str) -> None:
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        (await uow.session.get(Case, app.ids[NAME])).name = name
        await uow.commit()


def info(data: bytes) -> dict[str, str]:
    return {k.decode(): v.decode("latin-1") for k, v in
            re.findall(rb"/(Title|Author|Subject|Creator|Keywords|Producer) \(((?:[^()\\]|\\.)*)\)", data)}


async def test_through_the_real_adapter_markup_and_pdf_syntax_in_a_value_are_drawn_as_text(app, http):
    documents.use_renderer(ReportLabRenderer(Company("Print Test", [])))
    await rename(app, EVIL)
    r = await printed(http, app, "ray")
    assert r.status_code == 200 and r.content.startswith(b"%PDF-")
    seen = tj_text(r.content).replace(" ", "")
    assert EVIL.replace(" ", "") in seen                                          # literal, whole
    assert b"/Subtype /Image" not in r.content                                    # no image
    assert b"/Annot" not in r.content and b"/URI" not in r.content and b"/Link" not in r.content   # no link
    sizes = {float(x) for x in re.findall(rb"([\d.]+) Tf", drawn(r.content))}
    assert sizes and max(sizes) <= 19                                             # no font change (the title is 19)
    # admit: a plain name is drawn too
    await rename(app, NAME)
    assert NAME.replace(" ", "") in tj_text((await printed(http, app, "ray")).content).replace(" ", "")


async def test_the_pdf_information_says_the_document_and_the_app_only(app, http):
    documents.use_renderer(ReportLabRenderer(Company("Print Test", [])))
    r = await printed(http, app, "hal")
    d = info(r.content)
    assert d["Title"] == "Case" and d["Subject"] == "Case"
    assert d["Author"] == "Print Test" and d["Creator"] == "Print Test"
    assert d.get("Keywords", "") == ""
    assert all(v not in json.dumps(d) for v in ("Lena", "0199", "Ottawa", "ZX"))
    assert "Lena" not in tj_text(r.content)                                       # hidden from hal: not drawn
    assert "LenaPark" in tj_text((await printed(http, app, "ray")).content).replace(" ", "")   # admit


def test_the_adapter_counts_pages_stops_past_the_limit_and_says_rows_left_out():
    rr = ReportLabRenderer(Company("Print Test", []))
    rows = [[f"row {i}"] for i in range(300)]
    doc = Document("Long", "7", blocks=(table([Col("Row", 1)], rows, cap=200),))
    made = rr.render(doc, limits=DEFAULT_LIMITS)
    assert made.pages >= 3 and f"Page {made.pages} of {made.pages}".encode() in drawn(made.data)
    assert "...100morerowsnotprinted" in tj_text(made.data).replace(" ", "")
    with pytest.raises(DocumentTooLarge) as e:
        rr.render(doc, limits=RenderLimits(pages=2))
    assert e.value.what == "pages"
    a4 = ReportLabRenderer(Company("Print Test", []), paper="a4").render(doc, limits=DEFAULT_LIMITS)
    assert re.search(rb"/MediaBox \[ 0 0 595\.\d+ 841\.\d+ \]", a4.data)
    assert re.search(rb"/MediaBox \[ 0 0 612 792 \]", made.data)                # letter by default
    with pytest.raises(ValueError):
        ReportLabRenderer(Company("x", []), paper="legal")


def test_reportlab_is_imported_only_by_the_layout_and_its_adapter():
    root = pathlib.Path(__file__).resolve().parents[1] / "uniops_base"
    allowed = {"pdf.py", "documents/reportlab_renderer.py"}
    found = set()
    for f in root.rglob("*.py"):
        for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            names = ([a.name for a in node.names] if isinstance(node, ast.Import) else
                     [node.module or ""] if isinstance(node, ast.ImportFrom) else [])
            if isinstance(node, ast.ImportFrom) and node.module == "uniops_base":
                names = [f"uniops_base.{a.name}" for a in node.names]
            if any(n.split(".")[0] == "reportlab" or n == "uniops_base.pdf" for n in names):
                found.add(f.relative_to(root).as_posix())
    assert found == allowed, found


# ── a print writes: never from another site (§12.6) ─────────────────────────
@pytest_asyncio.fixture
async def session_stack(identity_tables, clean, al_tables, fake):  # noqa: F811
    from uniops_base.clock import FixedClock, use_clock
    from uniops_base.identity.oidc import OidcClient, OidcSettings
    from uniops_base.identity.sign_in import OidcSignIn, SessionConfig
    from tests.fake_idp import CLIENT_ID, CLIENT_SECRET, ISSUER, FakeIdp
    from tests.test_sign_in import BASE, NETWORK, T0, Stack, link
    use_clock(clock := FixedClock(T0))
    idp = FakeIdp(clock, redirect_uri=f"{BASE}/auth/callback")
    oidc = OidcClient(OidcSettings(issuer=ISSUER, client_id=CLIENT_ID, client_secret=CLIENT_SECRET,
                                   redirect_uri=f"{BASE}/auth/callback"), transport=idp.transport())
    si = OidcSignIn(oidc, base_url=BASE, config=SessionConfig())
    app = BaseApp(name="prs", database_url=dr.ASYNC_URL, audit_model=AlChange, actor=si.current_actor,
                  grants=identity.grants, network=NETWORK, environ={},
                  modules=[identity.MODULE, ModuleDef(name="pr", permissions=Keys(), services=(CaseService,)),
                           audit_log_module(log_model=AlLog, action_model=AlAction, change_model=AlChange)])
    si.bind(app)
    app.ids = await seed(app)
    await link(app, "ray")
    use_store(SqlAuditingStore(app.session_factory, AlLog, AlAction))
    try:
        yield Stack(idp, si, app, clock)
    finally:
        use_clock(None)
        use_store(NullAuditingStore())
        await app.engine.dispose()


async def test_a_print_needs_the_session_csrf_token_so_another_site_cannot_plant_a_printed_line(session_stack, fake):
    from uniops_base.identity.sign_in import CSRF_COOKIE
    from tests.test_sign_in import BASE, sign_in, unsafe
    st = session_stack
    target = f"{P}/cases/{st.app.ids[NAME]}/print.pdf"

    async def lines_and_actions() -> tuple[int, int]:
        async with st.app.session_factory() as s:
            lines = await s.scalar(select(func.count()).select_from(AlChange).where(AlChange.action == "print"))
            acts = await s.scalar(select(func.count()).select_from(AlAction)
                                  .where(AlAction.method_name == "record_printed"))
        return lines, acts
    async with st.browser() as http:
        await sign_in(st, http, "ray")
        r = await http.get(target)                                                 # a link, a top-level navigation
        assert r.status_code == 405
        for headers in ({}, {"Origin": BASE}, {"X-CSRF-Token": http.cookies.get(CSRF_COOKIE)},
                        unsafe(http, Origin="https://evil.test"), unsafe(http, **{"X-CSRF-Token": "forged"})):
            r = await http.post(target, headers=headers)                          # a form posted from another site
            assert r.status_code == 403 and code(r) == "auth.csrf", headers
        assert fake.documents == [] and await lines_and_actions() == (0, 0)       # nothing drawn, nothing written
        r = await http.post(target, headers=unsafe(http))                          # admit: the page's own fetch
        assert r.status_code == 200 and r.content == fake.data
    assert await lines_and_actions() == (1, 1)



# ── the reveal of a type in its own registry (end of v1, item 5) ──────────────
async def test_the_reveal_uses_the_type_s_own_registry_admits_a_reader_and_refuses_outside(app, http):
    reveal = lambda login, case=NAME: http.post(f"{P}/cases/{app.ids[case]}/reveal", params={"field": "phone"},  # noqa: E731
                                               headers=who(login))
    r = await reveal("rex")
    assert r.status_code == 200 and r.json() == {"field": "phone", "value": PHONE}            # admit (was 404)
    r = await reveal("ray")                                                                  # reads, no reveal key
    assert r.status_code == 403 and code(r) == "auth.forbidden" and PHONE not in r.text
    for field in ("phone", "city", "nothing"):                                               # may not read the type:
        r = await http.post(f"{P}/cases/{app.ids[NAME]}/reveal", params={"field": field}, headers=who("nob"))
        assert r.status_code == 403 and code(r) == "auth.forbidden", field                    # the same answer, any field
        assert PHONE not in r.text and "allowed" not in r.json()["error"]["details"]
    r = await http.put(f"{P}/identity/roles/{await dr.role_id(app, 'revealer')}/data-rules/{T}/read",
                       json={"mode": "conditions", "condition": {"field": "name", "op": "eq", "value": NAME},
                             "reason": "test"}, headers=who("ava"))
    assert r.status_code == 200, r.text
    for field in ("phone", "city", "nothing"):                                               # outside his read rule:
        r = await http.post(f"{P}/cases/{app.ids['Other case']}/reveal", params={"field": field}, headers=who("rex"))
        assert r.status_code == 404 and code(r) == "entity.not_found" and "613" not in r.text, field  # any field alike
    assert (await reveal("rex")).json()["value"] == PHONE                                    # admit: the one he sees


async def test_a_reveal_is_a_post_with_the_session_csrf_token_so_no_link_or_other_site_writes_its_audit_row(
        session_stack, fake):
    """Review #10: a reveal writes an audit row (who looked at which field), so it is a POST: a GET (a link, a
    prefetch, an <img>) is no route, and a POST from another site is refused before anything is read or written."""
    from uniops_base.identity.sign_in import CSRF_COOKIE
    from tests.test_sign_in import BASE, link, sign_in, unsafe
    st = session_stack
    await link(st.app, "rex")
    target = f"{P}/cases/{st.app.ids[NAME]}/reveal?field=phone"

    async def reveals() -> int:
        async with st.app.session_factory() as s:
            return await s.scalar(select(func.count()).select_from(AlAction).where(AlAction.method_name == "reveal"))
    async with st.browser() as http:
        await sign_in(st, http, "rex")
        r = await http.get(target)                                                 # a link, a top-level navigation
        assert r.status_code == 405 and PHONE not in r.text
        for headers in ({}, {"Origin": BASE}, {"X-CSRF-Token": http.cookies.get(CSRF_COOKIE)},
                        unsafe(http, Origin="https://evil.test"), unsafe(http, **{"X-CSRF-Token": "forged"})):
            r = await http.post(target, headers=headers)                          # a form posted from another site
            assert r.status_code == 403 and code(r) == "auth.csrf" and PHONE not in r.text, headers
        assert await reveals() == 0                                                # nothing shown, nothing written
        r = await http.post(target, headers=unsafe(http))                          # admit: the page's own fetch
        assert r.status_code == 200 and r.json() == {"field": "phone", "value": PHONE}
    assert await reveals() == 1
