"""Identity's directory (uniops_base.directory.Directory): people are identity's users, groups its roles. Each method
is the statement tasks and notifications ran on these tables before the port (D4), moved here unchanged."""
from __future__ import annotations

import uuid
from collections.abc import Iterable
from typing import Any

from sqlalchemy import or_, select, text

from uniops_base.directory import Group, Person
from uniops_base.identity.access import counts_from, key_sources
from uniops_base.identity.models import OrgUnit, OrgUnitManager, OrgUnitMember, Role, User

# as access.KEY_SOURCES counts a role (a live grant, or a live membership at or below a unit that gives it, every unit
# above active), without asking for a key
_HOLDERS = text("""
SELECT u.user_id FROM identity_users u
JOIN identity_user_roles ur ON ur.user_ref = u.id AND ur.revoked_at IS NULL
JOIN identity_roles r ON r.id = ur.role_ref AND r.active
WHERE u.active AND r.id = ANY(:roles)
UNION
SELECT u.user_id FROM identity_users u
JOIN identity_org_unit_members m ON m.user_ref = u.id AND m.revoked_at IS NULL
JOIN identity_org_units mine ON mine.id = m.org_unit_ref AND mine.active
JOIN identity_org_units ou ON mine.path LIKE ou.path || '%' AND ou.active
JOIN identity_org_unit_roles our ON our.org_unit_ref = ou.id AND our.revoked_at IS NULL
JOIN identity_roles r ON r.id = our.role_ref AND r.active
WHERE u.active AND r.id = ANY(:roles)
  AND NOT EXISTS (SELECT 1 FROM identity_org_units up_ WHERE mine.path LIKE up_.path || '%' AND NOT up_.active)
""")


def _group(r: Any) -> Group:
    return Group(r.id, r.key, r.label, r.active)


class IdentityDirectory:
    async def people(self, session: Any, ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, Person]:
        ids = sorted(set(ids))
        if not ids:
            return {}
        rows = await session.execute(select(User.user_id, User.display_name, User.email, User.active)
                                     .where(User.user_id.in_(ids)))
        return {r.user_id: Person(r.user_id, r.display_name, r.email, r.active) for r in rows}

    async def find_people(self, session: Any, q: str, *, limit: int, with_email: bool = False) -> list[Person]:
        where = [User.active, User.display_name.icontains(q, autoescape=True)]
        if with_email:
            where.insert(1, User.email.is_not(None))
        rows = await session.execute(select(User.user_id, User.display_name, User.email, User.active)
                                     .where(*where).order_by(User.display_name).limit(limit))
        return [Person(r.user_id, r.display_name, r.email, r.active) for r in rows]

    async def groups(self, session: Any, ids: Iterable[int]) -> dict[int, Group]:
        ids = set(ids)
        if not ids:
            return {}
        rows = await session.execute(select(Role.id, Role.key, Role.label, Role.active).where(Role.id.in_(ids)))
        return {r.id: _group(r) for r in rows}

    async def active_groups(self, session: Any) -> list[Group]:
        rows = await session.execute(select(Role.id, Role.key, Role.label, Role.active).where(Role.active)
                                     .order_by(Role.label))
        return [_group(r) for r in rows]

    async def group_by_key(self, session: Any, key: str) -> Group | None:
        row = (await session.execute(select(Role.id, Role.key, Role.label, Role.active)
                                     .where(Role.key == key, Role.active))).first()
        return _group(row) if row else None

    async def groups_held(self, session: Any, user_id: uuid.UUID, zones: frozenset[str]) -> set[int]:
        return {r.role_id for r in await key_sources(session, user_id)
                if r.role_id is not None and counts_from(r, zones)}

    async def group_members(self, session: Any, ids: Iterable[int]) -> set[uuid.UUID]:
        roles = sorted(set(ids))
        return set((await session.execute(_HOLDERS, {"roles": roles})).scalars()) if roles else set()

    async def managers_of(self, session: Any, ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, set[uuid.UUID]]:
        ids = sorted(set(ids))
        if not ids:
            return {}
        manager, person = User.__table__.alias("manager"), User.__table__.alias("person")
        rows = await session.execute(
            select(person.c.user_id, manager.c.user_id).select_from(OrgUnitMember.__table__)
            .join(person, person.c.id == OrgUnitMember.user_ref)
            .join(OrgUnit, OrgUnit.id == OrgUnitMember.org_unit_ref)
            .join(OrgUnitManager, OrgUnitManager.org_unit_ref == OrgUnit.id)
            .join(manager, manager.c.id == OrgUnitManager.user_ref)
            .where(person.c.user_id.in_(ids), OrgUnitMember.revoked_at.is_(None), OrgUnitManager.revoked_at.is_(None),
                   OrgUnit.active, manager.c.active, manager.c.user_id != person.c.user_id))
        out: dict[uuid.UUID, set[uuid.UUID]] = {}
        for who, boss in rows:
            out.setdefault(who, set()).add(boss)
        return out

    def inactive_assignee(self, user_column: Any, role_column: Any) -> Any:
        return or_(user_column.in_(select(User.user_id).where(User.active.is_(False))),
                   role_column.in_(select(Role.id).where(Role.active.is_(False))))


__all__ = ["IdentityDirectory"]
