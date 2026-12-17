"""P1.3 slice 2: the demo signs in through its provider (DEMO_SIGN_IN=oidc), the seeded people bound by the seed
(demo_app.dex), against the in-process provider (base tests/fake_idp.py). The note's probes (docs/design/p1-3-oidc.md
§10), each refusal beside its admission."""
from __future__ import annotations

import os
from datetime import timedelta

import pytest_asyncio
import sqlalchemy as sa
from httpx import ASGITransport, AsyncClient

from uniops_base.clock import FixedClock, use_clock, utc_now
from uniops_base.identity import User
from uniops_base.identity.models import ExternalIdentity, SignInSession
from uniops_base.identity.sign_in import CSRF_COOKIE
from tests.fake_idp import CLIENT_ID, CLIENT_SECRET, ISSUER, FakeIdp  # the base's (PYTHONPATH /base)

from demo_app import dex
from demo_app.db import DemoSecurityLog
from demo_app.main import build
from demo_app.seed import PEOPLE, seed

URL = os.environ["DEMO_DATABASE_URL"]  # the disposable *_test database (conftest refuses any other)
BASE = "https://demo.test"
P = "/api/v1"
INTRANET, OUTSIDE = "10.10.1.5", "203.0.113.9"  # placeholders: scripts/test.sh sets NETWORK_ZONES=intranet=10.10.0.0/16


def environ() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k != "DEMO_DEV_IDENTITY"}  # the header mode off: OIDC only
    env.update(DEMO_SIGN_IN="oidc", DEMO_OIDC_ISSUER=ISSUER, DEMO_OIDC_CLIENT_ID=CLIENT_ID,
               DEMO_OIDC_CLIENT_SECRET=CLIENT_SECRET, DEMO_BASE_URL=BASE)
    return env


class Stack:
    def __init__(self, idp: FakeIdp, app, clock: FixedClock) -> None:
        self.idp, self.app, self.clock = idp, app, clock
        self.api = app.create()

    def browser(self, at: str = INTRANET) -> AsyncClient:
        """A browser at this address (the socket's: X-Demo-Client-IP does not count with the sign-in)."""
        return AsyncClient(transport=ASGITransport(app=self.api, raise_app_exceptions=False, client=(at, 50000)),
                           base_url=BASE)


@pytest_asyncio.fixture
async def stack():
    assert await seed(URL, ISSUER) == 120  # the seed binds every person to the provider
    clock = FixedClock(utc_now())
    use_clock(clock)
    idp = FakeIdp(clock, redirect_uri=f"{BASE}/auth/callback")
    app = build(URL, environ(), oidc_transport=idp.transport())
    try:
        yield Stack(idp, app, clock)
    finally:
        use_clock(None)
        await app.engine.dispose()


async def start(st: Stack, http: AsyncClient, login: str, return_to: str = "/contacts") -> tuple[str, str]:
    r = await http.get("/auth/login", params={"return_to": return_to})
    assert r.status_code == 302, r.text
    return st.idp.authorize(r.headers["location"], dex.subject(login))


async def sign_in(st: Stack, http: AsyncClient, login: str) -> None:
    code_, state = await start(st, http, login)
    r = await http.get("/auth/callback", params={"code": code_, "state": state})
    assert r.status_code == 302 and r.headers["location"] == "/contacts", r.text


def unsafe(http: AsyncClient) -> dict[str, str]:
    return {"Origin": BASE, "X-CSRF-Token": http.cookies.get(CSRF_COOKIE) or ""}


def code(r) -> str:
    return r.json()["error"]["code"]


def failed(r) -> bool:
    return r.status_code == 303 and r.headers["location"].startswith("/auth/failed?cid=")


async def uid(st: Stack, login: str) -> int:
    async with st.app.session_factory() as s:
        return await s.scalar(sa.select(User.id).where(User.login == login))


async def total(http: AsyncClient) -> int:
    r = await http.get(f"{P}/contacts?page_size=1")
    assert r.status_code == 200, r.text
    return r.json()["total"]


