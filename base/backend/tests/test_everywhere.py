"""'Sign out everywhere' and deactivation reach the identity provider (note §7, slice 3 (4)): the person's provider
sessions end in the same transaction as their module sessions, and every module that got a sign-in from them is told
(back-channel). Every refusal has its admission beside it."""
from __future__ import annotations

import asyncio
import logging

import httpx
import pytest_asyncio
import sqlalchemy as sa

from uniops_base.identity.models import User
from uniops_base.identity.provider import crypto
from uniops_base.identity.provider.models import ProviderLogout, ProviderSession
from tests.test_backchannel import HOOK, Module
from tests.test_identity import identity_tables  # noqa: F401 — the fixture
from tests.test_provider import BASE, SECURITY, client, events, make_stack
from tests.test_rp_logout import sign_in

P = "/api/v1"


@pytest_asyncio.fixture
async def module():
    return Module()


@pytest_asyncio.fixture
async def stack(identity_tables, clean, monkeypatch, module):  # noqa: F811
    monkeypatch.setattr(crypto, "BCRYPT_ROUNDS", 4)
    async with make_stack(clients=(client(backchannel_logout_uri=HOOK),),
                          backchannel_transport=httpx.MockTransport(module.handler)) as st:
        yield st


def unsafe(http) -> dict[str, str]:
    return {"Origin": BASE, "X-CSRF-Token": http.cookies.get("__Host-csrf")}


async def ids(st, login: str) -> tuple[int, object]:
    async with st.app.session_factory() as s:
        row = (await s.execute(sa.select(User.id, User.user_id).where(User.login == login))).one()
    return row.id, row.user_id


async def provider_sessions(st) -> dict[str, list[str | None]]:
    async with st.app.session_factory() as s:
        rows = (await s.execute(sa.select(User.login, ProviderSession.end_cause)
                                .join(User, User.user_id == ProviderSession.user_id))).all()
    out: dict[str, list[str | None]] = {}
    for login, cause in rows:
        out.setdefault(login, []).append(cause)
    return out


async def asks_for_password(http) -> bool:
    r = await http.get((await http.get("/auth/login")).headers["location"])
    return r.headers["location"].startswith("/idp/login?")


async def test_sign_out_everywhere_ends_the_person_s_provider_sessions_and_tells_their_modules(stack, module,
                                                                                               caplog):
    caplog.set_level(logging.INFO, logger=SECURITY)
    async with stack.browser() as ava, stack.browser() as cal, stack.browser() as cal2:
        await sign_in(ava, "ava")
        await sign_in(cal, "cal")
        await sign_in(cal2, "cal")  # a second browser: a second provider session
        cal_id, _ = await ids(stack, "cal")
        r = await ava.post(f"{P}/identity/users/{cal_id}/sessions/sign-out-everywhere", json={"reason": "laptop lost"},
                           headers=unsafe(ava))
        assert r.status_code == 200, r.text
        assert await provider_sessions(stack) == {"ava": [None], "cal": ["everywhere", "everywhere"]}
        assert await stack.provider.logout.deliver() == 2 and len(module.got) == 2  # both sessions' module told
        assert (await cal.get(f"{P}/me")).status_code == 401
        assert await asks_for_password(cal)  # admit: the provider's session is gone too
        assert not await asks_for_password(ava)  # deny: nobody else's ends
    [line] = events(caplog, "idp_session_ended")
    assert "'cause': 'everywhere'" in line and "'sessions': 2" in line
    async with stack.app.session_factory() as s:
        assert set((await s.scalars(sa.select(ProviderLogout.cause))).all()) == {"everywhere"}


async def test_deactivation_ends_the_person_s_provider_sessions_too(stack, module):
    async with stack.browser() as ava, stack.browser() as cal:
        await sign_in(ava, "ava")
        await sign_in(cal, "cal")
        cal_id, _ = await ids(stack, "cal")
        assert (await ava.post(f"{P}/identity/users/{cal_id}/deactivate", headers=unsafe(ava))).status_code == 200
        assert (await provider_sessions(stack))["cal"] == ["deactivated"]
        assert await stack.provider.logout.deliver() == 1 and len(module.got) == 1


async def test_a_sign_out_the_provider_itself_sent_does_not_end_its_other_sessions(stack, module):
    """The back-channel's sub-only message ends the module's sessions (revoke_sessions, provider_signed_out): the
    provider's own sessions are left as they are (no message back to it)."""
    from tests.test_rp_logout import logout_token, post_token
    async with stack.browser() as cal:
        await sign_in(cal, "cal")
        _, sub = await ids(stack, "cal")
        async with stack.browser() as provider:
            assert (await post_token(provider, logout_token(sid=None, sub=str(sub)))).status_code == 200
        assert (await cal.get(f"{P}/me")).status_code == 401  # the module's session ended
        assert (await provider_sessions(stack))["cal"] == [None]  # deny: the provider's did not
    async with stack.app.session_factory() as s:
        assert await s.scalar(sa.select(sa.func.count()).select_from(ProviderLogout)) == 0


async def test_with_the_app_running_the_modules_are_told_within_a_moment(stack, module):
    async with stack.api.router.lifespan_context(stack.api):
        async with stack.browser() as ava, stack.browser() as cal:
            await sign_in(ava, "ava")
            await sign_in(cal, "cal")
            cal_id, _ = await ids(stack, "cal")
            await ava.post(f"{P}/identity/users/{cal_id}/sessions/sign-out-everywhere", json={"reason": "x"},
                           headers=unsafe(ava))
            for _ in range(60):  # the loop is woken: no 30-second round to wait for
                if module.got:
                    break
                await asyncio.sleep(0.05)
    assert len(module.got) == 1
