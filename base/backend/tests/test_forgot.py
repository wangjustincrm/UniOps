""""Forgot password?" on the sign-in page (docs/design/identity-provider.md §5.4, identity/provider/links.py): the same
answer for every name, a mail only for a known active person under the hourly cap, sent after the answer; every
request counts toward the address's limit. Every refusal has its admission beside it."""
from __future__ import annotations

import asyncio
import dataclasses
import logging
import re
from datetime import timedelta
from urllib.parse import urlencode

import sqlalchemy as sa

from uniops_base.identity.models import User
from uniops_base.identity.provider import FORGOT_PASSWORD, ProviderLimits, crypto
from uniops_base.identity.provider.endpoints import LOCKED
from uniops_base.jobs import Background
from tests.test_identity import identity_tables  # noqa: F401 — the fixture
from tests.test_password_link import NEW, credential, links, open_link, post, stack  # noqa: F401 — the fixture
from tests.test_provider import BASE, authorize_params, events

ANSWER = "If the address or user name is known, a link to set a new password is on its way"


def params() -> dict[str, str]:
    return authorize_params("c" * 43)  # one request for all: the answers are compared whole


async def forgot_page(http, p: dict[str, str]):
    page = await http.get(f"/idp/forgot?{urlencode(p)}")
    assert page.status_code == 200 and "Forgot password" in page.text, page.text[:300]
    return page


async def ask(st, name: str, *, http=None):
    async def go(h):
        page = await forgot_page(h, params())
        f = dict(re.findall(r"name='(csrf|authorize)' value='([^']*)'", page.text))
        import html
        return await h.post("/idp/forgot", data={"csrf": f["csrf"], "authorize": html.unescape(f["authorize"]),
                                                 "login": name}, headers={"Origin": BASE})
    if http is not None:
        return await go(http)
    async with st.http() as h:
        return await go(h)


def mails(st) -> list:
    return [m for m in st.outbox.mails() if m.kind == FORGOT_PASSWORD]


async def test_the_sign_in_page_links_it_and_it_links_back(stack):
    p = params()
    async with stack.http() as http:
        r = await http.get(f"/idp/login?{urlencode(p)}")
        assert r.status_code == 200 and "Forgot password?" in r.text
        href = re.search(r"href='([^']*/forgot\?[^']*)'", r.text).group(1)
        page = await http.get(href.replace("&amp;", "&"))
        assert page.status_code == 200 and "Email or user name" in page.text and "form-action" in page.headers[
            "content-security-policy"]
        back = re.search(r"href='([^']*)'>Back to sign in", page.text).group(1).replace("&amp;", "&")
        assert (await http.get(back)).status_code == 200  # the sign-in page again, the same request
        assert (await http.get("/idp/forgot?client_id=nobody")).status_code == 400  # deny: no such client


async def test_the_same_answer_for_every_name_and_a_mail_only_for_a_known_active_person(stack, caplog):
    caplog.set_level(logging.DEBUG)
    async with stack.app.session_factory() as s:
        await s.execute(sa.update(User).where(User.login == "uri").values(active=False))
        await s.commit()
    answers = []
    for name in ("rex", "nobody", "noe", "uri", "rex@demo.test"):
        r = await ask(stack, name)
        answers.append((r.status_code, r.text))
    assert len(set(answers)) == 1 and answers[0][0] == 200 and ANSWER in answers[0][1]
    assert "Back to sign in" in answers[0][1]
    assert mails(stack) == []  # nothing before the answer: the mails go after it
    await stack.provider.links.flush()
    assert [m.to for m in mails(stack)] == ["rex@demo.test", "rex@demo.test"]  # admit: known, by name or address
    refused = events(caplog, "idp_reset_link_refused")
    assert [re.search(r"'reason': '(\w+)'", e).group(1) for e in refused] == ["unknown_name", "no_email",
                                                                               "user_inactive"]
    assert len(events(caplog, "idp_reset_link_sent")) == 2


