"""Who is asking and what they hold, read from the identity tables on every request (no cache across requests: a
revoked grant, a retired role or a deactivated person counts on the next request).

- `grants` is BaseApp's `grants` callable: a key counts when a live source of the active person names it — a direct
  grant, a live grant of an active role, or a role of a unit they are in or below (KEY_SOURCES, the one place).
  BaseApp then applies the definitions (a child only with its parent, features, unknown keys denied). There is no
  built-in administrator: a key nobody was granted is held by nobody.
- `principal(session, ...)` resolves the person the sign-in names (by `login` today; OIDC's issuer + subject in
  P1.3) to an `Actor`, and refuses an unknown or deactivated person (401). The sign-in adapter calls it per request.

Both read through `text()` statements on the identity tables: the platform's own bookkeeping, which the data filter
(a person's row scope) does not apply to — whether you may see the user list is not whether you exist.
"""
from __future__ import annotations

import uuid
from collections.abc import Iterable
from typing import Any

from sqlalchemy import select, text

from uniops_base.actors import Actor
from uniops_base.authorization import may
from uniops_base.errors import BusinessError
from uniops_base.identity.models import RolePermission

# THE one place an actor's keys come from (P1.1b §2): every live source, one row per (key, source). `held_keys` is its
# distinct keys (what the gate counts); `key_sources` is the same rows for the screens. Nothing else computes keys.
#   direct   — a live grant of the key to the person (identity_user_permissions)
#   role     — a live grant of an active role whose live grants name the key
#   org_unit — a live membership of an active unit whose units above are all active too; the roles assigned (live) to
#              that unit or to any unit above it (Q2), active, whose live grants name the key. `org_unit_*`: the unit
#              that carries the role.
# `role_zone`: the network zone the role counts from (None: anywhere); held_keys keeps a role or org-unit row only when
# the request is in that zone. Only an active person holds anything.
def _key_sources(person: str, who: str = "") -> str:
    """The three places a key comes from (direct, role, unit), for the people `person` picks; `who`: columns put first
    in each (the person's own, for a list of everyone)."""
    return f"""
SELECT {who}up.permission_key AS key, 'direct' AS kind, up.id AS grant_id, NULL::int AS role_id, NULL::text AS role_label,
       NULL::text AS role_zone, NULL::int AS org_unit_id, NULL::text AS org_unit_name
FROM identity_users u
JOIN identity_user_permissions up ON up.user_ref = u.id AND up.revoked_at IS NULL
WHERE {person}
UNION ALL
SELECT {who}rp.permission_key, 'role', NULL, r.id, r.label, r.zone, NULL, NULL
FROM identity_users u
JOIN identity_user_roles ur ON ur.user_ref = u.id AND ur.revoked_at IS NULL
JOIN identity_roles r ON r.id = ur.role_ref AND r.active
JOIN identity_role_permissions rp ON rp.role_ref = r.id AND rp.revoked_at IS NULL
WHERE {person}
UNION ALL
SELECT {who}rp.permission_key, 'org_unit', NULL, r.id, r.label, r.zone, ou.id, ou.name
FROM identity_users u
JOIN identity_org_unit_members m ON m.user_ref = u.id AND m.revoked_at IS NULL
JOIN identity_org_units mine ON mine.id = m.org_unit_ref AND mine.active
JOIN identity_org_units ou ON mine.path LIKE ou.path || '%' AND ou.active
JOIN identity_org_unit_roles our ON our.org_unit_ref = ou.id AND our.revoked_at IS NULL
JOIN identity_roles r ON r.id = our.role_ref AND r.active
JOIN identity_role_permissions rp ON rp.role_ref = r.id AND rp.revoked_at IS NULL
WHERE {person}
  AND NOT EXISTS (SELECT 1 FROM identity_org_units up_ WHERE mine.path LIKE up_.path || '%' AND NOT up_.active)
"""


KEY_SOURCES = text(_key_sources("u.user_id = :uid AND u.active"))
# the same, whether or not the person is active now: what they would hold once active again (an escalation check on
# a deactivated person must not see nothing)
KEY_SOURCES_ANY_STATE = text(_key_sources("u.user_id = :uid"))
# every key some active person holds, from any zone (what an upgrade left without holders, the lockout guard)
HELD_BY_SOMEONE = text("SELECT DISTINCT key FROM (" + _key_sources("u.active") + ") s")
# every active person's keys with where each comes from (the access CSV, role_people.py), one row per source
ACCESS_OF_EVERYONE = text("SELECT p.display_name, p.login, s.* FROM (" + _key_sources("u.active", who="u.id AS user_ref, ")
                          + ") s JOIN identity_users p ON p.id = s.user_ref"
                            " ORDER BY p.display_name, p.login, s.key, s.kind, s.role_label, s.org_unit_name")

PERSON_BY_LOGIN = text("SELECT user_id, display_name, login, active FROM identity_users WHERE login = :login")
PERSON_BY_ID = text("SELECT user_id, display_name, login, active FROM identity_users WHERE user_id = :uid")

_MEMO = "_identity_held"


async def key_sources(session: Any, user_id: uuid.UUID) -> list[Any]:
    """Every (key, source) a live grant gives this active person: rows with key, kind, grant_id, role_id, role_label."""
    return list((await session.execute(KEY_SOURCES, {"uid": user_id})).all())


async def granted_keys(session: Any, user_id: uuid.UUID) -> frozenset[str]:
    """Every key a live grant gives this person from any zone, active or not (the union of what they could hold)."""
    return frozenset((await session.execute(KEY_SOURCES_ANY_STATE, {"uid": user_id})).scalars().all())


def counts_from(row: Any, zones: frozenset[str]) -> bool:
    """Whether a source row counts for a request in `zones`: a direct grant always; a role's (given to the person or
    through a unit) only from its zone."""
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



async def role_names(session: Any, actor: Actor) -> list[str]:
    """BaseApp's `roles` (/me): the names of the active roles that give this person a key from this network, given
    to them or through a unit (KEY_SOURCES, so the same live rows and zones as the gate), sorted. A role with no live
    keys gives nothing and is not listed."""
    if actor.user_id is None:
        return []
    zones = actor.network.zones if actor.network is not None else frozenset()
    return sorted({r.role_label for r in await key_sources(session, actor.user_id)
                   if r.role_label is not None and counts_from(r, zones)})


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


# R3, "you give only what you hold": the one gate every grant path asks (roles, people, units, the starting set).
async def not_held(uow: Any, keys: Iterable[str]) -> list[str]:
    """The keys the actor does not hold, by the same gate every operation is checked by (`authorization.may`)."""
    return [k for k in sorted(set(keys)) if not await may(uow, k)]


async def live_role_keys(session: Any, role_id: int) -> list[str]:
    """The keys a role grants now (its unrevoked rows)."""
    return list((await session.execute(select(RolePermission.permission_key).where(
        RolePermission.role_ref == role_id, RolePermission.revoked_at.is_(None)))).scalars().all())
