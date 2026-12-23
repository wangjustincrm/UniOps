"""Saved views and table settings on the demo's Contacts list (demo_app/lists.py): a person's own views; the table
settings readable with the list's key, changed with contacts.manage, and carried by the list's /meta."""
from __future__ import annotations

INTRANET = "10.10.1.5"  # placeholder (scripts/test.sh: NETWORK_ZONES=intranet=10.10.0.0/16)
DOC = {"schema": 1, "live": {"in_progress": [{"field": "active", "op": "eq", "value": "false"}], "every_seconds": 10,
                             "stop_after_quiet_minutes": 3}}


def as_(login: str) -> dict[str, str]:
    return {"X-Demo-User": login, "X-Demo-Client-IP": INTRANET}


async def test_a_person_keeps_their_own_views_of_contacts(http):
    state = {"version": 1, "filters": [{"field": "active", "op": "eq", "value": "true"}]}
    r = await http.post("/views", json={"resource": "contacts", "name": "Mine", "state": state}, headers=as_("ray"))
    assert r.status_code == 201, r.text  # admit: a contacts reader
    assert [v["name"] for v in (await http.get("/views?resource=contacts", headers=as_("ray"))).json()] == ["Mine"]
    assert (await http.get("/views?resource=contacts", headers=as_("eve"))).json() == []  # not someone else's
    assert (await http.get("/views?resource=contacts", headers=as_("nia"))).status_code == 403  # deny: no list


async def test_table_settings_read_with_the_list_and_changed_with_manage(http):
    assert (await http.get("/table-settings?resource=contacts", headers=as_("nia"))).status_code == 403  # deny
    got = await http.get("/table-settings?resource=contacts", headers=as_("ray"))
    assert got.status_code == 200 and got.json()["saved"] is None  # admit: reading
    names = {c["name"] for c in got.json()["candidates"]}
    assert "active" in names and not names & {"phone", "email", "company", "city"}  # never a field under field access
    assert (await http.put("/table-settings?resource=contacts", json={"doc": DOC},
                           headers=as_("ray"))).status_code == 403  # deny: a reader does not change them
    meta = (await http.get("/contacts/meta", headers=as_("ray"))).json()
    assert meta["capabilities"]["table_settings"] == {"allowed": False} and meta["table_settings"]["live"] is None
    r = await http.put("/table-settings?resource=contacts", json={"doc": DOC}, headers=as_("eve"))
    assert r.status_code == 200, r.text  # admit: contacts.manage
    meta = (await http.get("/contacts/meta", headers=as_("eve"))).json()
    assert meta["capabilities"]["table_settings"] == {"allowed": True}
    assert meta["table_settings"]["live"]["in_progress"][0]["value"] == "false"  # as text: the web compares as text
    assert meta["table_settings"]["live"]["every_seconds"] == 10  # everyone's list now follows it
    assert (await http.get("/contacts/meta", headers=as_("ray"))).json()["table_settings"] == meta["table_settings"]


# ── contacts per unit (the Home chart: demo_app/lists.py ContactsByUnit) ─────────────────────────────────────────────
R = "/rollups/contacts-by-unit"


async def counted(http, login: str, **params) -> tuple[dict, int]:
    r = await http.get(R, params=params, headers=as_(login))
    assert r.status_code == 200, r.text
    listed = (await http.get("/contacts/count", headers=as_(login))).json()["total"]
    return r.json(), listed


async def test_a_person_counts_only_the_contacts_they_could_open(http):
    ava, ava_listed = await counted(http, "ava")                                      # admit: everyone's contacts
    assert ava["total"]["count"] + ava["unfiled"]["count"] == ava_listed == 120
    ray, ray_listed = await counted(http, "ray")                                      # deny: his rules, not Ava's
    assert ray["total"]["count"] + ray["unfiled"]["count"] == ray_listed == 40
    by = lambda out: {r["name"]: r["count"] for r in out["rows"]}  # noqa: E731
    assert by(ray)["East"] == by(ava)["East"] == 24 and by(ray).get("North", 0) < by(ava)["North"]
    for row in ray["rows"]:                                                            # active + not = the count
        assert sum(s["count"] for s in row["split"]) == row["count"]
    tom, tom_listed = await counted(http, "tom")
    assert tom["total"]["count"] + tom["unfiled"]["count"] == tom_listed == 60
    assert (await http.get(R, headers=as_("nia"))).status_code == 403                 # deny: no contacts key