async def test_known_and_unknown_run_the_same_statements(stack):
    seen: list[str] = []

    def record(conn, cursor, statement, *a):
        seen.append(" ".join(statement.split()[:3]))
    sa.event.listen(stack.app.engine.sync_engine, "before_cursor_execute", record)
    try:
        await ask(stack, "rex")
        known, seen[:] = list(seen), []
        await ask(stack, "nobody-at-all")
        unknown = list(seen)
    finally:
        sa.event.remove(stack.app.engine.sync_engine, "before_cursor_execute", record)
    await stack.provider.links.flush()

    def work(s: list[str]) -> list[str]:  # the forgot request's own (the page, the CSRF, the logger aside)
        return [x for x in s if "identity_provider_password_links" in x or x.startswith(("INSERT", "UPDATE"))]
    assert work(known) == work(unknown) and len(work(known)) >= 2, (known, unknown)


async def test_the_mail_goes_after_the_answer(stack):
    stack.provider.background = Background()
    gate = asyncio.Event()
    sent = stack.outbox.send

    async def slow(*a, **k):
        await gate.wait()
        await sent(*a, **k)
    stack.outbox.send = slow
    try:
        r = await asyncio.wait_for(ask(stack, "rex"), timeout=5)  # answered while the mail still waits
        assert r.status_code == 200 and mails(stack) == []
        gate.set()
        await stack.provider.background.drain()
        assert [m.to for m in mails(stack)] == ["rex@demo.test"]
    finally:
        stack.provider.background = None


async def test_hourly_cap_per_person_and_the_newest_link_wins(stack, caplog):
    caplog.set_level(logging.DEBUG)
    stack.provider.settings = dataclasses.replace(stack.provider.settings, limits=ProviderLimits(
        forgot_links_per_hour=2))
    for _ in range(3):
        assert (await ask(stack, "rex")).status_code == 200
    await stack.provider.links.flush()
    assert len(mails(stack)) == 2  # deny: the third, over the cap, sends nothing (and the answer is the same)
    assert "'reason': 'hourly'" in events(caplog, "idp_reset_link_refused")[0]
    assert [r.ended_cause for r in await links(stack)] == ["replaced", None]  # the capped one ended nothing
    stack.clock.advance(timedelta(hours=1, seconds=1))
    await ask(stack, "rex")
    await stack.provider.links.flush()
    assert len(mails(stack)) == 3  # admit: an hour later


async def test_every_request_counts_toward_the_address_limit(stack, caplog):
    caplog.set_level(logging.DEBUG)
    stack.provider.settings = dataclasses.replace(stack.provider.settings, limits=ProviderLimits(address_limit=3, account_limit=3))
    async with stack.http() as http:
        for _ in range(3):
            assert (await ask(stack, "nobody", http=http)).status_code == 200  # admit: within the limit
        r = await ask(stack, "rex", http=http)
        assert r.status_code == 429 and LOCKED in r.text  # deny: the address is locked now
        assert ANSWER not in r.text
    await stack.provider.links.flush()
    assert mails(stack) == []
    assert events(caplog, "idp_address_locked")


async def test_the_forgot_link_sets_the_password_through_the_same_page(stack, caplog):
    caplog.set_level(logging.DEBUG)
    await ask(stack, "rex")
    await stack.provider.links.flush()
    mail = mails(stack)[0]
    assert "ignore this mail" in mail.text
    link = re.search(r"(https://\S+/password/set\?t=\S+)", mail.text).group(1)
    async with stack.http() as http:
        page = await open_link(http, link)
        r = await post(http, page, "rex-old-pass")
        assert r.status_code == 400 and "not been using" in r.text  # the same rules
        r = await post(http, r)
        assert r.status_code == 200 and "Your password is set" in r.text
    assert crypto.verify_password(NEW, (await credential(stack, "rex")).password_hash)
    [row] = await links(stack)
    assert (row.kind, row.ended_cause, row.reason) == ("forgot", "used", None)
    assert "'kind': 'forgot'" in events(caplog, "idp_reset_completed")[0]


async def test_the_form_needs_its_csrf_token(stack):
    async with stack.http() as http:
        page = await forgot_page(http, params())
        authorize = re.search(r"name='authorize' value='([^']*)'", page.text).group(1)
        r = await http.post("/idp/forgot", data={"csrf": "wrong", "authorize": authorize, "login": "rex"},
                            headers={"Origin": BASE})
        assert r.status_code == 403
    await stack.provider.links.flush()
    assert mails(stack) == [] and await links(stack) == []
