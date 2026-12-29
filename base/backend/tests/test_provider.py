"""The identity provider, slice 1 (docs/design/identity-provider.md §3–§6, §13.1), in process: the base's own
sign-in (OidcSignIn + OidcClient) signs in through it, so both sides run for real. Every refusal has its admission
beside it. The controller's conditions (2026-12-17), one block each:
  1 hooks do no I/O; the code is stored before the redirect leaves
  2 code flow only; no request objects; nonce required; prompt=none never shows a page
  3 client_secret_basic only, constant time, secrets hashed, no client without a secret
  4 RS256 with kid; JWKS public only; the key file is the owner's only and never logged
  5 S256Only, and nothing else, enforces PKCE
  6 the provider session: its own cookie, 2 h / 12 h, CSRF on the form, the §9 events
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import html
import logging
import os
import re
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import jwt
import pytest
import pytest_asyncio
import sqlalchemy as sa
from authlib.oauth2.rfc7636 import CodeChallenge
from httpx import ASGITransport, AsyncClient
from joserfc.jwk import RSAKey

from uniops_base import identity
from uniops_base.app import BaseApp, ModuleDef
from uniops_base.clock import FixedClock, use_clock
from uniops_base.identity.models import ExternalIdentity, User
from uniops_base.identity.oidc import OidcClient, OidcSettings
from uniops_base.identity.provider import (IDP_COOKIE, IdentityProvider, ProviderClient, ProviderSettings, S256Only,
                                           SigningKey, SigningKeyError, hash_password, secret_hash)
from uniops_base.identity.provider import ProviderLimits, endpoints, oauth
from uniops_base.identity.provider import crypto
from uniops_base.identity.provider.crypto import verify_password
from uniops_base.identity.provider.models import (Credential, ProviderCode, ProviderFailure, ProviderLock,
                                                  ProviderSession, ProviderToken)
from uniops_base.identity.sign_in import SESSION_COOKIE, OidcSignIn
from tests.conftest import ASYNC_URL, AuditRow
from tests.test_identity import identity_tables  # noqa: F401 — the fixture
from tests.test_impersonation import INSIDE, ON, Shop, peer, seed, widgets
from uniops_base.network import ZoneResolver

BASE = "https://demo.test"
ISSUER = f"{BASE}/idp"
CALLBACK = f"{BASE}/auth/callback"
CLIENT_ID, CLIENT_SECRET = "demo", "a-client-secret-for-tests"
T0 = datetime(2026, 12, 17, 9, 0, tzinfo=timezone.utc)
NETWORK = ZoneResolver.build({"intranet": ["10.10.1.0/24"]}, peer_override=peer)
PASSWORD = {"ava": "ava-pass-1", "cal": "cal-pass-1", "nia": "nia-pass-1"}
_PEM = RSAKey.generate_key(2048).as_pem(private=True)  # once per module (2048-bit generation is slow)
KEY = SigningKey.from_pem(_PEM)
SECURITY = "uniops_base.identity.security"


class _LateASGI(httpx.AsyncBaseTransport):
    """The sign-in's OidcClient talks to the provider in the same app, which exists only after app.create()."""
    api = None

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        return await ASGITransport(app=self.api).handle_async_request(request)


class Stack:
    def __init__(self, app: BaseApp, provider: IdentityProvider, sign_in: OidcSignIn, clock: FixedClock,
                 transport: _LateASGI) -> None:
        self.app, self.provider, self.sign_in, self.clock = app, provider, sign_in, clock
        self.api = app.create()
        sign_in.mount(self.api)
        provider.mount(self.api)
        transport.api = self.api

    def browser(self) -> AsyncClient:
        return AsyncClient(transport=ASGITransport(app=self.api, raise_app_exceptions=False), base_url=BASE,
                           headers={"X-Test-Peer": INSIDE})


def client(**kw) -> ProviderClient:
    return ProviderClient(**{"client_id": CLIENT_ID, "name": "UniOps Demo", "secret_hash": secret_hash(CLIENT_SECRET),
                             "redirect_uris": (CALLBACK,), **kw})


@contextlib.asynccontextmanager
async def make_stack(*, mailer=None, environ=ON, modules_identity=identity.MODULE, clients=None, post_logout=None,
                     key=KEY, **settings):
    """The provider, the base's sign-in through it, and the people with passwords (cal alone has an e-mail)."""
    clock = FixedClock(T0)
    use_clock(clock)
    transport = _LateASGI()
    oidc = OidcClient(OidcSettings(issuer=ISSUER, client_id=CLIENT_ID, client_secret=CLIENT_SECRET,
                                   redirect_uri=CALLBACK, post_logout_redirect_uri=post_logout,
                                   password_change_url=f"{ISSUER}/password/change"), transport=transport)
    sign_in = OidcSignIn(oidc, base_url=BASE)
    provider = IdentityProvider(ProviderSettings(issuer=ISSUER, clients=clients or (client(),), key=key,
                                                   mailer=mailer, **settings))
    app = BaseApp(name="idp", database_url=ASYNC_URL, audit_model=AuditRow, actor=sign_in.current_actor,
                  grants=identity.grants, network=NETWORK, environ=environ,
                  modules=[modules_identity, ModuleDef(name="shop", permissions=Shop(), routers=(widgets,))])
    sign_in.bind(app)
    try:
        provider.bind(app)
        await seed(app)
        async with app.session_factory() as s:
            for login, password in PASSWORD.items():
                uid = await s.scalar(sa.select(User.user_id).where(User.login == login))
                s.add(Credential(user_id=uid, password_hash=hash_password(password, rounds=4), changed_at=T0))
                s.add(ExternalIdentity(user_id=uid, issuer=ISSUER, subject=str(uid), created_at=T0,
                                       created_by_name="SYSTEM"))
            await s.execute(sa.update(User).where(User.login == "cal").values(email="cal@demo.test"))
            await s.commit()
        yield Stack(app, provider, sign_in, clock, transport)
    finally:
        use_clock(None)
        await app.engine.dispose()


@pytest_asyncio.fixture
async def stack(identity_tables, clean, monkeypatch):  # noqa: F811
    monkeypatch.setattr(crypto, "BCRYPT_ROUNDS", 4)  # the passwords below are made at 4: today's cost, no rehash
    async with make_stack() as st:
        yield st


# ── helpers: a browser at the provider, and a client at /token ───────────────────────────────────────────────────

def pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    return verifier, base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()


def authorize_params(challenge: str, **over) -> dict[str, str]:
    p = {"response_type": "code", "client_id": CLIENT_ID, "redirect_uri": CALLBACK, "scope": "openid email profile",
         "state": "st-1", "nonce": "no-1", "code_challenge": challenge, "code_challenge_method": "S256", **over}
    return {k: v for k, v in p.items() if v is not None}


def query(r) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlsplit(r.headers["location"]).query).items()}


def form_of(page: str) -> dict[str, str]:
    return {n: html.unescape(v) for n, v in re.findall(r"name='(csrf|authorize)' value='([^']*)'", page)}


async def password_page(http: AsyncClient, params: dict[str, str]):
    """/authorize without a session: the sign-in page (through its redirect)."""
    r = await http.get("/idp/authorize", params=params)
    assert r.status_code == 302 and r.headers["location"].startswith("/idp/login?"), (r.status_code, r.text[:200])
    page = await http.get(r.headers["location"])
    assert page.status_code == 200 and "Sign in" in page.text and "to UniOps Demo" in page.text
    return page


async def submit(http: AsyncClient, page, login: str, password: str, *, origin: str | None = BASE, csrf=None):
    f = form_of(page.text)
    headers = {"Origin": origin} if origin else {}
    return await http.post("/idp/login", data={"csrf": f["csrf"] if csrf is None else csrf,
                                               "authorize": f["authorize"], "login": login, "password": password},
                           headers=headers)


async def code_for(http: AsyncClient, login: str = "cal", **over) -> tuple[str, str]:
    """A code (and its verifier): through the sign-in page, or at once while the provider session lives."""
    verifier, challenge = pkce()
    r = await http.get("/idp/authorize", params=authorize_params(challenge, **over))
    if r.headers["location"].startswith("/idp/login?"):
        r = await submit(http, await http.get(r.headers["location"]), login, PASSWORD[login])
    assert r.status_code == 302 and r.headers["location"].startswith(CALLBACK + "?"), (r.status_code, r.text[:300])
    q = query(r)
    assert q["iss"] == ISSUER and q["state"] == "st-1"
    return q["code"], verifier


