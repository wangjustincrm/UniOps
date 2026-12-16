"""Network zones without a database (P1.1b §10): the resolver, the configuration and the definitions' floors.

Every refusal has its admission beside it, so a test cannot pass because everything is refused."""
from __future__ import annotations

import ipaddress

import pytest
from httpx import ASGITransport, AsyncClient

from uniops_base.auditing.middleware import AuditingMiddleware
from uniops_base.auditing.scope import current_scope
from uniops_base.network import Zone, ZoneResolver, network_of, observed_ranges, parse_ip, zoned_key_warning
from uniops_base.permissions import PermissionDefinitionProvider, PermissionDefinitions

# placeholders (documentation ranges and private ranges): nothing here is a real network. The intranet's CIDRs leave
# out the proxy (10.10.50.65) and the router (10.10.0.1): a zone containing them is refused at start.
STAFF = ["10.10.1.0/24", "10.10.2.0/24"]
NET = ZoneResolver.build({"intranet": STAFF, "vpn": ["10.8.0.0/24"]},
                         trusted_proxies=["10.10.50.65", "172.30.0.0/24"], edge_addresses=["10.10.0.1"])
# the safer design: the intranet is the internal entry point AND a staff subnet; the VPN its own zone
GATED = ZoneResolver.build({"intranet": {"cidrs": STAFF, "ingress": "internal"},
                            "vpn": {"cidrs": ["10.8.0.0/24"], "ingress": "internal"}},
                           trusted_proxies=["10.10.50.65"], edge_addresses=["10.10.0.1"])


def scope(peer: str | None, *xff: str, ingress: str | None = None) -> dict:
    headers = [(b"x-forwarded-for", v.encode()) for v in xff]
    if ingress is not None:
        headers.append((b"x-uniops-ingress", ingress.encode()))
    return {"type": "http", "client": (peer, 5000) if peer else None, "headers": headers}


def resolved(peer: str | None, *xff: str, config: ZoneResolver = NET, ingress: str | None = None
             ) -> tuple[str | None, list[str]]:
    n = config.resolve(scope(peer, *xff, ingress=ingress))
    return (str(n.ip) if n.ip else None), sorted(n.zones)


# ── parsing ───────────────────────────────────────────────────────────────────
def test_an_address_parses_with_a_port_brackets_or_as_ipv4_mapped_and_garbage_is_none():
    assert parse_ip("10.10.1.5") == ipaddress.ip_address("10.10.1.5")
    assert parse_ip("10.10.1.5:5000") == ipaddress.ip_address("10.10.1.5")
    assert parse_ip("[2001:db8::1]:443") == ipaddress.ip_address("2001:db8::1")
    assert parse_ip("::ffff:10.10.1.5") == ipaddress.ip_address("10.10.1.5")  # what a dual-stack socket reports
    for bad in ("", None, "unknown", "10.10.1", "10.10.1.5.6", "<script>"):
        assert parse_ip(bad) is None, bad


# ── the resolver ──────────────────────────────────────────────────────────────
def test_the_peer_is_the_client_and_its_zones_come_from_the_configuration():
    assert resolved("10.10.1.5") == ("10.10.1.5", ["intranet"])
    assert resolved("10.8.0.7") == ("10.8.0.7", ["vpn"])
    assert resolved("203.0.113.9") == ("203.0.113.9", [])  # outside: no zone
    assert resolved("::ffff:10.10.1.5") == ("10.10.1.5", ["intranet"])  # IPv4-mapped counts as the IPv4 address


def test_x_forwarded_for_from_an_untrusted_peer_is_ignored():
    # anyone can write the header: from the outside it changes nothing
    assert resolved("203.0.113.9", "10.10.1.5") == ("203.0.113.9", [])
    # admission: the same header through the trusted proxy is believed
    assert resolved("10.10.50.65", "10.10.1.5") == ("10.10.1.5", ["intranet"])


