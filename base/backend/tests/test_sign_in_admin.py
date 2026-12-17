"""P1.3 slice 4: a person's sign-in accounts and sessions, as an administrator sees and changes them
(identity/sign_in_admin.py). Every refusal has its admission beside it."""
from __future__ import annotations

from datetime import timedelta

import pytest_asyncio
import sqlalchemy as sa
from httpx import ASGITransport, AsyncClient

from uniops_base.actors import SYSTEM_ACTOR
from uniops_base.clock import utc_now
from uniops_base.identity.models import ExternalIdentity, IdentityBase, SessionRevocation, SignInSession, User
from uniops_base.identity.seed import ensure_role, ensure_user
from uniops_base.identity.sign_in import FIND_USER
from tests.conftest import AuditRow
from tests.test_identity import admin_keys, identity_tables  # noqa: F401 — identity_tables: the fixture
from tests.test_network_zones import INSIDE, P, build, user_id, who

ISSUER = "https://idp.example/dex"
SIGNER = ["identity.users.read", "identity.users.sign_in", "identity.users.sessions", "shop.read"]


@pytest_asyncio.fixture
async def app(identity_tables, clean):  # noqa: F811
    a = build()
    async with a.engine.begin() as c:
        for t in reversed(IdentityBase.metadata.sorted_tables):
            await c.execute(t.delete())
    async with a.uow_factory(SYSTEM_ACTOR) as uow:
        s, d = uow.session, a.permissions
        await ensure_role(s, d, "admin", admin_keys(d), system=True)
        await ensure_role(s, d, "signer", SIGNER)  # a lesser administrator: sign-in only
        await ensure_role(s, d, "reader", ["shop.read"])
        await ensure_role(s, d, "users_reader", ["identity.users.read"])
        await ensure_role(s, d, "linker", ["identity.users.read", "identity.users.sign_in", "shop.read"])  # no sessions
        await ensure_user(s, "ava", "Ava Admin", roles=["admin"])
        await ensure_user(s, "sam", "Sam Signer", roles=["signer"])
        await ensure_user(s, "rex", "Rex Reader", roles=["reader"])
        await ensure_user(s, "uri", "Uri Usersreader", roles=["users_reader"])
        await ensure_user(s, "nia", "Nia Nobody")
        await ensure_user(s, "lin", "Lin Linker", roles=["linker"])
        await uow.commit()
    yield a
    await a.engine.dispose()


@pytest_asyncio.fixture
async def http(app):
    async with AsyncClient(transport=ASGITransport(app=app.create(), raise_app_exceptions=False),
                           base_url="http://t") as c:
        yield c


def accounts(uid: int) -> str:
    return f"{P}/identity/users/{uid}/sign-in-accounts"


async def link(http, by: str, uid: int, subject: str, reason: str = "new laptop"):
    return await http.post(accounts(uid), json={"issuer": ISSUER, "subject": subject, "reason": reason},
                           headers=who(by))


async def signs_in(app, subject: str) -> str | None:
    async with app.session_factory() as s:
        row = (await s.execute(FIND_USER, {"issuer": ISSUER, "subject": subject})).first()
        return row.display_name if row else None


# ── sign-in accounts ──────────────────────────────────────────────────────────────────────
async def test_the_accounts_need_their_own_key(http, app):
    rex = await user_id(app, "rex")
    r = await http.get(accounts(rex), headers=who("uri"))  # deny: identity.users.read is not enough
    assert r.status_code == 403, r.text
    r = await http.get(accounts(rex), headers=who("sam"))  # admit
    assert r.status_code == 200 and r.json() == {"user_id": rex, "live": [], "history": []}
    r = await link(http, "uri", rex, "rex-1")  # deny: nor for linking
    assert r.status_code == 403


async def test_a_linked_account_signs_the_person_in_with_its_reason_audited(http, app):
    rex = await user_id(app, "rex")
    assert await signs_in(app, "rex-1") is None
    r = await link(http, "sam", rex, "rex-1", reason="new laptop")
    assert r.status_code == 200, r.text
    [a] = r.json()["live"]
    assert (a["issuer"], a["subject"], a["reason"], a["granted_by_name"]) == (ISSUER, "rex-1", "new laptop",
                                                                               "Sam Signer")
    assert await signs_in(app, "rex-1") == "Rex Reader"
    async with app.session_factory() as s:
        audit = (await s.execute(sa.select(AuditRow.reason).where(AuditRow.action == "create",
                                                                  AuditRow.entity.ilike("%external%")))).scalars()
        assert list(audit) == ["new laptop"]