def basic(cid: str = CLIENT_ID, secret: str = CLIENT_SECRET) -> dict[str, str]:
    return {"Authorization": "Basic " + base64.b64encode(f"{cid}:{secret}".encode()).decode()}


async def token(http: AsyncClient, code: str, verifier: str | None, *, headers=None, **extra):
    data = {"grant_type": "authorization_code", "code": code, "redirect_uri": CALLBACK, **extra}
    if verifier is not None:
        data["code_verifier"] = verifier
    return await http.post("/idp/token", data=data, headers=basic() if headers is None else headers)


def events(caplog, action: str) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.name == SECURITY and f"'action': '{action}'" in r.getMessage()]


async def count(st: Stack, model) -> int:
    async with st.app.session_factory() as s:
        return await s.scalar(sa.select(sa.func.count()).select_from(model))


# ── the whole flow: the base signs in through its own provider ───────────────────────────────────────────────────

async def test_the_base_signs_in_through_the_provider(stack):
    async with stack.browser() as http:
        assert (await http.get("/api/v1/me")).status_code == 401  # deny: no session yet
        r = await http.get("/auth/login", params={"return_to": "/contacts"})
        assert r.status_code == 302 and r.headers["location"].startswith(f"{ISSUER}/authorize?")
        r = await http.get(r.headers["location"])
        assert r.headers["location"].startswith("/idp/login?")
        page = await http.get(r.headers["location"])
        r = await submit(http, page, "cal", PASSWORD["cal"])
        assert r.status_code == 302 and r.headers["location"].startswith(CALLBACK)
        r = await http.get(r.headers["location"])
        assert r.status_code == 302 and r.headers["location"] == "/contacts", r.headers.get("location")
        me = await http.get("/api/v1/me")  # admit
        assert me.status_code == 200 and me.json()["name"] == "Cal Clerk"
        assert http.cookies.get(IDP_COOKIE) and http.cookies.get(SESSION_COOKIE)
        assert http.cookies.get(IDP_COOKIE) != http.cookies.get(SESSION_COOKIE)  # two sessions (condition 6)


async def test_the_discovery_lists_only_what_is_offered(stack):
    async with stack.browser() as http:
        d = (await http.get("/idp/.well-known/openid-configuration")).json()
    assert d["issuer"] == ISSUER and d["jwks_uri"] == f"{ISSUER}/jwks"
    assert d["response_types_supported"] == ["code"] and d["grant_types_supported"] == ["authorization_code"]
    assert d["token_endpoint_auth_methods_supported"] == ["client_secret_basic"]
    assert d["code_challenge_methods_supported"] == ["S256"] and d["id_token_signing_alg_values_supported"] == ["RS256"]
    assert d["request_parameter_supported"] is False and d["request_uri_parameter_supported"] is False


# ── condition 1: hooks do no I/O; the code is stored before the redirect leaves ──────────────────────────────────

def test_the_authlib_module_cannot_reach_the_database():
    src = Path(oauth.__file__).read_text()
    imports = "\n".join(line for line in src.splitlines() if line.startswith(("import ", "from ")))
    for banned in ("sqlalchemy", "asyncpg", "uniops_base.app", "uniops_base.db", "httpx"):
        assert banned not in imports, banned
    assert "await " not in src and "async def" not in src  # nothing in it can wait on I/O
    assert "from uniops_base.identity.provider.crypto import" in imports  # positive: the scan read the imports


def test_a_hook_outside_a_request_context_raises_instead_of_looking_anything_up():
    grant = oauth.CodeGrant.__new__(oauth.CodeGrant)
    with pytest.raises(RuntimeError, match="outside a request's context"):  # deny
        grant.query_authorization_code("x", client())
    ctx = oauth.HookContext(issuer=ISSUER, key=KEY, now=0, id_token_ttl=300, access_token_ttl=300)
    assert oauth.run_with(ctx, lambda: grant.query_authorization_code("x", client())) is None  # admit: reads ctx


async def test_a_code_that_could_not_be_stored_never_leaves(stack, monkeypatch):
    verifier, challenge = pkce()
    async with stack.browser() as http:
        page = await password_page(http, authorize_params(challenge))
        monkeypatch.setattr(endpoints, "_INSERT_CODE", sa.text("INSERT INTO no_such_table VALUES (:h)"))
        r = await submit(http, page, "cal", PASSWORD["cal"])
        assert r.status_code == 500 and "location" not in r.headers  # deny: an error page, no redirect
        assert "code=" not in r.text and "Sign-in could not finish" in r.text
        monkeypatch.undo()
        r = await http.get("/idp/authorize", params=authorize_params(challenge))  # the session is there now
        assert r.status_code == 302 and "code" in query(r)  # admit
    assert await count(stack, ProviderCode) == 1


async def test_only_the_codes_hash_is_stored(stack):
    async with stack.browser() as http:
        code, _ = await code_for(http)
    async with stack.app.session_factory() as s:
        stored = (await s.execute(sa.select(ProviderCode.code_hash))).scalars().all()
    assert stored == [hashlib.sha256(code.encode()).hexdigest()] and code not in stored


# ── condition 2: code flow only; no request objects; nonce; prompt=none ──────────────────────────────────────────

@pytest.mark.parametrize("response_type", ["token", "id_token", "code id_token", "code token", "id_token token"])
async def test_implicit_and_hybrid_are_refused(stack, response_type):
    async with stack.browser() as http:
        await code_for(http)  # signed in: the refusal is not about the session
        _, challenge = pkce()
        r = await http.get("/idp/authorize", params=authorize_params(challenge, response_type=response_type))
        assert r.status_code == 302 and r.headers["location"].startswith(CALLBACK)
        q = query(r)
        assert q["error"] == "unsupported_response_type" and "code" not in q and "access_token" not in q
        assert "#" not in r.headers["location"]


@pytest.mark.parametrize("param,error", [("request", "request_not_supported"),
                                         ("request_uri", "request_uri_not_supported")])
async def test_request_objects_are_refused(stack, param, error):
    async with stack.browser() as http:
        await code_for(http)
        _, challenge = pkce()
        r = await http.get("/idp/authorize", params=authorize_params(challenge, **{param: "eyJhbGciOi.x.y"}))
        assert query(r)["error"] == error and "code" not in query(r)  # deny
        r = await http.get("/idp/authorize", params=authorize_params(challenge))
        assert "code" in query(r)  # admit


@pytest.mark.parametrize("param,error", [("request", "request_not_supported"),
                                         ("request_uri", "request_uri_not_supported")])
async def test_a_request_object_is_refused_before_anything_inside_it_is_missed(stack, param, error):
    """The suite puts PKCE, nonce and state inside the request object: the answer must still be *_not_supported,
    not a complaint about what is inside (found by the conformance run)."""
    async with stack.browser() as http:
        await code_for(http)
        bare = {"response_type": "code", "client_id": CLIENT_ID, "redirect_uri": CALLBACK, "scope": "openid",
                "state": "st-1", param: "eyJhbGciOiJub25lIn0.e30."}
        r = await http.get("/idp/authorize", params=bare)
        assert r.headers["location"].startswith(CALLBACK + "?") and query(r)["error"] == error  # deny, at the client
        assert "code" not in query(r)
        r = await http.get("/idp/authorize", params={**bare, "redirect_uri": f"{BASE}/elsewhere"})
        assert r.status_code == 400 and "location" not in r.headers  # an unregistered redirect URI: our page


@pytest.mark.parametrize("missing", ["nonce", "state"])
async def test_nonce_and_state_are_required(stack, missing):
    async with stack.browser() as http:
        await code_for(http)
        _, challenge = pkce()
        r = await http.get("/idp/authorize", params=authorize_params(challenge, **{missing: None}))
        assert query(r)["error"] == "invalid_request" and "code" not in query(r)  # deny


