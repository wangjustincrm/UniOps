"""Signing out of the provider (note §7, identity/provider/logout.py; RP-Initiated Logout 1.0). Every refusal has its
admission beside it."""
from __future__ import annotations

import logging
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import pytest_asyncio
import sqlalchemy as sa
from joserfc import jwt
from joserfc.jwk import RSAKey

from uniops_base.identity.provider import IDP_COOKIE, crypto
from uniops_base.identity.provider.logout import SIGNED_OUT
from uniops_base.identity.provider.models import ProviderSession
from tests.test_identity import identity_tables  # noqa: F401 — the fixture
from tests.test_provider import (BASE, CLIENT_ID, ISSUER, SECURITY, client, code_for, events, make_stack, token)

AFTER = f"{BASE}/signed-out"


@pytest_asyncio.fixture
async def stack(identity_tables, clean, monkeypatch):  # noqa: F811
    monkeypatch.setattr(crypto, "BCRYPT_ROUNDS", 4)
    async with make_stack(clients=(client(post_logout_redirect_uris=(AFTER,)),)) as st:
        yield st


async def signed_in(http) -> str:
    """Cal signed in at the provider; the ID token the module got."""
    code, verifier = await code_for(http)
    return (await token(http, code, verifier)).json()["id_token"]


async def live(st) -> int:
    async with st.app.session_factory() as s:
        return await s.scalar(sa.select(sa.func.count()).select_from(ProviderSession)
                              .where(ProviderSession.ended_at.is_(None)))


async def answers_at_once(http) -> bool:
    """/authorize answers without the password while the provider session lives."""
    from tests.test_provider import authorize_params, pkce
    r = await http.get("/idp/authorize", params=authorize_params(pkce()[1]))
    return not r.headers["location"].startswith("/idp/login?")


def confirm_form(page: str) -> dict[str, str]:
    import html
    import re
    return {n: html.unescape(v) for n, v in re.findall(r"name='(csrf|request)' value='([^']*)'", page)}


async def test_discovery_names_the_end_session_endpoint(stack):
    async with stack.browser() as http:
        meta = (await http.get("/idp/.well-known/openid-configuration")).json()
    assert meta["end_session_endpoint"] == f"{ISSUER}/end_session"


async def test_the_module_s_own_hint_signs_out_at_once_and_goes_back_with_its_state(stack, caplog):
    caplog.set_level(logging.INFO, logger=SECURITY)
    async with stack.browser() as http:
        hint = await signed_in(http)
        assert await answers_at_once(http) and await live(stack) == 1
        r = await http.get("/idp/end_session", params={"id_token_hint": hint, "post_logout_redirect_uri": AFTER,
                                                       "state": "s-9"})
        assert r.status_code == 302 and r.headers["location"] == f"{AFTER}?state=s-9"  # admit
        assert any(v.startswith(IDP_COOKIE + "=") and "Max-Age=0" in v for v in r.headers.get_list("set-cookie"))
        assert await live(stack) == 0
        assert not await answers_at_once(http)  # the next sign-in asks for the password
    async with stack.app.session_factory() as s:
        assert await s.scalar(sa.select(ProviderSession.end_cause)) == "signed_out"
    [line] = events(caplog, "idp_session_ended")
    assert "'cause': 'signed_out'" in line and "'user_name': 'Cal" in line


async def test_an_expired_hint_still_names_the_session(stack):
    async with stack.browser() as http:
        hint = await signed_in(http)
        stack.clock.advance(timedelta(hours=1))  # the ID token lived 5 minutes; the session lives on
        r = await http.post("/idp/end_session", data={"id_token_hint": hint})
        assert r.status_code == 200 and SIGNED_OUT in r.text and await live(stack) == 0


async def test_a_page_the_client_did_not_register_is_never_a_redirect(stack):
    async with stack.browser() as http:
        hint = await signed_in(http)
        for after in ("https://evil.test/x", f"{AFTER}/more", "https://demo.test/auth/callback"):
            r = await http.get("/idp/end_session", params={"id_token_hint": hint, "post_logout_redirect_uri": after})
            assert r.status_code == 400 and "location" not in r.headers, after  # deny
        r = await http.get("/idp/end_session", params={"post_logout_redirect_uri": AFTER})  # no client named
        assert r.status_code == 400
        assert await live(stack) == 1  # nothing ended


async def test_a_hint_this_provider_did_not_sign_or_for_another_client_is_refused(stack):
    other = RSAKey.generate_key(2048)
    forged = jwt.encode({"alg": "RS256"}, {"iss": ISSUER, "aud": CLIENT_ID, "sub": "x", "sid": "y"}, other)
    async with stack.browser() as http:
        hint = await signed_in(http)
        for bad in (forged, "not-a-jwt", hint[:-4] + "AAAA"):
            r = await http.get("/idp/end_session", params={"id_token_hint": bad})
            assert r.status_code == 400 and "location" not in r.headers  # deny
        r = await http.get("/idp/end_session", params={"id_token_hint": hint, "client_id": "another"})
        assert r.status_code == 400  # deny: two applications named
        assert await live(stack) == 1


async def test_without_the_hint_the_provider_asks_first_and_only_its_own_form_signs_out(stack):
    async with stack.browser() as http:
        await signed_in(http)
        r = await http.get("/idp/end_session", params={"client_id": CLIENT_ID, "post_logout_redirect_uri": AFTER,
                                                       "state": "s-1"})
        assert r.status_code == 200 and "Sign out of UniOps?" in r.text and "UniOps Demo asks" in r.text
        assert f"<a href='{BASE}/'>Stay signed in</a> and go back to UniOps Demo." in r.text  # a way back
        assert await live(stack) == 1  # deny: a link alone signs no one out
        f = confirm_form(r.text)
        bad = await http.post("/idp/end_session/confirm", data=f, headers={"Origin": "https://evil.test"})
        assert bad.status_code == 403 and await live(stack) == 1  # deny: another site's post
        bad = await http.post("/idp/end_session/confirm", data={**f, "csrf": "x"}, headers={"Origin": BASE})
        assert bad.status_code == 403 and await live(stack) == 1  # deny: not this page's token
        ok = await http.post("/idp/end_session/confirm", data=f, headers={"Origin": BASE})
        assert ok.status_code == 302 and ok.headers["location"] == f"{AFTER}?state=s-1"  # admit
        assert await live(stack) == 0


async def test_a_hint_from_another_session_asks_too(stack):
    async with stack.browser() as first:
        old = await signed_in(first)
    async with stack.browser() as http:  # another browser, its own session
        await signed_in(http)
        r = await http.get("/idp/end_session", params={"id_token_hint": old})
        assert r.status_code == 200 and "Sign out of UniOps?" in r.text and await live(stack) == 2  # deny
        r = await http.get("/idp/end_session")  # no application named: no link to guess
        assert "Stay signed in" not in r.text and "To stay signed in, close this tab." in r.text


async def test_with_no_session_the_browser_just_goes_on(stack):
    async with stack.browser() as http:
        r = await http.get("/idp/end_session", params={"client_id": CLIENT_ID, "post_logout_redirect_uri": AFTER})
        assert r.status_code == 302 and urlsplit(r.headers["location"]).path == "/signed-out"
        assert parse_qs(urlsplit(r.headers["location"]).query) == {}
        r = await http.get("/idp/end_session")
        assert r.status_code == 200 and SIGNED_OUT in r.text
