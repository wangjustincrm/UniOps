"""The second step (note §5.2, identity/provider/second_step.py): the e-mailed code after the password. Every refusal
has its admission beside it."""
from __future__ import annotations

import dataclasses
import logging
import re
from datetime import timedelta

import jwt
import pytest
import pytest_asyncio
import sqlalchemy as sa

from uniops_base import identity
from uniops_base.identity.models import User
from uniops_base.identity.provider.endpoints import IDP_CSRF_COOKIE
from uniops_base.identity.provider import (IDP_COOKIE, SIGN_IN_CODE, ProviderLimits, crypto, endpoints,
                                           with_provider)
from uniops_base.identity.provider.models import ProviderChallenge, ProviderSession
from uniops_base.identity.provider.second_step import (CODE_EXPIRED, CODE_SPENT, CODE_WRONG, DEV_BANNER, NO_EMAIL,
                                                       STEP_COOKIE, masked)
from tests.test_identity import identity_tables  # noqa: F401 — the fixture
from tests.test_impersonation import ON
from tests.test_provider import (BASE, CALLBACK, PASSWORD, SECURITY, authorize_params, events, form_of, make_stack,
                                 password_page, pkce, query, submit, token)

EMAIL_ON = {**ON, "IDENTITY_EMAIL_CODE": "1"}


