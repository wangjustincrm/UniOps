"""An application's starting roles and people. A role or a person is created with its seeded grants when it does not
exist yet; one that exists is left exactly as it is — nothing is changed, granted again, retired or revoked. So a dev
stack that seeds on every start keeps what was changed on the screens (a revoked grant stays revoked). Run inside a
unit of work (the system actor's): the rows are audited like any other."""
from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from sqlalchemy import select

from uniops_base.identity.models import OrgUnit, OrgUnitMember, OrgUnitRole, Role, RolePermission, User, UserRole
from uniops_base.permissions import PermissionDefinitions
from uniops_base.tree import add as add_node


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


async def ensure_org_unit(session: Any, code: str, name: str, *, parent: str | None = None,
                          roles: Iterable[str] = (), members: Iterable[str] = ()) -> OrgUnit:
    """A unit (by its code) under the unit coded `parent`, with its seeded roles and members, when it does not exist
    yet; one that exists is left as it is."""
    unit = await session.scalar(select(OrgUnit).where(OrgUnit.code == code))
    if unit is not None:
        return unit
    above = None
    if parent is not None:
        above = await session.scalar(select(OrgUnit).where(OrgUnit.code == parent))
        if above is None:
            raise ValueError(f"seed unit {code!r}: no unit {parent!r}")
    unit = await add_node(session, OrgUnit(kind="unit", code=code, name=name), above.id if above else None)
    for key in roles:
        role = await session.scalar(select(Role).where(Role.key == key))
        if role is None:
            raise ValueError(f"seed unit {code!r}: no role {key!r}")
        session.add(OrgUnitRole(org_unit_ref=unit.id, role_ref=role.id))
    for login in members:
        user = await session.scalar(select(User).where(User.login == login))
        if user is None:
            raise ValueError(f"seed unit {code!r}: no user {login!r}")
        session.add(OrgUnitMember(org_unit_ref=unit.id, user_ref=user.id))
    await session.flush()
    return unit
