"""A person changes their own password (docs/design/identity-provider.md §20.5; identity/provider/change.py and the
base's /auth/password). Every refusal has its admission beside it."""
from __future__ import annotations

import html
import logging
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import pytest_asyncio
import sqlalchemy as sa

from uniops_base.identity.models import SignInSession
from uniops_base.identity.provider import IDP_COOKIE, ProviderLimits, crypto
from uniops_base.identity.provider.change import CHANGED, WRONG_CURRENT
from uniops_base.identity.provider.crypto import verify_password
from uniops_base.identity.provider.endpoints import LOCKED
from uniops_base.identity.provider.models import ProviderSession
from uniops_base.identity.provider.password import NOT_THE_SAME, SAME_AS_NOW
from tests.test_identity import identity_tables  # noqa: F401 — the fixture
from tests.test_provider import (BASE, CLIENT_ID, ISSUER, PASSWORD, SECURITY, client, events, form_of, make_stack,
                                 submit)
from tests.test_rp_logout import HOME, HOOK, _Late, sessions, sign_in

NEW = "a-new-pass-77"
PAGE = f"{ISSUER}/password/change"


@pytest_asyncio.fixture
async def stack(identity_tables, clean, monkeypatch):  # noqa: F811
    monkeypatch.setattr(crypto, "BCRYPT_ROUNDS", 4)
    late = _Late()
    async with make_stack(clients=(client(post_logout_redirect_uris=(HOME,), backchannel_logout_uri=HOOK),),
                          post_logout=HOME, backchannel_transport=late,
                          limits=ProviderLimits(account_limit=3, address_limit=100)) as st:
        late.api = st.api
        yield st


async def to_page(http, return_to: str = "/contacts"):
    """The module's "Change password" → the provider's page (its URL, and the answer there)."""
    r = await http.get("/auth/password", params={"return_to": return_to})
    assert r.status_code == 302 and r.headers["cache-control"] == "no-store"
    return r.headers["location"], await http.get(r.headers["location"])


async def post(http, url: str, page, current: str, new: str = NEW, again: str | None = None, *, origin=BASE):
    f = form_of(page.text)
    return await http.post(url, data={"csrf": f["csrf"], "current": current, "new": new,
                                      "again": new if again is None else again},
                           headers={"Origin": origin} if origin else {})


async def credential(st):
    async with st.app.engine.connect() as c:
        return (await c.execute(sa.text("""SELECT c.password_hash, c.must_change, c.changed_at FROM identity_credentials c
            JOIN identity_users u ON u.user_id = c.user_id WHERE u.login = 'cal'"""))).one()


async def test_the_module_sends_the_browser_to_the_provider_s_page_with_where_to_come_back(stack):
    async with stack.browser() as http:
        await sign_in(http)
        url, page = await to_page(http)
        q = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        assert url.startswith(PAGE + "?") and q["client_id"] == CLIENT_ID and q["return_to"] == f"{BASE}/contacts"
        assert q["sign_in"] == f"{BASE}/auth/login?return_to=%2Fauth%2Fpassword%3Freturn_to%3D%252Fcontacts"
        assert page.status_code == 200 and "Change your password" in page.text  # admit: the form
        assert f"href='{BASE}/contacts'>Cancel" in page.text
        r = await http.get("/auth/password", params={"return_to": "https://evil.test/x"})
        assert parse_qs(urlsplit(r.headers["location"]).query)["return_to"] == [f"{BASE}/"]  # deny: only relative


async def test_without_a_provider_session_the_browser_signs_in_first_then_comes_back(stack):
    async with stack.browser() as http:
        url, page = await to_page(http)  # nobody signed in here
        assert page.status_code == 302 and page.headers["location"].startswith(f"{BASE}/auth/login?")
        r = await http.get(page.headers["location"])  # the module's sign-in
        r = await http.get(r.headers["location"])  # the provider: the password
        assert r.headers["location"].startswith("/idp/login?")
        r = await submit(http, await http.get(r.headers["location"]), "cal", PASSWORD["cal"])
        r = await http.get(r.headers["location"])  # the module's callback
        assert r.status_code == 302 and r.headers["location"] == "/auth/password?return_to=%2Fcontacts"
        url, page = await to_page(http)  # back here, signed in now
        assert page.status_code == 200 and "Current password" in page.text


async def test_only_a_known_client_and_its_own_origins(stack):
    async with stack.browser() as http:
        await sign_in(http)
        url, _ = await to_page(http)
        q = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        for bad in ({**q, "client_id": "nobody"}, {**q, "return_to": "https://evil.test/"},
                    {**q, "sign_in": "https://evil.test/login"}, {k: v for k, v in q.items() if k != "sign_in"}):
            assert (await http.get("/idp/password/change", params=bad)).status_code == 400  # deny
        assert (await http.get("/idp/password/change", params=q)).status_code == 200  # admit


async def test_back_to_is_a_plain_path_on_the_module_s_origin_else_its_home(stack):
    async with stack.browser() as http:
        await sign_in(http)
        url, _ = await to_page(http)
        q = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        r = await http.get("/idp/password/change", params={**q, "return_to": f"{BASE}\\evil.example"})
        assert r.status_code == 400  # deny: that is another host (demo.test\\evil.example), not a path
        for odd in ("//evil.example", "/\\evil.example"):
            r = await http.get("/idp/password/change", params={**q, "return_to": f"{BASE}{odd}"})
            assert r.status_code == 200 and f"href='{BASE}/'>Cancel" in r.text, odd  # the module's home instead
            r = await http.get("/auth/password", params={"return_to": odd})  # the module's side: relative only
            assert parse_qs(urlsplit(r.headers["location"]).query)["return_to"] == [f"{BASE}/"], odd
        r = await http.get("/idp/password/change", params={**q, "sign_in": f"{BASE}//evil.example"})
        assert r.status_code == 400  # deny: sign in again only at a plain path
        r = await http.get("/idp/password/change", params={**q, "return_to": f"{BASE}/contacts?x=1"})
        assert f"href='{BASE}/contacts?x=1'>Cancel" in r.text  # admit


