"""Network zones through the whole app (P1.1b §10): a role's zone, a module's floor, the refusal that says where a
key counts, /me, R14 and no escalation from outside (N4).

The request's address comes from an X-Test-Peer header (the app's `peer_override`, as the demo's dev sign-in does);
the zones are placeholders. Every refusal has its admission beside it."""
from __future__ import annotations

import logging
from dataclasses import replace

import pytest
import pytest_asyncio
import sqlalchemy as sa
from fastapi import Header
from httpx import ASGITransport, AsyncClient

from uniops_base import identity
from uniops_base.actors import SYSTEM_ACTOR, Actor
from uniops_base.app import BaseApp, ModuleDef
from uniops_base.identity.models import IdentityBase, Role, User
from uniops_base.identity.seed import ensure_role, ensure_user
from uniops_base.network import ZoneResolver, RequestNetwork
from uniops_base.permissions import PermissionDefinitionProvider
from tests.conftest import ASYNC_URL, AuditRow
from tests.test_identity import admin_keys, identity_tables  # noqa: F401 — identity_tables: the fixture

P = "/api/v1"
INSIDE, VPN, OUTSIDE, PROXY = "10.10.1.5", "10.8.0.7", "203.0.113.9", "10.10.50.65"


class Shop(PermissionDefinitionProvider):
    def define(self, ctx):
        ctx.group("shop", "Shop").add("shop.read", "View the shop").child("shop.operate", "Operate the shop")


class Vault(PermissionDefinitionProvider):
    """A key that counts only from the intranet, and its child (the floor is inherited)."""
    def define(self, ctx):
        ctx.group("vault", "Vault").add("vault.read", "Read the vault", zones=("intranet",)).child(
            "vault.open", "Open the vault")


def peer(scope) -> str | None:
    return dict(scope.get("headers", [])).get(b"x-test-peer", b"").decode() or None


NETWORK = ZoneResolver.build({"intranet": ["10.10.1.0/24"], "vpn": ["10.8.0.0/24"]}, trusted_proxies=[PROXY],
                              peer_override=peer)
# identity administered only from the intranet or the VPN (a module floor)
IDENTITY = replace(identity.MODULE, zones=("intranet", "vpn"))


def build(network: ZoneResolver = NETWORK, modules=None) -> BaseApp:
    holder: dict[str, BaseApp] = {}

    async def current_actor(x_login: str = Header(default="")) -> Actor:
        async with holder["app"].session_factory() as s:
            return await identity.principal_by_login(s, x_login)

    app = BaseApp(name="zones", database_url=ASYNC_URL, audit_model=AuditRow, actor=current_actor,
                  grants=identity.grants, roles=identity.role_names, network=network,
                  modules=modules or [IDENTITY, ModuleDef(name="shop", permissions=Shop()),
                                      ModuleDef(name="vault", permissions=Vault())])
    holder["app"] = app
    return app


@pytest_asyncio.fixture
async def app(identity_tables, clean):  # noqa: F811
    a = build()
    async with a.engine.begin() as c:
        for t in reversed(IdentityBase.metadata.sorted_tables):
            await c.execute(t.delete())
    async with a.uow_factory(SYSTEM_ACTOR) as uow:
        s, d = uow.session, a.permissions
        await ensure_role(s, d, "admin", admin_keys(d), system=True)  # every key but Login-as (Q9)
        await ensure_role(s, d, "clerk_in", ["shop.read", "shop.operate"])  # zoned to the intranet below
        await ensure_role(s, d, "reader", ["shop.read"])  # anywhere
        await ensure_role(s, d, "user_admin", ["identity.users.read", "identity.users.roles", "identity.roles.read",
                                               "identity.roles.manage", "identity.users.permissions", "shop.read"])
        await ensure_user(s, "ava", "Ava Admin", roles=["admin"])
        await ensure_user(s, "cal", "Cal Clerk", roles=["clerk_in"])
        await ensure_user(s, "eve", "Eve Both", roles=["clerk_in", "reader"])
        await ensure_user(s, "uma", "Uma Useradmin", roles=["user_admin"])
        await ensure_user(s, "nia", "Nia Nobody")
        await s.execute(sa.update(Role).where(Role.key == "clerk_in").values(zone="intranet"))
        await uow.commit()
    yield a
    await a.engine.dispose()


