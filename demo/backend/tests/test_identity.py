"""The demo's people are database users now (P1.1): the header only says who, the grants say what — and a change made
on the identity screens counts on the very next request."""
import asyncio
import logging
import os
from dataclasses import replace

import sqlalchemy as sa

from uniops_base.identity import Role, RolePermission, User, UserRole, principal_by_login
from demo_app.db import AuditRecord
from uniops_base.network import network_of

from demo_app.main import build
from demo_app.seed import seed

URL = os.environ["DEMO_DATABASE_URL"]  # the disposable *_test database (conftest refuses any other)


INTRANET, OUTSIDE = "10.10.1.5", "203.0.113.9"  # placeholders: scripts/test.sh sets NETWORK_ZONES=intranet=10.10.0.0/16


def as_(login: str, at: str = INTRANET) -> dict[str, str]:
    """The person, from the intranet unless said (the identity screens count only from there)."""
    return {"X-Demo-User": login, "X-Demo-Client-IP": at}


async def _id(demo, model, column, value) -> int:
    async with demo.session_factory() as s:
        return await s.scalar(sa.select(model.id).where(column == value))


NOT_ADMIN = {"identity.users.impersonate", "audit.read_all", "audit.export", "audit.requests.read",
             "audit.security.read",
             "contacts.delete"}  # security review #7: deleting for good is a new power nobody holds until given

async def test_me_is_the_seeded_grants(http, demo):
    r = await http.get("/me", headers=as_("ray"))
    assert r.status_code == 200 and r.json()["name"] == "Ray Reader" and r.json()["permissions"] == ["contacts.read"]
    assert r.json()["roles"] == ["Contacts reader"]  # the role in plain words (the person menu)
    r = await http.get("/me", headers=as_("ava"))
    # Q9: the administrator holds every key except Login-as (the Impersonator role's alone) and the Auditor's two (the
    # audit-log note's Q2: every change and the request log are not the administrator's silently)
    assert r.json()["permissions"] == sorted(k for k in demo.permissions.keys() if k not in NOT_ADMIN)
    assert (await http.get("/me", headers=as_("nia"))).json()["permissions"] == []
    assert (await http.get("/me", headers=as_("nia"))).json()["roles"] == []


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
                              .where(RolePermission.revoked_at.is_(None))) == 67  # admin 32 (Unlock, password link, provider read/rotate, Health, tasks read/manage, connections read/run/manage, files read/content/retry, runs), reader 1, impersonator 2,
        # editor 4, Ontario desk 2, Team lead 1, Regional viewer 1, Auditor 5, Field delegate 10, Contacts manager 2,
        # Connections manager 3, Files clerk 4
    assert (await http.get("/contacts", headers=as_("ray"))).status_code == 403


async def test_a_new_person_gets_the_default_role(http, demo):
    r = await http.post("/identity/users", json={"login": "dee", "display_name": "Dee New"}, headers=as_("ava"))
    assert r.status_code == 201, r.text
    assert (await http.get("/me", headers=as_("dee"))).json()["permissions"] == ["contacts.read"]  # Contacts reader
    admin = await _id(demo, Role, Role.key, "admin")  # not default: not given
    roles = (await http.get(f"/identity/users/{r.json()['id']}/roles", headers=as_("ava"))).json()["live"]
    assert [g["role_id"] for g in roles] != [admin] and [g["role_key"] for g in roles] == ["contacts_reader"]


# ── network zones (P1.1b §10) ─────────────────────────────────────────────────
async def test_the_identity_screens_count_only_from_the_intranet_and_the_refusal_says_so(http):
    r = await http.get("/identity/users", headers=as_("ava", OUTSIDE))
    assert r.status_code == 403
    err = r.json()["error"]
    assert err["code"] == "auth.network_zone" and err["details"]["zones"] == ["intranet"], err
    assert err["details"]["ip"] == OUTSIDE
    assert (await http.get("/identity/users", headers=as_("ray", OUTSIDE))).json()["error"]["code"] == "auth.forbidden"
    assert (await http.get("/identity/users", headers=as_("ava"))).status_code == 200  # admission: from inside
    # the contacts have no zone: from anywhere
    assert (await http.get("/contacts", headers=as_("ray", OUTSIDE))).status_code == 200


