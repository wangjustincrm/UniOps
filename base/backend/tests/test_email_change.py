"""Changing a person's e-mail address (identity/services.py `UserService._email_changes`; note §18.3): the address is
where "Forgot password?" and the e-mailed code go, so changing someone else's is refused when they hold a key you lack
(any zone, active or not), and whatever was pending under the old one ends. Every refusal has its admission beside it.
"""
from __future__ import annotations

import logging

import sqlalchemy as sa

from uniops_base.actors import SYSTEM_ACTOR
from uniops_base.identity.models import User
from uniops_base.identity.permissions import USERS_MANAGE
from uniops_base.identity.provider.models import ProviderPasswordLink
from uniops_base.identity.provider.mail import EMAIL_CHANGED
from uniops_base.identity.sign_in import email_changed
from uniops_base.identity.seed import ensure_role, ensure_user
from tests.test_forgot import ask, mails
from tests.test_identity import identity_tables  # noqa: F401 — the fixture
from tests.test_network_zones import P, user_id, who
from tests.test_password_link import links, send, stack  # noqa: F401 — the fixture
from tests.test_provider import SECURITY, events


async def with_manager(st) -> None:
    """Max manages users (read, manage) and holds nothing else."""
    async with st.app.uow_factory(SYSTEM_ACTOR) as uow:
        await ensure_role(uow.session, st.app.permissions, "manager", ["identity.users.read", USERS_MANAGE])
        await ensure_user(uow.session, "max", "Max Manager", roles=["manager"])
        await uow.commit()


async def patch(st, login: str, by: str, **body):
    """The Users page's save (PUT with the version read)."""
    async with st.app.session_factory() as s:
        version = await s.scalar(sa.select(User.version).where(User.login == login))
    async with st.http() as http:
        return await http.put(f"{P}/identity/users/{await user_id(st.app, login)}?version={version}", json=body,
                              headers=who(by))


async def email(st, login: str) -> str | None:
    async with st.app.session_factory() as s:
        return await s.scalar(sa.select(User.email).where(User.login == login))


async def test_a_weaker_administrator_cannot_move_a_stronger_person_s_mail(stack, caplog):
    caplog.set_level(logging.INFO, logger=SECURITY)
    await with_manager(stack)
    r = await patch(stack, "ava", "max", email="max-owns@evil.test")
    assert r.status_code == 403 and r.json()["error"]["code"] == "user.email_escalation"  # deny
    assert "identity.users.password_link" in r.json()["error"]["details"]["keys"]
    assert await email(stack, "ava") == "ava@demo.test"
    assert (await ask(stack, "ava")).status_code == 200
    await stack.provider.links.flush()
    assert [m.to for m in mails(stack)] == ["ava@demo.test"]  # the link still goes to the person's own address
    assert events(caplog, "user_email_changed") == []
    r = await patch(stack, "uri", "max", email="uri-new@demo.test")  # admit: Uri holds nothing Max lacks
    assert r.status_code == 200 and await email(stack, "uri") == "uri-new@demo.test"


async def test_deactivating_first_does_not_open_the_way(stack):
    await with_manager(stack)
    assert (await patch(stack, "ava", "max", active=False)).status_code == 200  # (deactivating needs nothing more)
    r = await patch(stack, "ava", "max", email="max-owns@evil.test", active=True)
    assert r.status_code == 403 and r.json()["error"]["code"] == "user.email_escalation"  # deny: active or not
    r = await patch(stack, "ava", "max", email="max-owns@evil.test")
    assert r.status_code == 403 and await email(stack, "ava") == "ava@demo.test"


