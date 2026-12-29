"""The demo signs in through its own provider (DEMO_SIGN_IN=oidc; docs/design/identity-provider.md §12): the
provider mounted at /idp, the seeded people bound to it and given passwords by the seed, the browser through the
real sign-in page. The P1.3 note's probes (docs/design/p1-3-oidc.md §10), each refusal beside its admission."""
from __future__ import annotations

import html
import os
import re
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import pytest_asyncio
import sqlalchemy as sa
from httpx import ASGITransport, AsyncClient
from joserfc.jwk import RSAKey

from uniops_base.clock import FixedClock, use_clock, utc_now
from uniops_base.identity import User
from uniops_base.identity.models import ExternalIdentity, SignInSession
from uniops_base.identity.provider import IDP_COOKIE, SigningKey
from uniops_base.identity.provider.models import Credential
from uniops_base.identity.sign_in import CSRF_COOKIE

from demo_app.db import DemoSecurityLog
from demo_app.main import build
from demo_app.seed import PEOPLE, seed

URL = os.environ["DEMO_DATABASE_URL"]  # the disposable *_test database (conftest refuses any other)
BASE = "https://demo.test"
P = "/api/v1"
ISSUER = f"{BASE}/idp"
CLIENT_SECRET = "a-demo-client-secret-for-tests"
INTRANET, OUTSIDE = "10.10.1.5", "203.0.113.9"  # placeholders: scripts/test.sh sets NETWORK_ZONES=intranet=10.10.0.0/16
KEY = SigningKey.from_pem(RSAKey.generate_key(2048).as_pem(private=True))
# the people the probes sign in as (bcrypt per password: only these)
PASSWORDS = {"ray": "ray-pass-1", "ava": "ava-pass-1", "ivy": "ivy-pass-1"}


def environ() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k != "DEMO_DEV_IDENTITY"}  # the header mode off: OIDC only
    env.update(DEMO_SIGN_IN="oidc", DEMO_OIDC_CLIENT_SECRET=CLIENT_SECRET, DEMO_BASE_URL=BASE)
    return env


class Stack:
    def __init__(self, app, clock: FixedClock) -> None:
        self.app, self.clock = app, clock
        self.api = app.create()

    def browser(self, at: str = INTRANET) -> AsyncClient:
        """A browser at this address (the socket's: X-Demo-Client-IP does not count with the sign-in)."""
        return AsyncClient(transport=ASGITransport(app=self.api, raise_app_exceptions=False, client=(at, 50000)),
                           base_url=BASE)


@pytest_asyncio.fixture
async def stack():
    assert await seed(URL, ISSUER, PASSWORDS) == 120  # the seed binds every person to the provider
    clock = FixedClock(utc_now())
    use_clock(clock)
    app = build(URL, environ(), idp_key=KEY)
    try:
        yield Stack(app, clock)
    finally:
        use_clock(None)
        await app.engine.dispose()


async def start(st: Stack, http: AsyncClient, login: str, return_to: str = "/contacts") -> tuple[str, str]:
    """The browser's way to a code: the sign-in → the provider (its page and the person's password, unless its
    session answers at once) → back at the callback (not followed: the caller does)."""
    r = await http.get("/auth/login", params={"return_to": return_to})
    assert r.status_code == 302 and r.headers["location"].startswith(f"{ISSUER}/authorize?"), r.text
    r = await http.get(r.headers["location"])
    if r.headers["location"].startswith("/idp/login?"):
        page = (await http.get(r.headers["location"])).text
        form = {n: html.unescape(v) for n, v in re.findall(r"name='(csrf|authorize)' value='([^']*)'", page)}
        r = await http.post("/idp/login", data={**form, "login": login, "password": PASSWORDS[login]},
                            headers={"Origin": BASE})
    assert r.status_code == 302 and r.headers["location"].startswith(f"{BASE}/auth/callback?"), r.text[:300]
    q = parse_qs(urlsplit(r.headers["location"]).query)
    return q["code"][0], q["state"][0]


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


