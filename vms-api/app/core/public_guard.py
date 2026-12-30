"""Client address and rate limits for the endpoints reachable without a login.

Client address: `X-Forwarded-For` is believed only when the direct peer is one
of `TRUSTED_PROXY_CIDRS` (the edge proxy). Then the right-most address in it
that is not itself a trusted proxy is the client — the proxy appends the
address it saw, so everything to the left of that came from the client and can
say anything. From any other peer the header is ignored.

Rate limits: a fixed window per (bucket, client address), in process. Memory
is bounded: at most `PUBLIC_RATE_MAX_KEYS` addresses are remembered (the least
recently seen are dropped first) and an address idle for a whole window is
forgotten. Several workers or containers each keep their own count, which only
makes the limit looser by that factor.
"""
from __future__ import annotations

import ipaddress
import threading
import time
from collections import OrderedDict
from functools import lru_cache

from fastapi import HTTPException, Request, status

from app.core.config import settings

_Network = ipaddress.IPv4Network | ipaddress.IPv6Network


@lru_cache(maxsize=8)
def _parse_cidrs(raw: str) -> tuple[_Network, ...]:
    out: list[_Network] = []
    for part in raw.split(","):
        part = part.strip()
        if part:
            out.append(ipaddress.ip_network(part, strict=False))
    return tuple(out)


def _is_trusted(addr: str) -> bool:
    try:
        ip = ipaddress.ip_address(addr)
    except ValueError:
        return False
    return any(ip in net for net in _parse_cidrs(settings.TRUSTED_PROXY_CIDRS))


def client_ip(request: Request) -> str:
    """The caller's address, for rate limits and the audit log (≤ 45 chars)."""
    peer = request.client.host if request.client else "unknown"
    if not _is_trusted(peer):
        return peer[:45]
    fwd = request.headers.get("x-forwarded-for")
    if not fwd:
        return peer[:45]
    for part in reversed([p.strip() for p in fwd.split(",")]):
        if not part:
            continue
        try:
            ipaddress.ip_address(part)
        except ValueError:
            # Not an address: the proxy did not write it. Stop here rather than
            # look further left, where the client writes what it likes.
            return part[:45]
        if not _is_trusted(part):
            return part[:45]
    return peer[:45]


class RateLimiter:
    """Fixed-window counter per key, bounded in size and idle time."""

    def __init__(self, max_keys: int) -> None:
        self._max_keys = max_keys
        self._hits: OrderedDict[str, tuple[float, int]] = OrderedDict()
        self._lock = threading.Lock()

    def hit(self, key: str, *, limit: int, window: float, now: float | None = None) -> bool:
        """Count one request; False when `key` is over `limit` in this window."""
        now = time.monotonic() if now is None else now
        with self._lock:
            self._expire(now, window)
            start, count = self._hits.pop(key, (now, 0))
            if now - start >= window:
                start, count = now, 0
            count += 1
            self._hits[key] = (start, count)          # most recently seen last
            while len(self._hits) > self._max_keys:
                self._hits.popitem(last=False)
            return count <= limit

    def _expire(self, now: float, window: float) -> None:
        # Least recently seen first: stop at the first key still in its window.
        while self._hits:
            key, (start, _) = next(iter(self._hits.items()))
            if now - start < window:
                break
            del self._hits[key]

    def __len__(self) -> int:
        return len(self._hits)

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


limiter = RateLimiter(settings.PUBLIC_RATE_MAX_KEYS)

TOO_MANY = "Too many requests. Please wait a few minutes and try again."


def enforce(request: Request, bucket: str) -> str:
    """Count this request against the caller's `bucket` ("load" / "submit");
    429 when over. Returns the client address. Call before reading the body."""
    ip = client_ip(request)
    limit = (settings.PUBLIC_RATE_LOAD_LIMIT if bucket == "load"
             else settings.PUBLIC_RATE_SUBMIT_LIMIT)
    if not limiter.hit(f"{bucket}:{ip}", limit=limit,
                       window=settings.PUBLIC_RATE_WINDOW_SECONDS):
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=TOO_MANY)
    return ip
