"""One-time "set your password" links (docs/design/identity-provider.md §5.4): an administrator sends one
(identity/provider/admin.py), the person sets a password with it (identity/provider/links.py). Every refusal has its
admission beside it."""
from __future__ import annotations

import html
import logging
import re
from datetime import timedelta

import pytest_asyncio
import sqlalchemy as sa
from httpx import ASGITransport, AsyncClient

from uniops_base.actors import SYSTEM_ACTOR
from uniops_base.clock import FixedClock, use_clock
from uniops_base.identity.models import IdentityBase, User
from uniops_base.identity.provider import (PASSWORD_LINK, USERS_PASSWORD_LINK, IdentityProvider, ProviderSettings,
                                           crypto, hash_password)
from uniops_base.identity.provider.endpoints import IDP_CSRF_COOKIE
from uniops_base.identity.provider.links import DEAD, LINK_COOKIE
from uniops_base.identity.provider.models import Credential, ProviderPasswordLink, ProviderSession
from uniops_base.identity.provider.password import NOT_THE_SAME, SAME_AS_NOW
from uniops_base.identity.seed import ensure_role, ensure_user
from uniops_base.identity.sign_in import digest
from tests.test_identity import admin_keys, identity_tables  # noqa: F401 — identity_tables: the fixture
from tests.test_provider import BASE, ISSUER, KEY, T0, client, events
from tests.test_second_step import Recorder
from tests.test_unlock import MODULES
from tests.test_network_zones import INSIDE, OUTSIDE, P, build, user_id, who

NEW = "link-new-pass-1"


@pytest_asyncio.fixture
async def stack(identity_tables, clean, monkeypatch):  # noqa: F811
    monkeypatch.setattr(crypto, "BCRYPT_ROUNDS", 4)
    clock = FixedClock(T0)
    use_clock(clock)
    a = build(modules=MODULES)
    outbox = Recorder()
    provider = IdentityProvider(ProviderSettings(issuer=ISSUER, clients=(client(),), key=KEY, mailer=outbox))
    provider.bind(a)
    async with a.engine.begin() as c:
        for t in reversed(IdentityBase.metadata.sorted_tables):
            await c.execute(t.delete())
    async with a.uow_factory(SYSTEM_ACTOR) as uow:
        s, d = uow.session, a.permissions
        await ensure_role(s, d, "admin", admin_keys(d), system=True)
        await ensure_role(s, d, "sender", ["identity.users.read", USERS_PASSWORD_LINK, "shop.read"])
        await ensure_role(s, d, "users_reader", ["identity.users.read"])
        await ensure_role(s, d, "reader", ["shop.read"])
        await ensure_user(s, "ava", "Ava Admin", roles=["admin"])
        await ensure_user(s, "sam", "Sam Sender", roles=["sender"])
        await ensure_user(s, "uri", "Uri Usersreader", roles=["users_reader"])
        await ensure_user(s, "rex", "Rex Reader", roles=["reader"])
        await ensure_user(s, "noe", "Noe Nomail", roles=["reader"])
        await uow.commit()
    async with a.session_factory() as s:
        for login in ("ava", "sam", "uri", "rex"):
            await s.execute(sa.update(User).where(User.login == login).values(email=f"{login}@demo.test"))
        uid = await s.scalar(sa.select(User.user_id).where(User.login == "rex"))
        s.add(Credential(user_id=uid, password_hash=hash_password("rex-old-pass", rounds=4), must_change=True,
                         changed_at=T0))
        await s.commit()
    api = a.create()
    provider.mount(api)
    st = type("St", (), {})()
    st.app, st.provider, st.outbox, st.clock, st.api = a, provider, outbox, clock, api
    st.http = lambda: AsyncClient(transport=ASGITransport(app=api, raise_app_exceptions=False), base_url=BASE,
                                  headers={"X-Test-Peer": INSIDE})
    try:
        yield st
    finally:
        use_clock(None)
        await a.engine.dispose()


def url(uid: int) -> str:
    return f"{P}/identity/users/{uid}/password-link"


def link_of(outbox: Recorder) -> str:
    return re.search(r"(https://\S+/password/set\?t=\S+)", outbox.mails()[0].text).group(1)


async def send(st, login: str = "rex", by: str = "sam", reason: str = "new starter", **kw):
    async with st.http() as http:
        return await http.post(url(await user_id(st.app, login)), json={"reason": reason}, headers=who(by, **kw))


async def credential(st, login: str):
    async with st.app.session_factory() as s:
        uid = await s.scalar(sa.select(User.user_id).where(User.login == login))
        return await s.get(Credential, uid)


async def links(st) -> list[ProviderPasswordLink]:
    async with st.app.session_factory() as s:
        return list((await s.execute(sa.select(ProviderPasswordLink).order_by(ProviderPasswordLink.id))).scalars())