async def test_the_seed_binds_every_person_once_gives_passwords_once_and_the_header_is_not_read():
    assert await seed(URL, ISSUER, PASSWORDS) == 120
    assert await seed(URL, ISSUER, {"ray": "another"}) == 0  # a second start: no contact, no second binding
    app = build(URL, environ(), idp_key=KEY)
    try:
        async with app.session_factory() as s:
            bound = dict((await s.execute(sa.select(User.login, ExternalIdentity.subject)
                                          .join(ExternalIdentity, ExternalIdentity.user_id == User.user_id)
                                          .where(ExternalIdentity.issuer == ISSUER))).all())
            ids = dict((await s.execute(sa.select(User.login, User.user_id))).all())
            hashes = dict((await s.execute(sa.select(User.login, Credential.password_hash)
                                           .join(Credential, Credential.user_id == User.user_id))).all())
        assert bound == {login: str(ids[login]) for login in PEOPLE}  # the provider's subject: the user_id
        assert set(hashes) == set(PASSWORDS) and all(h.startswith("$2b$12$") for h in hashes.values())
        assert PASSWORDS["ray"] not in hashes["ray"]
        from uniops_base.identity.provider.crypto import verify_password
        assert verify_password(PASSWORDS["ray"], hashes["ray"])  # the first password kept, not "another"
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
        assert (await tab1.post("/auth/logout", headers=unsafe(tab1))).status_code == 200  # + the provider's sign-out
        assert (await tab1.get(f"{P}/me")).status_code == 401  # deny: signed out, the Login-as with it
        await sign_in(stack, tab1, "ivy")
        me = (await tab1.get(f"{P}/me")).json()
        assert me["name"] == "Ivy Impersonator" and me["impersonator"] is None  # admit: herself again


async def test_15_login_as_start_and_end_keep_the_cookie_so_the_sealed_hint_still_opens(stack):
    """#15: the hint is sealed with the session cookie; Login-as rides on the session row and never sets the cookie."""
    from urllib.parse import parse_qs
    async with stack.browser() as ivy:
        await sign_in(stack, ivy, "ivy")
        cookie = ivy.cookies.get("__Host-session")
        r = await ivy.post(f"{P}/identity/users/{await uid(stack, 'ray')}/impersonate", json={"reason": "#15"},
                           headers=unsafe(ivy))
        assert r.status_code == 200 and "__Host-session" not in r.headers.get("set-cookie", "")
        r = await ivy.post(f"{P}/identity/impersonation/end", headers=unsafe(ivy))
        assert r.status_code == 200 and "__Host-session" not in r.headers.get("set-cookie", "")
        assert ivy.cookies.get("__Host-session") == cookie
        out = await ivy.post("/auth/logout", headers=unsafe(ivy))
        hint = parse_qs(urlsplit(out.json()["end_session_url"]).query).get("id_token_hint")
        assert hint and hint[0].count(".") == 2  # admit: opened with the same cookie
        r = await ivy.get(out.json()["end_session_url"])
        assert r.status_code == 302 and r.headers["location"] == f"{BASE}/signed-out"  # at once: no question asked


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
    app = build(URL, {**environ(), "DEMO_FAKE_CLIENT_IP": "1"}, idp_key=KEY)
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
    assert len(start) == 1 and start[0].detail["switches"] == {
        "DEMO_SIGN_IN": "oidc", "DEMO_FAKE_CLIENT_IP": False, "DEMO_DEV_OUTBOX": False, "DEMO_IDP_LOCK_FAILURES": 30,
        "DEMO_IDP_LOCK_PAIR_FAILURES": 5,
        "DEMO_IDP_LOCK_ADDRESS_ACCOUNTS": 10, "DEMO_IDP_LOCK_ADDRESS_FAILURES": 300, "DEMO_IDP_LOCK_WINDOW_SECONDS": 900, "DEMO_IDP_LOCK_SECONDS": 900,
        "DEMO_IDP_SESSION_IDLE_SECONDS": 7200, "DEMO_IDP_SESSION_ABSOLUTE_SECONDS": 43200, "DEMO_IDP_CODE_LENGTH": 6,
        "DEMO_IDP_CODE_SECONDS": 600, "DEMO_IDP_CODE_TRIES": 5, "DEMO_IDP_CODE_RESEND_SECONDS": 60,
        "DEMO_IDP_CODE_RESENDS_PER_HOUR": 5, "DEMO_IDP_LOGOUT_TRIES": 10, "DEMO_IDP_LOGOUT_RETRY_SECONDS": 30,
        "DEMO_IDP_LOGOUT_TIMEOUT_SECONDS": 5, "DEMO_IDP_PASSWORD_MIN_LENGTH": 8,
        "DEMO_IDP_PASSWORD_EXPIRY_DAYS": 0, "DEMO_IDP_PASSWORD_CHANGE_SECONDS": 600,
        "DEMO_IDP_PASSWORD_LINK_SECONDS": 1800, "DEMO_IDP_FORGOT_LINKS_PER_HOUR": 3,
        "DEMO_IDP_KEY_ROTATE_DAYS": 90, "DEMO_IDP_KEY_PUBLISH_AHEAD_SECONDS": 86400, "DEMO_IDP_KEY_KEEP_SECONDS": 172800,
        "DEMO_IDP_KEY_CACHE_SECONDS": 60}  # the provider's limits in effect
    assert "DEMO_IDP_LOCK_FAILURES=30" in start[0].text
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
    # the provider's own sign-in once (its session answers the second time), then the demo's
    assert actions == ["idp_sign_in_succeeded", "login_failed", "login_succeeded", "logout"]


