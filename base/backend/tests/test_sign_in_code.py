"""Who is asked for the e-mailed sign-in code (identity/provider/sign_in_code.py): the company's mode (off / per user /
everyone, under the server's IDENTITY_EMAIL_CODE) and each person's flag. Every refusal has its admission beside it."""
from __future__ import annotations

import jwt
import pytest_asyncio
import sqlalchemy as sa

from uniops_base.actors import SYSTEM_ACTOR
from uniops_base.identity.models import SignInCodeSetting, User
from uniops_base.identity.provider import IDP_COOKIE
from uniops_base.identity.provider.second_step import NO_EMAIL, STEP_COOKIE
from uniops_base.identity.provider.sign_in_code import PROVIDER_SIGN_IN_CODE, asked, known
from uniops_base.identity.seed import ensure_role, ensure_user
from tests.test_access_events import events as sink, said  # noqa: F401 — the security events, as sent
from tests.test_identity import identity_tables  # noqa: F401 — the fixture
from tests.test_provider import CALLBACK, query, token
from tests.test_second_step import outbox, stack, to_code_page  # noqa: F401 — the fixtures
from tests.test_unlock import app, http  # noqa: F401 — the fixtures: Ava (every key), Uma, Uri, Rex
from tests.test_network_zones import P, user_id, who

WHY = {"reason": "security review"}


def test_the_rule_the_server_then_the_mode_then_the_flag():
    assert [asked(True, m, f) for m in ("off", "per_user", "everyone") for f in (False, True)] == [
        False, False, False, True, True, True]
    assert not asked(False, "everyone", True)  # deny: the server's ceiling first
    assert known("sometimes") == known(None) == "everyone"  # a mode it does not know: more checking, never less


# ── the company's mode ────────────────────────────────────────────────────────────────────────────────────────────
async def test_the_mode_is_read_with_the_provider_s_read_key_and_changed_with_its_own(http, app, sink):  # noqa: F811
    assert (await http.get(f"{P}/identity/sign-in-code", headers=who("rex"))).status_code == 403  # deny
    r = await http.get(f"{P}/identity/sign-in-code", headers=who("ava"))
    assert r.status_code == 200 and r.json()["mode"] == "everyone", r.text  # admit: no row yet reads as everyone
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        await ensure_role(uow.session, app.permissions, "provider_reader", ["identity.users.read",
                                                                            "identity.provider.read"])
        await ensure_user(uow.session, "pia", "Pia Reader", roles=["provider_reader"])
        await uow.commit()
    r = await http.put(f"{P}/identity/sign-in-code", json={"mode": "per_user", **WHY}, headers=who("pia"))
    assert r.status_code == 403 and r.json()["error"]["details"]["permission"] == PROVIDER_SIGN_IN_CODE  # deny
    r = await http.put(f"{P}/identity/sign-in-code", json={"mode": "per_user"}, headers=who("ava"))
    assert r.status_code == 422 and r.json()["error"]["code"] == "sign_in.reason_required"  # deny: say why
    r = await http.put(f"{P}/identity/sign-in-code", json={"mode": "sometimes", **WHY}, headers=who("ava"))
    assert r.status_code == 422  # deny: three modes only
    assert said(sink, "sign_in_code_mode_changed") == []
    r = await http.put(f"{P}/identity/sign-in-code", json={"mode": "per_user", **WHY}, headers=who("ava"))
    assert r.status_code == 200 and r.json()["mode"] == "per_user", r.text  # admit
    assert [(e["mode_from"], e["mode_to"], e["reason"]) for e in said(sink, "sign_in_code_mode_changed")] == [
        ("everyone", "per_user", "security review")]
    r = await http.put(f"{P}/identity/sign-in-code", json={"mode": "per_user", **WHY}, headers=who("ava"))
    assert r.status_code == 200 and len(said(sink, "sign_in_code_mode_changed")) == 1  # nothing changed: no event
    async with app.session_factory() as s:
        assert [(x.id, x.mode, x.created_by_name) for x in (await s.execute(sa.select(SignInCodeSetting))).scalars()] \
            == [(1, "per_user", "Ava Admin")]


# ── a person's flag ───────────────────────────────────────────────────────────────────────────────────────────────
async def flag(http, app, login: str, ask: bool, by: str, **body):
    uid = await user_id(app, login)
    return await http.put(f"{P}/identity/users/{uid}/sign-in-code", json={"ask": ask, **WHY, **body}, headers=who(by))


