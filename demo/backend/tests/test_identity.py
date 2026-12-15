"""The demo's people are database users now (P1.1): the header only says who, the grants say what — and a change made
on the identity screens counts on the very next request."""
import os

import sqlalchemy as sa

from uniops_base.identity import Role, RolePermission, User, UserRole

from demo_app.seed import seed

URL = os.environ["DEMO_DATABASE_URL"]  # the disposable *_test database (conftest refuses any other)


def as_(login: str) -> dict[str, str]:
    return {"X-Demo-User": login}


async def _id(demo, model, column, value) -> int:
    async with demo.session_factory() as s:
        return await s.scalar(sa.select(model.id).where(column == value))


async def test_me_is_the_seeded_grants(http, demo):
    r = await http.get("/me", headers=as_("ray"))
    assert r.status_code == 200 and r.json()["name"] == "Ray Reader" and r.json()["permissions"] == ["contacts.read"]
    r = await http.get("/me", headers=as_("ava"))
    assert r.json()["permissions"] == sorted(demo.permissions.keys())  # the admin holds every key: may grant any role
    assert (await http.get("/me", headers=as_("nia"))).json()["permissions"] == []


async def test_the_identity_screens_need_their_keys(http):
    for path in ("/identity/users", "/identity/roles", "/identity/permissions"):
        assert (await http.get(path, headers=as_("ray"))).status_code == 403, path
        assert (await http.get(path, headers=as_("ava"))).status_code == 200, path


async def test_revoking_a_role_counts_on_the_next_request(http, demo):
    assert (await http.get("/contacts", headers=as_("ray"))).status_code == 200
    ray = await _id(demo, User, User.login, "ray")
    gid = (await http.get(f"/identity/users/{ray}/roles", headers=as_("ava"))).json()["live"][0]["id"]
    assert (await http.post(f"/identity/users/{ray}/roles/{gid}/revoke", headers=as_("ava"))).status_code == 200
    assert (await http.get("/contacts", headers=as_("ray"))).status_code == 403


async def test_taking_a_key_from_a_role_counts_on_the_next_request(http, demo):
    reader = await _id(demo, Role, Role.key, "contacts_reader")
    r = await http.patch(f"/identity/roles/{reader}/permissions", json={"remove": ["contacts.read"]},
                         headers=as_("ava"))
    assert r.status_code == 200 and r.json()["keys"] == []
    assert (await http.get("/contacts", headers=as_("ray"))).status_code == 403
    r = await http.patch(f"/identity/roles/{reader}/permissions", json={"add": ["contacts.read"]}, headers=as_("ava"))
    assert (await http.get("/contacts", headers=as_("ray"))).status_code == 200


async def test_a_deactivated_person_is_refused_on_the_next_request(http, demo):
    assert (await http.get("/me", headers=as_("nia"))).status_code == 200
    nia = await _id(demo, User, User.login, "nia")
    assert (await http.post(f"/identity/users/{nia}/deactivate", headers=as_("ava"))).status_code == 200
    r = await http.get("/me", headers=as_("nia"))
    assert r.status_code == 401 and r.json()["error"]["code"] == "auth.user_inactive"


async def test_the_seed_run_again_takes_nothing_back(http, demo):
    ray = await _id(demo, User, User.login, "ray")
    gid = (await http.get(f"/identity/users/{ray}/roles", headers=as_("ava"))).json()["live"][0]["id"]
    await http.post(f"/identity/users/{ray}/roles/{gid}/revoke", headers=as_("ava"))
    assert await seed(URL) == 0  # contacts: already there
    async with demo.session_factory() as s:
        live = await s.scalar(sa.select(sa.func.count()).select_from(UserRole)
                              .where(UserRole.user_ref == ray, UserRole.revoked_at.is_(None)))
        assert live == 0  # a dev stack seeds on every start: the revoke stays
        assert await s.scalar(sa.select(sa.func.count()).select_from(RolePermission)
                              .where(RolePermission.revoked_at.is_(None))) == 9  # admin 8, contacts reader 1
    assert (await http.get("/contacts", headers=as_("ray"))).status_code == 403


async def test_a_new_person_gets_the_default_role(http, demo):
    r = await http.post("/identity/users", json={"login": "dee", "display_name": "Dee New"}, headers=as_("ava"))
    assert r.status_code == 201, r.text
    assert (await http.get("/me", headers=as_("dee"))).json()["permissions"] == ["contacts.read"]  # Contacts reader
    admin = await _id(demo, Role, Role.key, "admin")  # not default: not given
    roles = (await http.get(f"/identity/users/{r.json()['id']}/roles", headers=as_("ava"))).json()["live"]
    assert [g["role_id"] for g in roles] != [admin] and [g["role_key"] for g in roles] == ["contacts_reader"]
