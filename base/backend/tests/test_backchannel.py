"""Back-channel logout (note §7, identity/provider/logout.py; OpenID Connect Back-Channel Logout 1.0): the provider
tells every module that got a sign-in from an ended provider session. Every refusal has its admission beside it."""
from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from urllib.parse import parse_qs

import httpx
import jwt
import pytest_asyncio
import sqlalchemy as sa

from uniops_base.identity.provider import ProviderLimits, crypto
from uniops_base.identity.provider.logout import LOGOUT_EVENT
from uniops_base.identity.provider.models import ProviderLogout, ProviderSessionClient
from tests.test_identity import identity_tables  # noqa: F401 — the fixture
from tests.test_provider import (BASE, CLIENT_ID, ISSUER, KEY, SECURITY, client, code_for, events, make_stack, token)

HOOK = f"{BASE}/auth/backchannel-logout"


class Module:
    """The module's back-channel endpoint, as the provider reaches it: what it was sent, and what it answers."""

    def __init__(self) -> None:
        self.got: list[str] = []
        self.answers: list[int] = []  # the next answers (then 200)

    def handler(self, request: httpx.Request) -> httpx.Response:
        assert str(request.url) == HOOK and request.method == "POST"
        self.got.append(parse_qs(request.content.decode())["logout_token"][0])
        return httpx.Response(self.answers.pop(0) if self.answers else 200)


@pytest_asyncio.fixture
async def module():
    return Module()


@pytest_asyncio.fixture
async def stack(identity_tables, clean, monkeypatch, module):  # noqa: F811
    monkeypatch.setattr(crypto, "BCRYPT_ROUNDS", 4)
    async with make_stack(clients=(client(backchannel_logout_uri=HOOK),),
                          limits=ProviderLimits(logout_tries=3, logout_retry=timedelta(seconds=30)),
                          backchannel_transport=httpx.MockTransport(module.handler)) as st:
        yield st


async def signed_in(http) -> dict:
    code, verifier = await code_for(http)
    return (await token(http, code, verifier)).json()


async def end(http, id_token: str):
    r = await http.get("/idp/end_session", params={"id_token_hint": id_token})
    assert r.status_code == 200, r.text[:200]


async def rows(st, model):
    async with st.app.session_factory() as s:
        return (await s.scalars(sa.select(model))).all()


async def test_discovery_says_back_channel_logout_with_sid(stack):
    async with stack.browser() as http:
        meta = (await http.get("/idp/.well-known/openid-configuration")).json()
    assert meta["backchannel_logout_supported"] is True and meta["backchannel_logout_session_supported"] is True


async def test_signing_out_tells_the_module_with_a_logout_token_for_that_session(stack, module):
    async with stack.browser() as http:
        body = await signed_in(http)
        claims = jwt.decode(body["id_token"], options={"verify_signature": False})
        assert [(r.sid, r.client_id) for r in await rows(stack, ProviderSessionClient)] == [(claims["sid"], CLIENT_ID)]
        await end(http, body["id_token"])
    [sent] = module.got  # admit: told once, at once
    header = jwt.get_unverified_header(sent)
    assert header["typ"] == "logout+jwt" and header["kid"] == KEY.kid and header["alg"] == "RS256"
    lt = jwt.decode(sent, KEY.private.as_pem(private=False), algorithms=["RS256"], audience=CLIENT_ID, issuer=ISSUER,
                    options={"verify_exp": False, "verify_iat": False})  # the tests' clock is fixed in the past
    assert lt["sid"] == claims["sid"] and lt["sub"] == claims["sub"] and lt["events"] == {LOGOUT_EVENT: {}}
    assert "nonce" not in lt and lt["exp"] - lt["iat"] == 120 and lt["jti"]
    [row] = await rows(stack, ProviderLogout)
    assert row.delivered_at is not None and row.tries == 1 and row.cause == "signed_out"
    assert await rows(stack, ProviderSessionClient) == []  # the session's modules are forgotten once told