def test_through_the_proxy_the_header_is_read_right_to_left_and_a_forged_left_entry_does_not_count():
    # the client wrote "10.10.1.5" itself; the proxy appended the address it saw (203.0.113.9): the nearest wins
    assert resolved("10.10.50.65", "10.10.1.5, 203.0.113.9") == ("203.0.113.9", [])
    # a chain of trusted hops is skipped (the edge → an inner proxy → the app)
    assert resolved("172.30.0.2", "10.10.1.5, 10.10.50.65") == ("10.10.1.5", ["intranet"])
    # several header lines are one list, in order
    assert resolved("10.10.50.65", "10.10.1.5", "10.8.0.7") == ("10.8.0.7", ["vpn"])


def test_an_unreadable_hop_or_a_missing_peer_has_no_zone():
    assert resolved("10.10.50.65", "garbage") == (None, [])
    assert resolved("10.10.50.65", "10.10.1.5, garbage") == (None, [])  # the nearest hop unreadable: unknown
    assert resolved(None) == (None, [])
    assert resolved("not-an-ip") == (None, [])
    assert resolved("10.10.50.65", "10.10.1.5") == ("10.10.1.5", ["intranet"])  # admission


def test_the_proxy_or_the_router_as_the_client_has_no_zone_the_nat_hairpin():
    # a proxy that forgot X-Forwarded-For, or every hop trusted: the address is the proxy's own
    assert resolved("10.10.50.65") == ("10.10.50.65", [])
    assert resolved("10.10.50.65", "172.30.0.9") == ("172.30.0.9", [])
    # the hairpin: the router's inside address reaches the edge: no zone (and no zone may contain it, see below)
    assert resolved("10.10.50.65", "10.10.0.1") == ("10.10.0.1", [])
    assert resolved("10.10.50.65", "10.10.1.2") == ("10.10.1.2", ["intranet"])  # a staff address: admission
    # even a CIDR wide enough to hold them, were it allowed, would not match the proxy or the router as the client
    wide = ZoneResolver({**NET.zones, "lan": Zone("lan", (ipaddress.ip_network("10.10.0.0/16"),))},
                        NET.trusted_proxies, NET.edge_addresses)  # built past `check`, which would refuse it
    assert resolved("10.10.50.65", "10.10.0.1", config=wide) == ("10.10.0.1", [])
    assert resolved("10.10.50.65", "10.10.7.7", config=wide) == ("10.10.7.7", ["lan"])


# ── the entry point (X-Uniops-Ingress) ────────────────────────────────────────
def test_the_entry_point_header_from_an_untrusted_peer_is_ignored_and_said(caplog):
    with caplog.at_level("WARNING", logger="uniops_base.network"):
        n = GATED.resolve(scope("10.10.1.5", ingress="internal"))  # a staff address, but it wrote the header itself
    assert n.zones == frozenset() and n.ingress is None and n.ignored == ("x-uniops-ingress",)
    assert any("untrusted peer" in r.getMessage() for r in caplog.records)
    # admission: the same address and entry point through the trusted edge
    n = GATED.resolve(scope("10.10.50.65", "10.10.1.5", ingress="internal"))
    assert n.zones == {"intranet"} and n.ingress == "internal" and n.ignored == ()


def test_the_right_entry_point_from_a_wrong_subnet_is_not_in_the_zone():
    assert resolved("10.10.50.65", "10.10.9.9", config=GATED, ingress="internal") == ("10.10.9.9", [])
    assert resolved("10.10.50.65", "203.0.113.9", config=GATED, ingress="internal") == ("203.0.113.9", [])
    assert resolved("10.10.50.65", "10.10.2.9", config=GATED, ingress="internal") == ("10.10.2.9", ["intranet"])


def test_a_staff_subnet_through_the_public_entry_point_is_not_in_the_zone():
    # e.g. a hairpin, or an inside address forged in the public listener's X-Forwarded-For
    assert resolved("10.10.50.65", "10.10.1.5", config=GATED, ingress="public") == ("10.10.1.5", [])
    assert resolved("10.10.50.65", "10.10.1.5", config=GATED) == ("10.10.1.5", [])  # no entry point stamped
    assert resolved("10.10.50.65", "10.10.1.5", config=GATED, ingress="internal") == ("10.10.1.5", ["intranet"])