@pytest_asyncio.fixture
async def http(app):
    async with AsyncClient(transport=ASGITransport(app=app.create(), raise_app_exceptions=False),
                           base_url="http://t") as c:
        yield c


def who(login: str, at: str | None = INSIDE, **more: str) -> dict[str, str]:
    h = {"X-Login": login, **more}
    if at is not None:
        h["X-Test-Peer"] = at
    return h


async def me(http, login: str, at: str | None = INSIDE) -> dict:
    r = await http.get(f"{P}/me", headers=who(login, at))
    assert r.status_code == 200, r.text
    return r.json()


async def role_id(app, key: str) -> int:
    async with app.session_factory() as s:
        return await s.scalar(sa.select(Role.id).where(Role.key == key))


async def user_id(app, login: str) -> int:
    async with app.session_factory() as s:
        return await s.scalar(sa.select(User.id).where(User.login == login))


# ── a role's zone ─────────────────────────────────────────────────────────────
async def test_a_zoned_role_counts_only_from_its_zone_and_me_says_where_it_would(http):
    inside = await me(http, "cal", INSIDE)
    assert inside["permissions"] == ["shop.operate", "shop.read"]
    assert inside["network"] == {"ip": INSIDE, "ingress": None, "zones": ["intranet"], "override": True} and inside["elsewhere"] == {}
    outside = await me(http, "cal", OUTSIDE)
    assert outside["permissions"] == []
    assert outside["network"] == {"ip": OUTSIDE, "ingress": None, "zones": [], "override": True}
    assert outside["elsewhere"] == {"shop.operate": ["intranet"], "shop.read": ["intranet"]}
    assert (await me(http, "cal", VPN))["permissions"] == []  # another zone: not the role's



async def test_me_names_the_roles_that_count_from_here(http):
    assert (await me(http, "eve", INSIDE))["roles"] == ["Clerk in", "Reader"]  # admit: both count inside
    assert (await me(http, "eve", OUTSIDE))["roles"] == ["Reader"]  # deny: the zoned role does not count outside
    assert (await me(http, "cal", OUTSIDE))["roles"] == []
    assert (await me(http, "nia", INSIDE))["roles"] == []  # no role: none named

async def test_a_key_from_an_unzoned_role_or_a_direct_grant_still_counts_from_outside(http, app):
    eve = await me(http, "eve", OUTSIDE)
    assert eve["permissions"] == ["shop.read"]  # the reader role, anywhere
    assert eve["elsewhere"] == {"shop.operate": ["intranet"]}  # the clerk role's other key: from the intranet only
    # a direct grant has no zone (N1): given to Cal, it counts from outside; his role's keys still do not
    r = await http.patch(f"{P}/identity/users/{await user_id(app, 'cal')}/permissions",
                         json={"add": ["shop.read"], "remove": []}, headers=who("ava"))
    assert r.status_code == 200, r.text
    sources = {k["key"]: k["sources"] for k in r.json()["keys"]}
    assert {"kind": "role", "role_id": await role_id(app, "clerk_in"), "role_label": "Clerk in",
            "role_zone": "intranet", "org_unit_id": None, "org_unit_name": None} in sources["shop.read"]
    assert {"kind": "direct", "role_id": None, "role_label": None, "role_zone": None,
            "org_unit_id": None, "org_unit_name": None} in sources["shop.read"]
    assert (await me(http, "cal", OUTSIDE))["permissions"] == ["shop.read"]


async def test_a_zoned_key_is_held_from_its_zone_only_whatever_the_role(http):
    inside, outside = await me(http, "ava", INSIDE), await me(http, "ava", OUTSIDE)
    assert {"vault.read", "vault.open"} <= set(inside["permissions"])
    assert not {"vault.read", "vault.open"} & set(outside["permissions"])
    assert outside["elsewhere"]["vault.open"] == ["intranet"]
    assert "vault.read" not in (await me(http, "ava", VPN))["permissions"]  # identity from the VPN; the vault: no
    assert "identity.roles.manage" in (await me(http, "ava", VPN))["permissions"]
    assert "shop.read" in outside["permissions"]  # an unzoned key of the same role: anywhere


