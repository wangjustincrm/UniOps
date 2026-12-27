"""The base's side of signing out everywhere (note §7, identity/sign_in.py and oidc.py): the module's sign-out goes on
to the provider's, and the provider's back-channel message ends the module sessions of its session. The base signs in
through its own provider here (test_provider's stack). Every refusal has its admission beside it."""
from __future__ import annotations

import logging
import secrets
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest_asyncio
import sqlalchemy as sa
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from httpx import ASGITransport
from joserfc import jwt as jose
from joserfc.jwk import RSAKey

from uniops_base.identity.models import SignInSession, User
from uniops_base.identity.oidc import OidcClient
from uniops_base.identity.provider import IDP_COOKIE, crypto
from uniops_base.identity.provider.crypto import SigningKey
from uniops_base.identity.provider.logout import LOGOUT_EVENT
from uniops_base.identity.provider.models import ProviderSession
from uniops_base.identity.sign_in import SESSION_COOKIE, open_hint, seal_hint
from tests.test_identity import identity_tables  # noqa: F401 — the fixture
from tests.test_provider import (BASE, CLIENT_ID, ISSUER, KEY, PASSWORD, SECURITY, client, events, make_stack,
                                 submit)

HOME = f"{BASE}/"
HOOK = f"{BASE}/auth/backchannel-logout"


class _Late(httpx.AsyncBaseTransport):
    """The provider's back-channel reaches the module in the same app, which exists only after app.create()."""
    api = None

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        return await ASGITransport(app=self.api).handle_async_request(request)


@pytest_asyncio.fixture
async def stack(identity_tables, clean, monkeypatch):  # noqa: F811
    monkeypatch.setattr(crypto, "BCRYPT_ROUNDS", 4)
    late = _Late()
    async with make_stack(clients=(client(post_logout_redirect_uris=(HOME,), backchannel_logout_uri=HOOK),),
                          post_logout=HOME, backchannel_transport=late) as st:
        late.api = st.api
        yield st


async def sign_in(http, login: str = "cal") -> None:
    """The whole browser flow: the module → the provider (the password when it asks) → back, signed in."""
    r = await http.get((await http.get("/auth/login", params={"return_to": "/contacts"})).headers["location"])
    if r.headers["location"].startswith("/idp/login?"):
        r = await submit(http, await http.get(r.headers["location"]), login, PASSWORD[login])
    r = await http.get(r.headers["location"])
    assert r.status_code == 302 and r.headers["location"] == "/contacts", r.headers.get("location")


async def sign_out(http):
    return await http.post("/auth/logout", headers={"Origin": BASE, "X-CSRF-Token": http.cookies.get("__Host-csrf")})


async def sessions(st) -> list[SignInSession]:
    async with st.app.session_factory() as s:
        return list((await s.scalars(sa.select(SignInSession).order_by(SignInSession.created_at))).all())


async def test_the_module_s_sign_out_goes_on_to_the_provider_s_with_its_hint_and_comes_back(stack):
    async with stack.browser() as http:
        await sign_in(http)
        [row] = await sessions(stack)
        async with stack.app.session_factory() as s:
            sid = await s.scalar(sa.select(ProviderSession.sid))
        assert row.idp_sid == sid and row.id_token_sealed  # kept on the module's session, sealed (#15)
        cookie = http.cookies.get(SESSION_COOKIE)
        out = await sign_out(http)
        assert out.status_code == 200 and (await http.get("/api/v1/me")).status_code == 401
        url = out.json()["end_session_url"]
        q = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        assert url.startswith(f"{ISSUER}/end_session?") and q["client_id"] == CLIENT_ID
        hint = q["id_token_hint"]
        assert hint.count(".") == 2 and hint.encode() not in bytes(row.id_token_sealed)  # the token; not as kept
        assert open_hint(cookie, row.id_hash, row.id_token_sealed) == hint
        assert q["post_logout_redirect_uri"] == HOME
        r = await http.get(url)  # the browser goes there
        assert r.status_code == 302 and r.headers["location"] == HOME  # admit: at once, back to the module
        assert (await sessions(stack))[0].revoked_reason == "logout"
        r = await http.get("/auth/login")  # the next sign-in asks for the password
        assert (await http.get(r.headers["location"])).headers["location"].startswith("/idp/login?")
    async with stack.app.session_factory() as s:
        assert await s.scalar(sa.select(ProviderSession.end_cause)) == "signed_out"