async def test_me_shows_the_address_and_where_the_missing_keys_count(http, demo):
    out = (await http.get("/me", headers=as_("ava", OUTSIDE))).json()
    assert out["network"] == {"ip": OUTSIDE, "ingress": None, "zones": [], "override": True}
    assert "contacts.read" in out["permissions"]
    assert not [k for k in out["permissions"] if k.startswith("identity.")]
    assert out["elsewhere"] and all(v == ["intranet"] for v in out["elsewhere"].values())
    every_but_login_as = sorted(k for k in demo.permissions.keys() if k not in NOT_ADMIN)  # Q9, audit Q2
    assert sorted(out["permissions"] + list(out["elsewhere"])) == every_but_login_as
    inside = (await http.get("/me", headers=as_("ava"))).json()
    assert inside["network"] == {"ip": INTRANET, "ingress": None, "zones": ["intranet"], "override": True} and inside["elsewhere"] == {}


async def test_without_network_zones_nobody_administers_and_the_start_says_so(http, caplog):
    env = {k: v for k, v in os.environ.items() if k not in ("NETWORK_ZONES", "TRUSTED_PROXIES", "EDGE_ADDRESSES")}
    with caplog.at_level(logging.WARNING, logger="demo"):
        bare = build(URL, environ=env)
    try:
        said = [r.getMessage() for r in caplog.records if "network zones" in r.getMessage()]
        assert said and "NETWORK_ZONES is not set" in said[0] and "identity.users.read" in said[0]
        async with bare.session_factory() as s:
            ava = await principal_by_login(s, "ava")
            here = network_of({"type": "http", "client": ("10.10.1.5", 1), "headers": []}, bare.network)
            assert not await bare.check_permission(s, replace(ava, network=here), "identity.users.read")
            assert await bare.check_permission(s, replace(ava, network=here), "contacts.read")
    finally:
        await bare.engine.dispose()


# ── organization units (P1.1b slice 3) ───────────────────────────────────────
async def test_a_unit_gives_its_role_to_the_members_below_it(http, demo):
    assert (await http.get("/me", headers=as_("tom"))).json()["permissions"] == ["contacts.read"]  # via North
    assert (await http.get("/me", headers=as_("tom"))).json()["roles"] == ["Contacts reader"]  # through his unit
    tom = await _id(demo, User, User.login, "tom")
    live = (await http.get(f"/identity/users/{tom}/org-units", headers=as_("ava"))).json()["live"]
    assert [g["org_unit_path"] for g in live] == ["North › Toronto"]
    r = await http.post(f"/identity/users/{tom}/org-units/{live[0]['id']}/revoke", headers=as_("ava"))
    assert r.status_code == 200
    assert (await http.get("/me", headers=as_("tom"))).json()["permissions"] == []  # left the unit: nothing
    assert (await http.get("/me", headers=as_("tom"))).json()["roles"] == []  # nor its role
    # the units' screens are identity's: from the intranet only
    r = await http.get("/identity/org-units/children", headers=as_("ava", OUTSIDE))
    assert r.status_code == 403 and r.json()["error"]["code"] == "auth.network_zone"
    assert (await http.get("/identity/org-units/children", headers=as_("ava"))).status_code == 200