def test_both_conditions_admit_and_each_zone_stands_on_its_own():
    assert resolved("10.10.50.65", "10.8.0.7", config=GATED, ingress="internal") == ("10.8.0.7", ["vpn"])
    assert resolved("10.10.50.65", "10.10.1.5", config=GATED, ingress="internal") == ("10.10.1.5", ["intranet"])
    # an entry point given twice (an edge that appends instead of overwriting): unknown, fail closed
    twice = scope("10.10.50.65", "10.10.1.5", ingress="internal")
    twice["headers"].append((b"x-uniops-ingress", b"public"))
    assert GATED.resolve(twice).zones == frozenset() and GATED.resolve(twice).ingress is None
    assert GATED.resolve(scope("10.10.50.65", "10.10.1.5", ingress="internal, public")).zones == frozenset()


def test_require_any_takes_one_condition_and_an_entry_point_alone_is_a_zone():
    either = ZoneResolver.build({"office": {"cidrs": STAFF, "ingress": "internal", "require": "any"},
                                 "kiosk": {"ingress": "kiosk"}}, trusted_proxies=["10.10.50.65"])
    assert resolved("10.10.50.65", "203.0.113.9", config=either, ingress="internal") == ("203.0.113.9", ["office"])
    assert resolved("10.10.50.65", "10.10.1.5", config=either, ingress="public") == ("10.10.1.5", ["office"])
    assert resolved("10.10.50.65", "203.0.113.9", config=either, ingress="public") == ("203.0.113.9", [])
    assert resolved("10.10.50.65", "203.0.113.9", config=either, ingress="kiosk") == ("203.0.113.9", ["kiosk"])


def test_the_app_may_name_the_peer_itself_and_the_answer_is_kept_in_the_scope():
    cfg = ZoneResolver.build({"intranet": ["10.10.0.0/16"]},
                              peer_override=lambda s: dict(s["headers"]).get(b"x-test-peer", b"").decode() or None)
    s = {"type": "http", "client": ("203.0.113.9", 1), "headers": [(b"x-test-peer", b"10.10.1.5")]}
    first = network_of(s, cfg)
    assert (str(first.ip), sorted(first.zones)) == ("10.10.1.5", ["intranet"])
    assert network_of(s, ZoneResolver()) is first  # resolved once per request
    no_override = {"type": "http", "client": ("203.0.113.9", 1), "headers": []}
    assert sorted(network_of(no_override, cfg).zones) == []


def test_with_no_configuration_nothing_has_a_zone():
    assert resolved("10.10.1.5", config=ZoneResolver()) == ("10.10.1.5", [])
    assert resolved("127.0.0.1", "10.10.1.5", config=ZoneResolver.from_env({})) == ("127.0.0.1", [])


# ── the configuration ─────────────────────────────────────────────────────────
def test_the_environment_is_read_and_a_bad_value_stops_the_start():
    cfg = ZoneResolver.from_env({"NETWORK_ZONES": "intranet=10.10.1.0/24, 10.9.0.0/16;vpn=10.8.0.0/24",
                                 "NETWORK_ZONE_INGRESS": "intranet=internal;kiosk=kiosk",
                                 "NETWORK_ZONE_REQUIRE": "vpn=any",
                                 "TRUSTED_PROXIES": "10.10.50.65", "EDGE_ADDRESSES": "10.10.0.1"}, observed=())
    assert cfg.names == {"intranet", "vpn", "kiosk"}
    assert cfg.zones["intranet"].ingress == "internal" and cfg.zones["intranet"].require == "all"
    assert cfg.zones["vpn"].require == "any" and cfg.zones["kiosk"].cidrs == ()
    assert resolved("10.10.50.65", "10.9.1.1", config=cfg, ingress="internal") == ("10.9.1.1", ["intranet"])
    assert resolved("10.10.50.65", "10.9.1.1", config=cfg) == ("10.9.1.1", [])
    for env, says in [({"NETWORK_ZONES": "intranet=10.10.1.0/33"}, "not an address or a CIDR"),
                      ({"NETWORK_ZONES": "intranet=10.10.1.0/24", "TRUSTED_PROXIES": "proxy"}, "TRUSTED_PROXIES"),
                      ({"NETWORK_ZONES": "intranet"}, "is not name=value"),
                      ({"NETWORK_ZONES": "intranet="}, "no address and no entry point"),
                      ({"NETWORK_ZONES": "Intra-Net=10.10.1.0/24"}, "a name is"),
                      ({"NETWORK_ZONE_INGRESS": "intranet=Internal Door"}, "entry point"),
                      ({"NETWORK_ZONES": "intranet=10.10.1.0/24", "NETWORK_ZONE_REQUIRE": "intranet=most"},
                       "require is all or any"),
                      ({"NETWORK_ZONE_REQUIRE": "intranet=all"}, "which no zone defines"),
                      ({"EDGE_ADDRESSES": "10.10.0.1/40"}, "EDGE_ADDRESSES")]:
        with pytest.raises(ValueError, match=says):
            ZoneResolver.from_env(env, observed=())
    assert ZoneResolver.from_env({}, observed=()).names == frozenset()  # unset: no zones, no default