async def test_the_provider_s_back_channel_ends_the_other_module_sessions_of_that_provider_session(stack, caplog):
    caplog.set_level(logging.INFO, logger=SECURITY)
    async with stack.browser() as a, stack.browser() as b:
        await sign_in(a)
        b.cookies.set(IDP_COOKIE, a.cookies.get(IDP_COOKIE), domain="demo.test")  # the same provider session
        await sign_in(b)  # (another tab or module: no password asked)
        assert (await b.get("/api/v1/me")).status_code == 200
        assert len({s.idp_sid for s in await sessions(stack)}) == 1
        await a.get((await sign_out(a)).json()["end_session_url"])
        assert (await b.get("/api/v1/me")).status_code == 401  # admit: told through the back-channel
    assert [s.revoked_reason for s in await sessions(stack)] == ["logout", "provider_signed_out"]
    assert any("'reason': 'provider_signed_out'" in m for m in events(caplog, "sessions_revoked"))


def logout_token(**over) -> str:
    import secrets
    now = int(stack_now().timestamp())
    claims = {"iss": ISSUER, "aud": CLIENT_ID, "iat": now, "exp": now + 120, "jti": secrets.token_urlsafe(8),
              "sid": "s", "sub": "x",
              "events": {LOGOUT_EVENT: {}}, **over}
    key = over.pop("_key", KEY.private)
    kid = over.pop("_kid", KEY.kid)
    claims.pop("_key", None)
    claims.pop("_kid", None)
    return jose.encode({"alg": "RS256", "kid": kid, "typ": "logout+jwt"},
                       {k: v for k, v in claims.items() if v is not None}, key)


def stack_now():
    from uniops_base.clock import clock
    return clock().now()


async def post_token(http, token: str):
    return await http.post("/auth/backchannel-logout", data={"logout_token": token})


async def test_a_logout_token_must_be_the_provider_s_for_this_module_and_say_it_is_a_logout(stack, caplog):
    caplog.set_level(logging.INFO, logger=SECURITY)
    async with stack.browser() as http:
        await sign_in(http)
        sid = (await sessions(stack))[0].idp_sid
        other = RSAKey.generate_key(2048)
        for bad in (logout_token(sid=sid, _key=other), logout_token(sid=sid, aud="another"),
                    logout_token(sid=sid, iss="https://evil.test/idp"), logout_token(sid=sid, nonce="n"),
                    logout_token(sid=sid, events={"other": {}}), logout_token(sid=None, sub=None),
                    logout_token(sid=sid, exp=int(stack_now().timestamp()) - 3600),
                    logout_token(sid=sid, iat=int(stack_now().timestamp()) + 3600), "not-a-token"):
            r = await post_token(http, bad)
            assert r.status_code == 400 and r.json() == {"error": "invalid_request"}  # deny
        r = await http.post("/auth/backchannel-logout", json={"logout_token": logout_token(sid=sid)})
        assert r.status_code == 400  # deny: not a form
        assert (await http.get("/api/v1/me")).status_code == 200  # nothing ended
        assert len(events(caplog, "backchannel_logout_refused")) == 10
        async with stack.browser() as provider:  # no cookie, no CSRF: the token is the proof
            assert (await post_token(provider, logout_token(sid=sid))).status_code == 200  # admit
        assert (await http.get("/api/v1/me")).status_code == 401


async def test_a_logout_token_with_sub_alone_ends_every_session_of_that_person(stack):
    async with stack.browser() as a, stack.browser() as b:
        await sign_in(a)
        await sign_in(b)  # a second provider session (the password again)
        async with stack.app.session_factory() as s:
            sub = str(await s.scalar(sa.select(User.user_id).where(User.login == "cal")))
        async with stack.browser() as provider:
            assert (await post_token(provider, logout_token(sid=None, sub=sub))).status_code == 200
        assert (await a.get("/api/v1/me")).status_code == 401 and (await b.get("/api/v1/me")).status_code == 401
    assert {s.revoked_reason for s in await sessions(stack)} == {"provider_signed_out"}