async def test_linking_needs_a_reason_and_refuses_yourself_a_stronger_person_and_a_taken_account(http, app):
    rex, sam, ava, nia = [await user_id(app, x) for x in ("rex", "sam", "ava", "nia")]
    r = await link(http, "sam", rex, "rex-1", reason="  ")
    assert r.status_code == 422 and r.json()["error"]["code"] == "sign_in.reason_required"
    r = await link(http, "sam", sam, "sam-2")
    assert r.status_code == 403 and r.json()["error"]["code"] == "sign_in.self"
    r = await link(http, "sam", ava, "ava-2")  # Ava holds keys Sam lacks: linking would sign Sam in as her
    assert r.status_code == 403 and r.json()["error"]["code"] == "sign_in.escalation"
    assert await signs_in(app, "ava-2") is None
    r = await link(http, "ava", ava, "ava-2")  # nobody links their own: not even the administrator
    assert r.status_code == 403
    assert (await link(http, "sam", rex, "rex-1")).status_code == 200  # admit
    r = await link(http, "sam", nia, "rex-1")  # the same account for another person
    assert r.status_code == 409 and r.json()["error"]["code"] == "sign_in.account_taken"
    assert await signs_in(app, "rex-1") == "Rex Reader"


async def test_a_deactivated_person_gets_no_new_account(http, app):
    nia = await user_id(app, "nia")
    async with app.session_factory() as s:
        await s.execute(sa.update(User).where(User.id == nia).values(active=False))
        await s.commit()
    r = await link(http, "sam", nia, "nia-1")
    assert r.status_code == 409 and r.json()["error"]["code"] == "user.inactive"


async def test_an_unlinked_account_signs_nobody_in_and_stays_in_the_history(http, app):
    rex = await user_id(app, "rex")
    [a] = (await link(http, "sam", rex, "rex-1")).json()["live"]
    url = f"{accounts(rex)}/{a['id']}/unlink"
    r = await http.post(url, json={"reason": ""}, headers=who("sam"))
    assert r.status_code == 422
    r = await http.post(url, json={"reason": "lost phone"}, headers=who("uri"))  # deny: no key
    assert r.status_code == 403
    assert await signs_in(app, "rex-1") == "Rex Reader"
    r = await http.post(url, json={"reason": "lost phone"}, headers=who("sam"))  # admit
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["live"] == [] and body["history"][0]["revoke_reason"] == "lost phone"
    assert body["history"][0]["revoked_by_name"] == "Sam Signer"
    assert await signs_in(app, "rex-1") is None
    r = await http.post(url, json={"reason": "again"}, headers=who("sam"))
    assert r.status_code == 409 and r.json()["error"]["code"] == "sign_in.account_unlinked"
    assert (await link(http, "sam", rex, "rex-1", reason="found it")).status_code == 200  # linked again: a new row
    assert await signs_in(app, "rex-1") == "Rex Reader"
    assert len((await http.get(accounts(rex), headers=who("sam"))).json()["history"]) == 2


async def test_unlinking_a_stronger_persons_account_is_refused(http, app):
    ava = await user_id(app, "ava")
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        uow.session.add(ExternalIdentity(user_id=(await uow.session.get(User, ava)).user_id, issuer=ISSUER,
                                         subject="ava-1", created_at=utc_now()))
        await uow.commit()
    [mine] = (await http.get(accounts(ava), headers=who("ava"))).json()["live"]
    r = await http.post(f"{accounts(ava)}/{mine['id']}/unlink", json={"reason": "x"}, headers=who("sam"))
    assert r.status_code == 403 and r.json()["error"]["code"] == "sign_in.escalation"
    assert await signs_in(app, "ava-1") == "Ava Admin"


