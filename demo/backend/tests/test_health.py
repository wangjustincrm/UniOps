"""Health on the demo (phase 2 gap 11): the administrator reads it; the Auditor and a reader are refused; this app has
no outbox, and the page says so without counting it; its scheduled jobs, connections and files are counted; the seed
gives the key once and never again to a role it was taken from on the screens."""
import os

import sqlalchemy as sa

from uniops_base.identity import Role, RolePermission
from uniops_base.actors import SYSTEM_ACTOR
from demo_app.seed import seed

URL = os.environ["DEMO_DATABASE_URL"]  # the disposable *_test database (conftest refuses any other)
INTRANET, OUTSIDE = "10.10.1.5", "203.0.113.9"  # placeholders (scripts/test.sh: NETWORK_ZONES=intranet=10.10.0.0/16)
KEY = "system.health.read"


def as_(login: str, at: str = INTRANET) -> dict[str, str]:
    return {"X-Demo-User": login, "X-Demo-Client-IP": at}


def check(body: dict, key: str) -> dict:
    return next(c for c in body["checks"] if c["key"] == key)


async def test_the_administrator_reads_health_and_the_auditor_and_a_reader_do_not(http):
    for login in ("ada", "ray", "nia"):  # deny: the Auditor reads every change, still not Health
        r = await http.get("/system/health", headers=as_(login))
        assert r.status_code == 403 and r.json()["error"]["details"] == {"permission": KEY}, (login, r.text)
    assert KEY not in (await http.get("/me", headers=as_("ada"))).json()["permissions"]  # no menu entry for her
    r = await http.get("/system/health", headers=as_("ava"))  # admission
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["app"] == "demo"
    assert check(body, "outbox") == {"key": "outbox", "label": "Outgoing sends", "result": "NOT_APPLICABLE",
                                     "detail": "This app has no outbox", "count": None}
    # the scheduled jobs, the connections and the files are counted (gap 11): nothing has run yet on a fresh seed
    assert check(body, "jobs")["result"] == "PASSED" and "no successful run yet" in check(body, "jobs")["detail"]
    assert check(body, "connections")["result"] == "PASSED" and check(body, "files")["result"] == "PASSED"
    assert body["last_runs"] == []
    assert check(body, "pdf")["result"] == "PASSED"  # scripts/test.sh gives the font
    assert {"DEMO_SIGN_IN"} <= {s["name"] for s in body["switches"]}
    assert all(s["value"] in ("on", "off", "set", "not set") for s in body["switches"] + body["features"])


async def test_health_counts_only_from_the_intranet_and_the_refusal_says_so(http):
    r = await http.get("/system/health", headers=as_("ivy", OUTSIDE))  # deny: the key holds, the place does not
    assert r.status_code == 403
    err = r.json()["error"]
    assert err["code"] == "auth.network_zone" and err["details"]["zones"] == ["intranet"], err
    assert err["details"]["ip"] == OUTSIDE
    me = (await http.get("/me", headers=as_("ivy", OUTSIDE))).json()
    assert KEY not in me["permissions"] and me["elsewhere"][KEY] == ["intranet"]  # the menu entry goes with it
    assert (await http.get("/system/health", headers=as_("ivy"))).status_code == 200  # admission: from inside


async def test_the_seed_never_gives_the_key_back_to_a_role_it_was_taken_from(http, demo):
    async with demo.uow_factory(SYSTEM_ACTOR) as uow:
        admin = await uow.session.scalar(sa.select(Role.id).where(Role.key == "admin"))
    r = await http.patch(f"/identity/roles/{admin}/permissions", json={"remove": [KEY]}, headers=as_("ivy"))
    assert r.status_code == 200 and KEY not in r.json()["keys"], r.text
    assert (await http.get("/system/health", headers=as_("ava"))).status_code == 403
    await seed(URL)  # a dev stack seeds on every start
    async with demo.session_factory() as s:
        live = await s.scalar(sa.select(sa.func.count()).select_from(RolePermission).where(
            RolePermission.role_ref == admin, RolePermission.permission_key == KEY, RolePermission.revoked_at.is_(None)))
    assert live == 0  # the revoke stays
    assert (await http.get("/system/health", headers=as_("ava"))).status_code == 403
    # (giving it back needs someone who holds it, R2: nobody here does now, as it should be)