async def test_an_administrator_holding_every_key_may_and_what_was_pending_ends(stack, caplog):
    caplog.set_level(logging.INFO, logger=SECURITY)
    assert (await send(stack, login="rex", by="ava")).status_code == 200  # a link on its way to the old address
    r = await patch(stack, "rex", "ava", email="rex-new@demo.test")
    assert r.status_code == 200 and await email(stack, "rex") == "rex-new@demo.test"  # admit
    [link] = await links(stack)
    assert link.ended_cause == "email_changed" and link.ended_at is not None  # the old address's link is dead
    [said] = events(caplog, "user_email_changed")
    assert "'user_name': 'Ava Admin'" in said and "'target_name': 'Rex Reader'" in said
    from uniops_base.security_log import describe  # the sentence on the Audit log page
    assert "Ava Admin changed Rex Reader's e-mail address" in describe_last(caplog, describe)
    assert (await ask(stack, "rex")).status_code == 200
    await stack.provider.links.flush()
    assert [m.to for m in mails(stack)] == ["rex-new@demo.test"]


def describe_last(caplog, describe) -> str:
    import ast
    from uniops_base.security import SecurityEvent
    msg = events(caplog, "user_email_changed")[-1].removeprefix("security event ")
    return describe(SecurityEvent(**ast.literal_eval(msg)))


async def test_the_same_address_again_changes_nothing(stack, caplog):
    caplog.set_level(logging.INFO, logger=SECURITY)
    await with_manager(stack)
    assert (await patch(stack, "ava", "max", email="ava@demo.test")).status_code == 200  # nothing changes: no check
    assert events(caplog, "user_email_changed") == []
    async with stack.app.session_factory() as s:
        assert (await s.scalar(sa.select(sa.func.count()).select_from(ProviderPasswordLink))) == 0


# ── the old address is told (EMAIL_CHANGED) ───────────────────────────────────
def told(st) -> list:
    return [m for m in st.outbox.mails() if m.kind == EMAIL_CHANGED]


async def test_the_old_address_is_told_who_changed_it_and_never_the_new_one(stack):
    await with_manager(stack)
    assert (await patch(stack, "uri", "max", email="uri-new@demo.test")).status_code == 200
    await stack.provider.links.flush()
    [m] = told(stack)
    assert m.to == "uri@demo.test" and m.subject == "Your UniOps e-mail address was changed"
    assert "sign-in name uri) was changed by Max Manager on " in m.text
    assert "If you did not expect this, tell your administrator at once." in m.text
    assert "uri-new@demo.test" not in m.text  # the new address is never sent to the old one


async def test_a_person_changing_their_own_address_is_told_it_was_them(stack):
    assert (await patch(stack, "ava", "ava", email="ava-new@demo.test")).status_code == 200
    await stack.provider.links.flush()
    [m] = told(stack)
    assert m.to == "ava@demo.test" and ") was changed by you on " in m.text


async def test_a_refused_or_unchanged_address_tells_nobody(stack):
    await with_manager(stack)
    assert (await patch(stack, "ava", "max", email="max-owns@evil.test")).status_code == 403  # deny: escalation
    assert (await patch(stack, "ava", "max", email="ava@demo.test")).status_code == 200  # the same address
    await stack.provider.links.flush()
    assert told(stack) == []
    assert (await patch(stack, "uri", "max", email="uri-new@demo.test")).status_code == 200  # admit
    await stack.provider.links.flush()
    assert [m.to for m in told(stack)] == ["uri@demo.test"]


async def test_only_a_committed_change_is_told_and_no_old_address_means_no_mail(stack):
    async with stack.app.session_factory() as s:
        uid = await s.scalar(sa.select(User.user_id).where(User.login == "uri"))
    async with stack.app.session_factory() as s:  # the hook ran, then the change rolled back: nothing goes out
        await email_changed(s, uid, "uri@demo.test", "Someone")
        await s.rollback()
        await s.execute(sa.select(1))  # the same session goes on, and commits something else
        await s.commit()
    async with stack.app.session_factory() as s:
        await email_changed(s, uid, None, "Someone")  # no address before: nobody to tell
        await s.commit()
    await stack.provider.links.flush()
    assert told(stack) == []
    async with stack.app.session_factory() as s:  # admission: committed, told once
        await email_changed(s, uid, "uri@demo.test", "Someone")
        await s.commit()
        await s.commit()
    await stack.provider.links.flush()
    assert [m.to for m in told(stack)] == ["uri@demo.test"]
