"""Network zones (P1.1b §10): where a request comes from, as named zones, so a key can count only from the intranet.

- `ZoneResolver`: the zones, the trusted proxies (the edge) and the edge addresses (the router's inside address).
  Configuration, never code: `ZoneResolver.from_env()` reads NETWORK_ZONES (CIDRs), NETWORK_ZONE_INGRESS (entry
  points), NETWORK_ZONE_REQUIRE, TRUSTED_PROXIES and EDGE_ADDRESSES. There are NO defaults: with no zones configured,
  every zoned key is held by nobody (fail closed), and `zoned_key_warning` says so at start-up.
- A `Zone` has up to two conditions: `cidrs` (the client's address is in one) and `ingress` (the request came in
  through that entry point of the edge: the trusted proxy stamps it in X-Uniops-Ingress). `require="all"` (the
  default): every condition the zone has must hold — "came in through the internal listener AND from a staff subnet";
  "any": one is enough. A zone with CIDRs only is the simple mode (the demo, the tests).
- `resolve(scope)`: the client's address, the entry point and the zones, ONCE per request (the auditing middleware
  calls it and keeps the answer in the scope, `network_of`). X-Forwarded-For and X-Uniops-Ingress are read only when
  the socket peer is a trusted proxy; from anyone else they are ignored and the attempt is logged (a security event:
  logger "uniops_base.network", and the request's audit row). X-Forwarded-For is read right to left, skipping trusted
  hops. An address that is missing or does not parse, or an entry point given twice, has no zone (fail closed).

NAT hairpin: an inside user who opens the public name is sent out to the router and back, and reaches the edge from
the router's inside address. If that address were in a zone, everything the router forwards (the whole internet)
would be in it. So the start refuses a zone whose CIDRs contain a trusted proxy, an edge address, or a Docker bridge /
gateway range seen on this machine (`observed_ranges`), and a request whose client resolves to a proxy or an edge
address has no CIDR match anyway. Split-horizon DNS plus an internal entry point (`ingress`) is the real fix; the
reason a key is unavailable names the address and entry point the server saw, so the case can be diagnosed.
"""
from __future__ import annotations

import ipaddress
import logging
import os
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

IP = ipaddress.IPv4Address | ipaddress.IPv6Address
Net = ipaddress.IPv4Network | ipaddress.IPv6Network
ZONE_NAME = re.compile(r"^[a-z][a-z0-9_]{0,49}$")
INGRESS_NAME = re.compile(r"^[a-z][a-z0-9_-]{0,49}$")
SCOPE_KEY = "uniops.network"
XFF = b"x-forwarded-for"
INGRESS = b"x-uniops-ingress"  # set (overwritten, never appended) by the trusted edge: which listener took the request
_log = logging.getLogger("uniops_base.network")


@dataclass(frozen=True)
class RequestNetwork:
    """Where one request comes from: the client's address (None: unknown), the edge's entry point (None: none
    trusted), the zones that match, the forwarding headers ignored because an untrusted peer sent them, and whether
    the resolver takes the peer from a `peer_override` (DEV ONLY: a page may then offer to pretend an address)."""
    ip: IP | None
    zones: frozenset[str]
    ingress: str | None = None
    ignored: tuple[str, ...] = ()
    override: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {"ip": str(self.ip) if self.ip is not None else None, "ingress": self.ingress,
                "zones": sorted(self.zones), "override": self.override}


NO_NETWORK = RequestNetwork(None, frozenset())


def parse_ip(value: str | None) -> IP | None:
    if not value:
        return None
    v = value.strip()
    if v.startswith("[") and "]" in v:  # "[::1]:443"
        v = v[1:v.index("]")]
    elif v.count(":") == 1:             # "10.0.0.1:5000"
        v = v.split(":")[0]
    try:
        ip = ipaddress.ip_address(v)
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def _nets(values: Iterable[str], what: str) -> tuple[Net, ...]:
    out = []
    for v in values:
        v = v.strip()
        if not v:
            continue
        try:
            out.append(ipaddress.ip_network(v, strict=False))
        except ValueError as e:
            raise ValueError(f"network: {what}: {v!r} is not an address or a CIDR") from e
    return tuple(out)


def _overlaps(a: Net, b: Net) -> bool:
    return a.version == b.version and a.overlaps(b)