async def test_the_seed_binds_every_person_once_and_the_header_is_not_read():
    assert await seed(URL, ISSUER) == 120
    assert await seed(URL, ISSUER) == 0  # a second start adds no contact and no second binding
    app = build(URL, environ())
    try:
        async with app.session_factory() as s:
            bound = dict((await s.execute(sa.select(User.login, ExternalIdentity.subject)
                                          .join(ExternalIdentity, ExternalIdentity.user_id == User.user_id)
                                          .where(ExternalIdentity.issuer == ISSUER))).all())
        assert bound == {login: dex.subject(login) for login in PEOPLE}
        async with AsyncClient(transport=ASGITransport(app=app.create(), raise_app_exceptions=False),
                               base_url=BASE) as http:
            r = await http.get(f"{P}/me", headers={"X-Demo-User": "ava", "X-Demo-Client-IP": INTRANET})
            assert r.status_code == 401 and code(r) == "auth.unauthenticated"  # deny: the dev header names nobody
    finally:
        await app.engine.dispose()


async def test_probe_1_ray_signs_in_to_his_contacts_and_a_tampered_state_fails(stack):
    async with stack.browser() as http:
        assert (await http.get(f"{P}/contacts?page_size=1")).status_code == 401  # deny: not signed in
        code_, state = await start(stack, http, "ray")
        assert failed(await http.get("/auth/callback", params={"code": code_, "state": state + "x"}))  # deny
    async with stack.browser() as http:
        await sign_in(stack, http, "ray")  # admit
        me = (await http.get(f"{P}/me")).json()
        assert me["name"] == "Ray Reader" and me["permissions"] == ["contacts.read"]
        assert await total(http) == 40  # his data access, as with the header


async def test_probe_2_a_callback_is_single_use(stack):
    async with stack.browser() as http:
        code_, state = await start(stack, http, "ray")
        login_cookie = http.cookies.get("__Host-login")
        r = await http.get("/auth/callback", params={"code": code_, "state": state})
        assert r.status_code == 302  # admit: the first time
        http.cookies.set("__Host-login", login_cookie)  # the same browser replays the very same callback
        assert failed(await http.get("/auth/callback", params={"code": code_, "state": state}))  # deny


async def test_probe_3_a_person_deactivated_by_ava_is_refused_on_the_next_request(stack):
    async with stack.browser() as ray, stack.browser() as ava:
        await sign_in(stack, ray, "ray")
        await sign_in(stack, ava, "ava")
        assert (await ray.get(f"{P}/me")).status_code == 200  # admit: before
        r = await ava.post(f"{P}/identity/users/{await uid(stack, 'ray')}/deactivate", headers=unsafe(ava))
        assert r.status_code == 200, r.text
        r = await ray.get(f"{P}/me")
        assert r.status_code == 401 and code(r) == "auth.user_inactive"  # deny: the next request
        assert (await ava.get(f"{P}/me")).status_code == 200  # admit: the administrator is untouched
    async with stack.app.session_factory() as s:
        person = await s.scalar(sa.select(User.user_id).where(User.login == "ray"))
        assert await s.scalar(sa.select(sa.func.count()).select_from(SignInSession).where(
            SignInSession.user_id == person, SignInSession.revoked_at.is_(None))) == 0


async def test_probe_4_a_post_needs_the_csrf_token(stack):
    async with stack.browser() as http:
        await sign_in(stack, http, "ava")
        target = (await http.get(f"{P}/contacts?page_size=1")).json()["items"][0]["id"]
        r = await http.post(f"{P}/contacts/{target}/deactivate", headers={"Origin": BASE})
        assert r.status_code == 403 and code(r) == "auth.csrf"  # deny
        r = await http.post(f"{P}/contacts/{target}/deactivate", headers=unsafe(http))
        assert r.status_code == 200, r.text  # admit


