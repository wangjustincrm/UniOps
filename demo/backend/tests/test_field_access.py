"""Field access on the demo's contacts (P1.4 slice 1, docs/design/p1-4-field-access.md §8): the probes the coordinator
runs, each deny with its admit. The seed: the contacts reader's Phone hidden (Ray; Tom through North; every new user,
the reader being the Default role), the contacts editor's Email read-only (Eve), Fay Fields (the Field delegate: Phone
hidden, may set levels, grant roles and log in as others)."""
import sqlalchemy as sa

from uniops_base.actors import SYSTEM_ACTOR
from uniops_base.identity import Role, User
from uniops_base.identity.models import UserPermission

from demo_app.contacts.models import Contact

INTRANET = "10.10.1.5"  # placeholder (scripts/test.sh: NETWORK_ZONES=intranet=10.10.0.0/16)
T = "contacts.contact"


def as_(login: str) -> dict[str, str]:
    return {"X-Demo-User": login, "X-Demo-Client-IP": INTRANET}


def code(r) -> str:
    return r.json()["error"]["code"]


async def _items(http, login: str, **params) -> list[dict]:
    r = await http.get("/contacts", params={"page_size": 200, **params}, headers=as_(login))
    assert r.status_code == 200, r.text
    return r.json()["items"]


async def _user(demo, login: str) -> User:
    async with demo.session_factory() as s:
        return await s.scalar(sa.select(User).where(User.login == login))


async def _role(demo, key: str) -> int:
    async with demo.session_factory() as s:
        return await s.scalar(sa.select(Role.id).where(Role.key == key))


async def _direct(demo, login: str, key: str) -> None:
    async with demo.uow_factory(SYSTEM_ACTOR, reason="test") as uow:
        u = await uow.session.scalar(sa.select(User).where(User.login == login))
        uow.session.add(UserPermission(user_ref=u.id, permission_key=key))
        await uow.commit()


async def _rays_contact(http) -> dict:
    return next(c for c in await _items(http, "ray") if c["active"])


async def test_probe_1_ray_gets_no_phone_key_on_the_list_or_a_contact(http, demo):
    items = await _items(http, "ray")
    assert items and all("phone" not in c for c in items)                                 # deny
    one = (await http.get(f"/contacts/{items[0]['id']}", headers=as_("ray"))).json()
    assert "phone" not in one and one["email"]
    assert (await http.get(f"/contacts/{items[0]['id']}", headers=as_("ava"))).json()["phone"]  # admit


async def test_probe_2_ray_s_meta_has_no_phone(http, demo):
    names = [f["name"] for f in (await http.get("/contacts/meta", headers=as_("ray"))).json()["fields"]]
    assert "phone" not in names and "email" in names                                       # deny
    assert "phone" in [f["name"] for f in (await http.get("/contacts/meta", headers=as_("ava"))).json()["fields"]]


async def test_probe_3_filter_sort_group_on_phone_answer_as_a_made_up_field(http, demo):
    first = (await _items(http, "ava"))[0]
    async with demo.uow_factory(SYSTEM_ACTOR) as uow:  # record-pdf.md Q4: the list shows the phone masked; the stored one
        phone = await uow.session.scalar(sa.select(Contact.phone).where(Contact.id == first["id"]))
    for made_up, real in (({"filter": "nothing:eq:x"}, {"filter": f"phone:eq:{phone}"}),
                          ({"sort": "nothing"}, {"sort": "phone"}), ({"group": "nothing"}, {"group": "phone"})):
        a = await http.get("/contacts", params=made_up, headers=as_("ray"))
        b = await http.get("/contacts", params=real, headers=as_("ray"))
        assert b.status_code == 422 and code(b) == code(a)                                 # deny: the same answer
        assert b.json()["error"]["details"]["allowed"] == a.json()["error"]["details"]["allowed"]
        assert "phone" not in str(b.json()["error"]["details"]["allowed"])
    assert code(await http.get("/contacts", params={"filter": "phone:eq:x"}, headers=as_("ray"))) == \
        "query.unknown_field"
    r = await http.get("/contacts", params={"filter": f"phone:eq:{phone}"}, headers=as_("ava"))
    assert r.status_code == 200 and r.json()["total"] >= 1                                 # admit
    # record-pdf.md Q4: a sensitive field is never sorted, for anyone (Ava too); she sorts by another field
    r = await http.get("/contacts", params={"sort": "phone"}, headers=as_("ava"))
    assert r.status_code == 422 and code(r) == "query.unknown_field"
    assert (await http.get("/contacts", params={"sort": "city"}, headers=as_("ava"))).status_code == 200


