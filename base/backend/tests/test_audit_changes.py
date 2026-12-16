"""The audit log's Changes tab, slice 2 (docs/design/audit-log.md §3.4–§3.6): which changes a reader sees (the record
type's read, `audit.read_all` for deleted records and tables that are no record type, a part following its root), what
they see of one (masked, hidden fields left out and counted), how its record is named and linked, and the Requests
detail filtered the same way. Each rule has a deny and an admit. Row scope by data rules: demo/backend's
tests/test_audit_log.py (the demo's real rules)."""
from __future__ import annotations

import uuid

import pytest_asyncio
import sqlalchemy as sa
from fastapi import Depends, Header
from httpx import ASGITransport, AsyncClient
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from uniops_base import data_filter as df
from uniops_base import identity
from uniops_base.actors import SYSTEM_ACTOR, Actor
from uniops_base.app import BaseApp, ModuleDef
from uniops_base.audit import AuditRecordMixin
from uniops_base.audit_log import AUDIT_EXPORT, AUDIT_READ, AUDIT_READ_ALL, AUDIT_REQUESTS_READ, audit_log_module
from uniops_base.auditing import NullAuditingStore, use_store
from uniops_base.auditing.sql_store import SqlAuditingStore
from uniops_base.authorization import authorize
from uniops_base.commands import lock
from uniops_base.entities import Audited
from uniops_base.field_access import AccessField, FieldAccess
from uniops_base.identity.models import FieldAccessLevel, IdentityBase
from uniops_base.identity.seed import ensure_role, ensure_user
from uniops_base.parts import PartOf
from uniops_base.permissions import PermissionDefinitionProvider
from uniops_base.records import Record
from uniops_base.registry import Registry
from uniops_base.routes import Router
from uniops_base.sensitive import declare
from tests.conftest import ASYNC_URL
from tests.test_audit_log import AlAction, AlLog, al_tables  # noqa: F401 — the request log's tables (fixture)
from tests.test_identity import identity_tables  # noqa: F401 — the fixture
from tests.test_impersonation import INSIDE, NETWORK, ON

P = "/api/v1"
PHONE = "416-555-0101"  # placeholder


class AcBase(DeclarativeBase):
    pass


class AcRecord(Record):
    __record_registry__ = Registry("audit changes test types")


class Note(AcRecord, FieldAccess, Audited, AcBase, record_type="ac.note", label="Note", read="ac.read",
           write="ac.write", title="name",
           access_fields={"name": AccessField("Name"), "secret": AccessField("Secret")}):
    __tablename__ = "ac_notes"
    name: Mapped[str] = mapped_column(sa.String(50))
    secret: Mapped[str | None] = mapped_column(sa.String(50), nullable=True)
    phone: Mapped[str | None] = mapped_column(sa.String(50), nullable=True)


declare(Note, {"phone": "phone"}, reveal="ac.reveal")


class NoteLine(Audited, AcBase):
    """A part of a note: its changes follow the note."""
    __tablename__ = "ac_note_lines"
    __part_of__ = PartOf(Note, "note_id")
    id: Mapped[int] = mapped_column(primary_key=True)
    note_id: Mapped[int] = mapped_column(sa.ForeignKey("ac_notes.id"))
    text: Mapped[str] = mapped_column(sa.String(50))


class Tag(Audited, AcBase):
    """Neither a record type nor a part: its changes are audit.read_all's only."""
    __tablename__ = "ac_tags"
    id: Mapped[int] = mapped_column(primary_key=True)
    label: Mapped[str] = mapped_column(sa.String(50))


class AcChange(AuditRecordMixin, AcBase):
    __tablename__ = "ac_audit"
    audit_log_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)


class Keys(PermissionDefinitionProvider):
    def define(self, ctx):
        g = ctx.group("ac", "Notes")
        g.add("ac.read", "View notes").child("ac.write", "Change notes")
        g.add("ac.reveal", "Reveal note phones")