async def test_probe_5_idle_past_thirty_minutes_is_signed_out(stack):
    async with stack.browser() as http:
        await sign_in(stack, http, "ray")
        stack.clock.advance(timedelta(minutes=29))
        assert (await http.get(f"{P}/me")).status_code == 200  # admit: within the idle time (and moves it on)
        stack.clock.advance(timedelta(minutes=31))
        r = await http.get(f"{P}/me")
        assert r.status_code == 401 and code(r) == "auth.unauthenticated"  # deny


async def test_probe_6_ivy_logs_in_as_ray_in_every_tab_until_she_signs_out(stack):
    async with stack.browser() as tab1:
        await sign_in(stack, tab1, "ivy")
        r = await tab1.post(f"{P}/identity/users/{await uid(stack, 'ray')}/impersonate", json={"reason": "probe 6"},
                            headers=unsafe(tab1))
        assert r.status_code == 200, r.text
        async with stack.browser() as tab2:  # another tab: the same browser's cookies
            tab2.cookies = tab1.cookies
            me = (await tab2.get(f"{P}/me")).json()
            assert me["name"] == "Ray Reader" and me["impersonator"]["name"] == "Ivy Impersonator"
            assert await total(tab2) == 40  # as Ray
        assert (await tab1.post("/auth/logout", headers=unsafe(tab1))).status_code == 204
        assert (await tab1.get(f"{P}/me")).status_code == 401  # deny: signed out, the Login-as with it
        await sign_in(stack, tab1, "ivy")
        me = (await tab1.get(f"{P}/me")).json()
        assert me["name"] == "Ivy Impersonator" and me["impersonator"] is None  # admit: herself again


async def test_probe_7_from_outside_the_zoned_keys_do_not_count(stack):
    async with stack.browser(OUTSIDE) as outside:
        await sign_in(stack, outside, "ava")  # anyone may sign in from any zone (Q11)
        assert (await outside.get(f"{P}/identity/users")).status_code == 403  # deny: identity counts from the intranet
        assert await total(outside) == 120  # her contacts are not zoned
    async with stack.browser() as inside:
        await sign_in(stack, inside, "ava")
        assert (await inside.get(f"{P}/identity/users")).status_code == 200  # admit


async def test_the_demo_client_ip_header_is_ignored_with_the_sign_in_unless_said_so(stack):
    async with stack.browser(OUTSIDE) as http:
        await sign_in(stack, http, "ava")
        r = await http.get(f"{P}/identity/users", headers={"X-Demo-Client-IP": INTRANET})
        assert r.status_code == 403  # deny: the header names no zone
        assert (await http.get(f"{P}/me")).json()["network"]["override"] is False  # and the page offers no picker
    async with stack.app.session_factory() as s:
        assert set((await s.execute(sa.select(SignInSession.ip))).scalars()) == {OUTSIDE}  # nor the kept address
    app = build(URL, {**environ(), "DEMO_FAKE_CLIENT_IP": "1"}, oidc_transport=stack.idp.transport())
    try:
        async with AsyncClient(transport=ASGITransport(app=app.create(), raise_app_exceptions=False,
                                                       client=(OUTSIDE, 50000)), base_url=BASE) as http:
            http.headers["X-Demo-Client-IP"] = INTRANET
            await sign_in(stack, http, "ava")
            assert (await http.get(f"{P}/identity/users")).status_code == 200  # admit: said so (a dev machine)
            assert (await http.get(f"{P}/me")).json()["network"]["override"] is True  # the page's picker works
    finally:
        await app.engine.dispose()