async def test_probe_4_searching_a_phone_s_digits_finds_nothing_for_ray(http, demo):
    c = await _rays_contact(http)
    async with demo.uow_factory(SYSTEM_ACTOR) as uow:
        digits = (await uow.session.scalar(sa.select(Contact.phone).where(Contact.id == c["id"])))[-4:]
    ray = await _items(http, "ray", search=digits)
    assert c["id"] not in [i["id"] for i in ray]                                           # deny
    # record-pdf.md Q4: the phone is sensitive now, so the free search reads it for nobody (Ava neither); she finds
    # the contact by the whole number (a sensitive field takes whole-value filters only)
    assert c["id"] not in [i["id"] for i in await _items(http, "ava", search=digits)]
    async with demo.uow_factory(SYSTEM_ACTOR) as uow:
        whole = await uow.session.scalar(sa.select(Contact.phone).where(Contact.id == c["id"]))
    r = await http.get("/contacts", params={"filter": f"phone:eq:{whole}"}, headers=as_("ava"))
    assert c["id"] in [i["id"] for i in r.json()["items"]]                                 # admit


async def test_probe_5_ray_cannot_export_phone_and_his_export_has_none(http, demo):
    r = await http.get("/contacts/export.csv", params={"columns": "name,phone"}, headers=as_("ray"))
    assert r.status_code == 422 and code(r) == "export.unknown_column"                      # deny
    head = (await http.get("/contacts/export.csv", headers=as_("ray"))).content.decode("utf-8-sig").splitlines()[0]
    assert "Phone" not in head.split(",") and "Email" in head.split(",")
    head = (await http.get("/contacts/export.csv", headers=as_("ava"))).content.decode("utf-8-sig").splitlines()[0]
    assert "Phone" in head.split(",")                                                       # admit


async def test_probe_6_ray_s_history_withholds_a_phone_change(http, demo):
    c = await _rays_contact(http)
    full = (await http.get(f"/contacts/{c['id']}", headers=as_("ava"))).json()
    r = await http.put(f"/contacts/{c['id']}?version={full['version']}", json={"phone": "555-000-0001"},
                       headers=as_("ava"))
    assert r.status_code == 200, r.text
    ray = (await http.get(f"/contacts/{c['id']}/audit", headers=as_("ray"))).json()[0]
    assert ray["withheld"] == 1 and "phone" not in (ray["before"] or {}) and "phone" not in (ray["after"] or {})
    assert "555-000-0001" not in str(ray)                                                   # deny
    ava = (await http.get(f"/contacts/{c['id']}/audit", headers=as_("ava"))).json()[0]
    # admit: Ava sees the change, the number masked as everywhere (record-pdf.md Q4: whole only through the reveal)
    assert ava["withheld"] == 0 and ava["after"]["phone"] == "••• ••• 0001" and ava["before"]["phone"]


async def _access(http, role: int, login: str, level: str | None):
    version = (await http.get(f"/identity/roles/{role}/access", headers=as_("ava"))).json()["version"]
    change = [{"record_type": T, "field": "phone", "level": level}]
    return await http.patch(f"/identity/roles/{role}/access", headers=as_(login),
                            json={"reason": "probe 13", "base_version": version, "fields": change})