async def test_login_as_acts_as_the_target_and_says_who_really_did_it(http, demo):
    """Login-as (P1.1b slice 4): on in the demo (IDENTITY_IMPERSONATION=1). Ivy (Impersonator) may; Ava may not (Q9)."""
    ava = await _id(demo, User, User.login, "ava")
    r = await http.post(f"/identity/users/{ava}/impersonate", json={"reason": "demo"}, headers=as_("ava"))
    assert r.status_code == 403  # deny: the administrator does not hold Login-as
    r = await http.post(f"/identity/users/{ava}/impersonate", json={"reason": "demo"}, headers=as_("ivy", OUTSIDE))
    assert r.status_code == 403 and r.json()["error"]["code"] == "auth.network_zone"  # deny: identity is intranet-only
    r = await http.post(f"/identity/users/{ava}/impersonate", json={"reason": "check Ava's view"}, headers=as_("ivy"))
    assert r.status_code == 200, r.text
    session = {**as_("ivy"), "X-Impersonation": r.json()["session_id"]}
    me = (await http.get("/me", headers=session)).json()
    assert me["name"] == "Ava Admin" and me["impersonator"]["name"] == "Ivy Impersonator"
    r = await http.post("/contacts", json={"name": "Imp Ersonated", "email": "imp@example.com"}, headers=session)
    assert r.status_code == 201, r.text  # Q3: a write as Ava
    async with demo.session_factory() as s:
        row = (await s.execute(sa.select(AuditRecord).where(AuditRecord.entity == "contacts",
                                                            AuditRecord.action == "create")
                               .order_by(AuditRecord.id.desc()).limit(1))).scalar_one()
    assert (row.user_name, row.impersonator_name) == ("Ava Admin", "Ivy Impersonator")
    nia = await _id(demo, User, User.login, "nia")
    r = await http.patch(f"/identity/users/{nia}/permissions", json={"add": ["contacts.read"]}, headers=session)
    assert r.status_code == 403 and r.json()["error"]["code"] == "impersonation.identity_write"  # R12
    assert (await http.post("/identity/impersonation/end", headers=session)).json() == {"ended": 1}
    assert (await http.get("/me", headers=session)).status_code == 409  # the banner goes
    assert (await http.get("/me", headers=as_("ivy"))).json()["name"] == "Ivy Impersonator"


async def test_the_dev_header_lists_the_active_people_with_no_sign_in_and_drops_a_deactivated_one(http, demo):
    """GET /dev/people (the page's picker, dev header only): no X-Demo-User needed; a deactivated person goes."""
    r = await http.get("/dev/people")  # admit: no header, no session
    assert r.status_code == 200
    people = {p["login"]: p["name"] for p in r.json()}
    assert people["ava"] == "Ava Admin" and people["nia"] == "Nia Nobody" and len(people) == 13  # Cam: tasks; Dan: connections
    nia = await _id(demo, User, User.login, "nia")
    assert (await http.post(f"/identity/users/{nia}/deactivate", headers=as_("ava"))).status_code == 200
    assert "nia" not in {p["login"] for p in (await http.get("/dev/people")).json()}  # deny: no longer offered


async def _before_the_release(demo) -> list[str]:
    """As on :5198: the administrator's role was made before the connections and files keys existed."""
    from uniops_base.actors import SYSTEM_ACTOR
    from demo_app.roles import ADMIN_KEYS
    admin = await _id(demo, Role, Role.key, "admin")
    gone = sorted(k for k in ADMIN_KEYS if k.startswith(("connections.", "files.")))
    assert gone  # the case is real
    async with demo.uow_factory(SYSTEM_ACTOR) as uow:
        await uow.session.execute(sa.delete(RolePermission).where(RolePermission.role_ref == admin,
                                                                  RolePermission.permission_key.in_(gone)))
        await uow.commit()
    return gone


async def _admin_keys(demo) -> set[str]:
    admin = await _id(demo, Role, Role.key, "admin")
    async with demo.session_factory() as s:
        return set((await s.execute(sa.select(RolePermission.permission_key).where(
            RolePermission.role_ref == admin, RolePermission.revoked_at.is_(None)))).scalars())


async def test_a_second_seed_run_adds_no_key_to_a_role_that_exists(http, demo):
    gone = await _before_the_release(demo)
    assert await seed(URL) == 0
    assert not await _admin_keys(demo) & set(gone)  # nothing changes by itself (permission-keys.md §4)


