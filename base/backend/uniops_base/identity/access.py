"""Who is asking and what they hold, read from the identity tables on every request (no cache across requests: a
revoked grant, a retired role or a deactivated person counts on the next request).

- `grants` is BaseApp's `grants` callable: a key counts when a live source of the active person names it — a direct
  grant or a live grant of an active role (KEY_SOURCES, the one place). BaseApp then applies the definitions (a child
  only with its parent, features, unknown keys denied). There is no
  built-in administrator: a key nobody was granted is held by nobody.
- `principal(session, ...)` resolves the person the sign-in names (by `login` today; OIDC's issuer + subject in
  P1.3) to an `Actor`, and refuses an unknown or deactivated person (401). The sign-in adapter calls it per request.

Both read through `text()` statements on the identity tables: the platform's own bookkeeping, which the data filter
(a person's row scope) does not apply to — whether you may see the user list is not whether you exist.
"""
from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text

from uniops_base.actors import Actor
from uniops_base.errors import BusinessError

# THE one place an actor's keys come from (P1.1b §2): every live source, one row per (key, source). `held_keys` is its
# distinct keys (what the gate counts); `key_sources` is the same rows for the screens. Nothing else computes keys.
#   direct — a live grant of the key to the person (identity_user_permissions)
#   role   — a live grant of an active role whose live grants name the key; `role_zone`: the network zone the role
#            counts from (None: anywhere). held_keys keeps a role row only when the request is in that zone.
# Only an active person holds anything.
KEY_SOURCES = text("""
SELECT up.permission_key AS key, 'direct' AS kind, up.id AS grant_id, NULL::int AS role_id, NULL::text AS role_label,
       NULL::text AS role_zone
FROM identity_users u
JOIN identity_user_permissions up ON up.user_ref = u.id AND up.revoked_at IS NULL
WHERE u.user_id = :uid AND u.active
UNION ALL
SELECT rp.permission_key, 'role', NULL, r.id, r.label, r.zone
FROM identity_users u
JOIN identity_user_roles ur ON ur.user_ref = u.id AND ur.revoked_at IS NULL
JOIN identity_roles r ON r.id = ur.role_ref AND r.active
JOIN identity_role_permissions rp ON rp.role_ref = r.id AND rp.revoked_at IS NULL
WHERE u.user_id = :uid AND u.active
""")

PERSON_BY_LOGIN = text("SELECT user_id, display_name, login, active FROM identity_users WHERE login = :login")
PERSON_BY_ID = text("SELECT user_id, display_name, login, active FROM identity_users WHERE user_id = :uid")

_MEMO = "_identity_held"


async def key_sources(session: Any, user_id: uuid.UUID) -> list[Any]:
    """Every (key, source) a live grant gives this active person: rows with key, kind, grant_id, role_id, role_label."""
    return list((await session.execute(KEY_SOURCES, {"uid": user_id})).all())


def counts_from(row: Any, zones: frozenset[str]) -> bool:
    """Whether a source row counts for a request in `zones`: a direct grant always; a role's only from its zone."""
    return row.role_zone is None or row.role_zone in zones


async def held_keys(session: Any, user_id: uuid.UUID, zones: frozenset[str] = frozenset()) -> frozenset[str]:
    """Every key a live source gives this active person from a request in `zones` (before the definitions apply):
    direct ∪ the roles that count from here."""
    return frozenset(r.key for r in await key_sources(session, user_id) if counts_from(r, zones))


async def grants(session: Any, actor: Actor, key: str) -> bool:
    """BaseApp's `grants`: read once per session (a request's unit of work), never across requests."""
    if actor.user_id is None:
        return False
    net = actor.network
    zones = net.zones if net is not None else frozenset()
    memo: dict = session.info.setdefault(_MEMO, {})
    mk = (actor.user_id, zones)
    if mk not in memo:
        memo[mk] = await held_keys(session, actor.user_id, zones)
    return key in memo[mk]


def _actor(row: Any) -> Actor:
    if row is None:
        raise BusinessError("auth.unknown_user", "this person is not a user here", status_code=401)
    if not row.active:
        raise BusinessError("auth.user_inactive", "this user is deactivated", status_code=401)
    return Actor(row.user_id, row.display_name, role=row.login)


async def principal_by_login(session: Any, login: str) -> Actor:
    return _actor((await session.execute(PERSON_BY_LOGIN, {"login": login})).first())


async def principal_by_id(session: Any, user_id: uuid.UUID) -> Actor:
    return _actor((await session.execute(PERSON_BY_ID, {"uid": user_id})).first())