async def test_the_openid_scope_and_the_query_response_mode_are_required(stack):
    async with stack.browser() as http:
        await code_for(http)
        _, challenge = pkce()
        r = await http.get("/idp/authorize", params=authorize_params(challenge, scope="email profile"))
        assert query(r)["error"] == "invalid_scope"
        r = await http.get("/idp/authorize", params=authorize_params(challenge, response_mode="fragment"))
        assert r.headers["location"].startswith(CALLBACK + "?") and query(r)["error"] == "invalid_request"
        r = await http.get("/idp/authorize", params=authorize_params(challenge, response_mode="query"))
        assert "code" in query(r)  # admit


async def test_prompt_none_without_a_session_answers_login_required_and_never_shows_a_page(stack):
    _, challenge = pkce()
    async with stack.browser() as http:
        r = await http.get("/idp/authorize", params=authorize_params(challenge, prompt="none"))
        assert r.status_code == 302 and r.headers["location"].startswith(CALLBACK + "?")  # deny: to the client
        assert query(r) == {"error": "login_required", "state": "st-1", "iss": ISSUER}
        await code_for(http)
        r = await http.get("/idp/authorize", params=authorize_params(challenge, prompt="none"))
        assert "code" in query(r)  # admit: with a session it answers at once
        stack.clock.advance(timedelta(minutes=10))
        r = await http.get("/idp/authorize", params=authorize_params(challenge, prompt="none", max_age="60"))
        assert query(r)["error"] == "login_required"  # too old for max_age: still never a page


async def test_prompt_login_and_max_age_ask_for_the_password_again(stack):
    _, challenge = pkce()
    async with stack.browser() as http:
        await code_for(http)
        stack.clock.advance(timedelta(minutes=10))
        r = await http.get("/idp/authorize", params=authorize_params(challenge))
        assert "code" in query(r)  # admit: the session answers
        for over in ({"prompt": "login"}, {"max_age": "300"}):
            stack.clock.advance(timedelta(minutes=10))  # the last sign-in is 10 min old each time
            page = await password_page(http, authorize_params(challenge, **over))  # deny: the page again
            r = await submit(http, page, "cal", PASSWORD["cal"])
            assert "code" in query(r)  # and it completes (no loop back to the page)
        r = await http.get("/idp/authorize", params=authorize_params(challenge, max_age="3600"))
        assert "code" in query(r)  # admit: recent enough


@pytest.mark.parametrize("over", [{"client_id": "nobody"}, {"redirect_uri": f"{BASE}/elsewhere"},
                                  {"redirect_uri": CALLBACK + "/"}, {"client_id": None}])
async def test_an_unknown_client_or_redirect_uri_gets_our_page_never_a_redirect(stack, caplog, over):
    caplog.set_level(logging.INFO, logger=SECURITY)
    _, challenge = pkce()
    async with stack.browser() as http:
        r = await http.get("/idp/authorize", params=authorize_params(challenge, **over))
        assert r.status_code == 400 and "location" not in r.headers and "not valid" in r.text  # deny
        assert r.headers["x-frame-options"] == "DENY"
    assert len(events(caplog, "idp_client_refused")) == 1


async def test_authorize_by_post_with_a_form_works_as_get(stack):
    """OIDC Core 3.1.2.1: GET and POST. Found by the conformance run (oidcc-ensure-post-request-succeeds: 405)."""
    _, challenge = pkce()
    async with stack.browser() as http:
        r = await http.post("/idp/authorize", data=authorize_params(challenge))
        assert r.status_code == 302 and r.headers["location"].startswith("/idp/login?")  # admit: no session, the page
        await code_for(http)
        r = await http.post("/idp/authorize", data=authorize_params(challenge))
        assert r.status_code == 302 and "code" in query(r) and query(r)["iss"] == ISSUER  # admit: the session answers
        r = await http.post("/idp/authorize", data=authorize_params(challenge, nonce=None))
        assert query(r)["error"] == "invalid_request"  # the same rules as GET
        r = await http.post("/idp/authorize", json=authorize_params(challenge))
        assert r.status_code == 400 and "location" not in r.headers  # deny: not a form
        r = await http.post("/idp/authorize?client_id=demo", data=authorize_params(challenge))
        assert r.status_code == 400 and "location" not in r.headers  # deny: a query and a form at once
        r = await http.put("/idp/authorize", data=authorize_params(challenge))
        assert r.status_code == 405


async def test_a_repeated_parameter_is_refused(stack):
    _, challenge = pkce()
    async with stack.browser() as http:
        p = urlencode(authorize_params(challenge)) + "&redirect_uri=" + CALLBACK
        r = await http.get(f"/idp/authorize?{p}")
        assert r.status_code == 400 and "location" not in r.headers


# ── condition 3: client_secret_basic only, constant time, hashed, no client without a secret ────────────────────

async def test_only_client_secret_basic_authenticates_a_client(stack, caplog):
    caplog.set_level(logging.INFO, logger=SECURITY)
    async with stack.browser() as http:
        code, verifier = await code_for(http)
        r = await token(http, code, verifier, headers={}, client_id=CLIENT_ID, client_secret=CLIENT_SECRET)
        assert r.status_code == 401 and r.json()["error"] == "invalid_client"  # deny: client_secret_post
        r = await token(http, code, verifier, headers=basic(secret="wrong"))
        assert r.status_code == 401 and r.json()["error"] == "invalid_client"  # deny: a wrong secret
        r = await token(http, code, verifier, headers=basic(cid="nobody"))
        assert r.status_code == 401
        r = await token(http, code, verifier)  # admit: the code was not burnt by the refused attempts
        assert r.status_code == 200, r.text
        body = r.json()
        assert set(body) >= {"access_token", "id_token", "token_type", "expires_in"} and "refresh_token" not in body
        assert r.headers["cache-control"] == "no-store"
    reasons = [re.search(r"'reason': '(\w+)'", m).group(1) for m in events(caplog, "idp_client_refused")]
    assert reasons == ["no_basic_auth", "wrong_secret", "unknown_client"]


def test_secrets_are_compared_in_constant_time(monkeypatch):
    calls = []
    real = oauth.secret_matches.__globals__["hmac"].compare_digest
    monkeypatch.setattr(oauth.secret_matches.__globals__["hmac"], "compare_digest",
                        lambda a, b: calls.append(1) or real(a, b))
    c = client()
    assert c.check_client_secret(CLIENT_SECRET) and calls  # admit, through compare_digest
    assert not c.check_client_secret("wrong") and not c.check_client_secret("") and len(calls) == 2  # deny


def test_a_client_keeps_only_its_secrets_hash_and_needs_one():
    c = client()
    assert CLIENT_SECRET not in repr(c) and c.secret_hash == hashlib.sha256(CLIENT_SECRET.encode()).hexdigest()
    for bad in ("", CLIENT_SECRET, "0" * 63):  # no secret, a plain secret, not a SHA-256
        with pytest.raises(ValueError, match="no secret"):
            client(secret_hash=bad)
    with pytest.raises(ValueError, match="https"):
        client(redirect_uris=("http://demo.test/auth/callback",))
    with pytest.raises(ValueError, match="no redirect"):
        client(redirect_uris=())
    for grant_type in ("refresh_token", "client_credentials", "password"):
        assert not c.check_grant_type(grant_type)
    assert c.check_grant_type("authorization_code") and c.check_endpoint_auth_method("client_secret_basic", "token")
    assert not c.check_endpoint_auth_method("client_secret_post", "token")


# ── the code: once, 60 s, bound to its client, redirect URI and verifier ─────────────────────────────────────────

async def test_a_code_works_once_and_its_second_use_revokes_what_the_first_gave(stack, caplog):
    caplog.set_level(logging.INFO, logger=SECURITY)
    async with stack.browser() as http:
        code, verifier = await code_for(http)
        r = await token(http, code, verifier)
        access = r.json()["access_token"]
        bearer = {"Authorization": f"Bearer {access}"}
        assert (await http.get("/idp/userinfo", headers=bearer)).status_code == 200  # admit
        r = await token(http, code, verifier)
        assert r.status_code == 400 and r.json()["error"] == "invalid_grant"  # deny: a second use
        assert (await http.get("/idp/userinfo", headers=bearer)).status_code == 401  # and the first's token is gone
    assert any("code_reused" in m for m in events(caplog, "idp_client_refused"))