async def test_ava_applies_the_administrator_s_starting_set_and_gets_the_new_keys(http, demo, caplog):
    caplog.set_level(logging.INFO, logger="uniops_base.identity.security")
    gone = await _before_the_release(demo)
    admin = await _id(demo, Role, Role.key, "admin")
    r = await http.get(f"/identity/roles/{admin}/starting-set", headers=as_("ava"))
    assert r.status_code == 200 and [k["key"] for k in r.json()["missing"]] == gone
    r = await http.post(f"/identity/roles/{admin}/starting-set", json={"reason": "after the release"},
                        headers=as_("ray"))
    assert r.status_code == 403  # deny: a contacts reader
    r = await http.post(f"/identity/roles/{admin}/starting-set", json={"reason": "after the release"},
                        headers=as_("ava"))
    assert r.status_code == 200 and r.json()["missing"] == [], r.text  # admit: keys Ava did not hold
    assert set(gone) <= set((await http.get("/me", headers=as_("ava"))).json()["permissions"])
    assert any("starting_set_applied" in m.getMessage() and "'role': 'admin'" in m.getMessage()
               for m in caplog.records)
    async with demo.session_factory() as s:
        reasons = set((await s.execute(sa.select(AuditRecord.reason).where(
            AuditRecord.reason.like("starting set:%")))).scalars())
    assert reasons == {"starting set: admin: after the release"}


# ── roles/access gap #1: nobody locks out a stronger administrator; break-glass is the recorded way back ──────────
async def test_the_administrator_deactivates_the_auditor_but_not_the_impersonator(http, demo):
    """The demo's seeds as they are: only identity keys count, so Ava may deactivate Ada (audit keys only), not Ivy
    (Login-as); Ivy, holding all of Ava's, may deactivate Ava."""
    ivy, ada = await _id(demo, User, User.login, "ivy"), await _id(demo, User, User.login, "ada")
    r = await http.post(f"/identity/users/{ivy}/deactivate", headers=as_("ava"))  # deny
    assert r.status_code == 403 and r.json()["error"]["code"] == "user.deactivate_escalation"
    assert r.json()["error"]["details"] == {"keys": ["identity.users.impersonate"]}
    assert (await http.post(f"/identity/users/{ada}/deactivate", headers=as_("ava"))).status_code == 200  # admit


async def test_break_glass_gives_ava_the_administrator_back_through_the_demo_app(http, demo, capsys):
    from demo_app.db import DemoSecurityLog
    from uniops_base.identity.break_glass import main
    ava = await _id(demo, User, User.login, "ava")
    assert (await http.post(f"/identity/users/{ava}/deactivate", headers=as_("ivy"))).status_code == 200
    # as on the server: its own process' event loop (a thread here: asyncio.run cannot nest in the test's loop)
    code = await asyncio.to_thread(main, ["demo_app.main:build", "--login", "ava", "--reason", "drill"])  # dry run
    out = capsys.readouterr().out
    assert code == 0 and '"apply": false' in out, out
    assert (await http.get("/me", headers=as_("ava"))).status_code == 401
    code = await asyncio.to_thread(main, ["demo_app.main:build", "--login", "ava", "--reason", "drill", "--apply"])
    out = capsys.readouterr().out
    assert code == 0 and '"changed": ["reactivated"]' in out, out
    assert (await http.get("/me", headers=as_("ava"))).status_code == 200
    async with demo.session_factory() as s:
        [row] = (await s.execute(sa.select(DemoSecurityLog).where(DemoSecurityLog.action == "break_glass_admin"))).scalars()
        assert row.text == "break-glass: ava given the admin role back (reactivated): drill"
        assert await s.scalar(sa.select(AuditRecord.reason).where(AuditRecord.user_name == "break-glass")) == \
            "break-glass: drill"