def observed_ranges(route_file: str = "/proc/net/route", in_container: bool | None = None) -> tuple[Net, ...]:
    """The Docker bridge networks and gateways this machine sees at start-up (IPv4, from the routing table): inside a
    container every route (its bridge and its gateway); on a host the docker*/br-* interfaces only (the host's own LAN
    may well be the intranet). Nothing readable: nothing observed."""
    if in_container is None:
        in_container = Path("/.dockerenv").exists()
    try:
        lines = Path(route_file).read_text().splitlines()[1:]
    except OSError:
        return ()
    out: list[Net] = []

    def ip_of(hex_le: str) -> ipaddress.IPv4Address:
        return ipaddress.IPv4Address(int(hex_le, 16).to_bytes(4, "little"))

    for line in lines:
        f = line.split()
        if len(f) < 8 or not (in_container or re.match(r"^(docker\d*|br-)", f[0])):
            continue
        dest, gateway, mask = ip_of(f[1]), ip_of(f[2]), ip_of(f[7])
        if int(dest) != 0:
            out.append(ipaddress.IPv4Network(f"{dest}/{mask}", strict=False))
        if int(gateway) != 0:
            out.append(ipaddress.IPv4Network(f"{gateway}/32"))
    return tuple(dict.fromkeys(out))


@dataclass(frozen=True)
class Zone:
    """One named zone: the conditions a request must meet to be in it (`require`: "all" of them, or "any")."""
    name: str
    cidrs: tuple[Net, ...] = ()
    ingress: str | None = None
    require: str = "all"

    def matches(self, ip: IP | None, ingress: str | None) -> bool:
        checks = []
        if self.cidrs:
            checks.append(ip is not None and any(ip in n for n in self.cidrs if n.version == ip.version))
        if self.ingress is not None:
            checks.append(ingress == self.ingress)
        if not checks:
            return False
        return all(checks) if self.require == "all" else any(checks)


ZoneSpec = Iterable[str] | Mapping[str, Any]


