"""Choosing a new password at sign-in (docs/design/identity-provider.md §5.1): "must change" and expiry."""
from __future__ import annotations

import dataclasses
import logging
from datetime import timedelta

import jwt
import pytest
import pytest_asyncio
import sqlalchemy as sa

from uniops_base import identity
from uniops_base.actors import SYSTEM_ACTOR
from uniops_base.identity.models import User
from uniops_base.identity.provider import IDP_COOKIE, ProviderLimits, crypto, with_provider
from uniops_base.identity.provider.endpoints import IDP_CSRF_COOKIE
from uniops_base.identity.provider.models import Credential, ProviderPasswordStep, ProviderSession
from uniops_base.identity.provider.password import EXPIRED, MUST_CHANGE, NOT_THE_SAME, SAME_AS_NOW, STEP_COOKIE
from tests.test_identity import identity_tables  # noqa: F401 — the fixture
from tests.test_provider import (BASE, CALLBACK, PASSWORD, T0, authorize_params, events, form_of, make_stack,
                                 password_page, pkce, query, submit, token)
from tests.test_second_step import EMAIL_ON, Recorder, last_code
from tests.test_second_step import post as post_code

NEW = "a-new-pass-2"


@pytest_asyncio.fixture
async def stack(identity_tables, clean, monkeypatch):  # noqa: F811
    monkeypatch.setattr(crypto, "BCRYPT_ROUNDS", 4)
    async with make_stack() as st:
        yield st


def limits(st, **kw) -> None:
    st.provider.settings = dataclasses.replace(st.provider.settings, limits=ProviderLimits(**kw))


async def credential(st, login: str):
    async with st.app.session_factory() as s:
        uid = await s.scalar(sa.select(User.user_id).where(User.login == login))
        return await s.get(Credential, uid)


async def set_credential(st, login: str, **values) -> None:
    async with st.app.session_factory() as s:
        uid = await s.scalar(sa.select(User.user_id).where(User.login == login))
        await s.execute(sa.update(Credential).where(Credential.user_id == uid).values(**values))
        await s.commit()


async def sessions(st) -> int:
    async with st.app.session_factory() as s:
        return await s.scalar(sa.select(sa.func.count()).select_from(ProviderSession))


async def to_choose_page(http, login: str = "cal"):
    verifier, challenge = pkce()
    page = await password_page(http, authorize_params(challenge))
    return await submit(http, page, login, PASSWORD[login]), verifier


async def choose(http, page, new: str = NEW, again: str | None = None):
    return await http.post("/idp/password", data={"csrf": form_of(page.text)["csrf"], "new": new,
                                                  "again": new if again is None else again}, headers={"Origin": BASE})


async def test_must_change_asks_for_a_new_password_before_the_session_opens(stack, caplog):
    caplog.set_level(logging.DEBUG)
    await set_credential(stack, "cal", must_change=True)
    async with stack.browser() as http:
        page, verifier = await to_choose_page(http)
        # deny: the right password alone opens nothing while the password must change
        assert page.status_code == 200 and "Choose a new password" in page.text and MUST_CHANGE in page.text
        assert http.cookies.get(STEP_COOKIE) and not http.cookies.get(IDP_COOKIE) and await sessions(stack) == 0
        csp = page.headers["content-security-policy"]
        assert "form-action" in csp and "frame-ancestors 'none'" in csp
        stack.clock.advance(timedelta(minutes=1))
        r = await choose(http, page)  # admit
        assert r.status_code == 302 and r.headers["location"].startswith(CALLBACK + "?"), r.text[:300]
        assert http.cookies.get(IDP_COOKIE) and not http.cookies.get(STEP_COOKIE) and await sessions(stack) == 1
        tok = await token(http, query(r)["code"], verifier)
        assert jwt.decode(tok.json()["id_token"], options={"verify_signature": False})["amr"] == ["pwd"]
    c = await credential(stack, "cal")
    assert not c.must_change and c.changed_at == T0 + timedelta(minutes=1)
    assert crypto.verify_password(NEW, c.password_hash) and not crypto.verify_password(PASSWORD["cal"], c.password_hash)
    assert len(events(caplog, "idp_password_changed")) == 1 and "Cal Clerk" in events(caplog, "idp_password_changed")[0]
    async with stack.browser() as http:  # the next sign-in, with the new password, goes straight through
        verifier, challenge = pkce()
        r = await submit(http, await password_page(http, authorize_params(challenge)), "cal", NEW)
        assert r.status_code == 302 and r.headers["location"].startswith(CALLBACK + "?")