def test_a_zone_holding_a_proxy_the_router_or_a_docker_range_is_refused_at_start():
    for kw, says in [({"trusted_proxies": ["10.10.50.65"]}, "trusted proxy 10.10.50.65"),
                     ({"edge_addresses": ["10.10.0.1"]}, "edge address 10.10.0.1"),
                     ({"observed": ["10.10.200.0/24"]}, "Docker network or gateway")]:
        with pytest.raises(ValueError, match=says):
            ZoneResolver.build({"intranet": ["10.10.0.0/16"]}, **kw)
        ZoneResolver.build({"intranet": STAFF}, **kw)  # admission: the staff subnets leave them out
    with pytest.raises(ValueError, match="Docker network"):
        ZoneResolver.from_env({"NETWORK_ZONES": "intranet=172.25.0.0/16"}, observed=["172.25.0.0/16"])


def test_the_docker_ranges_are_read_from_the_routing_table(tmp_path):
    route = tmp_path / "route"
    route.write_text(
        "Iface\tDestination\tGateway\tFlags\tRefCnt\tUse\tMetric\tMask\tMTU\tWindow\tIRTT\n"
        "eth0\t00000000\t010019AC\t0003\t0\t0\t0\t00000000\t0\t0\t0\n"      # default via 172.25.0.1
        "eth0\t000019AC\t00000000\t0001\t0\t0\t0\t0000FFFF\t0\t0\t0\n"      # 172.25.0.0/16
        "docker0\t000011AC\t00000000\t0001\t0\t0\t0\t0000FFFF\t0\t0\t0\n")  # 172.17.0.0/16
    inside = [str(n) for n in observed_ranges(str(route), in_container=True)]
    assert inside == ["172.25.0.1/32", "172.25.0.0/16", "172.17.0.0/16"]
    # on a host only the docker interfaces: the host's own LAN (eth0) may be the intranet
    assert [str(n) for n in observed_ranges(str(route), in_container=False)] == ["172.17.0.0/16"]
    assert observed_ranges(str(tmp_path / "missing"), in_container=True) == ()


def test_the_start_up_warning_names_the_keys_no_zone_can_give():
    zoned = {"vault.read": ("intranet",), "vault.open": ("intranet",), "shop.audit": ("vpn",)}
    said = zoned_key_warning(ZoneResolver(), zoned)
    assert said is not None and "NETWORK_ZONES is not set" in said
    assert "shop.audit, vault.open, vault.read" in said
    partly = zoned_key_warning(ZoneResolver.build({"intranet": STAFF}), zoned)
    assert partly is not None and "shop.audit" in partly and "vault.read" not in partly
    assert zoned_key_warning(NET, zoned) is None  # every zone configured: nothing to say


# ── the definitions ───────────────────────────────────────────────────────────
class Vault(PermissionDefinitionProvider):
    def define(self, ctx):
        g = ctx.group("vault", "Vault")
        g.add("vault.read", "Read", zones=("intranet",)).child("vault.open", "Open")
        g.add("vault.list", "List")