async def test_saving_changes_the_password_and_ends_every_other_session_but_this_one(stack, caplog):
    caplog.set_level(logging.INFO, logger=SECURITY)
    async with stack.browser() as here, stack.browser() as there:
        await sign_in(here)
        await sign_in(there)  # another browser: its own provider session
        url, page = await to_page(here)
        r = await post(here, url, page, PASSWORD["cal"])
        assert r.status_code == 200 and html.escape(CHANGED) in r.text and f"href='{BASE}/contacts'" in r.text
        assert (await here.get("/api/v1/me")).status_code == 200  # this browser stays signed in
        assert (await there.get("/api/v1/me")).status_code == 401  # every other session ended
        assert (await here.get("/auth/password")).status_code == 302
        _, again = await to_page(here)
        assert again.status_code == 200  # the provider session that made the change stays
        there_page = await there.get(url)
        assert there_page.status_code == 302  # the other one's is over: signed in again first
    hashed, must_change, changed_at = await credential(stack)
    assert verify_password(NEW, hashed) and not verify_password(PASSWORD["cal"], hashed)
    assert must_change is False and changed_at == stack.clock.now()
    assert sorted(s.revoked_reason or "" for s in await sessions(stack)) == ["", "password_changed"]
    async with stack.app.session_factory() as s:
        ends = sorted((await s.scalars(sa.select(ProviderSession.end_cause))).all(), key=lambda c: c or "")
    assert ends == [None, "password_changed"]  # this browser's stays, the other one's ended
    assert len(events(caplog, "idp_password_changed")) == 1


async def test_must_change_is_cleared_by_a_change(stack):
    async with stack.browser() as http:
        await sign_in_without_must_change(stack, http)
        url, page = await to_page(http)
        assert (await post(http, url, page, PASSWORD["cal"])).status_code == 200
    assert (await credential(stack)).must_change is False


async def sign_in_without_must_change(st, http) -> None:
    """Signed in while must_change is set (the flag set after the sign-in, as an administrator would)."""
    async with st.app.engine.begin() as c:
        await c.execute(sa.text("UPDATE identity_credentials SET must_change = false"))
    await sign_in(http)
    async with st.app.engine.begin() as c:
        await c.execute(sa.text("UPDATE identity_credentials SET must_change = true"))


async def test_the_new_password_follows_the_rules(stack):
    before = await credential(stack)
    async with stack.browser() as http:
        await sign_in(http)
        url, page = await to_page(http)
        for new, again, said in ((NEW, NEW + "x", NOT_THE_SAME), ("short", "short", "at least"),
                                 ("é" * 37, "é" * 37, "72 bytes"), (PASSWORD["cal"], PASSWORD["cal"], SAME_AS_NOW)):
            r = await post(http, url, page, PASSWORD["cal"], new, again)
            assert r.status_code == 400 and html.escape(said) in r.text, (new, r.text[:400])  # deny
            page = r
        assert (await credential(stack)) == before  # nothing changed
        assert (await post(http, url, page, PASSWORD["cal"])).status_code == 200  # admit


async def test_a_wrong_current_password_counts_toward_the_lockout(stack, caplog):
    caplog.set_level(logging.INFO, logger=SECURITY)
    before = await credential(stack)
    async with stack.browser() as http:
        await sign_in(http)
        url, page = await to_page(http)
        r = await post(http, url, page, "wrong-1")
        assert r.status_code == 401 and html.escape(WRONG_CURRENT) in r.text  # deny
        r = await post(http, url, r, "wrong-2")
        assert r.status_code == 401
        r = await post(http, url, r, "wrong-3")  # the third failure (LOCK_FAILURES 3) locks the account
        assert r.status_code == 429 and html.escape(LOCKED) in r.text
        r = await post(http, url, r, PASSWORD["cal"])
        assert r.status_code == 429  # deny: locked, the right password too
        assert (await credential(stack)) == before
        assert (await http.get("/api/v1/me")).status_code == 200  # (a lock ends no session)
    assert [m for m in events(caplog, "idp_password_change_refused") if "'reason': 'wrong_current_password'" in m]
    assert events(caplog, "idp_account_locked")
    async with stack.browser() as other:  # the lock is the sign-in's: the sign-in page refuses too
        r = await other.get((await other.get("/auth/login")).headers["location"])
        r = await submit(other, await other.get(r.headers["location"]), "cal", PASSWORD["cal"])
        assert r.status_code == 429
    stack.clock.advance(timedelta(hours=1))  # admit: after the lock
    async with stack.browser() as http:
        await sign_in(http)
        url, page = await to_page(http)
        assert (await post(http, url, page, PASSWORD["cal"])).status_code == 200


async def test_the_form_must_come_from_the_page_and_a_live_session(stack):
    async with stack.browser() as http:
        await sign_in(http)
        url, page = await to_page(http)
        assert (await post(http, url, page, PASSWORD["cal"], origin="https://evil.test")).status_code == 403  # deny
        page = await http.get(url)
        http.cookies.delete(IDP_COOKIE)
        r = await post(http, url, page, PASSWORD["cal"])
        assert r.status_code == 401 and "Sign in again" in r.text  # deny: no provider session
    async with stack.app.session_factory() as s:
        assert not (await s.scalars(sa.select(SignInSession).where(SignInSession.revoked_at.is_not(None)))).all()