class Recorder:
    """A Mailer for the tests: what would have been sent, newest first."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, str, str, str]] = []

    async def send(self, to: str, subject: str, text: str, *, kind: str) -> None:
        self.sent.insert(0, (to, subject, text, kind))

    def mails(self):
        return [type("Mail", (), {"to": t, "subject": s, "text": x, "kind": k}) for t, s, x, k in self.sent]


@pytest_asyncio.fixture
async def outbox():
    return Recorder()


@pytest_asyncio.fixture
async def stack(identity_tables, clean, monkeypatch, outbox):  # noqa: F811
    monkeypatch.setattr(crypto, "BCRYPT_ROUNDS", 4)
    async with make_stack(mailer=outbox, environ=EMAIL_ON, modules_identity=with_provider(identity.MODULE)) as st:
        yield st


def last_code(outbox: Recorder) -> str:
    return re.search(r"code is (\d+)\.", outbox.mails()[0].text).group(1)


async def to_code_page(http, login: str = "cal"):
    verifier, challenge = pkce()
    page = await password_page(http, authorize_params(challenge))
    r = await submit(http, page, login, PASSWORD[login])
    return r, verifier


async def post(http, page, path: str = "/idp/code", **data):
    return await http.post(path, data={"csrf": form_of(page.text)["csrf"], **data}, headers={"Origin": BASE})


async def test_the_password_then_the_code_signs_in_with_mfa(stack, outbox, caplog):
    caplog.set_level(logging.DEBUG)
    async with stack.browser() as http:
        page, verifier = await to_code_page(http)
        assert page.status_code == 200 and "Enter the code" in page.text and "c…@demo.test" in page.text
        assert IDP_COOKIE not in http.cookies and STEP_COOKIE in http.cookies  # deny: no session after the password
        assert [(m.to, m.kind) for m in outbox.mails()] == [("cal@demo.test", SIGN_IN_CODE)]
        assert DEV_BANNER not in page.text  # no outbox here: no banner, no link
        [step] = [v for v in page.headers.get_list("set-cookie") if v.startswith(STEP_COOKIE + "=")]
        assert "Max-Age=3600" in step and "HttpOnly" in step and "SameSite=strict" in step and "Secure" in step
        assert step.startswith("__Host-") and "Path=/" in step and "Domain" not in step  # the step's hour
        code = last_code(outbox)
        assert len(code) == 6
        r = await post(http, page, code=str((int(code) + 1) % 10 ** 6).zfill(6))
        assert r.status_code == 401 and CODE_WRONG in r.text and IDP_COOKIE not in http.cookies  # deny
        r = await post(http, r, code=code)  # admit
        assert r.status_code == 302 and r.headers["location"].startswith(CALLBACK + "?"), r.text[:300]
        assert IDP_COOKIE in http.cookies and STEP_COOKIE not in http.cookies
        body = (await token(http, query(r)["code"], verifier)).json()
    claims = jwt.decode(body["id_token"], options={"verify_signature": False})
    assert claims["amr"] == ["pwd", "mfa"]
    async with stack.app.session_factory() as s:
        assert (await s.scalar(sa.select(ProviderSession.amr))) == ["pwd", "mfa"]
    assert "'amr': 'pwd+email_code'" in events(caplog, "idp_sign_in_succeeded")[0]
    assert [re.search(r"'reason': '(\w+)'", m).group(1) for m in events(caplog, "idp_sign_in_failed")] == [
        "code_wrong"]
    assert len(events(caplog, "idp_code_sent")) == 1
    assert not [rec for rec in caplog.records if code in rec.getMessage()]  # never logged


async def test_without_the_code_the_password_alone_never_signs_in(stack, outbox):
    async with stack.browser() as http:
        page, _ = await to_code_page(http)
        http.cookies.delete(STEP_COOKIE)
        r = await post(http, page, code=last_code(outbox))
        assert r.status_code == 400 and "This sign-in has ended" in r.text  # deny: the step is this browser's
        r = await http.post("/idp/code", data={"code": last_code(outbox)}, headers={"Origin": BASE})
        assert r.status_code == 403  # deny: no CSRF token
        _, challenge = pkce()
        r = await http.get("/idp/authorize", params=authorize_params(challenge))
        assert r.headers["location"].startswith("/idp/login?")  # still no provider session


async def test_a_code_is_used_once(stack, outbox):
    async with stack.browser() as http:
        page, _ = await to_code_page(http)
        step, csrf, code = http.cookies.get(STEP_COOKIE), http.cookies.get(IDP_CSRF_COOKIE), last_code(outbox)
        assert (await post(http, page, code=code)).status_code == 302  # admit
        http.cookies.set(STEP_COOKIE, step)  # the same browser posts the same code again
        http.cookies.set(IDP_CSRF_COOKIE, csrf)
        r = await post(http, page, code=code)
        assert r.status_code == 400 and "This sign-in has ended" in r.text  # deny: a second time


async def test_five_tries_per_code_then_a_new_code_is_needed(stack, outbox):
    # the code's own limit (CODE_TRIES 5), seen with the lockout raised: at the defaults the fifth wrong code is also
    # the fifth failure from this address, and the pair lock (LOCK_PAIR_FAILURES 5) refuses it first
    stack.provider.settings = dataclasses.replace(stack.provider.settings, limits=ProviderLimits(pair_limit=10))
    async with stack.browser() as http:
        r, _ = await to_code_page(http)
        code = last_code(outbox)
        wrong = str((int(code) + 1) % 10 ** 6).zfill(6)
        for n in range(1, 6):
            r = await post(http, r, code=wrong)
            assert r.status_code == 401 and (CODE_SPENT if n == 5 else CODE_WRONG) in r.text, n
        r = await post(http, r, code=code)
        assert r.status_code == 401 and CODE_SPENT in r.text  # deny: the right code, but its tries are spent
        stack.clock.advance(timedelta(seconds=61))
        r = await post(http, r, "/idp/code/resend")
        assert r.status_code == 200 and "A new code was sent" in r.text
        r = await post(http, r, code=last_code(outbox))
        assert r.status_code == 302  # admit: the new code works


async def test_a_code_lasts_ten_minutes(stack, outbox):
    async with stack.browser() as http:
        r, _ = await to_code_page(http)
        code = last_code(outbox)
        stack.clock.advance(timedelta(minutes=10))
        r = await post(http, r, code=code)
        assert r.status_code == 401 and CODE_EXPIRED in r.text  # deny: the server holds the code to its 10 minutes
        r = await post(http, r, "/idp/code/resend")  # the browser still has the step: a new code, not "ended"
        assert r.status_code == 200 and "A new code was sent" in r.text
        [step] = [v for v in r.headers.get_list("set-cookie") if v.startswith(STEP_COOKIE + "=")]
        assert "Max-Age=3000" in step  # what is left of the step's hour, set again
        r = await post(http, r, code=code)
        assert r.status_code == 401  # the old code: replaced
        r = await post(http, r, "/idp/code/resend")  # (a moment later: too soon for another)
        assert r.status_code == 429
        assert (await post(http, r, code=last_code(outbox))).status_code == 302  # admit


async def test_resend_waits_60_seconds_and_sends_at_most_5_an_hour(stack, outbox, caplog):
    caplog.set_level(logging.INFO, logger=SECURITY)
    async with stack.browser() as http:
        r, _ = await to_code_page(http)  # the first code (1 of 5)
        first = last_code(outbox)
        r = await post(http, r, "/idp/code/resend")
        assert r.status_code == 429 and "Wait 60 seconds" in r.text and len(outbox.mails()) == 1  # deny: too soon
        for n in range(2, 6):
            stack.clock.advance(timedelta(seconds=60))
            r = await post(http, r, "/idp/code/resend")
            assert r.status_code == 200, n  # admit
        stack.clock.advance(timedelta(seconds=60))
        r = await post(http, r, "/idp/code/resend")
        assert r.status_code == 429 and "Too many codes" in r.text and len(outbox.mails()) == 5  # deny: the 6th
        r = await post(http, r, code=first)
        assert r.status_code == 401  # a replaced code no longer works
        r = await post(http, r, code=last_code(outbox))
        assert r.status_code == 302
    reasons = [re.search(r"'reason': '(\w+)'", m).group(1) for m in events(caplog, "idp_code_resend_refused")]
    assert reasons == ["wait", "hourly"]


async def test_a_person_with_no_email_is_refused_with_plain_words(stack, outbox):
    async with stack.browser() as http:
        r, _ = await to_code_page(http, "ava")  # ava has no e-mail address
        assert r.status_code == 403 and NO_EMAIL in r.text and IDP_COOKIE not in http.cookies  # deny
    assert outbox.mails() == []


async def test_wrong_codes_count_towards_the_lockout(stack, outbox):
    stack.provider.settings = dataclasses.replace(stack.provider.settings,
                                                  limits=ProviderLimits(account_limit=3, address_limit=30))
    async with stack.browser() as http:
        r, _ = await to_code_page(http)
        code = last_code(outbox)
        wrong = str((int(code) + 1) % 10 ** 6).zfill(6)
        assert [(r := await post(http, r, code=wrong)).status_code for _ in range(2)] == [401, 401]
        r = await post(http, r, code=wrong)
        assert r.status_code == 429 and endpoints.LOCKED in r.text  # the third failure locks
        r = await post(http, r, code=code)
        assert r.status_code == 429  # deny: the right code too, while locked


async def test_a_person_deactivated_while_the_code_travels_does_not_sign_in(stack, outbox):
    async with stack.browser() as http:
        r, _ = await to_code_page(http)
        async with stack.app.session_factory() as s:
            await s.execute(sa.update(User).where(User.login == "cal").values(active=False))
            await s.commit()
        r = await post(http, r, code=last_code(outbox))
        assert r.status_code == 400 and IDP_COOKIE not in http.cookies


async def test_a_dev_outbox_of_the_application_is_linked_under_a_banner(stack, outbox):
    stack.provider.settings = dataclasses.replace(stack.provider.settings, outbox_url="/dev/outbox")
    async with stack.browser() as http:
        page, _ = await to_code_page(http)
        assert DEV_BANNER in page.text and "href='/dev/outbox'" in page.text  # admit
        assert "every code" not in page.text and "this browser only" in page.text  # since #13: only its own codes
        assert (await http.get("/idp/dev-outbox")).status_code == 404  # the base serves no outbox itself


async def test_the_company_switch_off_signs_in_with_the_password_alone(stack, outbox):
    stack.app.features.note_stored("IDENTITY_EMAIL_CODE", False)  # a stored value turns it off
    async with stack.browser() as http:
        r, _ = await to_code_page(http)
        assert r.status_code == 302 and r.headers["location"].startswith(CALLBACK + "?")  # admit: no code asked
    assert outbox.mails() == []


async def test_a_mail_that_could_not_be_sent_says_so(stack):
    class Broken:
        async def send(self, to: str, subject: str, text: str, *, kind: str) -> None:
            raise OSError(f"smtp down while sending {text}")  # the message would hold the code
    stack.provider.settings = dataclasses.replace(stack.provider.settings, mailer=Broken())
    async with stack.browser() as http:
        r, _ = await to_code_page(http)
        assert r.status_code == 503 and "could not be sent" in r.text


async def test_the_switch_on_needs_a_mailer_and_off_needs_none(identity_tables, clean, monkeypatch):  # noqa: F811
    monkeypatch.setattr(crypto, "BCRYPT_ROUNDS", 4)
    with pytest.raises(RuntimeError, match="no mailer"):
        async with make_stack(environ=EMAIL_ON, modules_identity=with_provider(identity.MODULE)):
            pass
    async with make_stack(environ=ON, modules_identity=with_provider(identity.MODULE)) as st:  # the server: off
        async with st.browser() as http:
            r, _ = await to_code_page(http)
            assert r.status_code == 302  # admit: password only
        st.app.features.note_stored("IDENTITY_EMAIL_CODE", True)  # a stored value cannot turn it on past the server
        async with st.browser() as http:
            assert (await to_code_page(http))[0].status_code == 302
        async with st.app.session_factory() as s:
            assert await s.scalar(sa.select(sa.func.count()).select_from(ProviderChallenge)) == 0


def test_the_address_is_masked():
    assert masked("cal@demo.test") == "c…@demo.test" and masked("") == "your e-mail address"