async def test_the_provider_session_is_its_own_and_signing_out_of_the_demo_keeps_it(stack):
    """The demo's sign-out ends the demo's session and names the provider's sign-out; until the browser goes there (the
    page does, test_rp_logout in the base), the next sign-in is answered by the provider's session."""
    async with stack.browser() as http:
        await sign_in(stack, http, "ray")
        idp = http.cookies.get(IDP_COOKIE)
        assert idp and idp != http.cookies.get("__Host-session")
        out = await http.post("/auth/logout", headers=unsafe(http))
        assert out.status_code == 200 and out.json()["end_session_url"].startswith(f"{BASE}/idp/end_session?")
        assert (await http.get(f"{P}/me")).status_code == 401  # deny: the demo's session is over
        assert http.cookies.get(IDP_COOKIE) == idp
        r = await http.get((await http.get("/auth/login")).headers["location"])
        assert r.headers["location"].startswith(f"{BASE}/auth/callback?code=")  # no page: the provider's session


CONFORMANCE = {"client_id": "conformance", "name": "Conformance", "secret": "a-conformance-secret",
               "redirect_uris": ["https://localhost.emobix.co.uk:8443/test/a/uniops/callback"]}


async def test_probe_9_ray_is_locked_out_and_ava_unlocks_him(stack):
    """Provider slice 2 through the real sign-in: 5 wrong passwords from one address lock him there; Unlock (with a reason) lets him in at once;
    the administrator holds the key, the person does not."""
    async with stack.browser() as ray:
        for n in range(5):
            r = await ray.get("/auth/login", params={"return_to": "/contacts"})
            r = await ray.get(r.headers["location"])
            page = (await ray.get(r.headers["location"])).text
            form = {k: html.unescape(v) for k, v in re.findall(r"name='(csrf|authorize)' value='([^']*)'", page)}
            r = await ray.post("/idp/login", data={**form, "login": "ray", "password": "wrong"},
                               headers={"Origin": BASE})
            assert r.status_code == (429 if n == 4 else 401)
            assert ("Too many attempts" in r.text) == (n == 4)
    rid = await uid(stack, "ray")
    async with stack.browser() as ava:
        await sign_in(stack, ava, "ava")
        r = await ava.get(f"{P}/identity/users/{rid}/sign-in-lock")
        assert r.status_code == 200 and r.json()["locked_until"] is not None, r.text
        r = await ava.post(f"{P}/identity/users/{rid}/unlock", json={"reason": ""}, headers=unsafe(ava))
        assert r.status_code == 422  # deny: a reason first
        r = await ava.post(f"{P}/identity/users/{rid}/unlock", json={"reason": "called the help desk"},
                           headers=unsafe(ava))
        assert r.status_code == 200 and r.json()["locked_until"] is None, r.text  # admit
    async with stack.browser() as ray:
        await sign_in(stack, ray, "ray")  # at once, not after 15 minutes
        assert (await ray.get(f"{P}/identity/users/{rid}/sign-in-lock")).status_code == 403  # deny: not his key


async def test_probe_10_with_the_switch_on_ray_signs_in_with_the_code_from_the_dev_outbox(stack):
    """Provider slice 2 (3) through the real sign-in: the password, then the code from the dev outbox page."""
    app = build(URL, {**environ(), "IDENTITY_EMAIL_CODE": "1", "DEMO_DEV_OUTBOX": "1"}, idp_key=KEY)
    try:
        api = app.create()
        async with AsyncClient(transport=ASGITransport(app=api, raise_app_exceptions=False, client=(INTRANET, 50000)),
                               base_url=BASE) as ray:
            r = await ray.get("/auth/login", params={"return_to": "/contacts"})
            r = await ray.get(r.headers["location"])
            page = (await ray.get(r.headers["location"])).text
            form = {k: html.unescape(v) for k, v in re.findall(r"name='(csrf|authorize)' value='([^']*)'", page)}
            r = await ray.post("/idp/login", data={**form, "login": "ray", "password": PASSWORDS["ray"]},
                               headers={"Origin": BASE})
            assert r.status_code == 200 and "Enter the code" in r.text and "r…@example.com" in r.text  # no session
            assert (await ray.get(f"{P}/me")).status_code == 401
            box = (await ray.get("/idp/dev-outbox")).text
            code = re.search(r"code is (\d{6})\.", box).group(1)
            csrf = html.unescape(re.search(r"name='csrf' value='([^']*)'", r.text).group(1))
            r = await ray.post("/idp/code", data={"csrf": csrf, "code": code}, headers={"Origin": BASE})
            assert r.status_code == 302 and r.headers["location"].startswith(f"{BASE}/auth/callback?"), r.text[:300]
            r = await ray.get(r.headers["location"])
            assert r.status_code == 302 and r.headers["location"] == "/contacts"
            assert (await ray.get(f"{P}/me")).json()["name"] == "Ray Reader"
    finally:
        await app.engine.dispose()