async def test_a_code_lasts_60_seconds(stack):
    async with stack.browser() as http:
        code, verifier = await code_for(http)
        stack.clock.advance(timedelta(seconds=61))
        assert (await token(http, code, verifier)).json()["error"] == "invalid_grant"  # deny
        code, verifier = await code_for(http, login="cal")
        stack.clock.advance(timedelta(seconds=59))
        assert (await token(http, code, verifier)).status_code == 200  # admit


async def test_a_code_is_bound_to_its_redirect_uri(stack):
    async with stack.browser() as http:
        code, verifier = await code_for(http)
        r = await token(http, code, verifier, redirect_uri=f"{BASE}/other")
        assert r.json()["error"] == "invalid_grant"  # deny (and the code is used: no retry with the right one)


async def test_a_code_is_bound_to_its_client(stack):
    other = ProviderClient(client_id="other", name="Other", secret_hash=secret_hash("other-secret"),
                           redirect_uris=(CALLBACK,))
    stack.provider.clients["other"] = other
    async with stack.browser() as http:
        code, verifier = await code_for(http)
        r = await token(http, code, verifier, headers=basic("other", "other-secret"))
        assert r.json()["error"] == "invalid_grant"  # deny: another client's code
        assert (await token(http, code, verifier)).status_code == 200  # admit: not burnt by the other client


# ── condition 4: RS256 with kid; JWKS public only; the key file ──────────────────────────────────────────────────

async def test_the_id_token_is_rs256_with_the_keys_kid_and_the_jwks_is_public_only(stack):
    async with stack.browser() as http:
        code, verifier = await code_for(http)
        id_token = (await token(http, code, verifier)).json()["id_token"]
        jwks = (await http.get("/idp/jwks")).json()
    header = jwt.get_unverified_header(id_token)
    assert header["alg"] == "RS256" and header["kid"] == KEY.kid
    [jwk] = jwks["keys"]
    assert jwk["kid"] == KEY.kid and jwk["kty"] == "RSA" and {"n", "e"} <= set(jwk)
    assert not {"d", "p", "q", "dp", "dq", "qi"} & set(jwk)  # deny: no private part
    claims = jwt.decode(id_token, jwt.PyJWK(jwk).key, algorithms=["RS256"], audience=CLIENT_ID,
                        options={"verify_exp": False, "verify_iat": False})
    async with stack.app.session_factory() as s:
        cal = await s.scalar(sa.select(User.user_id).where(User.login == "cal"))
        sid = await s.scalar(sa.select(ProviderSession.sid))
    assert claims["iss"] == ISSUER and claims["sub"] == str(cal) and claims["nonce"] == "no-1"
    assert claims["sid"] == sid and claims["amr"] == ["pwd"] and claims["exp"] - claims["iat"] == 300
    assert claims["auth_time"] == int(T0.timestamp()) and "role" not in claims and "roles" not in claims
    # the person's claims come from /userinfo only (OIDC Core 5.4), even with the email and profile scopes
    assert not {"email", "email_verified", "name"} & set(claims)


def test_the_key_file_must_be_the_owners_only(tmp_path):
    p = tmp_path / "idp.pem"
    p.write_bytes(_PEM)
    os.chmod(p, 0o644)
    with pytest.raises(SigningKeyError, match="chmod 600"):  # deny
        SigningKey.from_file(str(p))
    os.chmod(p, 0o600)
    assert SigningKey.from_file(str(p)).kid == KEY.kid  # admit


def test_the_key_is_never_shown_and_must_be_a_private_rsa_key():
    assert repr(KEY) == f"SigningKey(kid={KEY.kid!r})" and "PRIVATE" not in str(KEY)
    public = RSAKey.import_key(_PEM).as_pem(private=False)
    with pytest.raises(SigningKeyError, match="no private part"):
        SigningKey.from_pem(public)
    with pytest.raises(SigningKeyError) as e:
        SigningKey.from_pem(b"-----BEGIN PRIVATE KEY-----\nnot-a-key\n-----END PRIVATE KEY-----\n")
    assert "not-a-key" not in str(e.value)


# ── condition 5: S256Only enforces PKCE ──────────────────────────────────────────────────────────────────────────

def test_the_registered_pkce_extension_is_s256only_and_not_authlibs_default():
    server = oauth.build_server()
    [(grant_cls, extensions)] = server._authorization_grants
    assert grant_cls is oauth.CodeGrant
    pkce_ext = [e for e in extensions if isinstance(e, CodeChallenge)]
    assert len(pkce_ext) == 1 and type(pkce_ext[0]) is S256Only and pkce_ext[0].required


@pytest.mark.parametrize("over", [{"code_challenge": None, "code_challenge_method": None},
                                  {"code_challenge_method": None}, {"code_challenge_method": "plain"}])
async def test_pkce_s256_is_required_of_a_confidential_client(stack, over):
    _, challenge = pkce()
    async with stack.browser() as http:
        await code_for(http)
        r = await http.get("/idp/authorize", params=authorize_params(challenge, **over))
        assert query(r)["error"] == "invalid_request" and "code" not in query(r)  # deny


async def test_the_token_needs_the_right_verifier(stack):
    async with stack.browser() as http:
        code, _ = await code_for(http)
        assert (await token(http, code, None)).json()["error"] == "invalid_request"  # deny: no verifier
        code, _ = await code_for(http)
        assert (await token(http, code, secrets.token_urlsafe(48))).json()["error"] == "invalid_grant"  # deny
        code, verifier = await code_for(http)
        assert (await token(http, code, verifier)).status_code == 200  # admit


# ── condition 6: the provider session ────────────────────────────────────────────────────────────────────────────

async def test_the_provider_session_cookie_and_its_row(stack):
    verifier, challenge = pkce()
    async with stack.browser() as http:
        page = await password_page(http, authorize_params(challenge))
        r = await submit(http, page, "cal", PASSWORD["cal"])
        cookie = next(c for c in r.headers.get_list("set-cookie") if c.startswith(f"{IDP_COOKIE}=")).lower()
        for flag in ("httponly", "secure", "samesite=lax", "path=/", "max-age=43200"):
            assert flag in cookie, flag
        value = http.cookies.get(IDP_COOKIE)
    async with stack.app.session_factory() as s:
        [row] = (await s.execute(sa.select(ProviderSession))).scalars().all()
    assert row.id_hash == hashlib.sha256(value.encode()).hexdigest() and value not in (row.id_hash, row.sid)
    assert row.idle_expires_at == T0 + timedelta(hours=2) and row.absolute_expires_at == T0 + timedelta(hours=12)


async def test_the_provider_session_outlives_the_modules_and_has_its_own_timeouts(stack):
    _, challenge = pkce()
    async with stack.browser() as http:
        await code_for(http)
        http.cookies.delete(SESSION_COOKIE)  # the module's session is another one: nothing changes here
        stack.clock.advance(timedelta(hours=1, minutes=59))
        assert "code" in query(await http.get("/idp/authorize", params=authorize_params(challenge)))  # admit
        stack.clock.advance(timedelta(hours=2, seconds=1))  # idle past 2 h since that use
        await password_page(http, authorize_params(challenge))  # deny
    async with stack.browser() as http:  # absolute: 12 h even when used every hour
        await code_for(http)
        for _ in range(11):
            stack.clock.advance(timedelta(hours=1))
            assert "code" in query(await http.get("/idp/authorize", params=authorize_params(challenge)))
        stack.clock.advance(timedelta(hours=1))
        await password_page(http, authorize_params(challenge))


async def test_a_deactivated_persons_provider_session_ends(stack):
    _, challenge = pkce()
    async with stack.browser() as http:
        await code_for(http)
        async with stack.app.session_factory() as s:
            await s.execute(sa.update(User).where(User.login == "cal").values(active=False))
            await s.commit()
        await password_page(http, authorize_params(challenge))  # deny
        page = await password_page(http, authorize_params(challenge))
        r = await submit(http, page, "cal", PASSWORD["cal"])  # the right password is not enough
        assert r.status_code == 401 and endpoints.WRONG in r.text
    async with stack.app.session_factory() as s:
        assert (await s.scalar(sa.select(ProviderSession.end_cause))) == "inactive"


