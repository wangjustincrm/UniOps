"""Csrf (CORE §4.4 ``Csrf``; contract §8.3): on every unsafe method of a cookie session, the ``Origin`` (or, when
absent, the ``Referer``) must be the deployment origin or an allowed one, the ``X-CSRF-Token`` header must equal
the ``__Host-csrf`` cookie, and that value must hash to the session's ``csrf_hash``. Anything else is 403
``auth.csrf``. Request-agnostic: the HTTP layer passes the headers and the cookie.
"""

from __future__ import annotations

import hmac
from collections.abc import Iterable
from urllib.parse import urlsplit

from platform_core.kernel import PermissionDenied

from .sessions import digest

UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_DEFAULT_PORTS = {"http": 80, "https": 443}


def origin_of(url: str | None) -> str | None:
    """``scheme://host[:port]`` in lower case with the default port dropped; None when ``url`` has no origin."""
    if not url:
        return None
    try:
        parts = urlsplit(url.strip())
        port = parts.port
    except ValueError:
        return None
    if parts.scheme not in _DEFAULT_PORTS or not parts.hostname:
        return None
    host = parts.hostname.lower()
    if ":" in host:
        host = f"[{host}]"
    return f"{parts.scheme}://{host}" + (f":{port}" if port and port != _DEFAULT_PORTS[parts.scheme] else "")


class Csrf:
    def __init__(self, base_url: str, allowed_origins: Iterable[str] = ()):
        origins = {origin_of(base_url), *(origin_of(o) for o in allowed_origins)}
        if None in origins:
            raise ValueError("Csrf: base_url and allowed_origins must be http(s) origins")
        self.origins = frozenset(o for o in origins if o)

    def verify(self, *, method: str, csrf_hash: str, token: str | None, cookie: str | None, origin: str | None,
               referer: str | None) -> None:
        if method.upper() not in UNSAFE_METHODS:
            return
        source = origin_of(origin) if origin is not None else origin_of(referer)
        if source is None or source not in self.origins:
            raise PermissionDenied("auth.csrf")
        if not token or not cookie or not hmac.compare_digest(token.encode(), cookie.encode()):
            raise PermissionDenied("auth.csrf")  # the header must echo this browser's cookie
        if not hmac.compare_digest(digest(token), csrf_hash):
            raise PermissionDenied("auth.csrf")  # and the cookie must belong to this session