# ── the refusal ───────────────────────────────────────────────────────────────
async def test_a_refusal_for_the_network_says_where_the_key_counts_and_what_address_was_seen(http):
    r = await http.get(f"{P}/identity/users", headers=who("ava", OUTSIDE))
    assert r.status_code == 403
    body = r.json()
    code = body.get("code") or body.get("error", {}).get("code")
    assert code == "auth.network_zone", body
    assert OUTSIDE in r.text and "intranet" in r.text and "vpn" in r.text
    # someone who holds the key from nowhere: the plain refusal, no zone talk
    r = await http.get(f"{P}/identity/users", headers=who("nia", OUTSIDE))
    assert r.status_code == 403 and "auth.forbidden" in r.text and "auth.network_zone" not in r.text
    # admission: the same request from inside
    assert (await http.get(f"{P}/identity/users", headers=who("ava", INSIDE))).status_code == 200
    assert (await http.get(f"{P}/identity/users", headers=who("ava", VPN))).status_code == 200


async def test_a_forged_forwarded_header_does_not_bring_a_request_inside(http):
    forged = who("ava", OUTSIDE, **{"X-Forwarded-For": INSIDE})
    assert (await http.get(f"{P}/identity/users", headers=forged)).status_code == 403
    through_proxy = who("ava", PROXY, **{"X-Forwarded-For": INSIDE})
    assert (await http.get(f"{P}/identity/users", headers=through_proxy)).status_code == 200
    # the proxy itself as the client (no header: a hairpin, or a proxy that forgot it): no zone
    assert (await http.get(f"{P}/identity/users", headers=who("ava", PROXY))).status_code == 403


async def test_an_intranet_by_entry_point_and_subnet_admits_only_both(app):
    """The safer design (§10, 2026-12-15): the intranet is the edge's internal entry point AND a staff subnet."""
    gated = ZoneResolver.build({"intranet": {"cidrs": ["10.10.1.0/24"], "ingress": "internal"},
                                "vpn": {"cidrs": ["10.8.0.0/24"], "ingress": "internal"}},
                               trusted_proxies=[PROXY], peer_override=peer)
    a = build(gated)
    try:
        async with AsyncClient(transport=ASGITransport(app=a.create(), raise_app_exceptions=False),
                               base_url="http://t") as c:
            async def get(at: str, xff: str | None, ingress: str | None):
                h = who("ava", at)
                if xff:
                    h["X-Forwarded-For"] = xff
                if ingress:
                    h["X-Uniops-Ingress"] = ingress
                return await c.get(f"{P}/identity/users", headers=h)
            assert (await get(OUTSIDE, None, "internal")).status_code == 403  # the header from an untrusted peer
            assert (await get(INSIDE, None, "internal")).status_code == 403   # even from a staff address
            assert (await get(PROXY, "10.10.9.9", "internal")).status_code == 403  # right entry, wrong subnet
            r = await get(PROXY, INSIDE, "public")                            # right subnet, public entry
            assert r.status_code == 403 and r.json()["error"]["details"]["ingress"] == "public", r.text
            assert "via public" in r.text
            assert (await get(PROXY, INSIDE, "internal")).status_code == 200  # both: admitted
            assert (await get(PROXY, VPN, "internal")).status_code == 200     # the VPN: its own zone
    finally:
        await a.engine.dispose()


# ── R14: a role's zone ────────────────────────────────────────────────────────
async def test_changing_a_roles_zone_needs_every_key_of_the_role_both_ways(http, app):
    clerk = await role_id(app, "clerk_in")
    # Uma manages roles but holds only shop.read of the clerk's keys: she may not widen it, nor narrow it
    r = await http.patch(f"{P}/identity/roles/{clerk}/zone", json={"zone": None}, headers=who("uma"))
    assert r.status_code == 403 and "role.zone_escalation" in r.text and "shop.operate" in r.text
    r = await http.patch(f"{P}/identity/roles/{clerk}/zone", json={"zone": "vpn"}, headers=who("uma"))
    assert r.status_code == 403 and "role.zone_escalation" in r.text
    # Ava holds every key: widened, Cal's keys count from outside; narrowed back, they do not
    r = await http.patch(f"{P}/identity/roles/{clerk}/zone", json={"zone": None}, headers=who("ava"))
    assert r.status_code == 200 and r.json()["zone"] is None, r.text
    assert (await me(http, "cal", OUTSIDE))["permissions"] == ["shop.operate", "shop.read"]
    r = await http.patch(f"{P}/identity/roles/{clerk}/zone", json={"zone": "intranet"}, headers=who("ava"))
    assert r.status_code == 200 and r.json()["zone"] == "intranet"
    assert (await me(http, "cal", OUTSIDE))["permissions"] == []
    # Uma may change the zone of a role whose keys she all holds
    reader = await role_id(app, "reader")
    r = await http.patch(f"{P}/identity/roles/{reader}/zone", json={"zone": "vpn"}, headers=who("uma"))
    assert r.status_code == 200 and r.json()["zone"] == "vpn"