async def test_a_person_s_flag_is_set_with_the_users_key_and_a_reason(http, app, sink):  # noqa: F811
    rex = await user_id(app, "rex")
    assert (await http.get(f"{P}/identity/users/{rex}/sign-in-code", headers=who("rex"))).status_code == 403  # deny
    r = await http.get(f"{P}/identity/users/{rex}/sign-in-code", headers=who("uri"))  # admit: users.read
    assert r.status_code == 200 and r.json()["ask"] is False and r.json()["asked"] is False, r.text  # no provider
    r = await flag(http, app, "rex", True, by="uri")
    assert r.status_code == 403 and r.json()["error"]["details"]["permission"] == "identity.users.manage"  # deny
    r = await flag(http, app, "rex", True, by="ava", reason="")
    assert r.status_code == 422 and r.json()["error"]["code"] == "sign_in.reason_required"  # deny
    r = await flag(http, app, "rex", True, by="ava")
    assert r.status_code == 200 and r.json()["ask"] is True, r.text  # admit
    assert [(e["by"], e["target_name"], e["ask"]) for e in said(sink, "user_sign_in_code_changed")] == [
        ("Ava Admin", "Rex Reader", True)]
    assert (await flag(http, app, "rex", True, by="ava")).status_code == 200
    assert len(said(sink, "user_sign_in_code_changed")) == 1  # nothing changed: no event
    async with app.session_factory() as s:
        assert await s.scalar(sa.select(User.ask_sign_in_code).where(User.login == "rex")) is True


async def test_turning_it_off_is_refused_on_yourself_and_on_someone_stronger(http, app, sink):  # noqa: F811
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        await ensure_role(uow.session, app.permissions, "user_manager",
                          ["identity.users.read", "identity.users.manage", "shop.read"])
        await ensure_user(uow.session, "max", "Max Manager", roles=["user_manager"])
        await uow.commit()
    assert (await flag(http, app, "max", True, by="max")).status_code == 200  # admit: on for yourself only asks more
    r = await flag(http, app, "max", False, by="max")
    assert r.status_code == 403 and r.json()["error"]["code"] == "sign_in_code.self", r.text  # deny
    assert (await flag(http, app, "ava", True, by="max")).status_code == 200  # admit: on for someone stronger
    r = await flag(http, app, "ava", False, by="max")
    assert r.status_code == 403 and r.json()["error"]["code"] == "sign_in_code.escalation", r.text  # deny
    assert (await flag(http, app, "max", False, by="ava")).status_code == 200  # admit: another administrator
    assert [(e["target_name"], e["ask"]) for e in said(sink, "user_sign_in_code_changed")] == [
        ("Max Manager", True), ("Ava Admin", True), ("Max Manager", False)]  # the refused ones: none


# ── at sign-in ────────────────────────────────────────────────────────────────────────────────────────────────────
async def set_mode(stack, mode: str) -> None:
    async with stack.app.uow_factory(SYSTEM_ACTOR) as uow:
        uow.session.add(SignInCodeSetting(id=1, mode=mode))
        await uow.commit()


async def set_flag(stack, login: str, ask: bool = True, email: str | None = None) -> None:
    async with stack.app.uow_factory(SYSTEM_ACTOR) as uow:
        values = {"ask_sign_in_code": ask, **({"email": email} if email is not None else {})}
        await uow.session.execute(sa.update(User).where(User.login == login).values(**values))
        await uow.commit()


async def signed_in_with(stack, http, r, verifier) -> list[str]:
    assert r.status_code == 302 and r.headers["location"].startswith(CALLBACK + "?"), r.text[:300]
    body = (await token(http, query(r)["code"], verifier)).json()
    return jwt.decode(body["id_token"], options={"verify_signature": False})["amr"]


async def test_per_user_asks_only_the_people_chosen(stack, outbox):  # noqa: F811
    await set_mode(stack, "per_user")
    async with stack.browser() as http:
        r, verifier = await to_code_page(http, "cal")
        assert await signed_in_with(stack, http, r, verifier) == ["pwd"]  # deny: not chosen, no code asked
        assert outbox.mails() == [] and STEP_COOKIE not in http.cookies
    await set_flag(stack, "cal")
    async with stack.browser() as http:
        r, _ = await to_code_page(http, "cal")
        assert r.status_code == 200 and "Enter the code" in r.text and IDP_COOKIE not in http.cookies  # admit: asked
        assert len(outbox.mails()) == 1