@dataclass(frozen=True)
class ZoneResolver:
    """Where a request comes from (BaseApp needs only `names` and `resolve`: another resolver may take its place)."""
    zones: Mapping[str, Zone] = field(default_factory=dict)
    trusted_proxies: tuple[Net, ...] = ()
    edge_addresses: tuple[Net, ...] = ()
    # The app's own way to name the peer (the demo's dev sign-in fakes it, only in its dev mode); None: the socket's.
    peer_override: Callable[[Any], str | None] | None = None
    # Docker bridge / gateway ranges seen at start-up: no zone's CIDRs may contain them.
    observed: tuple[Net, ...] = ()

    @classmethod
    def build(cls, zones: Mapping[str, ZoneSpec], trusted_proxies: Iterable[str] = (),
              edge_addresses: Iterable[str] = (), peer_override: Callable[[Any], str | None] | None = None,
              observed: Iterable[str] = ()) -> ZoneResolver:
        """`zones`: name → CIDRs, or name → {"cidrs": [...], "ingress": "internal", "require": "all" | "any"}."""
        built = {}
        for name, spec in zones.items():
            if isinstance(spec, Mapping):
                unknown = set(spec) - {"cidrs", "ingress", "require"}
                if unknown:
                    raise ValueError(f"network: zone {name!r}: unknown settings {sorted(unknown)}")
                built[name] = Zone(name, _nets(spec.get("cidrs") or (), f"zone {name}"),
                                   (spec.get("ingress") or None), spec.get("require") or "all")
            else:
                built[name] = Zone(name, _nets(spec, f"zone {name}"))
        cfg = cls(built, _nets(trusted_proxies, "TRUSTED_PROXIES"), _nets(edge_addresses, "EDGE_ADDRESSES"),
                  peer_override, _nets(observed, "observed ranges"))
        cfg.check()
        return cfg

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None, *, observed: Iterable[Any] | None = None,
                 **kw: Any) -> ZoneResolver:
        """NETWORK_ZONES="intranet=10.10.20.0/24,10.10.21.0/24;vpn=10.8.0.0/24" (CIDRs),
        NETWORK_ZONE_INGRESS="intranet=internal" (the entry point the edge stamps in X-Uniops-Ingress),
        NETWORK_ZONE_REQUIRE="intranet=all" (all: the default; any), TRUSTED_PROXIES="<edge>",
        EDGE_ADDRESSES="<router>".
        A zone named in either of the first two exists. Unset: no zones (every zoned key is held by nobody).
        `observed`: the ranges no zone may contain (default: what this machine sees, `observed_ranges`)."""
        env = os.environ if environ is None else environ
        specs: dict[str, dict[str, Any]] = {}
        for var, setting in (("NETWORK_ZONES", "cidrs"), ("NETWORK_ZONE_INGRESS", "ingress"),
                             ("NETWORK_ZONE_REQUIRE", "require")):
            for part in (env.get(var) or "").split(";"):
                if not part.strip():
                    continue
                name, sep, value = part.partition("=")
                if not sep:
                    raise ValueError(f"network: {var}: {part!r} is not name=value")
                name = name.strip()
                if var == "NETWORK_ZONE_REQUIRE" and name not in specs:
                    raise ValueError(f"network: NETWORK_ZONE_REQUIRE names {name!r}, which no zone defines")
                specs.setdefault(name, {})[setting] = value.split(",") if setting == "cidrs" else value.strip()
        split = lambda name: (env.get(name) or "").split(",")  # noqa: E731
        seen = observed_ranges() if observed is None else observed
        return cls.build(specs, split("TRUSTED_PROXIES"), split("EDGE_ADDRESSES"),
                         observed=[str(n) for n in seen], **kw)

    def check(self) -> None:
        """Refuses (at start) a bad zone name, a zone with no condition, a bad entry point or `require`, and a zone
        whose CIDRs contain a trusted proxy, an edge address or an observed Docker range (the hairpin: everything
        that address forwards would be in the zone)."""
        problems = []
        for name, z in self.zones.items():
            if not ZONE_NAME.match(name):
                problems.append(f"zone {name!r}: a name is a-z, 0-9 and _")
            if not z.cidrs and z.ingress is None:
                problems.append(f"zone {name!r} has no address and no entry point")
            if z.ingress is not None and not INGRESS_NAME.match(z.ingress):
                problems.append(f"zone {name!r}: entry point {z.ingress!r}: a name is a-z, 0-9, _ and -")
            if z.require not in ("all", "any"):
                problems.append(f"zone {name!r}: require is all or any, not {z.require!r}")
            for kind, nets in (("trusted proxy", self.trusted_proxies), ("edge address", self.edge_addresses),
                               ("Docker network or gateway seen on this machine", self.observed)):
                for e in nets:
                    if any(_overlaps(n, e) for n in z.cidrs):
                        problems.append(f"zone {name!r} contains the {kind} {e}: everything it forwards would be in "
                                        f"the zone (NAT hairpin); leave it out of the zone's CIDRs")
        if problems:
            raise ValueError("network: " + "; ".join(problems))

    @property
    def names(self) -> frozenset[str]:
        return frozenset(self.zones)

    def _in(self, ip: IP | None, nets: tuple[Net, ...]) -> bool:
        return ip is not None and any(ip in n for n in nets if n.version == ip.version)

    def zones_of(self, ip: IP | None, ingress: str | None = None) -> frozenset[str]:
        """The zones a client at `ip`, come in through `ingress`, is in. A proxy or the router as the client (a proxy
        that forgot X-Forwarded-For, a hairpin) matches no CIDR."""
        if self._in(ip, self.trusted_proxies) or self._in(ip, self.edge_addresses):
            ip = None
        return frozenset(name for name, z in self.zones.items() if z.matches(ip, ingress))

    def resolve(self, scope: Any) -> RequestNetwork:
        peer_text = self.peer_override(scope) if self.peer_override else None
        if peer_text is None:
            client = scope.get("client")
            peer_text = client[0] if client else None
        ip = parse_ip(peer_text)
        forwarded, stamped = _headers(scope, XFF), _headers(scope, INGRESS)
        if not self._in(ip, self.trusted_proxies):
            ignored = tuple(n for n, v in (("x-forwarded-for", forwarded), ("x-uniops-ingress", stamped)) if v)
            if ignored:
                _log.warning("network: %s from an untrusted peer %s ignored (a security event)",
                             ", ".join(ignored), ip)
            return RequestNetwork(ip, self.zones_of(ip), None, ignored, self.peer_override is not None)
        hops = [h.strip() for v in forwarded for h in v.split(",") if h.strip()]
        if hops:
            chosen: IP | None = None
            for h in reversed(hops):  # right to left: the nearest hop first
                hop = parse_ip(h)
                if hop is None:
                    chosen = None     # an unreadable hop: the client is unknown (fail closed)
                    break
                chosen = hop
                if not self._in(hop, self.trusted_proxies):
                    break
            ip = chosen
        values = [x.strip() for v in stamped for x in v.split(",") if x.strip()]
        ingress = values[0] if len(values) == 1 else None  # none, or given twice (an edge that appends): unknown
        return RequestNetwork(ip, self.zones_of(ip, ingress), ingress, override=self.peer_override is not None)


def _headers(scope: Any, name: bytes) -> list[str]:
    return [v.decode("latin-1") for k, v in scope.get("headers", []) if k == name]


def network_of(scope: Any, config: ZoneResolver | None) -> RequestNetwork:
    """The request's network, resolved once and kept in the scope (the auditing middleware resolves it first)."""
    found = scope.get(SCOPE_KEY)
    if found is None:
        found = (config or ZoneResolver()).resolve(scope)
        scope[SCOPE_KEY] = found
    return found


def zoned_key_warning(config: ZoneResolver, zoned: Mapping[str, tuple[str, ...]]) -> str | None:
    """Said at start: the zoned keys no configured zone can ever give (no NETWORK_ZONES, or a zone it lacks)."""
    dead = sorted(k for k, zs in zoned.items() if not set(zs) & config.names)
    if not dead:
        return None
    return (f"network zones: no configured zone gives {', '.join(dead)} (configured: "
            f"{', '.join(sorted(config.names)) or 'none — NETWORK_ZONES is not set'}); these keys are held by nobody")