async def test_units_are_named_to_a_reader_of_units_or_where_their_contacts_are(http):
    ava, _ = await counted(http, "ava")
    assert ava["every_node"] is True and all("count" in r for r in ava["rows"])
    ray, _ = await counted(http, "ray")                                                # no identity.org_units.read
    assert ray["every_node"] is False and all(r["count"] > 0 for r in ray["rows"])
    north = next(r for r in ava["rows"] if r["name"] == "North")
    down, _ = await counted(http, "ava", parent=north["id"])                           # one level down: Toronto
    assert [r["name"] for r in down["rows"]] == ["Toronto"]
    assert down["here"]["count"] + down["rows"][0]["count"] == north["count"] and down["here"]["count"] > 0  # at North itself
    assert down["total"]["count"] == north["count"]


async def _page(http, login: str, **params):
    r = await http.get("/contacts", params={"page_size": 200, **params}, headers=as_(login))
    assert r.status_code == 200, r.text
    return r.json()


async def test_a_grouped_list_reads_one_group_s_rows_within_the_person_s_own_rows(http):
    """A grouped list pages its groups, each group its own rows (`within`): every key `groups` gives Ray, sent back,
    selects exactly its count — a status, a bool, a company and a city, the empty one too — and only his rows."""
    import json
    for group in ("status", "-active", "company", "city", "active,company"):
        page = await _page(http, "ray", group=group, page_size=1)
        assert page["groups"], group
        for g in page["groups"]:
            inside = await _page(http, "ray", group=group, within=json.dumps(g["key"]))
            assert inside["total"] == g["count"] == len(inside["items"]), (group, g["key"])
            assert "groups" not in inside or inside["groups"] in (None, [])
    mine = {tuple(g["key"]) for g in (await _page(http, "ray", group="company,city"))["groups"]}
    theirs = [g for g in (await _page(http, "ava", group="company,city"))["groups"] if tuple(g["key"]) not in mine]
    assert theirs  # the case is real: Ava sees a company in a city Ray does not
    outside = await _page(http, "ray", group="company,city", within=json.dumps(theirs[0]["key"]))
    assert outside["total"] == 0 and outside["items"] == []                       # deny: outside his data rules
    whole = await http.get("/contacts/export.csv", params={"group": "company,city",
                                                           "within": json.dumps(list(sorted(mine, key=str)[0]))},
                           headers=as_("ray"))
    assert len(whole.content.decode("utf-8-sig").splitlines()) == 1 + 40         # export: still the whole list


async def test_within_on_a_field_hidden_from_the_person_is_refused_like_its_group(http, demo):
    import json
    import sqlalchemy as sa
    from uniops_base.identity import Role
    async with demo.session_factory() as s:
        rid = await s.scalar(sa.select(Role.id).where(Role.key == "field_delegate"))
    assert (await _page(http, "fay", group="city", within=json.dumps(["Toronto"])))["total"] >= 0  # admit: visible
    version = (await http.get(f"/identity/roles/{rid}/access", headers=as_("ava"))).json()["version"]
    r = await http.patch(f"/identity/roles/{rid}/access", headers=as_("ivy"), json={  # as test_field_access._set_level
        "reason": "test", "base_version": version,
        "fields": [{"record_type": "contacts.contact", "field": "city", "level": "hidden"}]})
    assert r.status_code == 200, r.text
    r = await http.get("/contacts", params={"group": "city", "within": json.dumps(["Toronto"])}, headers=as_("fay"))
    assert r.status_code == 422 and r.json()["error"]["code"] == "query.not_groupable", r.text   # deny
    r = await http.get("/contacts", params={"group": "status", "within": '["x", "y"]'}, headers=as_("fay"))
    assert r.status_code == 422 and r.json()["error"]["code"] == "query.bad_within"
