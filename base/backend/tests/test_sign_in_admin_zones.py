"""Linking a sign-in account, rows from any zone (security read 2026-12-16): a linked account signs in from ANY
network, so the person's rows are judged in every configured zone — a role that counts only from the VPN and shows
every ledger is refused to an administrator who sees one ledger, though from the intranet the person sees none."""
from __future__ import annotations

import pytest_asyncio
from fastapi import Header
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from uniops_base import data_filter as df
from uniops_base import identity
from uniops_base.actors import Actor
from uniops_base.app import BaseApp, ModuleDef
from uniops_base.clock import use_clock
from uniops_base.identity.models import UserRole
from uniops_base.identity.seed import ensure_role, ensure_user
from uniops_base.network import ZoneResolver
from tests import test_data_rules as dr
from tests.conftest import ASYNC_URL, AuditRow
from tests.test_identity import identity_tables  # noqa: F401 — the fixture

TWO_ZONES = ZoneResolver.build({"intranet": ["10.10.1.0/24"], "vpn": ["10.8.0.0/24"]}, peer_override=dr.peer)


def build() -> BaseApp:
    holder: dict[str, BaseApp] = {}

    async def current_actor(x_login: str = Header(default="")) -> Actor:
        async with holder["app"].session_factory() as s:
            return await identity.principal_by_login(s, x_login)

    app = BaseApp(name="rules-zones", database_url=ASYNC_URL, audit_model=AuditRow, actor=current_actor,
                  grants=identity.grants, network=TWO_ZONES, environ={},
                  modules=[identity.MODULE, ModuleDef(name="led", permissions=dr.Keys(), services=(dr.LedgerService,))])
    holder["app"] = app
    return app


@pytest_asyncio.fixture
async def app(identity_tables, clean):  # noqa: F811
    use_clock(dr.FixedClock(dr.datetime(2026, 12, 15, 17, 0, tzinfo=dr.timezone.utc)))
    a = build()
    a.ids = await dr.seed(a)
    async with a.uow_factory(dr.SYSTEM_ACTOR) as uow:
        s, d = uow.session, a.permissions
        await ensure_role(s, d, "linker", ["identity.users.read", "identity.users.sign_in", "led.read"])
        vpn = await ensure_role(s, d, "vpn_reader", ["led.read"])  # every ledger (below), from the VPN only
        vpn.zone = "vpn"
        await ensure_user(s, "lee", "Lee Linker", roles=["linker"])
        await ensure_user(s, "vee", "Vee Vpn", roles=["vpn_reader"])
        await s.flush()
        rid = await s.scalar(select(dr.Role.id).where(dr.Role.key == "linker"))
        s.add(dr.DataRule(role_ref=rid, record_type=dr.T, action="read", mode="conditions", condition=dr.OTTAWA))
        s.add(dr.DataRule(role_ref=vpn.id, record_type=dr.T, action="read", mode="all"))
        await uow.commit()
    yield a
    use_clock(None)
    await a.engine.dispose()
    df.use_scope_policy(df.Unrestricted())


@pytest_asyncio.fixture
async def http(app):
    async with AsyncClient(transport=ASGITransport(app=app.create(), raise_app_exceptions=False),
                           base_url="http://t") as c:
        yield c


async def test_rows_a_person_sees_only_from_another_zone_still_count(app, http):
    async with app.session_factory() as s:
        vee = await s.scalar(select(dr.User.id).where(dr.User.login == "vee"))
    url = f"{dr.P}/identity/users/{vee}/sign-in-accounts"
    body = {"issuer": "https://idp.example", "subject": "vee-1", "reason": "new laptop"}
    r = await http.post(url, json=body, headers=dr.who("lee"))  # deny: from the intranet Vee sees nothing
    assert r.status_code == 403 and dr.code(r) == "impersonation.data_escalation", r.text
    assert r.json()["error"]["details"]["record_types"] == [dr.T]
    async with app.uow_factory(dr.SYSTEM_ACTOR) as uow:  # Lee now sees every ledger too ("reader": All)
        lee = await uow.session.scalar(select(dr.User.id).where(dr.User.login == "lee"))
        reader = await uow.session.scalar(select(dr.Role.id).where(dr.Role.key == "reader"))
        uow.session.add(UserRole(user_ref=lee, role_ref=reader))
        await uow.commit()
    r = await http.post(url, json=body, headers=dr.who("lee"))
    assert r.status_code == 200, r.text  # admit