async def at_the_code(http: AsyncClient, login: str) -> str:
    """The password taken and the code sent: the code page (no session yet, the step cookie set)."""
    r = await http.get("/auth/login", params={"return_to": "/contacts"})
    r = await http.get(r.headers["location"])
    page = (await http.get(r.headers["location"])).text
    form = {k: html.unescape(v) for k, v in re.findall(r"name='(csrf|authorize)' value='([^']*)'", page)}
    r = await http.post("/idp/login", data={**form, "login": login, "password": PASSWORDS[login]},
                        headers={"Origin": BASE})
    assert r.status_code == 200 and "Enter the code" in r.text, r.text[:300]
    return r.text


def codes(page: str) -> list[str]:
    return re.findall(r"code is (\d{6})\.", page)


async def test_13_the_dev_outbox_shows_a_code_only_in_the_browser_whose_sign_in_it_is(stack):
    """#13: the code page's popup is this browser: it holds the step cookie, and sees that person's code only."""
    from uniops_base.identity.provider import SIGN_IN_CODE
    from demo_app.outbox import BANNER, NOTHING, PATH
    app = build(URL, {**environ(), "IDENTITY_EMAIL_CODE": "1", "DEMO_DEV_OUTBOX": "1"}, idp_key=KEY)
    try:
        api = app.create()

        def browser() -> AsyncClient:
            return AsyncClient(transport=ASGITransport(app=api, raise_app_exceptions=False, client=(INTRANET, 50000)),
                               base_url=BASE)
        async with browser() as ray, browser() as ivy, browser() as ava, browser() as stranger:
            page = await at_the_code(ray, "ray")
            await at_the_code(ivy, "ivy")
            sent = {m.to: codes(m.text)[0] for m in app.provider.settings.mailer.mails() if m.kind == SIGN_IN_CODE}
            assert set(sent) == {"ray@example.com", "ivy@example.com"}
            mine = (await ray.get(PATH)).text
            assert BANNER in mine and codes(mine) == [sent["ray@example.com"]]  # admit: his own, only
            assert "ivy@example.com" not in mine  # deny: another person's sign-in, not even its address
            assert codes((await ivy.get(PATH)).text) == [sent["ivy@example.com"]]  # admit: hers
            out = (await stranger.get(PATH)).text
            assert codes(out) == [] and NOTHING in out and "example.com" not in out  # deny: no step, nothing
            csrf = html.unescape(re.search(r"name='csrf' value='([^']*)'", page).group(1))
            r = await ray.post("/idp/code", data={"csrf": csrf, "code": sent["ray@example.com"]},
                               headers={"Origin": BASE})
            assert r.status_code == 302, r.text[:300]
            assert (await ray.get(r.headers["location"])).headers["location"] == "/contacts"
            assert codes((await ray.get(PATH)).text) == []  # the step used: its code is gone from the page
            page = await at_the_code(ava, "ava")  # an administrator, signed in with her own code
            ava_code = codes((await ava.get(PATH)).text)
            assert len(ava_code) == 1 and ava_code[0] not in sent.values()
            csrf = html.unescape(re.search(r"name='csrf' value='([^']*)'", page).group(1))
            r = await ava.post("/idp/code", data={"csrf": csrf, "code": ava_code[0]}, headers={"Origin": BASE})
            assert (await ava.get(r.headers["location"])).headers["location"] == "/contacts"
            assert (await ava.get(f"{P}/me")).json()["name"] == "Ava Admin"
            assert codes((await ava.get(PATH)).text) == []  # deny: managing users shows no one's code (Ivy's waits)
    finally:
        await app.engine.dispose()