async def test_the_sign_in_form_needs_its_origin_and_csrf_token(stack, caplog):
    caplog.set_level(logging.INFO, logger=SECURITY)
    _, challenge = pkce()
    async with stack.browser() as http:
        page = await password_page(http, authorize_params(challenge))
        for kw in ({"origin": None}, {"origin": "https://evil.test"}, {"csrf": "forged"}, {"csrf": ""}):
            r = await submit(http, page, "cal", PASSWORD["cal"], **kw)
            assert r.status_code == 403 and IDP_COOKIE not in r.headers.get("set-cookie", ""), kw  # deny
        r = await submit(http, page, "cal", PASSWORD["cal"])
        assert r.status_code == 302 and "code" in query(r)  # admit
    assert len(events(caplog, "idp_sign_in_failed")) == 4


async def test_the_password_check_never_stops_other_requests(stack, monkeypatch):
    """bcrypt costs 100-300 ms of CPU: on the event loop, two sign-ins would stop every request of the process."""
    inside, lock = [0], threading.Lock()

    def slow_verify(password, password_hash):  # blocking, as bcrypt is
        with lock:
            inside[0] += 1
        time.sleep(0.3)
        with lock:
            inside[0] -= 1
        return verify_password(password, password_hash)

    _, challenge = pkce()
    async with stack.browser() as a, stack.browser() as b, stack.browser() as other:
        pages = [await password_page(a, authorize_params(challenge)), await password_page(b, authorize_params(challenge))]
        monkeypatch.setattr(endpoints, "verify_password", slow_verify)

        async def cheap() -> float:
            deadline = time.perf_counter() + 2
            while inside[0] == 0:  # wait until a password check is running (never seen if it holds the loop)
                assert time.perf_counter() < deadline, "the event loop never ran while a password was checked"
                await asyncio.sleep(0.005)
            t = time.perf_counter()
            r = await other.get("/idp/.well-known/openid-configuration")
            assert r.status_code == 200
            return time.perf_counter() - t

        ra, rb, took = await asyncio.gather(submit(a, pages[0], "cal", PASSWORD["cal"]),
                                            submit(b, pages[1], "ava", PASSWORD["ava"]), cheap())
    assert took < 0.1, took  # deny: not held behind the two checks
    assert ra.status_code == rb.status_code == 302 and "code" in query(ra) and "code" in query(rb)  # admit


async def test_the_sign_in_page_lets_a_browser_send_its_origin_and_posts_only_where_it_may(stack):
    """A page served with Referrer-Policy: no-referrer makes a browser send `Origin: null` on its own form POST: every
    browser sign-in was refused (12-17). The header is pinned; `Origin: null` stays refused."""
    other = ProviderClient(client_id="other", name="Other", secret_hash=secret_hash("other-secret"),
                           redirect_uris=("https://other.test:8443/auth/callback",))
    two = IdentityProvider(ProviderSettings(issuer=ISSUER, clients=(client(), other), key=KEY))
    assert two.form_action == "'self' https://demo.test https://other.test:8443"  # every client's callback
    _, challenge = pkce()
    async with stack.browser() as http:
        page = await password_page(http, authorize_params(challenge))
        assert page.headers["referrer-policy"] == "same-origin"  # never no-referrer
        csp = page.headers["content-security-policy"]
        assert "default-src 'none'" in csp and "form-action 'self' https://demo.test" in csp
        r = await submit(http, page, "cal", PASSWORD["cal"], origin="null")
        assert r.status_code == 403  # deny: an opaque origin
        r = await submit(http, page, "cal", "wrong")
        assert r.status_code == 401 and r.headers["referrer-policy"] == "same-origin"
        assert "form-action" in r.headers["content-security-policy"]


async def test_every_failure_says_the_same_and_is_logged_with_its_reason(stack, caplog):
    caplog.set_level(logging.INFO, logger=SECURITY)
    _, challenge = pkce()
    async with stack.browser() as http:
        bodies = []
        for login, password in (("cal", "wrong"), ("nobody", "x"), ("ivy", "anything")):  # ivy has no password
            page = await password_page(http, authorize_params(challenge))
            r = await submit(http, page, login, password)
            assert r.status_code == 401 and endpoints.WRONG in r.text and IDP_COOKIE not in http.cookies
            bodies.append(re.sub(r"value='[^']*'", "", r.text))
        assert len(set(bodies)) == 1  # the page cannot tell an unknown name from a wrong password
        page = await password_page(http, authorize_params(challenge))
        assert (await submit(http, page, "CAL@demo.test", PASSWORD["cal"])).status_code == 302  # admit: by e-mail
    failed = events(caplog, "idp_sign_in_failed")
    assert [re.search(r"'reason': '(\w+)'", m).group(1) for m in failed] == ["wrong_password", "unknown_name",
                                                                           "no_password"]
    assert len(events(caplog, "idp_sign_in_succeeded")) == 1


# ── §5.3 the lockout ──────────────────────────────────────────────────────────────────────────────────────────────

async def tries(st: Stack, http: AsyncClient, login: str, password: str, n: int) -> list[int]:
    _, challenge = pkce()
    out = []
    for _ in range(n):
        out.append((await submit(http, await password_page(http, authorize_params(challenge)), login, password))
                   .status_code)
    return out


def lockout(st: Stack, **kw) -> None:
    import dataclasses
    st.provider.settings = dataclasses.replace(st.provider.settings, limits=ProviderLimits(**kw))


async def test_five_failures_from_one_address_lock_the_person_there_for_15_minutes_then_it_unlocks(stack, caplog):
    caplog.set_level(logging.INFO, logger=SECURITY)
    _, challenge = pkce()
    async with stack.browser() as http:
        assert await tries(stack, http, "cal", "wrong", 4) == [401] * 4
        assert await tries(stack, http, "cal", "wrong", 1) == [429]  # the 5th from this address locks (LOCK_PAIR 5)
        r = await submit(http, await password_page(http, authorize_params(challenge)), "cal", PASSWORD["cal"])
        assert r.status_code == 429 and endpoints.LOCKED in r.text and IDP_COOKIE not in http.cookies  # deny
        r = await submit(http, await password_page(http, authorize_params(challenge)), "CAL@demo.test",
                         PASSWORD["cal"])
        assert r.status_code == 429  # by e-mail too: the lock is the person's, not the name typed
        assert (await code_for(http, "ava"))[0]  # admit: someone else from the same address is not locked
        http.cookies.clear()
        stack.clock.advance(timedelta(minutes=14, seconds=59))
        assert await tries(stack, http, "cal", PASSWORD["cal"], 1) == [429]
        stack.clock.advance(timedelta(seconds=1))
        assert (await code_for(http, "cal"))[0]  # admit: it unlocked by itself
    locked = events(caplog, "idp_account_address_locked")
    assert len(locked) == 1 and "'by': 'limit'" in locked[0] and "'user_name': 'Cal" in locked[0]
    assert not events(caplog, "idp_account_locked")  # the account is not locked everywhere
    reasons = [re.search(r"'reason': '(\w+)'", m).group(1) for m in events(caplog, "idp_sign_in_failed")]
    assert reasons == ["wrong_password"] * 5 + ["locked"] * 3
    assert await count(stack, ProviderLock) == 1


async def test_an_unlocked_lock_lets_the_person_in_at_once(stack):
    async with stack.browser() as http:
        assert await tries(stack, http, "cal", "wrong", 5) == [401] * 4 + [429]
        assert await tries(stack, http, "cal", PASSWORD["cal"], 1) == [429]  # deny
        async with stack.app.session_factory() as s:  # as Unlock sets it (tests/test_unlock.py)
            await s.execute(sa.update(ProviderLock).values(unlocked_at=stack.clock.now()))
            await s.commit()
        assert (await code_for(http, "cal"))[0]  # admit: no wait for the 15 minutes