# ── sessions ────────────────────────────────────────────────────────────────────────────────
async def add_session(app, login: str, key: str, *, ends_in: timedelta = timedelta(minutes=20),
                      revoked: bool = False) -> None:
    now = utc_now()
    async with app.session_factory() as s:
        uid = await s.scalar(sa.select(User.user_id).where(User.login == login))
        s.add(SignInSession(id_hash=key.ljust(64, "0"), user_id=uid, csrf_hash="c" * 64, created_at=now,
                            last_seen_at=now, idle_expires_at=now + ends_in, absolute_expires_at=now + timedelta(hours=8),
                            ip="10.10.1.9", user_agent="Firefox", revoked_at=now if revoked else None,
                            revoked_reason="logout" if revoked else None))
        await s.commit()


async def test_sign_out_everywhere_ends_every_live_session_of_that_person_only_with_a_reason(http, app):
    rex = await user_id(app, "rex")
    await add_session(app, "rex", "a")
    await add_session(app, "rex", "b")
    await add_session(app, "rex", "c", ends_in=timedelta(minutes=-1))  # idle past its end: not live
    await add_session(app, "rex", "d", revoked=True)
    await add_session(app, "nia", "e")
    url = f"{P}/identity/users/{rex}/sessions"
    assert (await http.get(url, headers=who("uri"))).status_code == 403  # deny: its own key
    r = await http.get(url, headers=who("sam"))  # admit
    assert r.status_code == 200
    live = r.json()["live"]
    assert len(live) == 2 and set(live[0]) == {"started_at", "last_seen_at", "ends_at", "ip", "browser", "login_as"}
    assert "id_hash" not in r.text and "0" * 40 not in r.text  # never the hash
    r = await http.post(f"{url}/sign-out-everywhere", json={"reason": ""}, headers=who("sam"))
    assert r.status_code == 422
    r = await http.post(f"{url}/sign-out-everywhere", json={"reason": "laptop stolen"}, headers=who("uri"))
    assert r.status_code == 403
    r = await http.post(f"{url}/sign-out-everywhere", json={"reason": "laptop stolen"}, headers=who("sam"))
    assert r.status_code == 200, r.text
    assert r.json()["live"] == []
    [done] = r.json()["signed_out"]
    assert (done["reason"], done["sessions"], done["by_name"]) == ("laptop stolen", 2, "Sam Signer")
    async with app.session_factory() as s:
        reasons = dict((await s.execute(sa.select(SignInSession.id_hash, SignInSession.revoked_reason))).all())
        assert reasons["a".ljust(64, "0")] == reasons["b".ljust(64, "0")] == "signed_out_everywhere"
        assert reasons["e".ljust(64, "0")] is None  # another person's session: untouched
        assert reasons["d".ljust(64, "0")] == "logout"
        audit = (await s.execute(sa.select(AuditRow.reason).where(AuditRow.entity.ilike("%revocation%")))).scalars()
        assert list(audit) == ["laptop stolen"]
        assert await s.scalar(sa.select(sa.func.count()).select_from(SessionRevocation)) == 1


async def test_sign_out_everywhere_refuses_yourself_and_a_stronger_person(http, app):
    for target, code in (("sam", "sign_in.self"), ("ava", "sign_in.escalation")):
        uid = await user_id(app, target)
        await add_session(app, target, target)
        r = await http.post(f"{P}/identity/users/{uid}/sessions/sign-out-everywhere", json={"reason": "x"},
                            headers=who("sam"))
        assert r.status_code == 403 and r.json()["error"]["code"] == code
        assert len((await http.get(f"{P}/identity/users/{uid}/sessions", headers=who("ava"))).json()["live"]) == 1


# ── unlink, and its "Also sign out everywhere" (the controller's follow-up to limit 1) ─────────────────────────────
async def live_of(app, login: str) -> int:
    async with app.session_factory() as s:
        uid = await s.scalar(sa.select(User.user_id).where(User.login == login))
        return await s.scalar(sa.select(sa.func.count()).select_from(SignInSession).where(
            SignInSession.user_id == uid, SignInSession.revoked_at.is_(None)))


async def test_unlink_with_sign_out_ends_the_sessions_by_the_same_path(http, app):
    rex = await user_id(app, "rex")
    [a] = (await link(http, "sam", rex, "rex-1")).json()["live"]
    await add_session(app, "rex", "a")
    r = await http.post(f"{accounts(rex)}/{a['id']}/unlink", json={"reason": "stolen", "sign_out": True},
                        headers=who("sam"))
    assert r.status_code == 200, r.text
    assert await live_of(app, "rex") == 0
    [done] = (await http.get(f"{P}/identity/users/{rex}/sessions", headers=who("sam"))).json()["signed_out"]
    assert (done["reason"], done["sessions"]) == ("stolen", 1)


