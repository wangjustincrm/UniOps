"""P1.3 slice 1: sign-in through an OpenID provider, completed by the server (docs/design/p1-3-oidc.md §1–§4), against
the in-process provider (fake_idp). Every refusal has its admission beside it: state, nonce, PKCE, single use,
issuer, audience, expiry, unknown identity, inactive person, CSRF, rotation, idle and absolute expiry, background
requests, sign-out, a cookie with an Authorization header, Login-as on the session (R12 intact) and across sign-out,
no secret in the logs."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

import pytest_asyncio
import sqlalchemy as sa
from httpx import ASGITransport, AsyncClient

from uniops_base import identity
from uniops_base.app import BaseApp, ModuleDef
from uniops_base.clock import FixedClock, use_clock
from uniops_base.identity.models import ExternalIdentity, Impersonation, SignInSession, User
from uniops_base.identity.oidc import OidcClient, OidcSettings
from uniops_base.identity.sign_in import CSRF_COOKIE, SESSION_COOKIE, OidcSignIn, SessionConfig, safe_return_to
from tests.conftest import ASYNC_URL, AuditRow
from tests.fake_idp import CLIENT_ID, CLIENT_SECRET, ISSUER, FakeIdp
from tests.test_identity import identity_tables  # noqa: F401 — the fixture (the identity tables, once per module)
from uniops_base.network import ZoneResolver
from tests.test_impersonation import INSIDE, OUTSIDE, ON, Shop, code, peer, seed, uid, widgets

BASE = "https://demo.test"
P = "/api/v1"
T0 = datetime(2026, 12, 16, 9, 0, tzinfo=timezone.utc)
PROXY = "10.10.9.2"  # placeholder: the edge proxy, the only peer whose X-Forwarded-For is believed
NETWORK = ZoneResolver.build({"intranet": ["10.10.1.0/24"]}, trusted_proxies=["10.10.9.0/24"], peer_override=peer)


def sub(login: str) -> str:
    return f"sub-{login}"


async def link(app: BaseApp, *logins: str) -> None:
    async with app.session_factory() as s:
        for login in logins:
            person = await s.scalar(sa.select(User.user_id).where(User.login == login))
            s.add(ExternalIdentity(user_id=person, issuer=ISSUER, subject=sub(login), created_at=T0,
                                   created_by_name="SYSTEM"))  # a plain session: no actor fills it
        await s.commit()


class Stack:
    def __init__(self, idp: FakeIdp, sign_in: OidcSignIn, app: BaseApp, clock: FixedClock) -> None:
        self.idp, self.sign_in, self.app, self.clock = idp, sign_in, app, clock
        self.api = app.create()
        sign_in.mount(self.api)

    def browser(self) -> AsyncClient:
        return AsyncClient(transport=ASGITransport(app=self.api, raise_app_exceptions=False), base_url=BASE,
                           headers={"X-Test-Peer": INSIDE})


@pytest_asyncio.fixture
async def stack(identity_tables, clean):  # noqa: F811
    clock = FixedClock(T0)
    use_clock(clock)
    idp = FakeIdp(clock, redirect_uri=f"{BASE}/auth/callback")
    oidc = OidcClient(OidcSettings(issuer=ISSUER, client_id=CLIENT_ID, client_secret=CLIENT_SECRET,
                                   redirect_uri=f"{BASE}/auth/callback"), transport=idp.transport())
    sign_in = OidcSignIn(oidc, base_url=BASE, config=SessionConfig())
    app = BaseApp(name="oidc", database_url=ASYNC_URL, audit_model=AuditRow, actor=sign_in.current_actor,
                  grants=identity.grants, network=NETWORK, environ=ON,
                  modules=[identity.MODULE, ModuleDef(name="shop", permissions=Shop(), routers=(widgets,))])
    sign_in.bind(app)
    await seed(app)
    await link(app, "ivy", "ava", "cal", "nia", "ike")
    try:
        yield Stack(idp, sign_in, app, clock)
    finally:
        use_clock(None)
        await app.engine.dispose()


async def sign_in(st: Stack, http: AsyncClient, login: str, return_to: str = "/contacts"):
    r = await http.get("/auth/login", params={"return_to": return_to})
    assert r.status_code == 302, r.text
    code_, state = st.idp.authorize(r.headers["location"], sub(login))
    return await http.get("/auth/callback", params={"code": code_, "state": state})


def unsafe(http: AsyncClient, **extra: str) -> dict[str, str]:
    return {"Origin": BASE, "X-CSRF-Token": http.cookies.get(CSRF_COOKIE) or "", **extra}


def failed_to(r) -> bool:
    return r.status_code == 303 and r.headers["location"].startswith("/auth/failed?cid=") and \
        SESSION_COOKIE not in r.headers.get("set-cookie", "").split("=")[0]


async def live_sessions(st: Stack, login: str) -> int:
    async with st.app.session_factory() as s:
        person = await s.scalar(sa.select(User.user_id).where(User.login == login))
        return await s.scalar(sa.select(sa.func.count()).select_from(SignInSession).where(
            SignInSession.user_id == person, SignInSession.revoked_at.is_(None)))


# ── the flow ──────────────────────────────────────────────────────────────────────────────────────────────────────

async def test_signing_in_opens_a_session_with_the_right_cookies_and_lands_on_return_to(stack):
    async with stack.browser() as http:
        r = await http.get(f"{P}/me")
        assert r.status_code == 401 and code(r) == "auth.unauthenticated"  # deny: no session yet
        r = await http.get("/auth/login", params={"return_to": "/contacts/7"})
        assert r.status_code == 302 and r.headers["location"].startswith(f"{ISSUER}/auth?")
        assert "code_challenge_method=S256" in r.headers["location"] and r.headers["cache-control"] == "no-store"
        login_cookie = r.headers["set-cookie"]
        assert login_cookie.startswith("__Host-login=") and "HttpOnly" in login_cookie and "Secure" in login_cookie
        code_, state = stack.idp.authorize(r.headers["location"], sub("cal"))
        r = await http.get("/auth/callback", params={"code": code_, "state": state})
        assert r.status_code == 302 and r.headers["location"] == "/contacts/7"
        cookies = {c.split("=", 1)[0]: c for c in r.headers.get_list("set-cookie")}
        session, csrf = cookies[SESSION_COOKIE].lower(), cookies[CSRF_COOKIE].lower()
        for flag in ("httponly", "secure", "samesite=lax", "path=/", "max-age=43200"):
            assert flag in session, flag
        assert "httponly" not in csrf and "secure" in csrf and "samesite=strict" in csrf  # the page reads it
        me = await http.get(f"{P}/me")  # admit
        assert me.status_code == 200 and me.json()["name"] == "Cal Clerk"
    async with stack.app.session_factory() as s:  # only the hash is stored, never the cookie value
        stored = (await s.execute(sa.select(SignInSession.id_hash))).scalars().all()
    assert len(stored) == 1 and http.cookies.get(SESSION_COOKIE) not in stored


async def test_prompt_login_or_none_is_passed_on_and_anything_else_refused(stack):
    async with stack.browser() as http:
        r = await http.get("/auth/login")
        assert "prompt" not in parse_qs(urlsplit(r.headers["location"]).query)  # no prompt unless asked
        for prompt in ("login", "none"):
            r = await http.get("/auth/login", params={"prompt": prompt})
            assert r.status_code == 302 and parse_qs(urlsplit(r.headers["location"]).query)["prompt"] == [prompt]
        for bad in ("consent", "select_account", "login none", ""):
            r = await http.get("/auth/login", params={"prompt": bad})
            assert failed_to(r), bad  # deny: never passed on
            assert stack.idp.issuer not in r.headers["location"]


async def test_state_must_match_and_the_callback_is_single_use(stack):
    async with stack.browser() as http:
        r = await http.get("/auth/login")
        code_, state = stack.idp.authorize(r.headers["location"], sub("cal"))
        assert failed_to(await http.get("/auth/callback", params={"code": code_, "state": state + "x"}))  # deny
        assert (await http.get(f"{P}/me")).status_code == 401
        r = await http.get("/auth/login")  # a new attempt
        code_, state = stack.idp.authorize(r.headers["location"], sub("cal"))
        login_cookie = http.cookies.get("__Host-login")
        assert (await http.get("/auth/callback", params={"code": code_, "state": state})).status_code == 302  # admit
        http.cookies.set("__Host-login", login_cookie, domain="demo.test")  # the same callback again
        assert failed_to(await http.get("/auth/callback", params={"code": code_, "state": state}))  # single use


async def test_a_reused_code_is_refused_by_the_provider(stack):
    async with stack.browser() as http:
        r = await http.get("/auth/login")
        code_, state = stack.idp.authorize(r.headers["location"], sub("cal"))
        assert (await http.get("/auth/callback", params={"code": code_, "state": state})).status_code == 302
        r = await http.get("/auth/login")
        _, state2 = stack.idp.authorize(r.headers["location"], sub("cal"))
        assert failed_to(await http.get("/auth/callback", params={"code": code_, "state": state2}))


async def test_pkce_nonce_issuer_audience_and_expiry_are_verified(stack):
    async def attempt(tamper) -> object:
        async with stack.browser() as http:
            r = await http.get("/auth/login")
            code_, state = stack.idp.authorize(r.headers["location"], sub("cal"))
            tamper(code_)
            r = await http.get("/auth/callback", params={"code": code_, "state": state})
            stack.idp.claims_override = {}
            return r
    deny = {
        "pkce": lambda c: stack.idp.codes[c].update(challenge="not-the-challenge"),
        "nonce": lambda c: stack.idp.codes[c].update(nonce="another-nonce"),
        "issuer": lambda c: stack.idp.claims_override.update(iss="https://evil.example.test"),
        "audience": lambda c: stack.idp.claims_override.update(aud="another-client"),
        "expired": lambda c: stack.idp.claims_override.update(exp=int((T0 - timedelta(minutes=5)).timestamp())),
    }
    for name, tamper in deny.items():
        assert failed_to(await attempt(tamper)), name
    assert (await attempt(lambda c: None)).status_code == 302  # admit: untouched


async def test_discovery_must_name_exactly_the_issuer(stack):
    stack.idp.discovery_issuer = "https://other.example.test"
    async with stack.browser() as http:
        assert failed_to(await http.get("/auth/login"))  # deny
    stack.idp.discovery_issuer = ISSUER
    async with stack.browser() as http:
        assert (await http.get("/auth/login")).status_code == 302  # admit (discovery is read once it matches)


async def test_unknown_and_inactive_people_do_not_sign_in(stack):
    async with stack.browser() as http:
        assert failed_to(await sign_in(stack, http, "zed"))  # deny: no identity linked (never by e-mail)
    async with stack.app.session_factory() as s:
        await s.execute(sa.update(User).where(User.login == "nia").values(active=False))
        await s.commit()
    async with stack.browser() as http:
        assert failed_to(await sign_in(stack, http, "nia"))  # deny: deactivated
    async with stack.browser() as http:
        assert (await sign_in(stack, http, "cal")).status_code == 302  # admit


async def test_return_to_is_relative_only():
    for bad in ("https://evil.test/x", "//evil.test", "/\\evil.test", "/a\nb", "x/y", "/" + "a" * 2000, ""):
        assert safe_return_to(bad) == "/", bad
    assert safe_return_to("/contacts/7?tab=roles") == "/contacts/7?tab=roles"  # admit


# ── the session on every request ──────────────────────────────────────────────────────────────────────────────────

async def test_unsafe_methods_need_the_csrf_token_and_the_origin(stack):
    async with stack.browser() as http:
        await sign_in(stack, http, "ivy")
        for headers in ({}, {"Origin": BASE}, {"X-CSRF-Token": http.cookies.get(CSRF_COOKIE)},
                        unsafe(http, Origin="https://evil.test"), unsafe(http, **{"X-CSRF-Token": "forged"})):
            r = await http.post(f"{P}/widgets?code=W1", headers=headers)
            assert r.status_code == 403 and code(r) == "auth.csrf", headers
        assert (await http.post(f"{P}/widgets?code=W1", headers=unsafe(http))).status_code == 200  # admit
        assert (await http.get(f"{P}/me")).status_code == 200  # a safe method needs none


async def test_a_cookie_with_an_authorization_header_is_ambiguous(stack):
    async with stack.browser() as http:
        await sign_in(stack, http, "cal")
        r = await http.get(f"{P}/me", headers={"Authorization": "Bearer x"})
        assert r.status_code == 401 and code(r) == "auth.ambiguous"
        assert (await http.get(f"{P}/me")).status_code == 200  # admit


async def test_idle_expiry_moves_with_interactive_requests_not_background_ones(stack):
    async with stack.browser() as http:
        await sign_in(stack, http, "cal")
        stack.clock.advance(timedelta(minutes=20))
        assert (await http.get(f"{P}/me")).status_code == 200  # interactive: idle now ends at 09:50
        stack.clock.advance(timedelta(minutes=25))
        assert (await http.get(f"{P}/me", headers={"X-Request-Kind": "background"})).status_code == 200  # admit
        stack.clock.advance(timedelta(minutes=6))  # 09:51: the background request did not extend it
        r = await http.get(f"{P}/me")
        assert r.status_code == 401 and code(r) == "auth.unauthenticated"


async def test_the_absolute_expiry_ends_even_a_busy_session(stack):
    async with stack.browser() as http:
        await sign_in(stack, http, "cal")
        for _ in range(35):  # every 20 minutes for 11 h 40
            stack.clock.advance(timedelta(minutes=20))
            assert (await http.get(f"{P}/me")).status_code == 200
        stack.clock.advance(timedelta(minutes=20))  # 12 h
        assert (await http.get(f"{P}/me")).status_code == 401


async def test_signing_in_again_rotates_the_session(stack):
    async with stack.browser() as http:
        await sign_in(stack, http, "cal")
        old = http.cookies.get(SESSION_COOKIE)
        await sign_in(stack, http, "cal")
        assert http.cookies.get(SESSION_COOKIE) != old and (await http.get(f"{P}/me")).status_code == 200  # admit
    async with stack.browser() as stolen:
        stolen.cookies.set(SESSION_COOKIE, old, domain="demo.test")
        assert (await stolen.get(f"{P}/me")).status_code == 401  # the old one was revoked (rotated)
    assert await live_sessions(stack, "cal") == 1


async def test_signing_out_revokes_the_session_and_clears_the_cookies(stack):
    async with stack.browser() as http:
        await sign_in(stack, http, "cal")
        cookie = http.cookies.get(SESSION_COOKIE)
        assert (await http.get("/auth/logout")).status_code == 405
        r = await http.post("/auth/logout", headers={"Origin": BASE})
        assert r.status_code == 403 and code(r) == "auth.csrf"  # deny: a live session needs the token
        r = await http.post("/auth/logout", headers=unsafe(http))
        assert r.status_code == 204 and r.headers["clear-site-data"] == '"cache"'
        assert {c.split("=", 1)[0] for c in r.headers.get_list("set-cookie")} == {SESSION_COOKIE, CSRF_COOKIE}
        assert (await http.get(f"{P}/me")).status_code == 401
    async with stack.browser() as again:
        again.cookies.set(SESSION_COOKIE, cookie, domain="demo.test")
        assert (await again.get(f"{P}/me")).status_code == 401
        assert (await again.post("/auth/logout")).status_code == 204  # no live session: nothing to check, cleared


async def test_deactivation_refuses_the_next_request_and_revokes_every_session(stack):
    async with stack.browser() as cal, stack.browser() as cal2, stack.browser() as ivy:
        await sign_in(stack, cal, "cal")
        await sign_in(stack, cal2, "cal")
        await sign_in(stack, ivy, "ivy")
        assert await live_sessions(stack, "cal") == 2
        r = await ivy.post(f"{P}/identity/users/{await uid(stack.app, 'cal')}/deactivate",
                           headers=unsafe(ivy, **{"X-Reason": "left"}))
        assert r.status_code == 200, r.text
        assert await live_sessions(stack, "cal") == 0  # revoked with the deactivation
        r = await cal.get(f"{P}/me")
        assert r.status_code == 401 and code(r) == "auth.user_inactive"  # said so: the page shows the inactive page
        assert (await ivy.get(f"{P}/me")).status_code == 200  # admit: someone else
        async with stack.app.session_factory() as s:  # active again (an administrator): the old cookie is only
            await s.execute(sa.update(User).where(User.login == "cal").values(active=True))  # signed out
            await s.commit()
        r = await cal2.get(f"{P}/me")
        assert r.status_code == 401 and code(r) == "auth.unauthenticated"
        await sign_in(stack, cal2, "cal")
        assert (await cal2.get(f"{P}/me")).status_code == 200  # admit: signed in again


async def test_a_session_of_a_person_deactivated_behind_its_back_says_inactive(stack):
    async with stack.browser() as http:
        await sign_in(stack, http, "cal")
        async with stack.app.session_factory() as s:  # deactivated without the service (another app, a script)
            await s.execute(sa.update(User).where(User.login == "cal").values(active=False))
            await s.commit()
        r = await http.get(f"{P}/me")
        assert r.status_code == 401 and code(r) == "auth.user_inactive"
        assert await live_sessions(stack, "cal") == 0


# ── Login-as on the session ───────────────────────────────────────────────────────────────────────────────────────

async def test_login_as_rides_on_the_session_in_every_tab_and_r12_holds(stack):
    async with stack.browser() as http:
        await sign_in(stack, http, "ivy")
        r = await http.post(f"{P}/identity/users/{await uid(stack.app, 'cal')}/impersonate", json={"reason": "ticket 9"},
                            headers=unsafe(http))
        assert r.status_code == 200, r.text
        me = (await http.get(f"{P}/me")).json()  # no header: the session carries it
        assert me["name"] == "Cal Clerk" and me["impersonator"]["name"] == "Ivy Impersonator"
        r = await http.patch(f"{P}/identity/users/{await uid(stack.app, 'nia')}/permissions", json={"add": ["shop.read"]},
                             headers=unsafe(http))
        assert r.status_code == 403 and code(r) == "impersonation.identity_write"  # R12
        assert (await http.post(f"{P}/widgets?code=W9", headers=unsafe(http))).status_code == 200  # as Cal
        r = await http.post(f"{P}/identity/impersonation/end", headers=unsafe(http))
        assert r.status_code == 200 and r.json() == {"ended": 1}
        assert (await http.get(f"{P}/me")).json()["name"] == "Ivy Impersonator"  # admit: herself again
    async with stack.app.session_factory() as s:
        assert await s.scalar(sa.select(sa.func.count()).select_from(SignInSession)
                              .where(SignInSession.impersonation_id.is_not(None))) == 0


async def test_the_header_is_not_read_with_a_session(stack):
    async with stack.browser() as ivy:
        await sign_in(stack, ivy, "ivy")
        r = await ivy.post(f"{P}/identity/users/{await uid(stack.app, 'cal')}/impersonate", json={"reason": "x"},
                           headers=unsafe(ivy))
        sid = r.json()["session_id"]
    async with stack.browser() as other:  # Ivy in another browser: her session there does not carry it
        await sign_in(stack, other, "ivy")
        me = (await other.get(f"{P}/me", headers={"X-Impersonation": sid})).json()
        assert me["name"] == "Ivy Impersonator" and me["impersonator"] is None


async def test_signing_out_ends_the_login_as_it_carried(stack):
    async with stack.browser() as http:
        await sign_in(stack, http, "ivy")
        r = await http.post(f"{P}/identity/users/{await uid(stack.app, 'cal')}/impersonate", json={"reason": "x"},
                            headers=unsafe(http))
        sid = r.json()["session_id"]
        assert (await http.post("/auth/logout", headers=unsafe(http))).status_code == 204
    async with stack.app.session_factory() as s:
        row = await s.get(Impersonation, __import__("uuid").UUID(sid))
    assert row.ended_at is not None and row.end_cause == "signed_out"
    async with stack.browser() as http:  # admit: signed in again, she is herself and may start a new one
        await sign_in(stack, http, "ivy")
        assert (await http.get(f"{P}/me")).json()["impersonator"] is None
        r = await http.post(f"{P}/identity/users/{await uid(stack.app, 'cal')}/impersonate", json={"reason": "y"},
                            headers=unsafe(http))
        assert r.status_code == 200


async def test_an_expired_login_as_is_said_once_then_the_session_is_the_person_again(stack):
    async with stack.browser() as http:
        await sign_in(stack, http, "ivy")
        await http.post(f"{P}/identity/users/{await uid(stack.app, 'cal')}/impersonate", json={"reason": "x"},
                        headers=unsafe(http))
        stack.clock.advance(timedelta(minutes=29))
        assert (await http.get(f"{P}/me")).json()["name"] == "Cal Clerk"
        stack.clock.advance(timedelta(minutes=1))
        r = await http.get(f"{P}/me")
        assert r.status_code == 409 and code(r) == "impersonation.ended"  # said once
        assert (await http.get(f"{P}/me")).json()["name"] == "Ivy Impersonator"  # then herself, no header to drop


async def test_deactivating_the_target_ends_the_login_as_of_them(stack):
    async with stack.browser() as ivy, stack.browser() as ava:
        await sign_in(stack, ivy, "ivy")
        await ivy.post(f"{P}/identity/users/{await uid(stack.app, 'nia')}/impersonate", json={"reason": "x"},
                       headers=unsafe(ivy))
        await sign_in(stack, ava, "ava")
        r = await ava.post(f"{P}/identity/users/{await uid(stack.app, 'nia')}/deactivate",
                           headers=unsafe(ava, **{"X-Reason": "left"}))
        assert r.status_code == 200, r.text
    async with stack.app.session_factory() as s:
        rows = (await s.execute(sa.select(Impersonation))).scalars().all()
    assert [r.end_cause for r in rows] == ["user_deactivated"]


# ── no secret in the logs ─────────────────────────────────────────────────────────────────────────────────────────

async def test_no_token_code_cookie_or_secret_reaches_the_logs(stack, caplog):
    caplog.set_level(logging.DEBUG)
    async with stack.browser() as http:
        r = await http.get("/auth/login")
        code_, state = stack.idp.authorize(r.headers["location"], sub("cal"))
        await http.get("/auth/callback", params={"code": code_, "state": state})
        cookies = [http.cookies.get(SESSION_COOKIE), http.cookies.get(CSRF_COOKIE)]
        assert all(cookies)
        await http.post("/auth/logout", headers=unsafe(http))
        assert failed_to(await sign_in(stack, http, "zed"))  # a failure is logged too, with its reason only
    # the server's lines only: the test's own client (the browser) logs the URLs it asks for, its own business
    server = [rec for rec in caplog.records if not (rec.name == "httpx" and f"{BASE}/" in rec.getMessage())]
    assert any(rec.name == "httpx" and "/token" in rec.getMessage() for rec in server)  # the server's IdP calls kept
    text = "\n".join(rec.getMessage() for rec in server)
    assert "login_succeeded" in text and "identity_unknown" in text  # the log is there (positive evidence)
    for secret in [CLIENT_SECRET, code_, state, "eyJ", *[c for c in cookies if c]]:
        assert secret not in text, secret[:8]


async def test_the_session_keeps_the_address_the_network_resolver_sees(stack):
    """Behind the edge proxy every socket is the proxy's: the session (and its security events) keep the browser's
    address from X-Forwarded-For, believed from a trusted proxy only (P1.1b §10)."""
    async def signed_in_from(headers: dict[str, str]) -> str | None:
        async with stack.browser() as http:
            http.headers.update(headers)
            assert (await sign_in(stack, http, "cal")).status_code == 302
        async with stack.app.session_factory() as s:
            return await s.scalar(sa.select(SignInSession.ip).order_by(SignInSession.created_at.desc(),
                                                                    SignInSession.id_hash).limit(1))
    # admit: the trusted proxy's X-Forwarded-For is the browser
    assert await signed_in_from({"X-Test-Peer": PROXY, "X-Forwarded-For": OUTSIDE}) == OUTSIDE
    async with stack.app.session_factory() as s:
        await s.execute(sa.delete(SignInSession))
        await s.commit()
    # deny: anyone else's X-Forwarded-For is ignored, the peer is the address
    assert await signed_in_from({"X-Test-Peer": INSIDE, "X-Forwarded-For": OUTSIDE}) == INSIDE