async def test_parallel_guesses_get_no_more_password_checks_than_the_limit(stack, monkeypatch):
    """30 wrong passwords at once and the right one among them, from one address (limit 5 there): every attempt is
    counted before its password is checked, so at most 5 checks run against cal's hash, and the right password is no
    way past it."""
    checked, lock = [0], threading.Lock()

    def slow_verify(password, password_hash):  # blocking, as bcrypt is: the requests pile up behind it
        if password_hash is not None:
            with lock:
                checked[0] += 1
        time.sleep(0.05)
        return verify_password(password, password_hash)

    _, challenge = pkce()
    browsers = [stack.browser() for _ in range(31)]
    try:
        pages = [await password_page(b, authorize_params(challenge)) for b in browsers]
        monkeypatch.setattr(endpoints, "verify_password", slow_verify)
        out = await asyncio.gather(*(submit(b, p, "cal", PASSWORD["cal"] if i == 15 else f"guess-{i}")
                                     for i, (b, p) in enumerate(zip(browsers, pages, strict=True))))
    finally:
        for b in browsers:
            await b.aclose()
    codes = [r.status_code for r in out]
    assert checked[0] <= 5, checked[0]  # deny: never more checks than the limit, however many arrive at once
    assert codes.count(401) <= 5 and set(codes) <= {401, 429, 302}, codes
    assert all(endpoints.LOCKED in r.text for r in out if r.status_code == 429)
    async with stack.browser() as http:  # and once they have failed, cal is locked: the right password is refused
        if codes.count(401) == 5:
            assert await tries(stack, http, "cal", PASSWORD["cal"], 1) == [429]
    monkeypatch.undo()
    async with stack.browser() as http:  # admit: someone else is not held up by it (the address is under its 300)
        assert (await code_for(http, "ava"))[0]


async def test_the_right_password_is_refused_when_failures_in_parallel_locked_the_account_meanwhile(stack,
                                                                                                    monkeypatch):
    """The lock is checked again after the password check: one that landed meanwhile refuses the right password."""
    real = endpoints.IdentityProvider._release

    async def lock_meanwhile(self, keys, ids, now):
        async with self.app.engine.begin() as c:  # as nine failures in parallel and a tenth would
            await c.execute(endpoints._LOCK, {"key": keys[0], "uid": None, "now": now,
                                              "until": now + timedelta(minutes=15)})
        return await real(self, keys, ids, now)

    async with stack.browser() as http:
        monkeypatch.setattr(endpoints.IdentityProvider, "_release", lock_meanwhile)
        assert await tries(stack, http, "cal", PASSWORD["cal"], 1) == [429]  # deny
        assert IDP_COOKIE not in http.cookies
    async with stack.app.session_factory() as s:
        assert await s.scalar(sa.select(sa.func.count()).select_from(ProviderFailure)
                              .where(ProviderFailure.key.like("user:%"))) == 0  # its reservation went


async def test_a_locked_name_nobody_has_looks_the_same_as_a_locked_account(stack):
    _, challenge = pkce()
    async with stack.browser() as http:
        await tries(stack, http, "nobody", "x", 5)
        await tries(stack, http, "cal", "wrong", 5)
        bodies = []
        for login in ("NOBODY", "cal"):
            r = await submit(http, await password_page(http, authorize_params(challenge)), login, "x")
            assert r.status_code == 429 and endpoints.LOCKED in r.text
            bodies.append(re.sub(r"value='[^']*'", "", r.text))
        assert bodies[0] == bodies[1]  # the page tells nobody whether the name exists


async def test_only_failures_within_15_minutes_count_and_a_sign_in_that_works_starts_again(stack):
    async with stack.browser() as http:
        assert await tries(stack, http, "cal", "wrong", 4) == [401] * 4
        stack.clock.advance(timedelta(minutes=15, seconds=1))
        assert await tries(stack, http, "cal", "wrong", 4) == [401] * 4  # the first four are out of the window
        assert (await code_for(http, "cal"))[0]
        http.cookies.clear()
        assert await tries(stack, http, "cal", "wrong", 4) == [401] * 4  # the sign-in started the count again
        assert await tries(stack, http, "cal", "wrong", 1) == [429]  # deny: the fifth in a row from here still locks
    async with stack.app.session_factory() as s:  # the pair's lock takes the pair's failures; the address keeps all
        keys = (await s.scalars(sa.select(ProviderFailure.key))).all()  # 13, and the account its last 5 (under 30)
    assert sorted(k.split(":")[0] for k in keys) == ["ip"] * 13 + ["user"] * 5 and not any("@" in k for k in keys)


async def test_the_right_password_of_a_deactivated_person_is_not_a_failure(stack):
    async with stack.app.session_factory() as s:
        await s.execute(sa.update(User).where(User.login == "cal").values(active=False))
        await s.commit()
    async with stack.browser() as http:
        assert await tries(stack, http, "cal", PASSWORD["cal"], 12) == [401] * 12
    assert await count(stack, ProviderLock) == 0 and await count(stack, ProviderFailure) == 0


async def test_one_address_cannot_lock_many_people_in_a_row(stack, caplog):
    caplog.set_level(logging.INFO, logger=SECURITY)
    lockout(stack, account_limit=3, address_limit=5)
    _, challenge = pkce()
    async with stack.browser() as http:
        assert [s for login in ("ava", "cal", "nia", "x1", "x2") for s in await tries(stack, http, login, "w", 1)] \
            == [401, 401, 401, 401, 429]
        r = await submit(http, await password_page(http, authorize_params(challenge)), "nia", PASSWORD["nia"])
        assert r.status_code == 429 and endpoints.LOCKED in r.text  # deny: the address is locked, for everyone
        http.headers["X-Test-Peer"] = "10.10.1.77"
        assert (await code_for(http, "nia"))[0]  # admit: from another address (nia is not locked)
    assert len(events(caplog, "idp_address_locked")) == 1 and not events(caplog, "idp_account_locked")


async def test_5_an_office_behind_one_address_mistyping_its_own_accounts_is_not_locked_out(stack, caplog):
    """#5: fifteen failures from one address, on three accounts (each locked there in its turn): the address is not
    locked, so a fourth person there signs in."""
    caplog.set_level(logging.INFO, logger=SECURITY)
    async with stack.browser() as http:
        for login in ("cal", "ava", "x1"):
            assert await tries(stack, http, login, "wrong", 5) == [401] * 4 + [429]  # each locks its own, there
        assert (await code_for(http, "nia"))[0]  # admit: the office's next person
    assert not events(caplog, "idp_address_locked") and not events(caplog, "idp_address_locked_spray")
    assert len(events(caplog, "idp_account_address_locked")) == 3


async def test_5_one_address_failing_on_more_accounts_than_allowed_is_a_spray_and_is_locked(stack, caplog):
    caplog.set_level(logging.INFO, logger=SECURITY)
    _, challenge = pkce()
    async with stack.browser() as http:
        assert [s for n in range(1, 11) for s in await tries(stack, http, f"x{n}", "w", 1)] == [401] * 10  # ten: under
        assert await tries(stack, http, "x11", "w", 1) == [429]  # deny: the eleventh account locks the address
        r = await submit(http, await password_page(http, authorize_params(challenge)), "nia", PASSWORD["nia"])
        assert r.status_code == 429 and endpoints.LOCKED in r.text  # for everyone there, the right password too
        http.headers["X-Test-Peer"] = "10.10.1.77"
        assert (await code_for(http, "nia"))[0]  # admit: from another address
    [said] = events(caplog, "idp_address_locked_spray")
    assert "10.10.1.5" in said and not events(caplog, "idp_address_locked")


async def test_5_the_strict_lock_is_the_account_from_this_address_only(stack, caplog):
    """By default (user 2026-12-29: LOCK_PAIR_FAILURES 5, LOCK_FAILURES 30) five failures from one address stop a
    guesser there; the person signs in from elsewhere, so a stranger cannot keep them out. Unlock ends that lock too."""
    caplog.set_level(logging.INFO, logger=SECURITY)
    async with stack.browser() as http:
        assert await tries(stack, http, "cal", "wrong", 5) == [401] * 4 + [429]  # deny: locked from here
        assert await tries(stack, http, "cal", PASSWORD["cal"], 1) == [429]
        http.headers["X-Test-Peer"] = "10.10.1.77"
        assert (await code_for(http, "cal"))[0]  # admit: from another address
    assert len(events(caplog, "idp_account_address_locked")) == 1 and not events(caplog, "idp_account_locked")
    async with stack.app.session_factory() as s:
        keys = (await s.scalars(sa.select(ProviderLock.key))).all()
    assert len(keys) == 1 and keys[0].startswith("user:") and keys[0].endswith("@10.10.1.5")


