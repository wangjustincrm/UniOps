"""An application's starting roles and people. A role or a person is created with its seeded grants when it does not
exist yet; one that exists is left exactly as it is — nothing is changed, granted again, retired or revoked. So a dev
stack that seeds on every start keeps what was changed on the screens (a revoked grant stays revoked). Run inside a
unit of work (the system actor's): the rows are audited like any other."""
from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from sqlalchemy import select

from uniops_base.identity.models import Role, RolePermission, User, UserRole
from uniops_base.permissions import PermissionDefinitions


async def ensure_role(session: Any, definitions: PermissionDefinitions, key: str, keys: Iterable[str], *,
                      label: str | None = None, system: bool = False, default: bool = False) -> Role:
    keys = set(keys)
    unknown = sorted(k for k in keys if k not in definitions)
    if unknown:
        raise ValueError(f"seed role {key!r}: not a permission: {unknown}")
    role = await session.scalar(select(Role).where(Role.key == key))
    if role is not None:
        return role
    role = Role(key=key, label=label or key.replace("_", " ").capitalize(), system=system, is_default=default)
    session.add(role)
    await session.flush()
    session.add_all(RolePermission(role_ref=role.id, permission_key=k) for k in sorted(keys))
    await session.flush()
    return role


async def ensure_user(session: Any, login: str, display_name: str, *, email: str | None = None,
                      roles: Iterable[str] = ()) -> User:
    user = await session.scalar(select(User).where(User.login == login))
    if user is not None:
        return user
    found = {}
    for key in roles:
        found[key] = await session.scalar(select(Role).where(Role.key == key))
        if found[key] is None:
            raise ValueError(f"seed user {login!r}: no role {key!r}")
    user = User(login=login, display_name=display_name, email=email)
    session.add(user)
    await session.flush()
    session.add_all(UserRole(user_ref=user.id, role_ref=r.id) for r in found.values())
    await session.flush()
    return user