async def test_13_the_password_links_show_only_to_someone_signed_in_who_manages_users(stack):
    """#13: the link mails (sent, asked for) and the address-change notices are an administrator's to hand over;
    a stranger and an ordinary user see none, and no one sees a code here that is not their sign-in's."""
    from uniops_base.identity.provider import EMAIL_CHANGED, FORGOT_PASSWORD, PASSWORD_LINK, SIGN_IN_CODE
    from demo_app.outbox import BANNER, NOTHING, PATH, DevOutbox
    app = build(URL, {**environ(), "DEMO_DEV_OUTBOX": "1"}, idp_key=KEY)
    off = build(URL, environ(), idp_key=KEY)
    try:
        box = app.provider.settings.mailer
        assert isinstance(box, DevOutbox) and app.provider.settings.outbox_url == PATH
        await box.send("ray@example.com", "Your UniOps sign-in code", "Your UniOps sign-in code is 123456.",
                       kind=SIGN_IN_CODE)
        await box.send("ray@example.com", "Reset your password", "https://x/reset?token=SECRET", kind="reset_link")
        await box.send("nia@example.com", "Set your UniOps password", "https://x/idp/password/set?t=LINK1",
                       kind=PASSWORD_LINK)
        await box.send("nia@example.com", "Set your UniOps password", "https://x/idp/password/set?t=LINK2",
                       kind=FORGOT_PASSWORD)
        await box.send("old@example.com", "Your address was changed", "It is now nia@example.com.", kind=EMAIL_CHANGED)
        api = app.create()

        def browser() -> AsyncClient:
            return AsyncClient(transport=ASGITransport(app=api, raise_app_exceptions=False, client=(INTRANET, 50000)),
                               base_url=BASE)
        async with browser() as ava, browser() as ray, browser() as stranger:
            await sign_in(stack, ava, "ava")
            await sign_in(stack, ray, "ray")
            page = (await ava.get(PATH)).text
            assert BANNER in page and "t=LINK1" in page and "t=LINK2" in page  # admit: the links, to hand over
            assert "It is now nia@example.com." in page and "Reset your password" in page  # the notice; a subject
            assert "SECRET" not in page  # deny: any other kind of mail shows no body
            assert "123456" not in page  # deny: a code is its sign-in's browser's only
            for who in (ray, stranger):  # deny: an ordinary user, and a stranger, see no mail at all
                page = (await who.get(PATH)).text
                assert NOTHING in page and "LINK" not in page and "123456" not in page and "example.com" not in page
        async with AsyncClient(transport=ASGITransport(app=off.create()), base_url=BASE) as http:
            assert (await http.get(PATH)).status_code == 404  # deny: no outbox, no page
        assert off.provider.settings.outbox_url is None
    finally:
        await app.engine.dispose()
        await off.engine.dispose()


async def test_7_a_link_body_shows_only_when_the_viewer_may_act_on_its_person(stack):
    """Review item 7: Ava manages users but not Login-as; Ivy holds it, so Ivy's link is not Ava's to hand over. A link
    to an address nobody has shows no body either; Nia's does (admit)."""
    from uniops_base.identity.provider import FORGOT_PASSWORD, PASSWORD_LINK
    from demo_app.outbox import PATH, STRONGER
    app = build(URL, {**environ(), "DEMO_DEV_OUTBOX": "1"}, idp_key=KEY)
    try:
        box = app.provider.settings.mailer
        await box.send("nia@example.com", "Set your UniOps password", "https://x/idp/password/set?t=NIALINK",
                       kind=PASSWORD_LINK)
        await box.send("ivy@example.com", "Set your UniOps password", "https://x/idp/password/set?t=IVYLINK",
                       kind=FORGOT_PASSWORD)
        await box.send("ghost@example.com", "Set your UniOps password", "https://x/idp/password/set?t=GHOST",
                       kind=PASSWORD_LINK)
        async with AsyncClient(transport=ASGITransport(app=app.create(), raise_app_exceptions=False,
                                                       client=(INTRANET, 50000)), base_url=BASE) as ava:
            await sign_in(stack, ava, "ava")
            page = (await ava.get(PATH)).text
        assert "t=NIALINK" in page                                                        # admit: hers to hand over
        assert "t=IVYLINK" not in page and "t=GHOST" not in page                          # deny: stronger, nobody's
        assert page.count(html.escape(STRONGER)) == 2 and "ivy@example.com" in page       # said, by subject and address
    finally:
        await app.engine.dispose()


# the base chain's changes since its first revision, taken back (create_all makes today's tables)
BEFORE_BASE02 = ("ALTER TABLE identity_data_rules DROP CONSTRAINT ck_identity_data_rules_action, "
                 "ALTER COLUMN action TYPE varchar(10), ADD CONSTRAINT ck_identity_data_rules_action "
                 "CHECK (action IN ('read', 'write', 'delete', 'export')); "
                 "DROP INDEX uq_identity_users_email; "  # and base03_user_email's
                 "ALTER TABLE identity_sessions DROP COLUMN id_token_sealed, ADD COLUMN id_token text; "  # base04's
                 "ALTER TABLE identity_users DROP COLUMN ask_sign_in_code; DROP TABLE identity_sign_in_code")  # base05's