async def test_probe_8_ava_signs_ray_out_everywhere_and_an_unlinked_account_signs_nobody_in(stack):
    """P1.3 slice 4 through the real sign-in: each action with a reason; the effect on the next request."""
    async with stack.browser() as ray, stack.browser() as ava:
        await sign_in(stack, ray, "ray")
        await sign_in(stack, ava, "ava")
        rid = await uid(stack, "ray")
        live = (await ava.get(f"{P}/identity/users/{rid}/sessions")).json()["live"]
        assert len(live) == 1 and live[0]["login_as"] is False
        r = await ava.post(f"{P}/identity/users/{rid}/sessions/sign-out-everywhere", json={"reason": "lost laptop"},
                           headers=unsafe(ava))
        assert r.status_code == 200 and r.json()["signed_out"][0]["sessions"] == 1, r.text
        r = await ray.get(f"{P}/me")
        assert r.status_code == 401 and code(r) == "auth.unauthenticated"  # deny: his session is over
        assert (await ava.get(f"{P}/me")).status_code == 200  # admit: hers is not
        [acct] = (await ava.get(f"{P}/identity/users/{rid}/sign-in-accounts")).json()["live"]
        r = await ava.post(f"{P}/identity/users/{rid}/sign-in-accounts/{acct['id']}/unlink",
                           json={"reason": "left the provider"}, headers=unsafe(ava))
        assert r.status_code == 200, r.text
    async with stack.browser() as ray:
        code_, state = await start(stack, ray, "ray")
        assert failed(await ray.get("/auth/callback", params={"code": code_, "state": state}))  # deny: unlinked
    async with stack.browser() as ava:
        await sign_in(stack, ava, "ava")
        r = await ava.post(f"{P}/identity/users/{rid}/sign-in-accounts",
                           json={"issuer": acct["issuer"], "subject": acct["subject"], "reason": "back"},
                           headers=unsafe(ava))
        assert r.status_code == 200, r.text
    async with stack.browser() as ray:
        await sign_in(stack, ray, "ray")  # admit: linked again


async def test_the_security_log_has_the_start_and_a_refusal_and_no_secret_value(stack):
    """Phase 2 gap 10: at start-up how the demo signs in, whether it takes a pretended address and which secrets are
    set (names only); a refusal with who, what and where."""
    async with stack.api.router.lifespan_context(stack.api):
        async with stack.browser() as ray:
            await sign_in(stack, ray, "ray")
            assert (await ray.get(f"{P}/identity/users")).status_code == 403
            assert (await ray.get(f"{P}/contacts?page_size=1")).status_code == 200  # admitted: not written
    async with stack.app.session_factory() as s:
        rows = list((await s.execute(sa.select(DemoSecurityLog).order_by(DemoSecurityLog.id))).scalars())
    start, refused = [r for r in rows if r.action == "server_started"], [r for r in rows if r.level == "WARNING"]
    assert len(start) == 1 and start[0].detail["switches"] == {"DEMO_SIGN_IN": "oidc", "DEMO_FAKE_CLIENT_IP": False}
    assert "DEMO_OIDC_CLIENT_SECRET" in start[0].detail["secrets_set"]
    assert CLIENT_SECRET not in start[0].text + str(start[0].detail)  # never the value
    assert [(r.user_name, r.permission) for r in refused if r.action == "permission_denied"] == [
        ("Ray Reader", "identity.users.read")]
    assert [r.text for r in rows if r.action == "login_succeeded"] == ["Ray Reader signed in"]  # identity's events too


async def test_the_security_log_has_a_failed_sign_in_and_a_sign_out(stack):
    async with stack.browser() as ray:
        code_, state = await start(stack, ray, "ray")
        assert failed(await ray.get("/auth/callback", params={"code": code_, "state": state + "x"}))
        await sign_in(stack, ray, "ray")
        assert (await ray.post("/auth/logout", headers=unsafe(ray))).status_code in (200, 204, 303)
    async with stack.app.session_factory() as s:
        actions = list((await s.execute(sa.select(DemoSecurityLog.action).order_by(DemoSecurityLog.id))).scalars())
    assert actions == ["login_failed", "login_succeeded", "logout"]


async def test_with_the_sign_in_there_is_no_people_list(stack):
    """The dev header's people list (dev_identity.py) is not mounted with the sign-in: nobody is listed unasked."""
    async with stack.browser() as http:
        assert (await http.get("/api/v1/dev/people")).status_code == 404  # deny
        assert (await http.get("/auth/login")).status_code == 302  # the sign-in itself is there