async def test_a_module_without_a_back_channel_uri_or_without_a_sign_in_is_not_told(identity_tables, clean,  # noqa: F811
                                                                                     monkeypatch, module):
    monkeypatch.setattr(crypto, "BCRYPT_ROUNDS", 4)
    async with make_stack(clients=(client(),), backchannel_transport=httpx.MockTransport(module.handler)) as st:
        async with st.browser() as http:
            body = await signed_in(http)
            await end(http, body["id_token"])
        assert module.got == [] and await rows(st, ProviderLogout) == []  # deny: no URI registered
    async with make_stack(clients=(client(backchannel_logout_uri=HOOK),),
                          backchannel_transport=httpx.MockTransport(module.handler)) as st:
        async with st.browser() as http:
            await code_for(http)  # a code, never redeemed: the module never signed in
            r = await http.get("/idp/end_session")
            f = __import__("tests.test_logout", fromlist=["confirm_form"]).confirm_form(r.text)
            assert (await http.post("/idp/end_session/confirm", data=f, headers={"Origin": BASE})).status_code == 200
        assert module.got == []  # deny: nothing to tell


async def test_a_module_that_fails_is_tried_again_later_then_given_up_with_an_event(stack, module, caplog):
    caplog.set_level(logging.INFO, logger=SECURITY)
    module.answers = [500, 503, 500]
    async with stack.browser() as http:
        await end(http, (await signed_in(http))["id_token"])
    assert len(module.got) == 1
    assert await stack.provider.logout.deliver() == 0 and len(module.got) == 1  # deny: not before the wait
    stack.clock.advance(timedelta(seconds=30))
    await stack.provider.logout.deliver()
    assert len(module.got) == 2 and not events(caplog, "idp_backchannel_failed")
    stack.clock.advance(timedelta(seconds=30))
    await stack.provider.logout.deliver()  # the 3rd and last try
    stack.clock.advance(timedelta(seconds=30))
    assert await stack.provider.logout.deliver() == 0 and len(module.got) == 3  # no 4th
    [row] = await rows(stack, ProviderLogout)
    assert row.gave_up_at is not None and row.delivered_at is None and row.last_error == "HTTP 500"
    [line] = events(caplog, "idp_backchannel_failed")
    assert "'tries': 3" in line and "'reason': 'HTTP 500'" in line and "Cal" in line


async def test_a_module_back_on_a_later_try_is_told(stack, module, caplog):
    caplog.set_level(logging.INFO, logger=SECURITY)
    module.answers = [502]
    async with stack.browser() as http:
        await end(http, (await signed_in(http))["id_token"])
    stack.clock.advance(timedelta(seconds=30))
    assert await stack.provider.logout.deliver() == 1  # admit
    [row] = await rows(stack, ProviderLogout)
    assert row.delivered_at is not None and row.tries == 2 and not events(caplog, "idp_backchannel_failed")


async def test_a_sign_out_sends_only_its_own_and_leaves_anyone_else_s_backlog_to_the_loop(stack, module):
    module.answers = [500]
    async with stack.browser() as first:
        await end(first, (await signed_in(first))["id_token"])  # failed: a backlog row, due again in 30 s
    stack.clock.advance(timedelta(seconds=30))
    async with stack.browser() as second:
        await end(second, (await signed_in(second))["id_token"])
    assert len(module.got) == 2  # the first try of each sign-out; not the first one's retry (deny)
    backlog, own = sorted(await rows(stack, ProviderLogout), key=lambda r: r.id)
    assert (backlog.tries, backlog.delivered_at) == (1, None) and own.delivered_at is not None
    assert await stack.provider.logout.deliver() == 1 and len(module.got) == 3  # admit: the loop takes it


async def test_two_senders_at_once_send_each_message_once(stack, module):
    module.answers = [500]
    async with stack.browser() as http:
        await end(http, (await signed_in(http))["id_token"])
    stack.clock.advance(timedelta(seconds=30))
    got = await asyncio.gather(*(stack.provider.logout.deliver() for _ in range(4)))
    assert sum(got) == 1 and len(module.got) == 2


async def test_the_retry_loop_runs_with_the_app_and_stops_with_it(stack, module):
    module.answers = [500]
    async with stack.browser() as http:
        await end(http, (await signed_in(http))["id_token"])
    stack.clock.advance(timedelta(seconds=30))
    async with stack.api.router.lifespan_context(stack.api):  # its first round runs at start
        for _ in range(50):
            if len(module.got) == 2:
                break
            await asyncio.sleep(0.05)
    assert len(module.got) == 2  # admit: the loop retried
    assert not [t for t in asyncio.all_tasks() if t.get_name() == "idp-backchannel"]  # stopped with the app
