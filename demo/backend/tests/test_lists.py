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