async def test_unknown_kids_fetch_the_keys_at_most_once_per_cooldown_and_a_new_key_still_verifies(stack, monkeypatch):
    """The back-channel endpoint is public: a token with a made-up kid must not make every request a fetch of the
    provider's keys (OidcSettings.jwks_refresh_min); a key the provider really published is taken after the wait."""
    fetched: list[str] = []
    real = OidcClient._get_json

    async def counting(self, url):
        if url.endswith("/jwks"):
            fetched.append(url)
        return await real(self, url)
    monkeypatch.setattr(OidcClient, "_get_json", counting)
    async with stack.browser() as http:
        await sign_in(http)  # the id token is verified: the keys are fetched once
        sid = (await sessions(stack))[0].idp_sid
        assert len(fetched) == 1
        for _ in range(50):  # deny: made-up kids, no fetch within the cooldown
            assert (await post_token(http, logout_token(sid=sid, _kid=secrets.token_urlsafe(8)))).status_code == 400
        assert len(fetched) == 1
        pem = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
        new = SigningKey.from_pem(pem)
        keys = stack.provider.keys
        monkeypatch.setattr(keys, "published", lambda now: KEY.public_jwks()["keys"] + new.public_jwks()["keys"])
        token = logout_token(sid=sid, _key=new.private, _kid=new.kid)
        assert (await post_token(http, token)).status_code == 400  # still within the cooldown: not fetched
        stack.clock.advance(timedelta(seconds=61))
        r = await post_token(http, logout_token(sid=sid, _key=new.private, _kid=new.kid))
        assert r.status_code == 200 and len(fetched) == 2  # admit: after the wait, one fetch, and the new key verifies
        assert (await http.get("/api/v1/me")).status_code == 401
    assert [s.revoked_reason for s in await sessions(stack)] == ["provider_signed_out"]


async def test_a_key_the_provider_stops_publishing_stops_being_trusted_within_the_max_age(stack, monkeypatch):
    """The keys in hand are read again once OidcSettings.jwks_max_age old and replaced: a dropped (or stolen and taken
    out) key is refused afterwards, a key still published is not (co's review)."""
    async with stack.browser() as http:
        await sign_in(http)  # the keys are read now
        pem = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
        new = SigningKey.from_pem(pem)
        monkeypatch.setattr(stack.provider.keys, "published", lambda now: new.public_jwks()["keys"])  # KEY taken out
        assert (await post_token(http, logout_token(sid="nobody"))).status_code == 200  # (within the age: in hand)
        stack.clock.advance(timedelta(seconds=301))
        assert (await post_token(http, logout_token(sid="nobody"))).status_code == 400  # deny: no longer published
        r = await post_token(http, logout_token(sid="nobody", _key=new.private, _kid=new.kid))
        assert r.status_code == 200  # admit: the key published now


async def test_the_sign_out_hint_is_never_in_a_session_read(stack):
    async with stack.browser() as http:
        await sign_in(http, "ava")  # an administrator reads her own sessions
        [row] = await sessions(stack)
        async with stack.app.session_factory() as s:
            uid = await s.scalar(sa.select(User.id).where(User.user_id == row.user_id))
        r = await http.get(f"/api/v1/identity/users/{uid}/sessions")
        assert r.status_code == 200 and r.json()["live"]  # admit: the read works
        assert "id_token" not in r.text and row.idp_sid not in r.text  # deny


async def test_an_expired_module_session_s_sign_out_still_goes_to_the_provider(stack):
    async with stack.browser() as http:
        await sign_in(http)
        stack.clock.advance(timedelta(minutes=10))  # the ID token is long expired; the hint still names the session
        out = await sign_out(http)
        assert (await http.get(out.json()["end_session_url"])).headers["location"] == HOME