async def test_probe_13_fay_cannot_set_phone_editable_on_another_role(http, demo):
    lead = await _role(demo, "team_lead")
    r = await _access(http, lead, "fay", "editable")
    assert r.status_code == 403 and code(r) == "role_access.refused"                        # deny
    cell = r.json()["error"]["details"]["cells"][0]
    assert cell["code"] == "field_access.escalation" and cell["details"]["fields"] == [
        {"record_type": T, "field": "phone", "yours": "hidden"}]
    r = await _access(http, lead, "ava", "editable")
    assert r.status_code == 200, r.text                                                     # admit
    ent = next(e for m in r.json()["modules"] for e in m["entities"] if e["record_type"] == T)
    assert next(f for f in ent["fields"] if f["name"] == "phone")["level"] == "editable"


async def test_probe_14_fay_cannot_grant_the_contacts_editor(http, demo):
    nia, editor = (await _user(demo, "nia")).id, await _role(demo, "contacts_editor")
    r = await http.post(f"/identity/users/{nia}/roles", json={"role_id": editor}, headers=as_("fay"))
    assert r.status_code == 403 and code(r) == "user_role.field_escalation"                 # deny
    assert {"record_type": T, "field": "phone", "yours": "hidden"} in r.json()["error"]["details"]["fields"]
    r = await http.post(f"/identity/users/{nia}/roles", json={"role_id": editor}, headers=as_("ava"))
    assert r.status_code == 200, r.text                                                     # admit


async def test_probe_15_fay_cannot_log_in_as_someone_who_sees_phone(http, demo):
    await _direct(demo, "nia", "contacts.read")  # no rows (no rule), Phone at its default: visible
    nia, ray = (await _user(demo, "nia")).id, (await _user(demo, "ray")).id
    r = await http.post(f"/identity/users/{nia}/impersonate", json={"reason": "probe 15"}, headers=as_("fay"))
    assert r.status_code == 403 and code(r) == "impersonation.field_escalation"            # deny
    r = await http.post(f"/identity/users/{ray}/impersonate", json={"reason": "probe 15"}, headers=as_("fay"))
    assert r.status_code == 200, r.text                                                     # admit


async def test_probe_16_most_visible_wins_sam_keeps_phone_with_the_reader_too(http, demo):
    assert all("phone" in c for c in await _items(http, "sam"))
    sam, reader = (await _user(demo, "sam")).id, await _role(demo, "contacts_reader")
    r = await http.post(f"/identity/users/{sam}/roles", json={"role_id": reader}, headers=as_("ava"))
    assert r.status_code == 200, r.text
    items = await _items(http, "sam")
    assert items and all("phone" in c for c in items)                                       # the desk's default wins
    assert all("phone" not in c for c in await _items(http, "ray"))                         # Ray alone: still hidden


async def test_probe_19_a_write_key_does_not_edit_a_field_you_cannot_see(http, demo):
    await _direct(demo, "ray", "contacts.manage")
    c = await _rays_contact(http)
    r = await http.put(f"/contacts/{c['id']}?version={c['version']}", json={"phone": "555-000-0002"},
                       headers=as_("ray"))
    assert r.status_code == 403 and code(r) == "field_access.denied", r.text                # deny
    assert r.json()["error"]["details"]["field"] == "phone"
    r = await http.put(f"/contacts/{c['id']}?version={c['version']}", json={"phone": "555-000-0002"},
                       headers=as_("ava"))
    assert r.status_code == 200, r.text                                                     # admit