# the same for the demo chain (demo02_contact_status, demo03_tasks, demo04_connections, demo05_files,
# demo06_record_files)
BEFORE_DEMO02 = ("ALTER TABLE contacts DROP COLUMN status; DROP TABLE demo_tasks; "
                 "DROP TABLE demo_connections, demo_job_runs, demo_settings; "
                 "DROP TABLE demo_run_log, demo_file_links, demo_files; DROP TABLE demo_record_files")
LOCK_COLUMNS = ("ALTER TABLE identity_provider_locks ADD COLUMN unlocked_by uuid, "
                "ADD COLUMN unlocked_by_name varchar(255), ADD COLUMN unlock_reason varchar(500)")


async def test_dev_sh_up_adopts_a_demo_database_made_before_the_chains_with_its_rows():
    """Phase-2 gap 1: a demo database made by create_all + the old catch-up list (even one from before slice 4 and
    dbd7b9b25) is adopted by the chains, rows kept, and the API starts; the start-up check refuses a chain behind."""
    import pytest
    from sqlalchemy.ext.asyncio import create_async_engine
    from uniops_base import append_only
    from uniops_base.db import CONNECT_ARGS
    from uniops_base.identity.models import IdentityBase
    from uniops_base.migrations import runner
    from uniops_base.schema_check import SchemaOutOfDate, check_heads
    from demo_app.db import APPEND_ONLY, DemoBase
    from demo_app.main import SCHEMA_ADVICE
    from demo_app.migrations import BASE_UPGRADE, CHAINS, DEMO_UPGRADE, PROVIDER_UPGRADE
    from demo_app.seed import create_tables
    sync = sa.create_engine(runner.sync_url(URL))
    with sync.begin() as c:  # what dev.sh up made before the chains
        IdentityBase.metadata.create_all(c)
        c.execute(sa.text(BEFORE_BASE02))
        DemoBase.metadata.create_all(c)
        c.execute(sa.text(BEFORE_DEMO02))
        for statement in BASE_UPGRADE + PROVIDER_UPGRADE + DEMO_UPGRADE:
            c.execute(sa.text(statement))
        for statement in append_only.statements("demo", APPEND_ONLY, "demo_audit_logs"):
            c.execute(sa.text(statement))
    with sync.begin() as c:  # older still: before slice 4 and dbd7b9b25, with a sign-in account of the time
        c.execute(sa.text("ALTER TABLE identity_provider_codes DROP COLUMN reused_at"))
        c.execute(sa.text("ALTER TABLE identity_sessions DROP COLUMN idp_sid, DROP COLUMN id_token"))
        c.execute(sa.text(LOCK_COLUMNS))  # ecbf50af0..271785412: a lock's who/why, empty
        c.execute(sa.text("DROP INDEX uq_identity_external_identities_live"))
        c.execute(sa.text("ALTER TABLE identity_external_identities " + ", ".join(f"DROP COLUMN {n}" for n in (
            "created_by", "created_by_name", "updated_at", "updated_by", "updated_by_name", "revoked_at",
            "revoked_by", "revoked_by_name", "reason", "revoke_reason")) + ", ALTER COLUMN created_at DROP DEFAULT"))
        c.execute(sa.text("ALTER TABLE identity_external_identities ADD CONSTRAINT uq_identity_external_identities "
                          "UNIQUE (issuer, subject)"))
        c.execute(sa.text("INSERT INTO identity_users (user_id, login, display_name, created_by_name, version, active) "
                          "VALUES (gen_random_uuid(), 'old', 'Old Timer', 'SYSTEM', 1, true)"))
        c.execute(sa.text("INSERT INTO identity_external_identities (user_id, issuer, subject, created_at) "
                          "SELECT user_id, 'https://idp', 'sub-old', now() FROM identity_users"))
    engine = create_async_engine(URL, connect_args=CONNECT_ARGS)
    try:
        await create_tables(URL)  # what `dev.sh up` runs before the API starts
        with sync.connect() as c:
            assert [tuple(r) for r in c.execute(sa.text(
                "SELECT u.login, e.created_by_name, e.revoked_at FROM identity_users u "
                "JOIN identity_external_identities e USING (user_id)"))] == [("old", "SYSTEM", None)]  # rows kept
            for chain in CHAINS:
                assert c.execute(sa.text(f"SELECT version_num FROM {chain.version_table}")).scalar() \
                    == runner.head(chain)
        await check_heads(engine, CHAINS)  # admit: the API starts
        with sync.begin() as c:
            c.execute(sa.text("DELETE FROM alembic_version_demo"))
        with pytest.raises(SchemaOutOfDate, match="demo: database at nothing"):  # deny: a chain behind
            await check_heads(engine, CHAINS, SCHEMA_ADVICE)
    finally:
        await engine.dispose()
        sync.dispose()
    with sync.connect() as c:  # the lock's old who/why columns were dropped (empty)
        assert not c.execute(sa.text(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'identity_provider_locks' "
            "AND column_name IN ('unlocked_by', 'unlocked_by_name', 'unlock_reason')")).all()
    assert SCHEMA_ADVICE.startswith("Run `bash demo/dev.sh up` again: it runs the migrations")  # the volume last
    assert SCHEMA_ADVICE.index("dev.sh up` again") < SCHEMA_ADVICE.index("docker volume rm")