async def test_a_logout_token_needs_exp_and_jti_is_fresh_and_counts_once(stack, caplog):
    caplog.set_level(logging.INFO, logger=SECURITY)
    now = int(stack_now().timestamp())
    async with stack.browser() as http:
        await sign_in(http)
        sid = (await sessions(stack))[0].idp_sid
        async with stack.browser() as provider:
            for bad, why in ((logout_token(sid=sid, exp=None), "token_invalid"),  # exp is required
                             (logout_token(sid=sid, jti=None), "token_invalid"),  # so is jti
                             (logout_token(sid=sid, iat=now - 6 * 60 - 61, exp=now + 86400), "too_old")):
                r = await post_token(provider, bad)
                assert r.status_code == 400, why  # deny
            assert (await http.get("/api/v1/me")).status_code == 200
            once = logout_token(sid=sid, iat=now - 4 * 60)  # within the 5 minutes
            assert (await post_token(provider, once)).status_code == 200  # admit
            assert (await http.get("/api/v1/me")).status_code == 401
            await sign_in(http)  # signed in again (a new module session of the same provider session)
            assert (await post_token(provider, once)).status_code == 400  # deny: the same token again
            assert (await http.get("/api/v1/me")).status_code == 200
    reasons = [m.split("'reason': '")[1].split("'")[0] for m in events(caplog, "backchannel_logout_refused")]
    assert reasons == ["logout_token_invalid", "logout_token_invalid", "logout_token_too_old",
                       "logout_token_replayed"]


# ── #15: the hint is sealed with the browser's own cookie, bound to its row ──────────────────────────────────────────
def hint_of(out) -> str | None:
    q = parse_qs(urlsplit(out.json()["end_session_url"]).query)
    return q["id_token_hint"][0] if "id_token_hint" in q else None


async def test_15_a_copy_of_the_table_opens_no_hint(stack):
    async with stack.browser() as http:
        await sign_in(http)
        [row] = await sessions(stack)
        cookie = http.cookies.get(SESSION_COOKIE)
        assert open_hint(cookie, row.id_hash, row.id_token_sealed)  # admit: the browser's cookie opens it
        for wrong in (cookie + "x", row.id_hash):  # deny: another cookie, the row's own digest (all a copy holds)
            assert open_hint(wrong, row.id_hash, row.id_token_sealed) is None
        assert open_hint(cookie, "another-row", row.id_token_sealed) is None  # deny: bound to its row
        a, b = seal_hint(cookie, row.id_hash, "t"), seal_hint(cookie, row.id_hash, "t")
        assert a[:12] != b[:12] and a != b  # a random nonce each time


async def test_15_a_blob_moved_to_another_session_or_changed_signs_out_without_the_hint_never_a_500(stack):
    async with stack.browser() as first, stack.browser() as second:
        await sign_in(first)
        second.cookies.set(IDP_COOKIE, first.cookies.get(IDP_COOKIE), domain="demo.test")
        await sign_in(second)
        one, two = await sessions(stack)
        async with stack.app.engine.begin() as c:  # the first session's blob copied onto the second's row
            await c.execute(sa.update(SignInSession).where(SignInSession.id_hash == two.id_hash)
                            .values(id_token_sealed=one.id_token_sealed))
            flipped = bytearray(one.id_token_sealed)
            flipped[-1] ^= 1
            await c.execute(sa.update(SignInSession).where(SignInSession.id_hash == one.id_hash)
                            .values(id_token_sealed=bytes(flipped)))
        for http in (second, first):  # deny: moved (opens only on its own row); changed (the tag fails)
            out = await sign_out(http)
            assert out.status_code == 200 and hint_of(out) is None  # signed out all the same, the provider asks
            assert (await http.get("/api/v1/me")).status_code == 401
    assert {s.revoked_reason for s in await sessions(stack)} == {"logout"}


async def test_15_signing_in_again_in_the_browser_seals_the_hint_with_the_new_cookie(stack):
    """The cookie is set only when a sign-in completes, with a new row each time (the old one ends, "rotated"): the
    hint is sealed then, with that cookie. Nothing else sets it (Login-as rides on the row: test_sign_in in the demo)."""
    async with stack.browser() as http:
        await sign_in(http)
        before = http.cookies.get(SESSION_COOKIE)
        await sign_in(http)  # the provider's session answers: a new module session, a new cookie
        assert http.cookies.get(SESSION_COOKIE) != before
        old, new = await sessions(stack)
        assert old.revoked_reason == "rotated"
        now = http.cookies.get(SESSION_COOKIE)
        assert open_hint(before, new.id_hash, new.id_token_sealed) is None  # deny: the old cookie opens nothing
        out = await sign_out(http)
        assert hint_of(out) is not None and hint_of(out) == open_hint(now, new.id_hash, new.id_token_sealed)  # admit