async def test_probe_20_a_new_user_gets_no_phone_key(http, demo):
    r = await http.post("/identity/users", json={"login": "neo", "display_name": "Neo New"}, headers=as_("ava"))
    assert r.status_code == 201, r.text
    neo = await _user(demo, "neo")
    async with demo.uow_factory(SYSTEM_ACTOR, reason="test") as uow:  # a contact of his own, so he sees one
        cid = await uow.session.scalar(sa.select(Contact.id).order_by(Contact.id).limit(1))
        await uow.session.execute(sa.update(Contact).where(Contact.id == cid).values(owner_id=neo.user_id))
        await uow.commit()
    one = await http.get(f"/contacts/{cid}", headers=as_("neo"))
    assert one.status_code == 200 and "phone" not in one.json()                              # deny: Default = reader
    names = [f["name"] for f in (await http.get("/contacts/meta", headers=as_("neo"))).json()["fields"]]
    assert "phone" not in names
    assert (await http.get(f"/contacts/{cid}", headers=as_("ava"))).json()["phone"]          # admit


# ── slice 2: probes 7–10, Eve's create ───────────────────────────────────────
EMAIL_RO = "You may see Email but not change it: Contacts editor gives Email read-only."


async def _eves_contact(http) -> dict:
    return next(c for c in await _items(http, "eve") if c["active"])


async def test_probe_7_eve_cannot_change_email_but_changes_the_name(http, demo):
    c = await _eves_contact(http)
    r = await http.put(f"/contacts/{c['id']}?version={c['version']}", json={"email": "new@example.com"},
                       headers=as_("eve"))
    assert r.status_code == 403 and code(r) == "field_access.denied"                        # deny
    assert r.json()["error"]["details"] == {"record_type": T, "field": "email", "level": "read_only",
                                            "reason": EMAIL_RO}
    r = await http.put(f"/contacts/{c['id']}?version={c['version']}", json={"name": "Renamed"}, headers=as_("eve"))
    assert r.status_code == 200, r.text                                                     # admit


async def test_probe_8_email_sent_unchanged_with_a_name_change_is_fine(http, demo):
    c = await _eves_contact(http)
    r = await http.put(f"/contacts/{c['id']}?version={c['version']}", json={"email": c["email"], "name": "Again"},
                       headers=as_("eve"))
    assert r.status_code == 200 and r.json()["name"] == "Again", r.text


async def test_probe_9_allowed_says_email_is_read_only_for_eve(http, demo):
    c = await _eves_contact(http)
    eve = (await http.get(f"/contacts/{c['id']}/allowed", headers=as_("eve"))).json()
    assert eve["fields"] == {"email": {"level": "read_only", "reason": EMAIL_RO}}             # deny
    assert "fields" not in (await http.get(f"/contacts/{c['id']}/allowed", headers=as_("ava"))).json()  # admit


async def test_probe_10_an_import_changing_an_email_is_a_row_error_naming_it(http, demo):
    c = await _eves_contact(http)
    body = f"email,name\n{c['email']},{c['name']}\n".encode()
    renamed = body.replace(c["name"].encode(), b"Imported name")
    r = await http.post("/contacts/import.csv", files={"file": ("c.csv", renamed, "text/csv")}, headers=as_("eve"))
    assert r.json()["ok"] is True                    # admit: her contact's email as its key, only the name changed
    # Email is the import's key, so a row with another email is a new contact: setting an email she may not set
    new = b"email,name\nfresh@example.com,Fresh\n"
    r = await http.post("/contacts/import.csv", files={"file": ("c.csv", new, "text/csv")}, headers=as_("eve"))
    err = r.json()["errors"][0]
    assert r.json()["ok"] is False and err["code"] == "field_access.denied" and err["column"] == "email"   # deny
    assert err["message"] == EMAIL_RO                 # UX round 3 M1: the role-naming reason, as the write refusal
    r = await http.post("/contacts/import.csv", files={"file": ("c.csv", new, "text/csv")}, headers=as_("ava"))
    assert r.json()["ok"] is True                                                           # admit


