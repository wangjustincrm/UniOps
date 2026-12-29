"""Unlock (note §5.3, P1.1b R13): an administrator ends a person's lockout (identity/provider/admin.py). Every
refusal has its admission beside it."""
from __future__ import annotations

import logging
from datetime import timedelta

import pytest_asyncio
import sqlalchemy as sa
from httpx import ASGITransport, AsyncClient

from uniops_base.actors import SYSTEM_ACTOR
from uniops_base.app import ModuleDef
from uniops_base.clock import utc_now
from uniops_base.identity.models import IdentityBase, User
from uniops_base.identity.provider import USERS_UNLOCK, endpoints, with_provider
from uniops_base.identity.provider.models import ProviderFailure, ProviderLock, ProviderUnlock
from uniops_base.identity.seed import ensure_role, ensure_user
from tests.conftest import AuditRow
from tests.test_identity import admin_keys, identity_tables  # noqa: F401 — identity_tables: the fixture
from tests.test_network_zones import IDENTITY, P, Shop, Vault, build, user_id, who

SECURITY = "uniops_base.identity.security"
MODULES = [with_provider(IDENTITY), ModuleDef(name="shop", permissions=Shop()),
           ModuleDef(name="vault", permissions=Vault())]


@pytest_asyncio.fixture
async def app(identity_tables, clean):  # noqa: F811
    a = build(modules=MODULES)
    async with a.engine.begin() as c:
        for t in reversed(IdentityBase.metadata.sorted_tables):
            await c.execute(t.delete())
    async with a.uow_factory(SYSTEM_ACTOR) as uow:
        s, d = uow.session, a.permissions
        await ensure_role(s, d, "admin", admin_keys(d), system=True)
        await ensure_role(s, d, "unlocker", ["identity.users.read", USERS_UNLOCK, "shop.read"])
        await ensure_role(s, d, "users_reader", ["identity.users.read"])
        await ensure_role(s, d, "reader", ["shop.read"])
        await ensure_user(s, "ava", "Ava Admin", roles=["admin"])
        await ensure_user(s, "uma", "Uma Unlocker", roles=["unlocker"])
        await ensure_user(s, "uri", "Uri Usersreader", roles=["users_reader"])
        await ensure_user(s, "rex", "Rex Reader", roles=["reader"])
        await uow.commit()
    yield a
    await a.engine.dispose()


@pytest_asyncio.fixture
async def http(app):
    async with AsyncClient(transport=ASGITransport(app=app.create(), raise_app_exceptions=False),
                           base_url="http://t") as c:
        yield c


async def key_of(app, login: str) -> str:
    async with app.session_factory() as s:
        return "user:" + str(await s.scalar(sa.select(User.user_id).where(User.login == login)))


async def lock(app, login: str, *, ends_in: timedelta = timedelta(minutes=10), failures: int = 3) -> None:
    key, now = await key_of(app, login), utc_now()
    async with app.session_factory() as s:
        uid = await s.scalar(sa.select(User.user_id).where(User.login == login))
        s.add(ProviderLock(key=key, user_id=uid, locked_at=now - timedelta(minutes=5), until=now + ends_in))
        for _ in range(failures):
            s.add(ProviderFailure(key=key, at=now))
        s.add(ProviderFailure(key="ip:10.10.1.5", at=now))
        await s.commit()


async def locked(app, login: str) -> bool:
    """As the provider's sign-in asks it."""
    async with app.engine.connect() as c:
        return bool((await c.execute(endpoints._LOCKED, {"keys": [await key_of(app, login)], "now": utc_now()})).all())


def url(uid: int, what: str = "sign-in-lock") -> str:
    return f"{P}/identity/users/{uid}/{what}"


async def test_the_key_exists_only_with_the_provider_and_unlock_needs_it(http, app):
    assert USERS_UNLOCK in app.permissions and app.permissions.get(USERS_UNLOCK).parent == "identity.users.read"
    assert app.permissions.get(USERS_UNLOCK).zones == ("intranet", "vpn")  # the identity module's floor holds it
    assert USERS_UNLOCK not in build().permissions  # deny: the identity module alone has no Unlock
    rex = await user_id(app, "rex")
    await lock(app, "rex")
    assert (await http.get(url(rex), headers=who("uri"))).status_code == 403  # deny: users.read is not enough
    assert (await http.post(url(rex, "unlock"), json={"reason": "x"}, headers=who("uri"))).status_code == 403
    assert (await http.post(url(rex, "unlock"), json={"reason": "x"}, headers=who("uma", at="203.0.113.9"))
            ).status_code == 403  # deny: from outside the zones the key does not count
    r = await http.get(url(rex), headers=who("uma"))  # admit
    assert r.status_code == 200 and r.json()["locked_until"] is not None and len(r.json()["locks"]) == 1
    assert await locked(app, "rex")