async def test_off_asks_nobody_and_everyone_asks_the_unflagged_too(stack, outbox):  # noqa: F811
    await set_mode(stack, "off")
    await set_flag(stack, "cal")
    async with stack.browser() as http:
        r, verifier = await to_code_page(http, "cal")
        assert await signed_in_with(stack, http, r, verifier) == ["pwd"]  # flagged, but the company says off
    async with stack.app.uow_factory(SYSTEM_ACTOR) as uow:
        await uow.session.execute(sa.update(SignInCodeSetting).values(mode="everyone"))
        await uow.commit()
    await set_flag(stack, "cal", False)
    async with stack.browser() as http:
        r, _ = await to_code_page(http, "cal")
        assert r.status_code == 200 and "Enter the code" in r.text  # admit: everyone, flag or not


async def test_a_person_asked_with_no_address_is_refused_in_the_step_s_own_words(stack, outbox):  # noqa: F811
    await set_mode(stack, "per_user")
    async with stack.browser() as http:
        r, verifier = await to_code_page(http, "ava")  # ava has no e-mail address; not chosen: signs in
        assert await signed_in_with(stack, http, r, verifier) == ["pwd"]
    await set_flag(stack, "ava")
    async with stack.browser() as http:
        r, _ = await to_code_page(http, "ava")
        assert r.status_code == 403 and NO_EMAIL in r.text and IDP_COOKIE not in http.cookies  # deny


# ── your own (item 7) ─────────────────────────────────────────────────────────────────────────────────────────────
async def test_you_may_turn_it_on_for_yourself_never_off_and_not_without_an_address(http, app, sink):  # noqa: F811
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        await uow.session.execute(sa.update(User).where(User.login == "rex").values(email="rex@example.com"))
        await uow.commit()
    r = await http.get(f"{P}/identity/me/sign-in-code", headers=who("rex"))  # no key needed
    assert r.status_code == 200 and r.json()["ask"] is False and r.json()["has_email"] is True, r.text
    r = await http.put(f"{P}/identity/me/sign-in-code", headers=who("uri"))
    assert r.status_code == 409 and r.json()["error"]["code"] == "sign_in_code.no_email", r.text  # deny: no address
    r = await http.put(f"{P}/identity/me/sign-in-code", headers=who("rex"))
    assert r.status_code == 200 and r.json()["ask"] is True, r.text  # admit: a reader, for themselves
    assert [(e["by"], e["target_name"], e["ask"], e["reason"]) for e in said(sink, "user_sign_in_code_changed")] == [
        ("Rex Reader", "Rex Reader", True, "asked for it themselves")]
    r = await flag(http, app, "rex", False, by="rex")
    assert r.status_code == 403  # deny: off is never yours (no users.manage here; sign_in_code.self with it)


async def test_during_login_as_neither_the_mode_nor_a_flag_nor_your_own_changes(identity_tables, clean,  # noqa: F811
                                                                                 monkeypatch):
    from uniops_base import identity
    from uniops_base.identity.provider import with_provider
    from tests import test_impersonation as imp
    monkeypatch.setattr(identity, "MODULE", with_provider(identity.MODULE))
    a = imp.build()
    await imp.seed(a)
    try:
        async with await imp.client(a) as c:
            r = await imp.start(c, a, "ivy", "ava")
            assert r.status_code == 200, r.text
            sid, ava = r.json()["session_id"], await imp.uid(a, "ava")
            acting = imp.who("ivy", sid)
            for path, body in ((f"{P}/identity/sign-in-code", {"mode": "off", **WHY}),
                               (f"{P}/identity/users/{ava}/sign-in-code", {"ask": True, **WHY}),
                               (f"{P}/identity/me/sign-in-code", None)):
                r = await c.put(path, json=body, headers=acting)
                assert r.status_code == 403 and imp.code(r) == "impersonation.identity_write", (path, r.text)  # deny
            r = await c.put(f"{P}/identity/sign-in-code", json={"mode": "off", **WHY}, headers=imp.who("ivy"))
            assert r.status_code == 200, r.text  # admit: the same person, back on their own account
        async with a.session_factory() as s:
            assert await s.scalar(sa.select(User.ask_sign_in_code).where(User.login == "ava")) is False
    finally:
        await a.engine.dispose()