def notes(get_uow):
    r = Router(prefix="/ac-notes", tags=["ac"])

    @r.post("")
    async def make(name: str, u=Depends(get_uow)):  # noqa: B008
        await authorize(u, "ac.write")
        u.session.add(Note(name=name, secret="made here"))
        return {"ok": True}

    return r


def build() -> BaseApp:
    holder: dict[str, BaseApp] = {}

    async def current_actor(x_login: str = Header(default="")) -> Actor:
        async with holder["app"].session_factory() as s:
            return await identity.principal_by_login(s, x_login)

    app = BaseApp(name="ac", database_url=ASYNC_URL, audit_model=AcChange, actor=current_actor,
                  grants=identity.grants, network=NETWORK, environ=ON,
                  modules=[identity.MODULE, ModuleDef(name="ac", permissions=Keys(), routers=(notes,)),
                           audit_log_module(log_model=AlLog, action_model=AlAction, change_model=AcChange,
                                            record_types=AcRecord.__record_registry__)])
    holder["app"] = app
    return app


ROLES = {
    "auditor": [AUDIT_READ, AUDIT_READ_ALL],                  # every change; may not open a note
    "full": [AUDIT_READ, AUDIT_READ_ALL, "ac.read"],          # every change, and opens the notes
    "reader": [AUDIT_READ, "ac.read"],                        # the changes of notes they read (Secret hidden)
    "blind": [AUDIT_READ, "ac.read"],                         # as reader, with Name hidden: a note is "#<id>"
    "keyonly": [AUDIT_READ],                                  # the tab, but no record type it may read
    "plain": ["ac.read"],                                     # no audit key at all
    "writer": ["ac.read", "ac.write"],
    "requests": [AUDIT_REQUESTS_READ],                        # the Requests tab alone
    "requests_reader": [AUDIT_REQUESTS_READ, AUDIT_READ, "ac.read"],
    "exporter": [AUDIT_READ, AUDIT_EXPORT, "ac.read"],              # as reader, and may export what they see
}
LEVELS = [("reader", "secret", "hidden"), ("requests_reader", "secret", "hidden"), ("blind", "name", "hidden"),
          ("exporter", "secret", "hidden")]


@pytest_asyncio.fixture
async def app(identity_tables, clean, al_tables):  # noqa: F811
    a = build()
    async with a.engine.begin() as c:
        await c.run_sync(lambda sc: AcBase.metadata.drop_all(sc))
        await c.run_sync(lambda sc: AcBase.metadata.create_all(sc))
        for table in reversed(IdentityBase.metadata.sorted_tables):  # a level kept from another test would clash
            await c.execute(table.delete())
    async with a.uow_factory(SYSTEM_ACTOR) as uow:
        s, d = uow.session, a.permissions
        roles = {k: await ensure_role(s, d, k, keys) for k, keys in ROLES.items()}
        for k in ROLES:
            await ensure_user(s, k, k.title(), roles=[k])
        await s.flush()
        s.add_all(FieldAccessLevel(role_ref=roles[r].id, record_type="ac.note", field=f, level=lv) for r, f, lv in LEVELS)
        await uow.commit()
    async with a.uow_factory(SYSTEM_ACTOR) as uow:  # Alpha with a line; Beta; Gamma (deleted below); a tag
        s = uow.session
        alpha = Note(name="Alpha", secret="s1", phone=PHONE)
        s.add_all([alpha, Note(name="Beta", secret="s2"), Note(name="Gamma"), Tag(label="t1")])
        await s.flush()
        s.add(NoteLine(note_id=alpha.id, text="first"))
        await uow.commit()
    async with a.uow_factory(SYSTEM_ACTOR) as uow:
        s = uow.session
        beta = await s.scalar(sa.select(Note).where(Note.name == "Beta"))
        beta.secret = "s2 changed"
        await s.delete(await s.scalar(sa.select(Note).where(Note.name == "Gamma")))
        await uow.commit()
    use_store(SqlAuditingStore(a.session_factory, AlLog, AlAction))
    try:
        yield a
    finally:
        use_store(NullAuditingStore())
        await a.engine.dispose()
        df.use_scope_policy(df.Unrestricted())


