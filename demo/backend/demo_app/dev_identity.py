"""DEV ONLY, replaced by OIDC sign-in in P1.3. The X-Demo-User header names a person by login, with no password and
no session: never run this outside a developer's machine (the application refuses to start without
DEMO_DEV_IDENTITY=1).

Since P1.1 the header only says who; everything else is the base's identity, read per request: the person must be a
user in the database and active (else 401), and what they may do is their roles' grants (uniops_base.identity.grants)
— nothing about a person is hard-coded here any more. The starting people and roles are seed data (demo_app.seed).

Network zones (P1.1b §10): X-Demo-Client-IP names the address the request comes from, so one browser can try the
intranet and the outside (the page's "Network (demo)" picker). It replaces only the socket's address, as the app's
`peer_override`: X-Forwarded-For is still believed only from a trusted proxy. Only ever wired in the dev mode.
"""
from __future__ import annotations

from typing import Any

from fastapi import Header

from uniops_base.actors import Actor
from uniops_base.errors import BusinessError
from uniops_base.identity import principal_by_login


class DevSignIn:
    """Resolves X-Demo-User through the identity tables; bound to the application's session factory once it is
    built (`bind`)."""

    def __init__(self) -> None:
        self._session_factory: Any = None

    def bind(self, session_factory: Any) -> None:
        self._session_factory = session_factory

    async def current_actor(self, x_demo_user: str = Header(default="")) -> Actor:
        if not x_demo_user:
            raise BusinessError("auth.unauthenticated", "pick a demo person (X-Demo-User)", status_code=401)
        if self._session_factory is None:
            raise RuntimeError("DevSignIn used before bind()")
        async with self._session_factory() as s:
            return await principal_by_login(s, x_demo_user)


def demo_client_ip(scope: Any) -> str | None:
    """The ZoneResolver's `peer_override` (DEV ONLY): X-Demo-Client-IP, else None (the socket's address)."""
    for name, value in scope.get("headers", []):
        if name == b"x-demo-client-ip":
            return value.decode("latin-1").strip() or None
    return None
