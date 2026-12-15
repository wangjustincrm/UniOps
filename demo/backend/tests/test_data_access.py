"""Data access on the demo's contacts (P1.2 slice 1): contacts opted in, the seeded rules, and a Read cell changed on
the role's Data access tab changing what Ray and Tom see — the numbers the probe pointers give.

The seed (demo_app/seed.py): contact i (by id) is owned by ray / tom / ava / nobody ×3 (i mod 6) and filed to East /
Toronto / North / nowhere ×2 (i mod 5). Contacts reader: "own rows, or my unit and below"; North's cell: "filed to the
unit that gives the role, or below". Ray holds the reader himself and is in East; Tom gets it through North (he is in
Toronto, below it)."""
import os

import sqlalchemy as sa

from uniops_base.identity import DataRule, OrgUnit, Role

INTRANET = "10.10.1.5"  # placeholder (scripts/test.sh: NETWORK_ZONES=intranet=10.10.0.0/16)
T = "contacts.contact"


def as_(login: str) -> dict[str, str]:
    return {"X-Demo-User": login, "X-Demo-Client-IP": INTRANET}


async def total(http, login: str) -> int:
    r = await http.get("/contacts?page_size=1", headers=as_(login))
    assert r.status_code == 200, r.text
    count = (await http.get("/contacts/count", headers=as_(login))).json()["total"]
    assert count == r.json()["total"]
    return count


async def _id(demo, model, column, value) -> int:
    async with demo.session_factory() as s:
        return await s.scalar(sa.select(model.id).where(column == value))


async def test_the_seeded_rules_give_each_person_their_contacts(http, demo):
    assert await total(http, "ava") == 120   # Administrator: All
    assert await total(http, "ivy") == 120
    assert await total(http, "ray") == 40    # his own 20, East's 24, 4 of them both
    assert await total(http, "tom") == 60    # his own 20, Toronto's and North's 48, 8 of them both
    assert (await http.get("/contacts", headers=as_("nia"))).status_code == 403  # no key at all
    page = (await http.get("/contacts?page_size=200", headers=as_("ray"))).json()["items"]
    assert all(c["owner_name"] == "Ray Reader" or c["org_unit_name"] == "East" for c in page)


async def test_a_contact_ray_may_not_see_is_the_same_404_as_a_missing_one_everywhere(http, demo):
    mine = {c["id"] for c in (await http.get("/contacts?page_size=200", headers=as_("ray"))).json()["items"]}
    hidden = next(i for i in range(1, 121) if i not in mine)
    for path in (f"/contacts/{hidden}", f"/contacts/{hidden}/audit"):
        r, missing = await http.get(path, headers=as_("ray")), await http.get("/contacts/99999", headers=as_("ray"))
        assert r.status_code == missing.status_code == 404, path
    assert (await http.get(f"/contacts/{hidden}", headers=as_("ava"))).status_code == 200
    export = (await http.get("/contacts/export.csv", headers=as_("ray"))).content.decode("utf-8-sig").splitlines()
    assert len(export) == 1 + 40
    name = (await http.get(f"/contacts/{hidden}", headers=as_("ava"))).json()["name"]
    found = (await http.get("/contacts", params={"q": name, "page_size": 200}, headers=as_("ray"))).json()["items"]
    assert hidden not in {c["id"] for c in found}


async def test_editing_the_contacts_reader_read_cell_changes_what_ray_and_tom_see(http, demo):
    reader = await _id(demo, Role, Role.key, "contacts_reader")
    cells = (await http.get(f"/identity/roles/{reader}/data-rules", headers=as_("ava"))).json()
    cell = next(c for c in cells["cells"] if c["record_type"] == T)
    assert cell["gives_key"] and [b["mode"] for b in cell["blocks"]] == ["conditions"]
    url = f"/identity/roles/{reader}/data-rules/{T}/read"
    r = await http.put(url, json={"mode": "all", "reason": "demo: everything"}, headers=as_("ava"))
    assert r.status_code == 200, r.text
    assert (await total(http, "ray"), await total(http, "tom")) == (120, 120)
    r = await http.put(url, json={"mode": "none", "reason": "demo: nothing"}, headers=as_("ava"))
    assert r.status_code == 200
    assert (await total(http, "ray"), await total(http, "tom")) == (0, 48)  # Tom keeps North's cell
    toronto = {"field": "city", "op": "eq", "value": "Toronto"}
    r = await http.put(url, json={"mode": "conditions", "condition": toronto, "reason": "demo: Toronto"},
                       headers=as_("ava"))
    assert r.status_code == 200
    ray_cities = {c["city"] for c in (await http.get("/contacts?page_size=200", headers=as_("ray"))).json()["items"]}
    assert ray_cities == {"Toronto"}
    preview = await http.post("/identity/data-rules/preview", headers=as_("ava"), json={
        "owner": "role", "owner_id": reader, "record_type": T, "mode": "conditions", "condition": toronto})
    assert preview.json()["of"] == 120 and preview.json()["rows"] == await total(http, "ray")


async def test_north_s_cell_and_the_seed_run_again_change_nothing(http, demo):
    from demo_app.main import build  # noqa: F401 — the app is built by the fixture
    from demo_app.seed import seed
    URL = os.environ["DEMO_DATABASE_URL"]
    north = await _id(demo, OrgUnit, OrgUnit.code, "NORTH")
    cells = (await http.get(f"/identity/org-units/{north}/data-rules", headers=as_("ava"))).json()
    assert [b["condition"] for c in cells["cells"] for b in c["blocks"]] == [
        {"field": "org_unit_id", "op": "under", "value": {"var": "source.org_unit"}}]
    assert await seed(URL) == 0
    async with demo.session_factory() as s:
        live = await s.scalar(sa.select(sa.func.count()).select_from(DataRule).where(DataRule.revoked_at.is_(None)))
    assert live == 3  # Administrator All, the reader's, North's (the impersonator gives no contacts.read)
    assert await total(http, "ray") == 40


async def test_the_role_matrix_shows_contacts_and_its_one_save_changes_what_ray_sees(http, demo):
    """The role screen's matrix (role-management-ux.md) over the demo: the Contacts module's entities with their keys,
    the reader's View rows, and one save (a reason, the version) that changes Ray's contacts like the old cell did."""
    reader = await _id(demo, Role, Role.key, "contacts_reader")
    r = await http.get(f"/identity/roles/{reader}/access", headers=as_("ava"))
    assert r.status_code == 200, r.text
    data = r.json()
    contacts = next(m for m in data["modules"] if m["name"] == "contacts")
    ents = {e["record_type"]: e for e in contacts["entities"]}
    assert set(ents) >= {"contacts.contact", "contacts.company"}
    contact = ents[T]
    assert contact["cells"]["view"]["given"] and not contact["cells"]["edit"]["given"]
    assert contact["cells"]["edit"]["shared_with"] == ["create", "delete"]  # "Add and change contacts": one key
    assert contact["scope"]["mode"] == "conditions" and ents["contacts.company"]["scope"] is None  # not opted in
    assert data["modules"][-1]["system"] is True
    body = {"reason": "demo: everything", "base_version": data["version"],
            "scopes": [{"record_type": T, "mode": "all"}]}
    assert (await http.patch(f"/identity/roles/{reader}/access", json=body, headers=as_("ray"))).status_code == 403
    r = await http.patch(f"/identity/roles/{reader}/access", json=body, headers=as_("ava"))
    assert r.status_code == 200, r.text
    assert await total(http, "ray") == 120
    assert (await http.patch(f"/identity/roles/{reader}/access", json=body, headers=as_("ava"))).status_code == 409
