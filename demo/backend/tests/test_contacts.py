"""Contacts through the demo application: what each synthetic person may do, the audit, the list's meta and CSV."""
import pytest
import sqlalchemy as sa

from demo_app.db import AuditRecord


def as_(login: str) -> dict[str, str]:
    return {"X-Demo-User": login}


async def test_the_seed_is_there_and_written_by_system(http, demo):
    r = await http.get("/contacts?page_size=5", headers=as_("ava"))
    assert r.status_code == 200 and r.json()["total"] == 120 and len(r.json()["items"]) == 5
    async with demo.engine.connect() as c:
        who = (await c.execute(sa.select(AuditRecord.user_name, sa.func.count()).where(AuditRecord.entity == "contacts", AuditRecord.action == "create")
                               .group_by(AuditRecord.user_name))).all()
    assert who == [("SYSTEM", 120)]


async def test_a_manager_adds_and_changes_a_contact_and_the_change_is_audited_under_their_name(http, demo):
    r = await http.post("/contacts", json={"name": "Zed Zulu", "email": " Zed@Example.com "}, headers=as_("ava"))
    assert r.status_code == 201, r.text
    c = r.json()
    assert c["email"] == "zed@example.com" and c["created_by_name"] == "Ava Admin"
    r = await http.put(f"/contacts/{c['id']}?version={c['version']}", json={"city": "Toronto"}, headers=as_("ava"))
    assert r.status_code == 200 and r.json()["city"] == "Toronto"
    r = await http.get(f"/contacts/{c['id']}/audit", headers=as_("ava"))
    assert r.status_code == 200, r.text
    async with demo.engine.connect() as conn:
        rows = (await conn.execute(sa.select(AuditRecord.user_name, AuditRecord.action)
                                   .where(AuditRecord.entity_id == str(c["id"])).order_by(AuditRecord.id))).all()
    assert rows == [("Ava Admin", "create"), ("Ava Admin", "update")]


async def test_one_email_once(http):
    body = {"name": "A", "email": "dup@example.com"}
    assert (await http.post("/contacts", json=body, headers=as_("ava"))).status_code == 201
    r = await http.post("/contacts", json=body, headers=as_("ava"))
    assert r.status_code == 409 and r.json()["error"]["code"] == "contact.email_taken"


@pytest.mark.parametrize("bad", ["no-at-sign", "a@b", ""])
async def test_an_email_must_look_like_one(http, bad):
    r = await http.post("/contacts", json={"name": "A", "email": bad}, headers=as_("ava"))
    assert r.status_code == 422


async def test_a_reader_reads_but_does_not_write(http):
    assert (await http.get("/contacts", headers=as_("ray"))).status_code == 200
    r = await http.post("/contacts", json={"name": "A", "email": "a@example.com"}, headers=as_("ray"))
    assert r.status_code == 403 and r.json()["error"]["details"] == {"permission": "contacts.manage"}


async def test_a_person_with_no_grant_sees_nothing_and_no_person_is_401(http):
    for path in ("/contacts", "/contacts/1", "/contacts/export.csv", "/contacts/meta"):
        assert (await http.get(path, headers=as_("nia"))).status_code == 403, path
    assert (await http.get("/contacts", headers=as_("ava"))).status_code == 200
    assert (await http.get("/contacts", headers=as_("mallory"))).status_code == 401
    assert (await http.get("/contacts")).status_code == 401


async def test_the_list_meta_and_the_csv(http):
    m = (await http.get("/contacts/meta", headers=as_("ava"))).json()
    assert [f["name"] for f in m["fields"]][:4] == ["id", "name", "email", "phone"]
    m = (await http.get("/contacts/meta", headers=as_("ray"))).json()  # P1.4: the contacts reader's Phone is hidden
    assert [f["name"] for f in m["fields"]][:4] == ["id", "name", "email", "company"]
    r = await http.get("/contacts/export.csv", headers=as_("ava"))
    assert r.status_code == 200
    lines = r.content.decode("utf-8-sig").splitlines()
    # UX round 3 M2: "All fields" in labels, as "Visible columns", and a superset of them (Owner, Unit…); the row
    # version last, so a re-import checks it
    head = lines[0].split(",")
    assert head[:6] == ["Name", "Email", "Phone", "Company", "City", "Enabled"] and len(lines) == 121, head
    assert {"Owner", "Unit", "Status"} <= set(head) and "Owner name" not in head and head[-1] == "Row version (do not edit)", head
    assert "Id" not in head and "Version" not in head


async def test_the_whole_all_fields_file_imports_back_cleanly(http):
    """A round trip of the All-fields file: its read-only columns (Owner, Unit, Created…) are ignored, every row is
    unchanged, and nothing is refused."""
    body = (await http.get("/contacts/export.csv", headers=as_("ava"))).content
    r = await http.post("/contacts/import.csv", files={"file": ("c.csv", body, "text/csv")}, headers=as_("ava"))
    assert r.json()["ok"] is True, r.text[:500]
    assert {p["action"] for p in r.json()["rows"]} == {"unchanged"} and len(r.json()["rows"]) == 120


async def test_a_file_exported_with_labels_imports_back_and_is_checked_for_later_changes(http):
    lines = (await http.get("/contacts/export.csv", headers=as_("ava"))).content.decode("utf-8-sig").splitlines()
    body = "\n".join(lines[:2]).replace(lines[1].split(",")[0], "Renamed by import", 1).encode()
    r = await http.post("/contacts/import.csv", files={"file": ("c.csv", body, "text/csv")}, headers=as_("ava"))
    assert r.json()["ok"] is True and [p["action"] for p in r.json()["rows"]] == ["update"], r.text  # admit: fresh
    # someone changes that contact after the export: the same file is now stale (the version label maps back)
    email = lines[1].split(",")[1]
    one = next(c for c in (await http.get("/contacts", params={"search": email}, headers=as_("ava"))).json()["items"]
               if c["email"] == email)
    r = await http.put(f"/contacts/{one['id']}?version={one['version']}", json={"city": "Changed later"},
                       headers=as_("ava"))
    assert r.status_code == 200, r.text
    r = await http.post("/contacts/import.csv", files={"file": ("c.csv", body, "text/csv")}, headers=as_("ava"))
    assert r.json()["ok"] is False and r.json()["errors"][0]["code"] == "entity.stale", r.text   # deny: stale
    bad = b"Nickname,Email\nx,a@example.com\n"
    r = await http.post("/contacts/import.csv", files={"file": ("c.csv", bad, "text/csv")}, headers=as_("ava"))
    assert r.json()["ok"] is False and r.json()["errors"][0]["code"] == "csv.unknown_column"        # deny: not a label


async def test_an_import_s_errors_are_in_people_s_words(http):
    """UX round 4 H2: by the column's label, never pydantic's text or the regex."""
    bad = b"Name,Email\n,new.person@example.com\nAnn,not-an-email\n"
    r = await http.post("/contacts/import.csv", files={"file": ("c.csv", bad, "text/csv")}, headers=as_("ava"))
    said = [(e["row"], e["message"]) for e in r.json()["errors"]]
    assert r.json()["ok"] is False
    assert said == [(1, "Name is missing"), (2, "Email is not a valid address (name@company.com)")], said  # deny
    assert not any("Input should" in m or "pattern" in m for _, m in said)
    good = b"Name,Email\nNew Person,new.person@example.com\n"
    r = await http.post("/contacts/import.csv?dry_run=true", files={"file": ("c.csv", good, "text/csv")},
                        headers=as_("ava"))
    assert r.json()["ok"] is True and r.json()["errors"] == [], r.text                       # admit
