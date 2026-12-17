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