async def test_an_expired_password_sets_must_change_and_says_so(stack, caplog):
    caplog.set_level(logging.DEBUG)
    limits(stack, password_expiry_days=90)
    await set_credential(stack, "cal", changed_at=T0 - timedelta(days=89, hours=23))
    async with stack.browser() as http:  # admit: one hour short of 90 days
        page, _ = await to_choose_page(http)
        assert page.status_code == 302 and page.headers["location"].startswith(CALLBACK + "?")
    assert not events(caplog, "idp_password_expired")
    await set_credential(stack, "cal", changed_at=T0 - timedelta(days=90))
    async with stack.browser() as http:  # deny: 90 days
        page, _ = await to_choose_page(http)
        assert page.status_code == 200 and EXPIRED in page.text and await sessions(stack) == 1  # the first one only
    assert (await credential(stack, "cal")).must_change  # as today: kept even if the person stops here
    assert len(events(caplog, "idp_password_expired")) == 1


async def test_no_expiry_by_default(stack):
    await set_credential(stack, "cal", changed_at=T0 - timedelta(days=3000))
    async with stack.browser() as http:
        page, _ = await to_choose_page(http)
        assert page.status_code == 302


@pytest.mark.parametrize(("new", "again", "error"), [
    ("short-7", None, "at least 8 characters"),
    ("é" * 37, None, "too long: at most 72 bytes"),  # 37 characters, 74 bytes: refused, never cut
    (NEW, NEW + "x", NOT_THE_SAME),
])
async def test_a_password_that_cannot_be_set_is_refused_in_words_and_the_page_stays(stack, new, again, error):
    await set_credential(stack, "cal", must_change=True)
    async with stack.browser() as http:
        page, _ = await to_choose_page(http)
        r = await choose(http, page, new, again)
        assert r.status_code == 400 and error in r.text and "Choose a new password" in r.text
        assert await sessions(stack) == 0 and (await credential(stack, "cal")).must_change
        r = await choose(http, r, "é" * 36)  # admit on the same step: 72 bytes exactly
        assert r.status_code == 302 and r.headers["location"].startswith(CALLBACK + "?")
    assert crypto.verify_password("é" * 36, (await credential(stack, "cal")).password_hash)


def test_the_rule_for_setting_a_password():
    assert crypto.new_password_problem("x" * 8, 8) is None and crypto.new_password_problem("x" * 72, 8) is None
    assert crypto.new_password_problem("x" * 7, 8) and crypto.new_password_problem("x" * 73, 8)
    assert crypto.new_password_problem("x" * 9, 10)  # the setting, not a fixed 8


async def test_the_step_works_once_and_ends_with_its_time(stack):
    await set_credential(stack, "cal", must_change=True)
    async with stack.browser() as http:
        page, _ = await to_choose_page(http)
        secret, csrf = http.cookies.get(STEP_COOKIE), http.cookies.get(IDP_CSRF_COOKIE)
        assert (await choose(http, page)).status_code == 302
        http.cookies.delete(IDP_COOKIE)
        http.cookies.set(STEP_COOKIE, secret)  # the same browser, posting the same page again
        http.cookies.set(IDP_CSRF_COOKIE, csrf)
        r = await choose(http, page, "other-pass-3")  # deny: the same step again
        assert r.status_code == 400 and "This sign-in has ended" in r.text
    assert crypto.verify_password(NEW, (await credential(stack, "cal")).password_hash)
    await set_credential(stack, "nia", must_change=True)
    async with stack.browser() as http:
        page, _ = await to_choose_page(http, "nia")
        stack.clock.advance(timedelta(minutes=10))  # PASSWORD_CHANGE_SECONDS
        r = await choose(http, page)
        assert r.status_code == 400 and "This sign-in has ended" in r.text
    assert (await credential(stack, "nia")).must_change