async def test_5_thirty_failures_from_many_addresses_lock_the_account_everywhere(stack, caplog):
    """The account-wide limit (LOCK_FAILURES 30) keeps password guessing limited when the guesses come from many
    addresses, each staying under its own five."""
    caplog.set_level(logging.INFO, logger=SECURITY)
    async with stack.browser() as http:
        out = []
        for n in range(10):  # ten addresses, three wrong passwords each: no pair reaches five
            http.headers["X-Test-Peer"] = f"10.10.2.{n + 1}"
            out += await tries(stack, http, "cal", "wrong", 3)
        assert out == [401] * 29 + [429]  # deny: the 30th failure locks the account
        http.headers["X-Test-Peer"] = "10.10.3.1"
        assert await tries(stack, http, "cal", PASSWORD["cal"], 1) == [429]  # deny: from a new address too
        assert (await code_for(http, "ava"))[0]  # admit: someone else, from that address
    assert len(events(caplog, "idp_account_locked")) == 1 and not events(caplog, "idp_account_address_locked")


def test_the_lock_events_read_in_words():
    from uniops_base.security import SecurityEvent
    from uniops_base.security_log import describe
    until = "2026-12-17T09:30:00+00:00"
    detail = {"by": "limit", "until": until}
    assert describe(SecurityEvent("idp_account_locked", user_name="Cal Clerk", detail=detail)) \
        == "Cal Clerk: sign-in locked after too many failures, until 2026-12-17 09:30 UTC"
    assert describe(SecurityEvent("idp_address_locked", client_ip="10.10.1.5", detail=detail)) \
        == "sign-in from 10.10.1.5 locked after too many failures, until 2026-12-17 09:30 UTC"


def test_the_provider_s_reasons_read_in_words_and_a_person_s_own_words_are_kept():
    from uniops_base.security import SecurityEvent
    from uniops_base.security_log import describe

    def line(action, **kw):
        return describe(SecurityEvent(action, **kw))
    assert line("idp_sign_in_failed", user_name="Cal Clerk", detail={"reason": "wrong_password"}) \
        == "Cal Clerk could not sign in to the identity provider: wrong password"
    assert line("idp_sign_in_failed", detail={"reason": "unknown_name"}) \
        == "someone could not sign in to the identity provider: no account has that sign-in name"
    assert line("idp_sign_in_failed", user_name="Cal Clerk", detail={"reason": "code_expired"}) \
        == "Cal Clerk could not sign in to the identity provider: the code had expired"
    assert line("idp_code_resend_refused", user_name="Cal Clerk", detail={"reason": "hourly"}) \
        == "Cal Clerk was refused another sign-in code: too many codes in the last hour"
    assert line("idp_session_ended", user_name="Cal Clerk", detail={"cause": "signed_out"}) \
        == "Cal Clerk's identity provider session ended: signed out"
    assert line("idp_session_ended", user_name="Cal Clerk", detail={"cause": "everywhere", "sessions": 2}) \
        == "Cal Clerk's identity provider session ended: signed out everywhere by an administrator"
    assert line("idp_client_refused", detail={"reason": "wrong_secret"}) \
        == "the identity provider refused a client: the client's secret is wrong"
    # deny the mapping where a person wrote the reason: Unlock's reason is shown as typed
    assert line("idp_account_unlocked", user_name="Ava Admin",
                detail={"reason": "called the help desk", "target_name": "Tom", "target_user_id": "x"}) \
        == "Ava Admin unlocked Tom's sign-in (called the help desk)"
    assert line("idp_sign_in_failed", detail={"reason": "some_new_code"}).endswith(": some_new_code")  # as it is


def test_every_reason_the_provider_writes_has_words():
    import pathlib
    from uniops_base.security_log import REASONS
    src = "".join(p.read_text() for p in (pathlib.Path(__file__).parents[1] / "uniops_base/identity/provider")
                  .glob("*.py"))
    written = set(re.findall(r'reason="(\w+)"', src)) | set(re.findall(r'why = "(\w+)"', src))
    written |= set(re.findall(r'"(\w+)" if ', src)) & {"unknown_name", "no_password", "wrong_password",
                                                       "user_inactive", "no_basic_auth", "unknown_client",
                                                       "wrong_secret", "hourly"}
    written |= set(re.findall(r'_refused\(request, "(\w+)"', src))
    assert {"csrf", "locked", "no_email", "code_wrong", "code_expired", "code_spent", "wait", "code_reused",
            "wrong_password", "unknown_name"} <= written  # the scan finds them (admit)
    assert written - REASONS.keys() == set()  # deny: a reason without words


def test_every_number_is_a_setting_from_the_environment_with_today_s_values_as_defaults():
    d = ProviderLimits()
    assert d.as_log() == {"LOCK_FAILURES": 30, "LOCK_PAIR_FAILURES": 5, "LOCK_ADDRESS_ACCOUNTS": 10,
                          "LOCK_ADDRESS_FAILURES": 300, "LOCK_WINDOW_SECONDS": 900,
                          "LOCK_SECONDS": 900, "SESSION_IDLE_SECONDS": 7200, "SESSION_ABSOLUTE_SECONDS": 43200,
                          "CODE_LENGTH": 6, "CODE_SECONDS": 600, "CODE_TRIES": 4, "CODE_RESEND_SECONDS": 60,
                          "CODE_RESENDS_PER_HOUR": 5, "LOGOUT_TRIES": 10, "LOGOUT_RETRY_SECONDS": 30,
                          "LOGOUT_TIMEOUT_SECONDS": 5, "PASSWORD_MIN_LENGTH": 8, "PASSWORD_EXPIRY_DAYS": 0,
                          "PASSWORD_CHANGE_SECONDS": 600, "PASSWORD_LINK_SECONDS": 1800,
                          "FORGOT_LINKS_PER_HOUR": 3, "KEY_ROTATE_DAYS": 90, "KEY_PUBLISH_AHEAD_SECONDS": 86400,
                          "KEY_KEEP_SECONDS": 172800, "KEY_CACHE_SECONDS": 60}
    assert ProviderLimits.from_env({}, "X_") == d and ProviderLimits.from_env({"X_LOCK_FAILURES": " "}, "X_") == d
    got = ProviderLimits.from_env({"X_LOCK_FAILURES": "3", "X_LOCK_SECONDS": "120", "X_SESSION_IDLE_SECONDS": "600",
                                   "X_CODE_LENGTH": "8", "LOCK_FAILURES": "50"}, "X_")  # admit; no prefix: not read
    assert (got.account_limit, got.lock_for, got.session_idle, got.code_length) == (3, timedelta(minutes=2),
                                                                                     timedelta(minutes=10), 8)


@pytest.mark.parametrize("env, says", [
    ({"X_LOCK_FAILURES": "2"}, "X_LOCK_FAILURES must be a whole number from 3 to 100"),
    ({"X_LOCK_FAILURES": "ten"}, "X_LOCK_FAILURES must be a whole number, not 'ten'"),
    ({"X_LOCK_FAILURES": "-5"}, "X_LOCK_FAILURES must be a whole number, not '-5'"),
    ({"X_LOCK_SECONDS": "1.5"}, "X_LOCK_SECONDS must be a whole number"),
    ({"X_LOCK_WINDOW_SECONDS": "90000"}, "X_LOCK_WINDOW_SECONDS must be a whole number from 60 to 86400 (seconds)"),
    ({"X_CODE_TRIES": "0"}, "X_CODE_TRIES must be a whole number from 1 to 10"),
    ({"X_LOCK_FAILURES": "40", "X_LOCK_ADDRESS_FAILURES": "30"}, "X_LOCK_ADDRESS_FAILURES must be at least X_LOCK_FAILURES"),
    ({"X_LOCK_PAIR_FAILURES": "2"}, "X_LOCK_PAIR_FAILURES must be a whole number from 3 to 100"),
    ({"X_LOCK_ADDRESS_ACCOUNTS": "2"}, "X_LOCK_ADDRESS_ACCOUNTS must be a whole number from 3 to 100"),
    ({"X_SESSION_IDLE_SECONDS": "50000"}, "X_SESSION_ABSOLUTE_SECONDS must be at least X_SESSION_IDLE_SECONDS"),
    ({"X_CODE_RESEND_SECONDS": "600", "X_CODE_SECONDS": "600"},
     "X_CODE_RESEND_SECONDS must be shorter than X_CODE_SECONDS"),
])
def test_a_bad_limit_refuses_with_a_plain_message_naming_the_variable(env, says):
    with pytest.raises(ValueError) as e:
        ProviderLimits.from_env(env, "X_")
    assert says in str(e.value)