async def test_adopt_refuses_to_drop_an_old_lock_column_that_holds_a_value_and_changes_nothing():
    import pytest
    from sqlalchemy.exc import DBAPIError
    from uniops_base import append_only
    from uniops_base.identity.models import IdentityBase
    from uniops_base.migrations import runner
    from demo_app.db import APPEND_ONLY, DemoBase
    from demo_app.migrations import CHAINS
    sync = sa.create_engine(runner.sync_url(URL))
    try:
        with sync.begin() as c:
            IdentityBase.metadata.create_all(c)
            DemoBase.metadata.create_all(c)
            c.execute(sa.text(BEFORE_BASE02))
            c.execute(sa.text(BEFORE_DEMO02))
            c.execute(sa.text(LOCK_COLUMNS))
            for statement in append_only.statements("demo", APPEND_ONLY, "demo_audit_logs"):
                c.execute(sa.text(statement))
            c.execute(sa.text("INSERT INTO identity_provider_locks (key, locked_at, until, unlock_reason) "
                              "VALUES ('user:x', now(), now(), 'why')"))
        with pytest.raises(DBAPIError, match="refusing to drop them; copy them out first"):  # deny: a value
            runner.migrate(URL, CHAINS)
        with sync.connect() as c:
            assert c.execute(sa.text("SELECT unlock_reason FROM identity_provider_locks")).all() == [("why",)]
            assert c.execute(sa.text("SELECT to_regclass('alembic_version_provider')")).scalar() is None  # not stamped
        with sync.begin() as c:
            c.execute(sa.text("UPDATE identity_provider_locks SET unlock_reason = NULL"))
        assert [o.action for o in runner.migrate(URL, CHAINS)] == ["current", "adopted", "adopted"]  # admit: empty
    finally:
        sync.dispose()


def test_the_code_switch_needs_the_dev_outbox_in_the_demo():
    import pytest
    with pytest.raises(RuntimeError, match="no mailer"):  # deny: on, and nothing to send with
        build(URL, {**environ(), "IDENTITY_EMAIL_CODE": "1"}, idp_key=KEY)
    assert build(URL, {**environ(), "IDENTITY_EMAIL_CODE": "1", "DEMO_DEV_OUTBOX": "1"}, idp_key=KEY)  # admit


def test_extra_clients_are_opt_in_all_or_nothing():
    import json
    import pytest
    env = environ()
    assert [c.client_id for c in build(URL, env, idp_key=KEY).provider.settings.clients] == ["uniops-demo"]  # off
    bad = [CONFORMANCE, {**CONFORMANCE, "client_id": "two", "redirect_uris": ["http://plain.test/cb"]}]
    for value in ("not json", "[]", "{}", json.dumps([{**CONFORMANCE, "extra": 1}]),
                  json.dumps([{**CONFORMANCE, "secret": ""}]), json.dumps([{**CONFORMANCE, "redirect_uris": "x"}]),
                  json.dumps(bad), json.dumps([CONFORMANCE, CONFORMANCE])):
        with pytest.raises(ValueError) as e:  # deny: refuses to start, nothing registered
            build(URL, {**env, "DEMO_IDP_EXTRA_CLIENTS": value}, idp_key=KEY)
        assert CONFORMANCE["secret"] not in str(e.value)