@pytest_asyncio.fixture
async def http(app):
    async with AsyncClient(transport=ASGITransport(app=app.create(), raise_app_exceptions=False),
                           base_url="http://t") as c:
        yield c


def who(login: str) -> dict[str, str]:
    return {"X-Login": login, "X-Test-Peer": INSIDE}


async def changes(http, login: str, **params) -> list[dict]:
    """The reader's changes of this test's tables (the seed's identity changes are audited too: read_all sees them)."""
    r = await http.get(f"{P}/audit-changes", params={"page_size": 100, **params}, headers=who(login))
    assert r.status_code == 200, r.text
    return [i for i in r.json()["items"] if i["entity"].startswith("ac_")]


def seen(items: list[dict]) -> set[tuple[str, str, str]]:
    return {(i["entity"], i["action"], i["record_title"]) for i in items}


async def note_id(app, name: str) -> int:
    async with app.session_factory() as s:
        return await s.scalar(sa.select(Note.id).where(Note.name == name))


async def test_the_tab_needs_audit_read(app, http):
    for login in ("plain", "requests"):  # deny: a note reader, a request reader
        assert (await http.get(f"{P}/audit-changes", headers=who(login))).status_code == 403, login
    assert (await http.get(f"{P}/audit-changes", headers=who("reader"))).status_code == 200  # admit


async def test_a_reader_sees_the_changes_of_records_they_read_only(app, http):
    assert await changes(http, "keyonly") == []  # deny: audit.read without the record type's read
    alpha, beta = await note_id(app, "Alpha"), await note_id(app, "Beta")
    # admit: the notes they read and Alpha's line (a part follows its root); deny: Gamma (deleted) and the tag (no
    # record type) — audit.read_all's only
    assert seen(await changes(http, "reader")) == {
        ("ac_notes", "create", "Alpha"), ("ac_notes", "create", "Beta"), ("ac_notes", "update", "Beta"),
        ("ac_note_lines", "create", "Alpha")}
    items = await changes(http, "reader")
    assert {(i["record_state"], (i["record"] or {}).get("key")) for i in items} == {("open", alpha), ("open", beta)}
    assert {i["record_type"] for i in items} == {"ac.note"} and {i["record_type_label"] for i in items} == {"Note"}
    meta = (await http.get(f"{P}/audit-changes/meta", headers=who("reader"))).json()
    assert [t["entity"] for t in meta["record_types"]] == ["ac_notes", "ac_note_lines"]  # the filter: their types only
    assert (await http.get(f"{P}/audit-changes/meta", headers=who("keyonly"))).json()["record_types"] == []


async def test_read_all_sees_deleted_records_and_other_tables(app, http):
    gamma = {i["entity_id"] for i in await changes(http, "full") if i["action"] == "delete"}
    items = await changes(http, "full")
    assert ("ac_notes", "delete", f"#{next(iter(gamma))}") in seen(items)  # admit: the deleted note, named by its id
    assert next(i for i in items if i["action"] == "delete")["record_state"] == "deleted"
    assert next(i for i in items if i["action"] == "delete")["record"] is None  # nothing to open
    tag = next(i for i in items if i["entity"] == "ac_tags")
    assert (tag["record_type"], tag["record_type_label"], tag["record"], tag["record_state"]) == (
        None, "ac_tags", None, "untyped")
    assert len(items) == 7  # 3 notes made, a line, a tag, Beta changed, Gamma deleted
    identity_rows = [i for i in (await http.get(f"{P}/audit-changes", params={"page_size": 100},
                                                headers=who("full"))).json()["items"] if i["entity"].startswith("identity_")]
    assert identity_rows and all(i["record"] is None for i in identity_rows)  # admit: identity's own (Q4: read_all)
    # audit.read_all without the note's read: every change listed, never linked; a person with no source of the read
    # key sees every restricted field hidden (P1.4), the title too: "#<id>" (§3.6: no key shows a hidden value)
    items = await changes(http, "auditor")
    assert len(items) == 7
    alpha = await note_id(app, "Alpha")
    row = next(i for i in items if i["entity"] == "ac_notes" and i["entity_id"] == str(alpha))
    assert (row["record_title"], row["record"], row["record_state"]) == (f"#{alpha}", None, "no_access")
    body = (await http.get(f"{P}/audit-changes/{row['id']}", headers=who("auditor"))).json()
    assert set(body["after"]) == {"id", "phone"} and body["withheld"] == 2  # Name and Secret left out, counted