class Shop(PermissionDefinitionProvider):
    def define(self, ctx):
        ctx.group("shop", "Shop").add("shop.read", "Read").child("shop.audit", "Audit", zones=("vpn", "intranet"))


def asker(held: set[str]):
    async def granted(key: str) -> bool:
        return key in held
    return granted


ALL = asker({"vault.read", "vault.open", "vault.list", "shop.read", "shop.audit"})


async def granted(defs: PermissionDefinitions, key: str, *zones: str) -> bool:
    return await defs.is_granted(key, granted=ALL, feature_on=lambda _f: True, zones=frozenset(zones))


async def test_a_zoned_key_counts_only_from_its_zone_and_its_children_inherit_the_floor():
    defs = PermissionDefinitions([Vault(), Shop()])
    assert await granted(defs, "vault.read", "intranet")
    assert not await granted(defs, "vault.read", "vpn")
    assert not await granted(defs, "vault.read")  # no zone (a job, an unknown address): fail closed
    assert await granted(defs, "vault.open", "intranet")  # the child: its parent's floor
    assert not await granted(defs, "vault.open", "vpn")
    assert await granted(defs, "vault.list")  # an unzoned key counts from anywhere
    assert await granted(defs, "shop.audit", "vpn") and await granted(defs, "shop.audit", "intranet")
    assert not await granted(defs, "shop.audit")
    assert defs.zoned() == {"vault.read": ("intranet",), "vault.open": ("intranet",),
                            "shop.audit": ("intranet", "vpn")}


async def test_a_module_floor_applies_to_every_key_it_defines_intersected_with_the_keys_own():
    defs = PermissionDefinitions([Vault(), Shop()], zone_floors=[None, ("intranet",)])
    assert await granted(defs, "shop.read", "intranet")
    assert not await granted(defs, "shop.read", "vpn")  # the module's floor
    assert not await granted(defs, "shop.audit", "vpn")  # its own (vpn, intranet) ∩ the module's (intranet)
    assert await granted(defs, "shop.audit", "intranet")
    assert await granted(defs, "vault.list", "vpn")  # another module's key: untouched
    with pytest.raises(ValueError, match="share none"):
        PermissionDefinitions([Vault()], zone_floors=[("vpn",)])  # vault.read's intranet ∩ vpn: none
    with pytest.raises(ValueError):
        PermissionDefinitions([Vault(), Shop()], zone_floors=[None])  # one floor per provider


# ── the request log ───────────────────────────────────────────────────────────
async def test_the_request_log_records_the_resolved_address_and_zones_never_the_forged_header():
    seen: dict = {}

    async def inner(scope, receive, send):
        log = current_scope().log
        seen.update(ip=log.client_ip, zones=log.network_zones, ignored=log.extra.get("network_ignored"))
        await send({"type": "http.response.start", "status": 204, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    async def call(peer: str, xff: str) -> dict:
        seen.clear()
        app = AuditingMiddleware(inner, logger="t.request", network=NET)
        async with AsyncClient(transport=ASGITransport(app=app, client=(peer, 5000)), base_url="http://t") as c:
            assert (await c.get("/x", headers={"X-Forwarded-For": xff})).status_code == 204
        return dict(seen)

    # the forged header: not believed, and kept with the request as a security event
    assert await call("203.0.113.9", "10.10.1.5") == {"ip": "203.0.113.9", "zones": [], "ignored": ["x-forwarded-for"]}
    assert await call("10.10.50.65", "10.10.1.5") == {"ip": "10.10.1.5", "zones": ["intranet"], "ignored": None}


def test_the_network_says_whether_a_peer_override_is_configured():
    """A page offers to pretend an address only where the server would honour it (a dev stack)."""
    scope = {"client": ("10.10.1.5", 1), "headers": []}
    plain = ZoneResolver.build({"intranet": ["10.10.1.0/24"]})
    assert plain.resolve(scope).as_dict()["override"] is False  # deny: none configured
    dev = ZoneResolver.build({"intranet": ["10.10.1.0/24"]}, peer_override=lambda sc: None)
    assert dev.resolve(scope).as_dict()["override"] is True  # admit: configured (even when it names no address)