def test_the_provider_limits_come_from_the_environment_and_a_bad_one_refuses_to_start():
    import pytest
    limits = build(URL, {**environ(), "DEMO_IDP_LOCK_FAILURES": "3", "DEMO_IDP_LOCK_SECONDS": "120"},
                   idp_key=KEY).provider.settings.limits
    assert (limits.account_limit, limits.lock_for.total_seconds(), limits.address_limit) == (3, 120, 300)  # admit
    for bad, says in (({"DEMO_IDP_LOCK_FAILURES": "0"}, "DEMO_IDP_LOCK_FAILURES must be a whole number from 3 to 100"),
                      ({"DEMO_IDP_CODE_TRIES": "five"}, "DEMO_IDP_CODE_TRIES must be a whole number, not 'five'")):
        with pytest.raises(ValueError, match=says):  # deny: refuses to start
            build(URL, {**environ(), **bad}, idp_key=KEY)


async def test_an_extra_client_signs_in_under_the_same_rules(stack):
    import base64
    import hashlib
    import json
    import secrets as pysecrets
    app = build(URL, {**environ(), "DEMO_IDP_EXTRA_CLIENTS": json.dumps([CONFORMANCE])}, idp_key=KEY)
    try:
        extra = app.provider.clients["conformance"]
        assert CONFORMANCE["secret"] not in repr(extra)
        assert extra.secret_hash == hashlib.sha256(CONFORMANCE["secret"].encode()).hexdigest()
        callback = CONFORMANCE["redirect_uris"][0]
        verifier = pysecrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        params = {"response_type": "code", "client_id": "conformance", "scope": "openid", "state": "s",
                  "nonce": "n", "code_challenge": challenge, "code_challenge_method": "S256"}
        async with AsyncClient(transport=ASGITransport(app=app.create(), raise_app_exceptions=False,
                                                       client=(INTRANET, 50000)), base_url=BASE) as http:
            r = await http.get("/idp/authorize", params={**params, "redirect_uri": callback + "/x"})
            assert r.status_code == 400  # deny: not its exact redirect URI
            r = await http.get("/idp/authorize", params={**params, "redirect_uri": callback})
            page = (await http.get(r.headers["location"])).text
            form = {n: html.unescape(v) for n, v in re.findall(r"name='(csrf|authorize)' value='([^']*)'", page)}
            r = await http.post("/idp/login", data={**form, "login": "ray", "password": PASSWORDS["ray"]},
                                headers={"Origin": BASE})
            assert r.headers["location"].startswith(callback + "?")
            code_ = parse_qs(urlsplit(r.headers["location"]).query)["code"][0]
            form = {"grant_type": "authorization_code", "code": code_, "redirect_uri": callback,
                    "code_verifier": verifier}
            r = await http.post("/idp/token", data={**form, "client_id": "conformance",
                                                    "client_secret": CONFORMANCE["secret"]})
            assert r.status_code == 401  # deny: client_secret_post
            auth = base64.b64encode(f"conformance:{CONFORMANCE['secret']}".encode()).decode()
            r = await http.post("/idp/token", data=form, headers={"Authorization": f"Basic {auth}"})
            assert r.status_code == 200 and "id_token" in r.json()  # admit: basic, the same code
    finally:
        await app.engine.dispose()


async def test_with_the_sign_in_there_is_no_people_list(stack):
    """The dev header's people list (dev_identity.py) is not mounted with the sign-in: nobody is listed unasked."""
    async with stack.browser() as http:
        assert (await http.get("/api/v1/dev/people")).status_code == 404  # deny
        assert (await http.get("/auth/login")).status_code == 302  # the sign-in itself is there


async def test_signing_out_of_the_demo_signs_out_of_its_provider_and_other_tabs_and_comes_back(stack):
    """Slice 3: the page follows end_session_url; the provider ends its session (the hint is this browser's), tells
    the demo through the back-channel (in process) and comes back to /signed-out."""
    async with stack.browser() as tab1, stack.browser() as tab2:
        await sign_in(stack, tab1, "ray")
        tab2.cookies.set(IDP_COOKIE, tab1.cookies.get(IDP_COOKIE), domain=urlsplit(BASE).hostname)
        r = await tab2.get((await tab2.get("/auth/login")).headers["location"])  # no password: the same session
        assert (await tab2.get(r.headers["location"])).status_code == 302
        assert (await tab2.get(f"{P}/me")).status_code == 200
        url = (await tab1.post("/auth/logout", headers=unsafe(tab1))).json()["end_session_url"]
        r = await tab1.get(url)
        assert r.status_code == 302 and r.headers["location"] == f"{BASE}/signed-out"  # back to the demo
        assert (await tab2.get(f"{P}/me")).status_code == 401  # admit: the other tab's session ended too
        r = await tab1.get((await tab1.get("/auth/login")).headers["location"])
        assert r.headers["location"].startswith("/idp/login?")  # the next sign-in asks for the password