async def test_an_entry_masks_and_leaves_out_hidden_fields(app, http):
    rows = {(i["entity"], i["action"], i["record_title"]): i["id"] for i in await changes(http, "full")}
    alpha = rows[("ac_notes", "create", "Alpha")]
    r = await http.get(f"{P}/audit-changes/{alpha}", headers=who("reader"))
    assert r.status_code == 200, r.text
    body = r.json()
    assert "secret" not in body["after"] and body["withheld"] == 1  # deny: hidden, counted
    assert body["after"]["phone"] == "••• ••• 0101"  # masked, as in every answer
    assert body["after"]["name"] == "Alpha"
    body = (await http.get(f"{P}/audit-changes/{alpha}", headers=who("full"))).json()
    assert body["after"]["secret"] == "s1" and body["withheld"] == 0  # admit: no level hides it
    beta_update = rows[("ac_notes", "update", "Beta")]
    body = (await http.get(f"{P}/audit-changes/{beta_update}", headers=who("reader"))).json()
    assert body["before"] == {} and body["after"] == {} and body["withheld"] == 1  # the change was Secret alone
    # the title field hidden: the note is "#<id>"; its name left out of the entry too
    items = await changes(http, "blind")
    assert {i["record_title"] for i in items} == {f"#{await note_id(app, 'Alpha')}", f"#{await note_id(app, 'Beta')}"}
    body = (await http.get(f"{P}/audit-changes/{alpha}", headers=who("blind"))).json()
    assert "name" not in body["after"] and body["after"]["secret"] == "s1"


async def test_an_entry_outside_the_readers_rows_is_not_found(app, http):
    rows = {(i["entity"], i["action"]): i["id"] for i in await changes(http, "full")}
    for key in (("ac_notes", "delete"), ("ac_tags", "create")):
        r = await http.get(f"{P}/audit-changes/{rows[key]}", headers=who("reader"))
        assert r.status_code == 404, key  # deny: the same answer as a missing one
        assert (await http.get(f"{P}/audit-changes/{rows[key]}", headers=who("full"))).status_code == 200  # admit
    assert (await http.get(f"{P}/audit-changes/999999", headers=who("full"))).status_code == 404
    assert (await http.get(f"{P}/audit-changes/{rows[('ac_tags', 'create')]}", headers=who("plain"))).status_code == 403


async def test_a_line_written_later_still_follows_its_note(app, http):
    alpha = await note_id(app, "Alpha")
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        await lock(uow.session, Note, alpha)
        line = await uow.session.scalar(sa.select(NoteLine).where(NoteLine.note_id == alpha))
        line.text = "second"
        await uow.commit()
    lines = [i for i in await changes(http, "reader") if i["entity"] == "ac_note_lines"]
    assert [(i["action"], i["record_title"], i["record"]["key"]) for i in lines] == [
        ("update", "Alpha", alpha), ("create", "Alpha", alpha)]