async def test_eve_is_told_why_she_cannot_create_a_contact(http, demo):
    eve = (await http.get("/contacts/meta", headers=as_("eve"))).json()["capabilities"]["create"]
    assert eve == {"allowed": False, "reason": "You cannot create a contact: Email is required, and you may not set it "
                                               "(Contacts editor gives Email read-only)."}  # deny
    r = await http.post("/contacts", json={"name": "N", "email": "n@example.com"}, headers=as_("eve"))
    assert r.status_code == 403 and code(r) == "field_access.denied"
    assert (await http.get("/contacts/meta", headers=as_("ava"))).json()["capabilities"]["create"]["allowed"] is True


# ── slice 3: the explainer's values (§4.7), conditions on hidden fields (§4.9), probes 17–18 ───────────────────────
TORONTO = {"field": "city", "op": "eq", "value": "Toronto"}


async def _set_level(http, demo, role: str, name: str, level: str | None):
    rid = await _role(demo, role)
    version = (await http.get(f"/identity/roles/{rid}/access", headers=as_("ava"))).json()["version"]
    # Ivy: the Field delegate role carries Login-as, which only she holds besides Fay (R3)
    r = await http.patch(f"/identity/roles/{rid}/access", headers=as_("ivy"), json={
        "reason": "test", "base_version": version, "fields": [{"record_type": T, "field": name, "level": level}]})
    assert r.status_code == 200, r.text


async def test_probe_17_the_explainer_shows_values_only_where_the_asker_sees_them(http, demo):
    lead = await _role(demo, "team_lead")
    r = await http.put(f"/identity/roles/{lead}/data-rules/{T}/read", headers=as_("ava"),
                       json={"mode": "conditions", "condition": TORONTO, "reason": "test"})
    assert r.status_code == 200, r.text
    await _set_level(http, demo, "field_delegate", "city", "hidden")
    async with demo.uow_factory(SYSTEM_ACTOR) as uow:
        cid, city = (await uow.session.execute(sa.select(Contact.id, Contact.city).where(
            Contact.city != "Toronto").order_by(Contact.id).limit(1))).one()
    body = {"user_id": (await _user(demo, "max")).id, "record_type": T, "record_id": cid}
    assert (await http.post("/identity/data-rules/explain", json=body, headers=as_("ray"))).status_code == 403  # P1.2
    fay = await http.post("/identity/data-rules/explain", json=body, headers=as_("fay"))
    assert fay.status_code == 200, fay.text
    assert "a value you cannot see" in str(fay.json()) and f'"{city}"' not in str(fay.json())   # deny
    ava = (await http.post("/identity/data-rules/explain", json=body, headers=as_("ava"))).json()
    assert f'is "{city}"' in str(ava) and "a value you cannot see" not in str(ava)                 # admit


async def test_a_condition_on_a_field_hidden_for_you_is_not_offered_nor_stored(http, demo):
    await _set_level(http, demo, "field_delegate", "city", "hidden")
    types = (await http.get("/identity/data-rules/types", headers=as_("fay"))).json()
    names = [f["name"] for t in types if t["key"] == T for f in t["fields"]]
    assert "city" not in names and "owner_id" in names                                          # deny: not offered
    ava = [f["name"] for t in (await http.get("/identity/data-rules/types", headers=as_("ava"))).json()
           if t["key"] == T for f in t["fields"]]
    assert "city" in ava                                                                        # admit
    lead = await _role(demo, "team_lead")
    cell = {"mode": "conditions", "condition": TORONTO, "reason": "test"}
    r = await http.put(f"/identity/roles/{lead}/data-rules/{T}/read", json=cell, headers=as_("fay"))
    assert r.status_code == 422 and code(r) == "data_rule.invalid" and "a field you cannot see" in r.text  # deny
    r = await http.post("/identity/data-rules/preview", headers=as_("fay"), json={
        "owner": "role", "owner_id": lead, "record_type": T, "mode": "conditions", "condition": TORONTO})
    assert r.status_code == 422 and "a field you cannot see" in r.text                          # nor a count
    r = await http.put(f"/identity/roles/{lead}/data-rules/{T}/read", json=cell, headers=as_("ava"))
    assert r.status_code == 200, r.text                                                         # admit