async def test_the_form_needs_its_step_cookie_and_its_csrf_token(stack):
    await set_credential(stack, "cal", must_change=True)
    async with stack.browser() as http:
        page, _ = await to_choose_page(http)
        r = await http.post("/idp/password", data={"csrf": "wrong", "new": NEW, "again": NEW}, headers={"Origin": BASE})
        assert r.status_code == 403
        http.cookies.delete(STEP_COOKIE)
        r = await choose(http, page)
        assert r.status_code == 400 and "This sign-in has ended" in r.text
    assert (await credential(stack, "cal")).must_change


async def test_a_person_deactivated_meanwhile_does_not_sign_in(stack):
    await set_credential(stack, "cal", must_change=True)
    async with stack.browser() as http:
        page, _ = await to_choose_page(http)
        async with stack.app.session_factory() as s:
            await s.execute(sa.update(User).where(User.login == "cal").values(active=False))
            await s.commit()
        r = await choose(http, page)
        assert r.status_code == 400 and await sessions(stack) == 0


async def test_after_the_code_the_new_password_keeps_mfa(identity_tables, clean, monkeypatch):  # noqa: F811
    monkeypatch.setattr(crypto, "BCRYPT_ROUNDS", 4)
    outbox = Recorder()
    async with make_stack(mailer=outbox, environ=EMAIL_ON,
                          modules_identity=with_provider(identity.MODULE)) as st:
        await set_credential(st, "cal", must_change=True)
        async with st.browser() as http:
            page, verifier = await to_choose_page(http)
            assert "Enter the code" in page.text  # the code comes first
            page = await post_code(http, page, code=last_code(outbox))
            assert page.status_code == 200 and MUST_CHANGE in page.text and await sessions(st) == 0
            r = await choose(http, page)
            assert r.status_code == 302
            tok = await token(http, query(r)["code"], verifier)
            assert jwt.decode(tok.json()["id_token"], options={"verify_signature": False})["amr"] == ["pwd", "mfa"]


async def test_the_step_keeps_only_a_hash_of_its_cookie(stack):
    await set_credential(stack, "cal", must_change=True)
    async with stack.browser() as http:
        await to_choose_page(http)
        secret = http.cookies.get(STEP_COOKIE)
    async with stack.app.session_factory() as s:
        rows = (await s.execute(sa.select(ProviderPasswordStep))).scalars().all()
    assert len(rows) == 1 and rows[0].id_hash != secret and secret not in rows[0].authorize


async def test_the_password_in_use_is_refused_and_the_step_stays(stack):
    await set_credential(stack, "cal", must_change=True)
    async with stack.browser() as http:
        page, _ = await to_choose_page(http)
        r = await choose(http, page, PASSWORD["cal"])  # deny: typing the same one again meets nothing
        assert r.status_code == 400 and SAME_AS_NOW in r.text and await sessions(stack) == 0
        assert (await credential(stack, "cal")).must_change
        r = await choose(http, r)  # admit, on the same step
        assert r.status_code == 302 and r.headers["location"].startswith(CALLBACK + "?")


async def live_sessions(st) -> int:
    async with st.app.session_factory() as s:
        return await s.scalar(sa.select(sa.func.count()).select_from(ProviderSession)
                              .where(ProviderSession.ended_at.is_(None)))


async def signed_in_through_the_base(http, login: str, password: str):
    r = await http.get("/auth/login", params={"return_to": "/contacts"})
    r = await http.get(r.headers["location"])
    r = await submit(http, await http.get(r.headers["location"]), login, password)
    return r


async def test_a_new_password_ends_every_other_session_and_the_new_one_works(stack, caplog):
    caplog.set_level(logging.DEBUG)
    async with stack.browser() as other:  # the person, signed in elsewhere before
        r = await signed_in_through_the_base(other, "cal", PASSWORD["cal"])
        await other.get(r.headers["location"])
        assert (await other.get("/api/v1/me")).status_code == 200 and await live_sessions(stack) == 1
        await set_credential(stack, "cal", must_change=True)
        async with stack.browser() as http:
            page = await signed_in_through_the_base(http, "cal", PASSWORD["cal"])
            assert MUST_CHANGE in page.text
            r = await choose(http, page)
            assert r.status_code == 302 and r.headers["location"].startswith(CALLBACK)
            await http.get(r.headers["location"])
            assert (await http.get("/api/v1/me")).status_code == 200  # admit: the new session
        assert (await other.get("/api/v1/me")).status_code == 401  # deny: the session from before ended
    assert await live_sessions(stack) == 1  # only the new provider session
    async with stack.app.session_factory() as s:
        causes = (await s.execute(sa.select(ProviderSession.end_cause)
                                  .where(ProviderSession.ended_at.is_not(None)))).scalars().all()
    assert causes == ["password_changed"]
    assert any("password_changed" in e for e in events(caplog, "sessions_revoked"))