async def open_link(http, link: str):
    """The mail's link: into the cookie, then the form."""
    r = await http.get(link.removeprefix(BASE))
    assert r.status_code == 303 and r.headers["location"] == "/idp/password/set", (r.status_code, r.text[:200])
    assert "t=" not in r.headers["location"] and r.headers["referrer-policy"] == "no-referrer"
    page = await http.get(r.headers["location"])
    assert page.status_code == 200 and "Set your password" in page.text, page.text[:300]
    return page


async def post(http, page, new: str = NEW, again: str | None = None):
    csrf = re.search(r"name='csrf' value='([^']*)'", page.text).group(1)
    return await http.post("/idp/password/set", data={"csrf": csrf, "new": new, "again": new if again is None
                                                       else again}, headers={"Origin": BASE})


# ── sending ─────────────────────────────────────────────────────────────────────────────────────────────────────

async def test_the_key_exists_with_the_provider_and_sending_needs_it(stack):
    assert stack.app.permissions.get(USERS_PASSWORD_LINK).parent == "identity.users.read"
    assert USERS_PASSWORD_LINK not in build().permissions  # deny: the identity module alone has no such key
    assert (await send(stack, by="uri")).status_code == 403  # deny: users.read is not enough
    assert (await send(stack, at=OUTSIDE)).status_code == 403  # deny: outside the zones the key does not count
    assert stack.outbox.mails() == [] and await links(stack) == []
    r = await send(stack)  # admit
    assert r.status_code == 200 and r.json()["sent_to"] == "r…@demo.test"
    assert r.json()["expires_at"].startswith((T0 + timedelta(minutes=30)).isoformat()[:19])


async def test_a_link_is_mailed_with_its_kind_stored_as_a_hash_and_audited(stack, caplog):
    caplog.set_level(logging.DEBUG)
    r = await send(stack, reason="  ")
    assert r.status_code == 422 and r.json()["error"]["code"] == "sign_in.reason_required"  # deny: a reason is needed
    r = await send(stack)
    assert r.status_code == 200
    mail = stack.outbox.mails()[0]
    assert mail.to == "rex@demo.test" and mail.kind == PASSWORD_LINK and "30 minutes" in mail.text
    secret = link_of(stack.outbox).split("t=")[1]
    [row] = await links(stack)
    assert row.token_hash == digest(secret) and secret not in (row.token_hash + (row.reason or ""))
    assert (row.kind, row.reason, row.created_by_name) == ("admin", "new starter", "Sam Sender")
    sent = events(caplog, "idp_reset_link_sent")
    assert len(sent) == 1 and "Sam Sender" in sent[0] and "Rex Reader" in sent[0] and secret not in sent[0]
    assert all(secret not in rec.getMessage() for rec in caplog.records)


async def test_r13_not_yourself_and_not_a_stronger_person(stack):
    r = await send(stack, login="sam", by="sam")
    assert r.status_code == 403 and r.json()["error"]["code"] == "user.password_link_self"  # deny
    r = await send(stack, login="ava", by="sam")
    assert r.status_code == 403 and r.json()["error"]["code"] == "user.password_link_escalation"  # deny
    assert stack.outbox.mails() == []
    assert (await send(stack, login="sam", by="ava")).status_code == 200  # admit: the stronger one


async def test_no_link_without_an_address_to_a_deactivated_person_or_without_mail(stack):
    r = await send(stack, login="noe")
    assert r.status_code == 409 and r.json()["error"]["code"] == "user.no_email"
    async with stack.app.session_factory() as s:
        await s.execute(sa.update(User).where(User.login == "uri").values(active=False))
        await s.commit()
    r = await send(stack, login="uri")
    assert r.status_code == 409 and r.json()["error"]["code"] == "user.inactive"
    import dataclasses
    mailer = stack.provider.settings.mailer
    stack.provider.settings = dataclasses.replace(stack.provider.settings, mailer=None)
    r = await send(stack)
    assert r.status_code == 503 and r.json()["error"]["code"] == "mail.unavailable"
    stack.provider.settings = dataclasses.replace(stack.provider.settings, mailer=mailer)
    assert await links(stack) == []
    assert (await send(stack)).status_code == 200  # admit


async def test_a_mail_that_fails_keeps_nothing(stack, monkeypatch):
    async def broken(*a, **k):
        raise OSError("down")
    monkeypatch.setattr(stack.outbox, "send", broken)
    r = await send(stack)
    assert r.status_code == 503 and r.json()["error"]["code"] == "mail.not_sent"
    assert await links(stack) == []


# ── using it ────────────────────────────────────────────────────────────────────────────────────────────────────

