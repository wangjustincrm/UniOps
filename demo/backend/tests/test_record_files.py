"""Record files in the demo (docs/design/record-files.md §8): contacts take a person's files. Ray sees only the files of
the contacts he sees (404 otherwise); a reader cannot change them; the Contacts manager uploads, replaces and removes;
the editor's Edit rule (enabled contacts only) holds for files too; each §6.5 refusal beside its admission; each
download one audit-log action; Health says no virus scanner is set; the migration's downgrade refuses while a file is
there. Each refusal has its admission beside it."""
from __future__ import annotations

import os

import pytest
import sqlalchemy as sa

from uniops_base.actors import SYSTEM_ACTOR

from demo_app.contacts.models import Contact, ContactFile
from demo_app.db import DemoAuditLog, DemoAuditLogAction

INTRANET = "10.10.1.5"  # placeholder (scripts/test.sh: NETWORK_ZONES=intranet=10.10.0.0/16)
PDF = b"%PDF-1.4\n1 0 obj << >> endobj\ntrailer << >>\n%%EOF\n"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24


def as_(login: str) -> dict[str, str]:
    return {"X-Demo-User": login, "X-Demo-Client-IP": INTRANET}


def code(r) -> str:
    return r.json()["error"]["code"]


async def ids(http, login: str) -> set[int]:
    r = await http.get("/contacts?page_size=200", headers=as_(login))
    assert r.status_code == 200, r.text
    return {c["id"] for c in r.json()["items"]}


async def upload(http, login: str, cid: int, name: str, data: bytes):
    return await http.post(f"/contacts/{cid}/files", files={"file": (name, data, "application/octet-stream")},
                           headers=as_(login))


async def test_ray_sees_the_files_of_his_contacts_only_and_may_not_add_any(http):
    rays = await ids(http, "ray")
    other = min((await ids(http, "ava")) - rays)
    mine = min(rays)
    for cid, name in ((other, "other.pdf"), (mine, "mine.pdf")):
        assert (await upload(http, "cam", cid, name, PDF + name.encode())).status_code == 201
    hidden = (await http.get(f"/contacts/{other}/files", headers=as_("cam"))).json()[0]["id"]
    for url in (f"/contacts/{other}/files", f"/contacts/{other}/files/{hidden}/content"):
        r = await http.get(url, headers=as_("ray"))
        assert r.status_code == 404 and code(r) == "entity.not_found" and b"%PDF" not in r.content
    r = await http.get(f"/contacts/{mine}/files", headers=as_("ray"))     # admit: his own contact's
    assert [f["name"] for f in r.json()] == ["mine.pdf"]
    r = await upload(http, "ray", mine, "x.pdf", PDF + b"x")              # a reader: no change
    assert r.status_code == 403 and code(r) == "auth.forbidden"
    meta = (await http.get("/contacts/meta", headers=as_("ray"))).json()["capabilities"]["attachments"]
    assert meta["allowed"] is False and meta["download"] is True and meta["max_bytes"] == 20 * 1024 * 1024


async def test_the_contacts_manager_uploads_replaces_and_removes(http, demo):
    cid = min(await ids(http, "cam"))
    r = await upload(http, "cam", cid, "v1.pdf", PDF)
    assert r.status_code == 201, r.text
    old = r.json()["id"]
    r = await http.post(f"/contacts/{cid}/files/{old}/replace", files={"file": ("v2.png", PNG)},
                        data={"reason": "the signed copy"}, headers=as_("cam"))
    assert r.status_code == 200, r.text
    new = r.json()["id"]
    assert [f["id"] for f in (await http.get(f"/contacts/{cid}/files", headers=as_("cam"))).json()] == [new]
    r = await http.post(f"/contacts/{cid}/files/{new}/remove", json={"reason": "wrong contact"}, headers=as_("cam"))
    assert r.status_code == 200, r.text
    assert (await http.get(f"/contacts/{cid}/files", headers=as_("cam"))).json() == []
    for login in ("cam", "ava"):                                         # nobody downloads a removed file in v1
        assert (await http.get(f"/contacts/{cid}/files/{new}/content", headers=as_(login))).status_code == 404
    reasons = [e["reason"] for e in (await http.get(f"/contacts/{cid}/audit", headers=as_("cam"))).json()][:3]
    assert reasons == [f"file removed: v2.png ({len(PNG)} bytes) — wrong contact",
                       f"file replaced: v1.pdf by v2.png ({len(PNG)} bytes) — the signed copy",
                       f"file replaced: v1.pdf by v2.png ({len(PNG)} bytes) — the signed copy"]
    async with demo.uow_factory(SYSTEM_ACTOR) as uow:
        rows = (await uow.session.execute(sa.select(ContactFile.id, ContactFile.record_type, ContactFile.replaced_by_id)
                                          .order_by(ContactFile.id))).all()
    assert rows == [(old, "contacts.contact", new), (new, "contacts.contact", None)]