@pytest.mark.parametrize("reason", ["signed_out_everywhere", "password_changed", "logout"])
async def test_a_waiting_step_ends_when_the_person_s_sessions_end(stack, reason):
    """A "choose a new password" step taken before Sign out everywhere, a reset or any other end of every session
    cannot be finished afterwards with its cookie (co's review): it would set the password and open a session."""
    from uniops_base.identity.sign_in import revoke_sessions
    await set_credential(stack, "cal", must_change=True)
    async with stack.browser() as http:
        page, _ = await to_choose_page(http)
        async with stack.app.session_factory() as s:
            uid = await s.scalar(sa.select(User.user_id).where(User.login == "cal"))
        async with stack.app.uow_factory(SYSTEM_ACTOR) as uow:  # its events are said after this commit
            await revoke_sessions(uow.session, uid, reason)
            await uow.commit()
        r = await choose(http, page)
        assert r.status_code == 400 and "This sign-in has ended" in r.text  # deny
    assert await sessions(stack) == 0 and (await credential(stack, "cal")).must_change is True
    async with stack.browser() as http:  # admit: a step started afterwards works
        page, _ = await to_choose_page(http)
        assert (await choose(http, page)).status_code == 302


async def test_a_waiting_code_ends_when_the_person_s_sessions_end(identity_tables, clean, monkeypatch):  # noqa: F811
    from uniops_base.identity.sign_in import revoke_sessions
    monkeypatch.setattr(crypto, "BCRYPT_ROUNDS", 4)
    outbox = Recorder()
    async with make_stack(mailer=outbox, environ=EMAIL_ON, modules_identity=with_provider(identity.MODULE)) as st:
        async with st.browser() as http:
            page, _ = await to_choose_page(http)
            assert "Enter the code" in page.text
            async with st.app.session_factory() as s:
                uid = await s.scalar(sa.select(User.user_id).where(User.login == "cal"))
            async with st.app.uow_factory(SYSTEM_ACTOR) as uow:  # its events are said after this commit
                await revoke_sessions(uow.session, uid, "signed_out_everywhere")
                await uow.commit()
            r = await post_code(http, page, code=last_code(outbox))
            assert r.status_code == 400 and "This sign-in has ended" in r.text  # deny
        assert await sessions(st) == 0


async def test_6_sessions_revoked_is_said_only_once_the_revoke_is_committed(stack, caplog):
    import pytest
    from uniops_base.actors import SYSTEM_ACTOR
    from uniops_base.identity.sign_in import revoke_sessions
    caplog.set_level(logging.DEBUG)
    async with stack.browser() as other:
        r = await signed_in_through_the_base(other, "cal", PASSWORD["cal"])
        await other.get(r.headers["location"])
        async with stack.app.session_factory() as s:
            uid = await s.scalar(sa.select(User.user_id).where(User.login == "cal"))
        with pytest.raises(RuntimeError):
            async with stack.app.uow_factory(SYSTEM_ACTOR) as uow:
                assert await revoke_sessions(uow.session, uid, "signed_out_everywhere") == 1
                raise RuntimeError("a later step failed")
        assert events(caplog, "sessions_revoked") == [] and events(caplog, "idp_session_ended") == []  # deny: undone
        assert (await other.get("/api/v1/me")).status_code == 200  # and the session lives
        async with stack.app.session_factory() as s:  # a plain session: nobody would send it, so it is refused
            with pytest.raises(TypeError, match="unit of work"):
                await revoke_sessions(s, uid, "signed_out_everywhere")
        assert events(caplog, "sessions_revoked") == [] and (await other.get("/api/v1/me")).status_code == 200
        async with stack.app.uow_factory(SYSTEM_ACTOR) as uow:
            await revoke_sessions(uow.session, uid, "signed_out_everywhere")
            await uow.commit()
        assert len(events(caplog, "sessions_revoked")) == 1  # admit
        assert len(events(caplog, "idp_session_ended")) == 1  # the provider's hook: after the same commit