async def test_unlock_ends_the_lock_now_forgets_the_failures_and_is_audited(http, app, caplog):
    caplog.set_level(logging.INFO, logger=SECURITY)
    rex = await user_id(app, "rex")
    await lock(app, "rex")
    r = await http.post(url(rex, "unlock"), json={"reason": "  "}, headers=who("uma"))
    assert r.status_code == 422 and await locked(app, "rex")  # deny: a reason first
    r = await http.post(url(rex, "unlock"), json={"reason": "called the help desk"}, headers=who("uma"))  # admit
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["locked_until"] is None and body["locks"][0]["unlocked_at"] is not None
    assert [(u["by_name"], u["reason"]) for u in body["unlocks"]] == [("Uma Unlocker", "called the help desk")]
    assert not await locked(app, "rex")
    async with app.session_factory() as s:
        assert (await s.scalars(sa.select(ProviderFailure.key))).all() == ["ip:10.10.1.5"]  # the address keeps its
        assert await s.scalar(sa.select(sa.func.count()).select_from(ProviderUnlock)) == 1
        audit = (await s.execute(sa.select(AuditRow.reason).where(AuditRow.entity.ilike("%unlock%")))).scalars()
        assert list(audit) == ["called the help desk"]
    [event] = [m.getMessage() for m in caplog.records if m.name == SECURITY and "idp_account_unlocked" in m.getMessage()]
    assert "'user_name': 'Uma Unlocker'" in event and "'target_name': 'Rex Reader'" in event
    r = await http.post(url(rex, "unlock"), json={"reason": "again"}, headers=who("uma"))
    assert r.status_code == 409 and r.json()["error"]["code"] == "user.not_locked"  # nothing left to unlock


async def test_a_lock_over_by_itself_is_not_locked(http, app):
    rex = await user_id(app, "rex")
    await lock(app, "rex", ends_in=timedelta(seconds=-1))
    r = await http.get(url(rex), headers=who("uma"))
    assert r.status_code == 200 and r.json()["locked_until"] is None and len(r.json()["locks"]) == 1
    r = await http.post(url(rex, "unlock"), json={"reason": "x"}, headers=who("uma"))
    assert r.status_code == 409 and r.json()["error"]["code"] == "user.not_locked"


async def test_r13_not_yourself_and_not_a_stronger_person(http, app):
    uma, ava = await user_id(app, "uma"), await user_id(app, "ava")
    await lock(app, "uma")
    await lock(app, "ava")
    r = await http.post(url(uma, "unlock"), json={"reason": "x"}, headers=who("uma"))
    assert r.status_code == 403 and r.json()["error"]["code"] == "user.lock_self"  # deny
    assert (await http.get(url(uma), headers=who("uma"))).status_code == 200  # your own you may read
    r = await http.post(url(ava, "unlock"), json={"reason": "x"}, headers=who("uma"))
    assert r.status_code == 403 and r.json()["error"]["code"] == "user.lock_escalation"  # deny: ava holds keys uma lacks
    assert "vault.read" in r.json()["error"]["details"]["keys"]
    assert (await http.get(url(ava), headers=who("uma"))).json()["error"]["code"] == "user.lock_escalation"
    assert await locked(app, "ava")
    r = await http.post(url(uma, "unlock"), json={"reason": "x"}, headers=who("ava"))  # admit: the stronger one
    assert r.status_code == 200 and not await locked(app, "uma")


async def test_left_unlock_is_said_only_once_it_is_committed(http, app, caplog, monkeypatch):
    """An Unlock its request then undoes keeps the lock and says nothing; committed, it is said once."""
    from uniops_base.identity.provider import admin
    caplog.set_level(logging.INFO, logger=SECURITY)

    def said() -> list[str]:
        return [m.getMessage() for m in caplog.records if m.name == SECURITY and "idp_account_unlocked" in m.getMessage()]
    rex = await user_id(app, "rex")
    await lock(app, "rex")

    async def later_step_fails(self, user):  # noqa: ARG001 — after the unlock and its event's queueing
        raise RuntimeError("a later step of the request failed")
    monkeypatch.setattr(admin.UnlockService, "_state", later_step_fails)
    r = await http.post(url(rex, "unlock"), json={"reason": "called the help desk"}, headers=who("uma"))
    assert r.status_code == 500 and await locked(app, "rex") and said() == []  # deny: undone, not said
    monkeypatch.undo()
    r = await http.post(url(rex, "unlock"), json={"reason": "called the help desk"}, headers=who("uma"))
    assert r.status_code == 200 and not await locked(app, "rex") and len(said()) == 1  # admit