async def test_unlink_without_sign_out_leaves_the_sessions(http, app):
    rex = await user_id(app, "rex")
    [a] = (await link(http, "sam", rex, "rex-1")).json()["live"]
    await add_session(app, "rex", "a")
    r = await http.post(f"{accounts(rex)}/{a['id']}/unlink", json={"reason": "renamed"}, headers=who("sam"))
    assert r.status_code == 200
    assert await live_of(app, "rex") == 1
    assert (await http.get(f"{P}/identity/users/{rex}/sessions", headers=who("sam"))).json()["signed_out"] == []


async def test_unlink_with_sign_out_needs_the_sessions_key_and_changes_nothing_without_it(http, app):
    rex = await user_id(app, "rex")
    [a] = (await link(http, "lin", rex, "rex-1")).json()["live"]
    await add_session(app, "rex", "a")
    url = f"{accounts(rex)}/{a['id']}/unlink"
    r = await http.post(url, json={"reason": "stolen", "sign_out": True}, headers=who("lin"))
    assert r.status_code == 403  # deny: signing out is identity.users.sessions'
    assert await signs_in(app, "rex-1") == "Rex Reader" and await live_of(app, "rex") == 1  # nothing changed
    assert (await http.post(url, json={"reason": "stolen"}, headers=who("lin"))).status_code == 200  # admit: unlink only


# ── stronger from any zone (security read 2026-12-16) ─────────────────────────────────────
async def zoned_role(app, key: str, keys: list[str], zone: str, login: str) -> None:
    """A role counting only from `zone`, given to `login` too (ensure_user leaves an existing person as they are)."""
    from uniops_base.identity.models import Role, UserRole
    async with app.uow_factory(SYSTEM_ACTOR) as uow:
        role = await ensure_role(uow.session, app.permissions, key, keys)
        role.zone = zone
        uid = (await uow.session.execute(sa.select(User.id).where(User.login == login))).scalar_one()
        uow.session.add(UserRole(user_ref=uid, role_ref=role.id))
        await uow.commit()


async def test_a_key_the_person_holds_only_from_another_zone_still_counts(http, app):
    """A linked account signs in from ANY network: Rex's VPN-only key counts though Sam works from the intranet."""
    await zoned_role(app, "operator_vpn", ["shop.read", "shop.operate"], "vpn", "rex")
    rex = await user_id(app, "rex")
    r = await link(http, "sam", rex, "rex-vpn")  # deny: Sam holds shop.operate from nowhere
    assert r.status_code == 403 and r.json()["error"]["code"] == "sign_in.escalation", r.text
    assert r.json()["error"]["details"]["keys"] == ["shop.operate"] and await signs_in(app, "rex-vpn") is None
    r = await http.get(f"{P}/identity/users/{rex}/sessions", headers=who("sam"))  # deny: nor their sessions
    assert r.status_code == 403 and r.json()["error"]["code"] == "sign_in.escalation"
    assert (await http.get(accounts(rex), headers=who("sam"))).status_code == 403  # nor their accounts
    await zoned_role(app, "operator_vpn_too", ["shop.read", "shop.operate"], "vpn", "sam")
    assert (await link(http, "sam", rex, "rex-vpn")).status_code == 200  # admit: Sam holds it too, from the VPN
    assert (await http.get(f"{P}/identity/users/{rex}/sessions", headers=who("sam"))).status_code == 200


async def test_reading_a_stronger_persons_sign_in_is_refused_and_your_own_is_not(http, app):
    ava, sam = await user_id(app, "ava"), await user_id(app, "sam")
    for path in (accounts(ava), f"{P}/identity/users/{ava}/sessions"):  # deny: their subjects, addresses, browsers
        r = await http.get(path, headers=who("sam"))
        assert r.status_code == 403 and r.json()["error"]["code"] == "sign_in.escalation", path
        assert (await http.get(path, headers=who("ava"))).status_code == 200  # admit: her own
    assert (await http.get(accounts(sam), headers=who("sam"))).status_code == 200  # admit: Sam's own
    assert (await http.get(accounts(sam), headers=who("ava"))).status_code == 200  # admit: a weaker person's