async def test_the_requests_detail_shows_the_changes_the_reader_may_see(app, http):
    assert (await http.post(f"{P}/ac-notes?name=Delta", headers=who("writer"))).status_code == 200
    async with app.session_factory() as s:
        log_id = await s.scalar(sa.select(AlLog.id).where(AlLog.route == f"{P}/ac-notes"))
    body = (await http.get(f"{P}/audit-logs/{log_id}/detail", headers=who("requests"))).json()
    assert body["changes"] == [] and body["changes_hidden"] == 1  # deny: no audit.read, so counted only
    body = (await http.get(f"{P}/audit-logs/{log_id}/detail", headers=who("requests_reader"))).json()
    assert body["changes_hidden"] == 0 and len(body["changes"]) == 1  # admit: the note they read, with its values
    (c,) = body["changes"]
    assert (c["record_title"], c["after"]["name"], "secret" in c["after"], c["withheld"]) == ("Delta", "Delta", False, 1)



async def test_the_export_needs_its_key_and_gives_the_rows_as_seen(app, http):
    for login in ("reader", "full"):  # deny: audit.read (and read_all) without audit.export
        r = await http.get(f"{P}/audit-changes/export.csv", headers=who(login))
        assert r.status_code == 403, login
    r = await http.get(f"{P}/audit-changes/export.csv", params={"filter": "action:eq:create"}, headers=who("exporter"))
    assert r.status_code == 200, r.text  # admit
    lines = r.text.lstrip("\ufeff").strip().splitlines()  # the file starts with a BOM (Excel reads UTF-8 then)
    assert lines[0].startswith("Time") and "Record type,Record,Record id,Reason" in lines[0]
    body = "\n".join(lines[1:])
    # their rows only (the notes they read and Alpha's line; not Gamma, not the tag, not identity's), named as on the
    # page; never a value of a change (Secret is hidden from them, and no before / after column exists)
    assert sorted(line.split(",")[3:6] for line in lines[1:]) == [  # the notes made that they read, and Alpha's line
        ["create", "Note", "Alpha"], ["create", "Note", "Alpha"], ["create", "Note", "Beta"]]
    assert "Gamma" not in body and "ac_tags" not in body and "identity" not in body
    assert "s1" not in body and "made here" not in body and PHONE not in body
    # the page's visible columns, by the ids its columns carry (Export CSV → Visible columns)
    r = await http.get(f"{P}/audit-changes/export.csv", headers=who("exporter"),
                       params={"filter": "action:eq:create", "columns": "at,user_name,action,record_type_label,record_title"})
    assert r.status_code == 200, r.text
    lines = r.text.lstrip("\ufeff").strip().splitlines()
    assert lines[0].split(",")[1:] == ["Who", "Action", "Record type", "Record"]
    assert sorted(line.split(",")[3:] for line in lines[1:]) == [["Note", "Alpha"], ["Note", "Alpha"], ["Note", "Beta"]]
    r = await http.get(f"{P}/audit-changes/export.csv", params={"columns": "after"}, headers=who("exporter"))
    assert r.status_code == 422  # deny: a change's values are no column
    meta = (await http.get(f"{P}/audit-changes/meta", headers=who("exporter"))).json()
    assert meta["capabilities"]["export"]["allowed"] is True
    meta = (await http.get(f"{P}/audit-changes/meta", headers=who("reader"))).json()
    assert meta["capabilities"]["export"]["allowed"] is False  # the button is offered to whom it works for


async def test_an_export_is_always_kept_in_the_request_log(app, http):
    await http.get(f"{P}/audit-changes", headers=who("exporter"))  # a list read: not kept (a GET)
    await http.get(f"{P}/audit-changes/export.csv", params={"search": "Alpha"}, headers=who("exporter"))
    async with app.session_factory() as s:
        rows = list((await s.execute(sa.select(AlLog).where(AlLog.route.like(f"{P}/audit-changes%")))).scalars())
    assert [(r.route, r.http_status, r.user_name) for r in rows] == [(f"{P}/audit-changes/export.csv", 200, "Exporter")]
    assert rows[0].extra["export"] == {"list": "audit-changes", "query": {"search": "Alpha"}}