async def test_the_link_sets_the_password_once_and_ends_every_session(stack, caplog):
    caplog.set_level(logging.DEBUG)
    rex = await credential(stack, "rex")
    async with stack.app.session_factory() as s:  # a provider session from before
        s.add(ProviderSession(id_hash="h" * 64, sid="old-sid", user_id=rex.user_id, auth_time=T0, created_at=T0,
                              last_seen_at=T0, idle_expires_at=T0 + timedelta(hours=2),
                              absolute_expires_at=T0 + timedelta(hours=12), amr=["pwd"]))
        await s.commit()
    await send(stack)
    link = link_of(stack.outbox)
    async with stack.http() as http:
        page = await open_link(http, link)
        assert "for Rex Reader" in page.text and http.cookies.get(LINK_COOKIE)
        assert (await credential(stack, "rex")).password_hash == rex.password_hash  # opening it spends nothing
        stack.clock.advance(timedelta(minutes=1))
        r = await post(http, page)  # admit
        assert r.status_code == 200 and "Your password is set" in r.text, r.text[:300]
        assert not http.cookies.get(LINK_COOKIE)
    c = await credential(stack, "rex")
    assert crypto.verify_password(NEW, c.password_hash) and not c.must_change and c.changed_at == T0 + timedelta(
        minutes=1)
    [row] = await links(stack)
    assert row.ended_cause == "used"
    async with stack.app.session_factory() as s:
        assert (await s.scalar(sa.select(ProviderSession.end_cause))) == "password_changed"
    assert len(events(caplog, "idp_reset_completed")) == 1
    async with stack.http() as http:  # deny: the same link again
        r = await http.get(link.removeprefix(BASE))
        assert r.status_code == 400 and html.escape(DEAD) in r.text


async def test_a_person_with_no_password_yet_gets_one(stack):
    await send(stack, login="uri")
    async with stack.http() as http:
        assert (await post(http, await open_link(http, link_of(stack.outbox)))).status_code == 200
    assert crypto.verify_password(NEW, (await credential(stack, "uri")).password_hash)


async def test_the_new_password_rules_hold_and_the_link_stays(stack):
    await send(stack)
    async with stack.http() as http:
        page = await open_link(http, link_of(stack.outbox))
        for new, again, error in [("rex-old-pass", None, SAME_AS_NOW), ("short", None, "at least 8 characters"),
                                  ("é" * 37, None, "too long"), (NEW, NEW + "x", NOT_THE_SAME)]:
            page = await post(http, page, new, again)
            assert page.status_code == 400 and error in page.text, (new, page.text[:300])
        assert (await post(http, page)).status_code == 200  # admit, with the same link
    assert crypto.verify_password(NEW, (await credential(stack, "rex")).password_hash)


async def test_a_newer_link_replaces_the_older_and_links_expire(stack):
    await send(stack)
    first = link_of(stack.outbox)
    await send(stack, reason="the first mail was lost")
    second = link_of(stack.outbox)
    async with stack.http() as http:
        r = await http.get(first.removeprefix(BASE))
        assert r.status_code == 400 and html.escape(DEAD) in r.text  # deny: replaced
        await open_link(http, second)  # admit
    assert [r.ended_cause for r in await links(stack)] == ["replaced", None]
    stack.clock.advance(timedelta(minutes=30))
    async with stack.http() as http:
        r = await http.get(second.removeprefix(BASE))
        assert r.status_code == 400 and html.escape(DEAD) in r.text  # deny: expired


async def test_the_form_needs_its_cookie_csrf_and_an_active_person(stack):
    await send(stack)
    async with stack.http() as http:
        page = await open_link(http, link_of(stack.outbox))
        r = await http.post("/idp/password/set", data={"csrf": "x", "new": NEW, "again": NEW}, headers={"Origin": BASE})
        assert r.status_code == 403  # deny: not this page's form
        assert http.cookies.get(IDP_CSRF_COOKIE)
        async with stack.app.session_factory() as s:
            await s.execute(sa.update(User).where(User.login == "rex").values(active=False))
            await s.commit()
        r = await post(http, page)
        assert r.status_code == 400 and html.escape(DEAD) in r.text  # deny: deactivated since
        http.cookies.delete(LINK_COOKIE)
        assert (await http.get("/idp/password/set")).status_code == 400  # no cookie: nothing to set
    assert crypto.verify_password("rex-old-pass", (await credential(stack, "rex")).password_hash)


async def test_6_the_link_s_event_is_said_only_once_its_change_is_committed(stack, caplog, monkeypatch):
    """Item 6: the mail goes before the commit (a failed send is the 503); the event after it. A request that fails
    after the link was written keeps no link and says none was sent."""
    from uniops_base.identity.provider import admin
    caplog.set_level(logging.DEBUG)

    def later_step_fails(**kw):  # noqa: ARG001 — after the mail and the event's queueing
        raise RuntimeError("a later step of the request failed")
    monkeypatch.setattr(admin, "PasswordLinkSent", later_step_fails)
    assert (await send(stack)).status_code == 500
    assert await links(stack) == [] and events(caplog, "idp_reset_link_sent") == []  # deny: undone, not said
    monkeypatch.undo()
    assert (await send(stack)).status_code == 200
    assert len(events(caplog, "idp_reset_link_sent")) == 1  # admit