async def test_why_cant_ray_see_phone(http, demo):
    c = await _rays_contact(http)
    body = {"user_id": (await _user(demo, "ray")).id, "record_type": T, "record_id": c["id"], "field": "phone"}
    f = (await http.post("/identity/data-rules/explain", json=body, headers=as_("ava"))).json()["field"]
    assert f["level"] == "hidden" and f["summary"] == "Ray Reader does not see Phone."
    assert f["sources"] == [{"name": "Contacts reader", "key": "read", "level": "hidden", "words": "Hidden",
                             "counts_here": True, "role_zone": None}]
    body["field"] = "email"  # the View key alone: the words agree with Read-only (no "Editable")
    f = (await http.post("/identity/data-rules/explain", json=body, headers=as_("ava"))).json()["field"]
    assert f["level"] == "read_only"
    assert [s["words"] for s in f["sources"]] == ["Visible; no Edit key, so read-only"]
    body["field"] = "phone"
    body["user_id"] = (await _user(demo, "ava")).id
    f = (await http.post("/identity/data-rules/explain", json=body, headers=as_("ava"))).json()["field"]
    assert f["level"] == "editable"


async def test_probe_18_the_role_and_the_person_say_phone_is_hidden_and_where_from(http, demo):
    reader = await _role(demo, "contacts_reader")
    read = (await http.get(f"/identity/roles/{reader}/access", headers=as_("ava"))).json()
    ent = next(e for m in read["modules"] for e in m["entities"] if e["record_type"] == T)
    assert {f["name"]: f["level"] for f in ent["fields"]}["phone"] == "hidden"
    ray = (await http.get(f"/identity/users/{(await _user(demo, 'ray')).id}/access", headers=as_("ava"))).json()
    ent = next(e for m in ray["modules"] for e in m["entities"] if e["record_type"] == T)
    phone = next(f for f in ent["fields"] if f["name"] == "phone")
    assert phone["level"] == "hidden" and phone["sources"][0]["role_label"] == "Contacts reader"
    email = next(f for f in ent["fields"] if f["name"] == "email")
    assert email["level"] == "read_only" and [s["words"] for s in email["sources"]] == [
        "Visible; no Edit key, so read-only"]


async def test_search_looks_in_city_and_the_owner_s_name_and_meta_names_what_it_searches(http):
    """UX round 4 H1: the search box looks where its hint says: City and the owner's name too (Phone stays hidden from
    Ray, so not searched); the list's meta names those fields, by the list's own labels."""
    every = await _items(http, "ray")
    halifax = await _items(http, "ray", search="halifax")
    assert halifax and {i["city"] for i in halifax} == {"Halifax"}                          # admit: City is searched
    assert len(halifax) == len([i for i in every if i["city"] == "Halifax"])
    toms = await _items(http, "ray", search="tom toron")
    assert toms and all(i["owner_name"] == "Tom Toronto" for i in toms)                     # admit: the owner's name
    assert len(toms) == len([i for i in every if i["owner_name"] == "Tom Toronto"])
    assert len(await _items(http, "ray", search="example.com")) == len(every)               # a part of Email
    assert await _items(http, "ray", search="nobody-by-this-name") == []                    # deny
    meta = (await http.get("/contacts/meta", headers=as_("ray"))).json()
    assert meta["search_fields"] == ["name", "email", "company", "city", "owner_name"]     # deny: no Phone for Ray
    assert meta["search_whole"] == []
    label = {f["name"]: f["label"] for f in meta["fields"]}
    assert label["owner_name"] == "Owner" and label["org_unit_name"] == "Unit"
    ava = (await http.get("/contacts/meta", headers=as_("ava"))).json()
    assert "phone" in ava["search_fields"]                                                  # admit: Ava sees Phone