async def test_a_changed_limit_really_changes_what_happens(stack):
    lockout(stack, account_limit=3, lock_for=timedelta(minutes=2))
    async with stack.browser() as http:
        assert await tries(stack, http, "cal", "wrong", 3) == [401, 401, 429]  # 3 failures lock
        stack.clock.advance(timedelta(minutes=2))
        assert (await code_for(http, "cal"))[0]  # and the lock lasted 2 minutes


async def test_after_signing_out_the_page_s_sign_in_again_asks_for_the_password_and_rotates(stack):
    """The page's "Sign in again" (base-ui signInHref(..., 'login')): someone else can sign in on this browser."""
    async with stack.browser() as http:
        r = await http.get(f"{ISSUER}/authorize?" + urlsplit((await http.get("/auth/login")).headers["location"]).query)
        r = await submit(http, await http.get(r.headers["location"]), "cal", PASSWORD["cal"])
        assert (await http.get(r.headers["location"])).status_code == 302
        csrf = http.cookies.get("__Host-csrf")
        out = await http.post("/auth/logout", headers={"Origin": BASE, "X-CSRF-Token": csrf})
        assert out.status_code == 200 and out.json()["end_session_url"]  # not followed here: the provider lives on
        first = http.cookies.get(IDP_COOKIE)
        r = await http.get((await http.get("/auth/login")).headers["location"])
        assert r.headers["location"].startswith(CALLBACK)  # without prompt: the provider's session answers at once
        r = await http.get((await http.get("/auth/login", params={"prompt": "login"})).headers["location"])
        assert r.headers["location"].startswith("/idp/login?")  # deny: the page, although its session is live
        r = await submit(http, await http.get(r.headers["location"]), "ava", PASSWORD["ava"])  # someone else
        assert (await http.get(r.headers["location"])).status_code == 302
        assert (await http.get("/api/v1/me")).json()["name"] == "Ava Admin"  # admit
        assert http.cookies.get(IDP_COOKIE) != first
    async with stack.app.session_factory() as s:
        causes = sorted((await s.execute(sa.select(ProviderSession.end_cause))).scalars().all(), key=str)
    assert causes == [None, "rotated"]


async def test_signing_in_again_rotates_the_provider_session(stack):
    _, challenge = pkce()
    async with stack.browser() as http:
        await code_for(http)
        first = http.cookies.get(IDP_COOKIE)
        await code_for(http, prompt="login")
        assert http.cookies.get(IDP_COOKIE) != first
    async with stack.app.session_factory() as s:
        causes = sorted((await s.execute(sa.select(ProviderSession.end_cause))).scalars().all(), key=str)
    assert causes == [None, "rotated"]


# ── userinfo, passwords, the logs ────────────────────────────────────────────────────────────────────────────────

async def test_userinfo_gives_the_scopes_claims_and_never_a_role(stack):
    async with stack.browser() as http:
        code, verifier = await code_for(http)
        access = (await token(http, code, verifier)).json()["access_token"]
        assert (await http.get("/idp/userinfo")).status_code == 401  # deny: no token
        assert (await http.get("/idp/userinfo", headers={"Authorization": "Bearer nope"})).status_code == 401
        info = (await http.get("/idp/userinfo", headers={"Authorization": f"Bearer {access}"})).json()
        assert info["name"] == "Cal Clerk" and info["email"] == "cal@demo.test" and info["email_verified"] is False
        assert set(info) == {"sub", "name", "email", "email_verified"}
        stack.clock.advance(timedelta(minutes=5, seconds=1))
        assert (await http.get("/idp/userinfo", headers={"Authorization": f"Bearer {access}"})).status_code == 401
    async with stack.app.session_factory() as s:
        assert access not in (await s.execute(sa.select(ProviderToken.token_hash))).scalars().all()


async def test_a_hash_below_today_s_cost_is_made_again_at_sign_in(stack, monkeypatch):
    monkeypatch.setattr(crypto, "BCRYPT_ROUNDS", 5)
    async def stored(login: str) -> str:
        async with stack.app.session_factory() as s:
            return await s.scalar(sa.select(Credential.password_hash).join(User, User.user_id == Credential.user_id)
                                  .where(User.login == login))
    assert (await stored("cal")).startswith("$2b$04$")
    async with stack.browser() as http:
        assert (await code_for(http, "cal"))[0]
    new = await stored("cal")
    assert new.startswith("$2b$05$") and verify_password(PASSWORD["cal"], new)  # admit: the same password, today's cost
    assert (await stored("ava")).startswith("$2b$04$")  # deny: only at a sign-in that works
    async with stack.browser() as http:
        assert await tries(stack, http, "ava", "wrong", 1) == [401]
    assert (await stored("ava")).startswith("$2b$04$")


def test_the_dummy_check_costs_today_s_cost(monkeypatch):
    seen = []
    real = crypto.bcrypt.checkpw
    monkeypatch.setattr(crypto.bcrypt, "checkpw", lambda p, h: seen.append(h[:7]) or real(p, h))
    for rounds in (4, 5):
        monkeypatch.setattr(crypto, "BCRYPT_ROUNDS", rounds)
        assert not verify_password("x", None)
    assert seen == [b"$2b$04$", b"$2b$05$"]


async def test_tokens_of_a_code_redeemed_again_meanwhile_never_leave(stack, monkeypatch):
    """A second redemption between the first's claim and its tokens being stored: the first's answer is refused
    (there would be no token row for the second to revoke)."""
    async with stack.browser() as http:
        code, verifier = await code_for(http)
        monkeypatch.setattr(endpoints, "_PURGE_TOKENS", sa.text(  # as a second redemption landing just then
            "UPDATE identity_provider_codes SET reused_at = now() WHERE CAST(:before AS timestamptz) IS NOT NULL"))
        r = await token(http, code, verifier)
        assert r.status_code == 400 and r.json()["error"] == "invalid_grant" and "access_token" not in r.text  # deny
        monkeypatch.undo()
        monkeypatch.setattr(crypto, "BCRYPT_ROUNDS", 4)
        code, verifier = await code_for(http)
        assert (await token(http, code, verifier)).status_code == 200  # admit: a code used once
    assert await count(stack, ProviderToken) == 1


def test_passwords_bcrypt_and_the_72_byte_rule():
    h = hash_password("correct horse", rounds=4)
    assert h.startswith("$2b$04$") and verify_password("correct horse", h)  # admit
    assert not verify_password("correct horsE", h) and not verify_password("x", None)  # deny
    long = "é" * 50  # 100 bytes: bcrypt reads the first 72, as passlib and bcrypt 4 did
    assert verify_password("é" * 36 + "anything", hash_password(long, rounds=4))
    assert not verify_password("x", "not-a-bcrypt-hash")
    with pytest.raises(ValueError):
        hash_password("")


async def test_no_password_secret_code_token_or_cookie_reaches_the_logs(stack, caplog):
    caplog.set_level(logging.DEBUG)
    assert logging.getLogger("authlib").getEffectiveLevel() == logging.INFO  # it logs whole tokens at DEBUG
    async with stack.browser() as http:
        code, verifier = await code_for(http)
        body = (await token(http, code, verifier)).json()
        page = await password_page(http, authorize_params(pkce()[1], prompt="login"))
        await submit(http, page, "cal", "a-wrong-password")
        cookie = http.cookies.get(IDP_COOKIE)
    text = "\n".join(r.getMessage() for r in caplog.records if r.name != "httpx")
    assert "idp_sign_in_succeeded" in text and "idp_sign_in_failed" in text  # positive: the log is there
    for secret in (PASSWORD["cal"], "a-wrong-password", CLIENT_SECRET, code, verifier, body["access_token"],
                   body["id_token"][:40], cookie):
        assert secret not in text, secret[:6]