async def test_a_zone_that_is_not_configured_is_refused_and_the_names_are_listed(http, app):
    clerk = await role_id(app, "clerk_in")
    r = await http.patch(f"{P}/identity/roles/{clerk}/zone", json={"zone": "office"}, headers=who("ava"))
    assert r.status_code == 422 and "role.zone_unknown" in r.text
    r = await http.get(f"{P}/identity/network", headers=who("ava"))
    assert r.status_code == 200 and r.json() == {"zones": ["intranet", "vpn"]}
    assert (await http.get(f"{P}/identity/network", headers=who("nia"))).status_code == 403
    # the tree says which keys are zoned
    tree = (await http.get(f"{P}/identity/permissions", headers=who("ava"))).json()
    nodes = {}

    def walk(ns):
        for n in ns:
            nodes[n["key"]] = n
            walk(n["children"])
    for g in tree:
        walk(g["permissions"])
    assert nodes["vault.open"]["zones"] == ["intranet"] and nodes["shop.read"]["zones"] is None
    assert nodes["identity.roles.manage"]["zones"] == ["intranet", "vpn"]


# ── N4: no escalation from outside ────────────────────────────────────────────
async def test_holding_means_from_here_so_a_zoned_key_is_given_only_from_its_zone(http, app):
    reader = await role_id(app, "reader")
    # from the VPN Ava administers identity, but the vault's keys do not count for her there: she may not give them
    r = await http.patch(f"{P}/identity/roles/{reader}/permissions", json={"add": ["vault.read"], "remove": []},
                         headers=who("ava", VPN))
    assert r.status_code == 403 and "role.permission_escalation" in r.text
    r = await http.patch(f"{P}/identity/roles/{reader}/permissions", json={"add": ["vault.read"], "remove": []},
                         headers=who("ava", INSIDE))
    assert r.status_code == 200, r.text


# ── no network: a job ─────────────────────────────────────────────────────────
async def test_an_actor_with_no_network_holds_no_zoned_key(app):
    async with app.session_factory() as s:
        ava = await identity.principal_by_login(s, "ava")
        assert ava.network is None
        assert await app.check_permission(s, ava, "shop.read")  # unzoned: counts
        assert not await app.check_permission(s, ava, "vault.read")
        inside = replace(ava, network=RequestNetwork(None, frozenset({"intranet"})))
        assert await app.check_permission(s, inside, "vault.read")


# ── start-up ──────────────────────────────────────────────────────────────────
async def test_with_no_zones_configured_the_zoned_keys_are_held_by_nobody_and_the_start_says_so(app, caplog):
    with caplog.at_level(logging.WARNING, logger="zones"):
        bare = build(ZoneResolver(peer_override=peer))  # NETWORK_ZONES unset: no default zone
    said = [r.getMessage() for r in caplog.records if "network zones" in r.getMessage()]
    assert said and "NETWORK_ZONES is not set" in said[0] and "vault.read" in said[0], said
    try:
        async with AsyncClient(transport=ASGITransport(app=bare.create(), raise_app_exceptions=False),
                               base_url="http://t") as c:
            r = await c.get(f"{P}/me", headers=who("ava", INSIDE))
            assert r.status_code == 200, r.text
            assert r.json()["network"] == {"ip": INSIDE, "ingress": None, "zones": [], "override": True}
            held = r.json()["permissions"]
            assert "shop.read" in held  # an unzoned key: as before
            assert not [k for k in held if k.startswith(("vault.", "identity."))]  # zoned: fail closed
            assert r.json()["elsewhere"] == {}  # no zone anywhere would give them
    finally:
        await bare.engine.dispose()


async def test_a_zone_the_code_names_but_the_configuration_lacks_stops_the_start(identity_tables, clean):  # noqa: F811
    with pytest.raises(ValueError, match=r"the code names \['intranet', 'vpn'\]"):
        build(ZoneResolver.build({"office": ["10.10.1.0/24"]}))
    ok = build(ZoneResolver.build({"intranet": ["10.10.1.0/24"], "vpn": ["10.8.0.0/24"]}))  # admission
    await ok.engine.dispose()