async def test_the_editors_edit_rule_holds_for_files_a_disabled_contact_takes_none(http, demo):
    cid = min(await ids(http, "eve"))
    async with demo.uow_factory(SYSTEM_ACTOR, reason="test") as uow:
        (await uow.session.get(Contact, cid)).active = False
        await uow.commit()
    r = await upload(http, "eve", cid, "a.pdf", PDF)
    assert r.status_code == 403 and code(r) == "record_file.not_allowed", r.text
    allowed = (await http.get(f"/contacts/{cid}/allowed", headers=as_("eve"))).json()
    assert allowed["files"]["allowed"] is False and allowed["files"]["reason"] == r.json()["error"]["message"]
    enabled = min((await ids(http, "eve")) - {cid})
    assert (await upload(http, "eve", enabled, "a.pdf", PDF)).status_code == 201   # admit: an enabled one


async def test_each_refusal_beside_an_admission_and_one_audit_action_per_download(http, demo):
    cid = min(await ids(http, "cam"))
    for name, data, status, c in (("setup.pdf", b"MZ\x90\x00" + b"\x00" * 60, 422, "record_file.type"),
                                  ("page.txt", b"<html><script>x</script>", 422, "record_file.markup"),
                                  ("photo.pdf", PNG, 422, "record_file.mismatch"),
                                  ("empty.pdf", b"", 422, "record_file.empty")):
        r = await upload(http, "cam", cid, name, data)
        assert (r.status_code, code(r)) == (status, c), (name, r.text)
    r = await upload(http, "cam", cid, "notes.pdf", PDF)
    assert r.status_code == 201
    fid = r.json()["id"]
    r = await upload(http, "cam", cid, "again.pdf", PDF)
    assert (r.status_code, code(r)) == (409, "record_file.already")
    for _ in range(2):
        r = await http.get(f"/contacts/{cid}/files/{fid}/content", headers=as_("cam"))
        assert r.status_code == 200 and r.content == PDF
        assert r.headers["content-disposition"] == 'attachment; filename="notes.pdf"'
        assert r.headers["content-security-policy"] == "default-src 'none'; sandbox"
    async with demo.uow_factory(SYSTEM_ACTOR) as uow:
        got = (await uow.session.execute(sa.select(DemoAuditLog.user_name, DemoAuditLog.extra)
                                         .join(DemoAuditLogAction, DemoAuditLogAction.audit_log_id == DemoAuditLog.id)
                                         .where(DemoAuditLogAction.method_name == "file_download"))).all()
    assert len(got) == 2 and got[0][0] == "Cam Contacts"
    assert got[0][1]["record_file"] == {"record_type": "contacts.contact", "id": cid, "file_id": fid,
                                        "name": "notes.pdf", "size": len(PDF)}


async def test_health_warns_while_no_virus_scanner_is_set(http):
    body = (await http.get("/system/health", headers=as_("ava"))).json()
    check = next(c for c in body["checks"] if c["key"] == "record_files")
    assert (check["result"], check["detail"]) == ("WARNING",
                                                  "no virus scanner is set: uploaded files are not scanned")
    assert body["result"] in ("WARNING", "FAILED")  # never "Every check passed" while uploads go unscanned


async def test_the_migrations_downgrade_refuses_while_a_file_is_there(http):
    from uniops_base.migrations import runner
    from demo_app.migrations import DEMO
    url = os.environ["DEMO_DATABASE_URL"]
    runner.downgrade(url, DEMO, "demo05_files")  # admit: no file yet
    db = sa.create_engine(runner.sync_url(url))
    try:
        with db.connect() as c:
            assert c.execute(sa.text("SELECT to_regclass('demo_record_files')")).scalar() is None
        runner.migrate(url, (DEMO,))
        cid = min(await ids(http, "cam"))
        assert (await upload(http, "cam", cid, "a.pdf", PDF)).status_code == 201
        with pytest.raises(Exception, match="nothing was changed: rows in demo_record_files"):
            runner.downgrade(url, DEMO, "demo05_files")  # deny
        with db.connect() as c:
            assert c.execute(sa.text("SELECT version_num FROM alembic_version_demo")).scalar() == runner.head(DEMO)
    finally:
        db.dispose()
