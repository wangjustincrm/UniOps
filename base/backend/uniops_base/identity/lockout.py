"""Nobody locks the identity screens: no change may leave zero ACTIVE people holding the keys that manage access.

`identity.roles.manage` (a role's keys) and `identity.users.roles` (a person's roles) are what gives access back. A
change that leaves nobody with one of them could only be undone in the database, so it is refused in the same
transaction (409 `identity.last_holder`): a person deactivated, a role retired, a key taken from a role or a person, a
role taken from a person or a unit, a membership ended, a unit archived or moved. Only keys that someone held before
the change are guarded (a database where nobody holds them yet refuses nothing). The way back when it happened anyway
is the recorded break-glass command (identity/break_glass.py).

    before = await guarded_held(session)
    … the change, flushed …
    await still_managed(session, before)
"""
from __future__ import annotations

from typing import Any

from uniops_base.errors import BusinessError
from uniops_base.identity.permissions import ROLES_MANAGE, USERS_ROLES
from uniops_base.identity.upgrade import held_by_someone

GUARDED = {ROLES_MANAGE: "manage roles", USERS_ROLES: "give people their roles"}


async def guarded_held(session: Any) -> frozenset[str]:
    """The guarded keys some active person holds a live grant of (any zone), as the database has them now."""
    return frozenset(GUARDED) & await held_by_someone(session)


async def still_managed(session: Any, before: frozenset[str]) -> None:
    """Refuses the change just made (flushed here, always) when a guarded key held before it is now held by nobody."""
    await session.flush()
    if not before:
        return
    gone = sorted(before - await guarded_held(session))
    if gone:
        what = " or ".join(GUARDED[k] for k in gone)
        raise BusinessError("identity.last_holder", f"This would leave nobody who can {what}.", {"keys": gone},
                            status_code=409)
