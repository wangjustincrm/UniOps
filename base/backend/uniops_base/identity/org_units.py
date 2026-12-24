"""Organization units (P1.1b slice 3): the tree, its members and its roles.

A member holds the roles of their unit AND of every unit above it (Q2), through the one statement
(access.KEY_SOURCES). So everything that changes who holds what through a unit needs holding what it gives — never
what the actor does not hold themselves (the same `authorization.may` as every rule):

- R7  assigning or removing a role on a unit needs every live key of the role (`org_unit_role.escalation`);
- R8  adding or removing a member needs every key the membership gives: the roles of the unit and of the units above
      (`org_unit_member.escalation`);
- R9  moving a unit needs every key of the roles the move gives to or takes from the members below it: the roles of
      the old units above Δ the new ones (`org_unit.move_escalation`);
- archiving or bringing back a unit with live members takes or gives the roles of the unit and of the units above
  (`org_unit.archive_escalation`: R8's keys);
- R1  nobody changes their own memberships, nor moves, archives or brings back a unit whose subtree they are in
      (`org_unit.self`).

The tree itself (browse, search, add, rename, move, archive) is the base's tree API (`TreeService`), at
/identity/org-units; the members and roles are GrantService's (identity routes).
"""
from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from sqlalchemy import select

from uniops_base.errors import BusinessError
from uniops_base.identity.models import OrgUnit, OrgUnitMember, OrgUnitRole, Role, RolePermission, User
from uniops_base.identity.permissions import ORG_UNITS_MANAGE, ORG_UNITS_READ
from uniops_base.tree import lock_tree
from uniops_base.tree_api import TreeService


def ancestor_ids(unit: Any, *, including_self: bool = True) -> list[int]:
    """The units above `unit` (from the root down), and the unit itself unless said."""
    ids = [int(i) for i in unit.path.strip("/").split("/") if i]
    return ids if including_self else ids[:-1]


async def roles_of(session: Any, unit_ids: Iterable[int]) -> set[int]:
    """The active roles live-assigned to any of these units."""
    ids = list(set(unit_ids))
    if not ids:
        return set()
    return set((await session.execute(
        select(OrgUnitRole.role_ref).join(Role, Role.id == OrgUnitRole.role_ref)
        .where(OrgUnitRole.org_unit_ref.in_(ids), OrgUnitRole.revoked_at.is_(None), Role.active))).scalars().all())


async def keys_of_roles(session: Any, role_ids: Iterable[int]) -> set[str]:
    ids = list(set(role_ids))
    if not ids:
        return set()
    return set((await session.execute(select(RolePermission.permission_key).where(
        RolePermission.role_ref.in_(ids), RolePermission.revoked_at.is_(None)))).scalars().all())


async def membership_keys(session: Any, unit: Any) -> set[str]:
    """What a membership of `unit` gives: the keys of the roles of the unit and of every unit above it (Q2)."""
    return await keys_of_roles(session, await roles_of(session, ancestor_ids(unit)))


async def actor_is_in_subtree(session: Any, actor: Any, unit: Any) -> bool:
    """Whether the actor is a live member of `unit` or of a unit below it."""
    found = await session.scalar(
        select(OrgUnitMember.id).join(User, User.id == OrgUnitMember.user_ref)
        .join(OrgUnit, OrgUnit.id == OrgUnitMember.org_unit_ref)
        .where(User.user_id == actor.user_id, OrgUnitMember.revoked_at.is_(None),
               OrgUnit.path.startswith(unit.path, autoescape=True)).limit(1))
    return found is not None


async def has_live_members(session: Any, unit_id: int) -> bool:
    return await session.scalar(select(OrgUnitMember.id).where(
        OrgUnitMember.org_unit_ref == unit_id, OrgUnitMember.revoked_at.is_(None)).limit(1)) is not None


def self_refused() -> BusinessError:
    return BusinessError("org_unit.self", "you cannot change your own organization units; another administrator has to",
                         status_code=403)


async def check_holds(service: Any, keys: Iterable[str], code: str, what: str) -> None:
    from uniops_base.identity.services import _not_held  # one gate for every rule
    missing = await _not_held(service.uow, keys)
    if missing:
        raise BusinessError(code, f"{what}: you do not hold {', '.join(missing)}", {"keys": missing}, status_code=403)


class OrgUnitTree(TreeService):
    """The units as a tree (the base tree API): every node is a "unit", under another unit or at the top; its code is
    required and fixed (it names the unit everywhere else)."""
    model = OrgUnit
    read_permission = ORG_UNITS_READ
    write_permission = ORG_UNITS_MANAGE
    under = {"unit": {None, "unit"}}
    coded = {"unit": None}

    async def move(self, node_id: int, parent_id: int | None) -> dict[str, Any]:
        """R9 and R1 first, under the tree's lock (no other move changes the units above meanwhile)."""
        await self._authorize(self.write_permission)
        await lock_tree(self.s, self.model)
        unit = await self._get(node_id)
        if unit.parent_id != parent_id:
            if await actor_is_in_subtree(self.s, self.actor, unit):
                raise self_refused()
            new_above = ancestor_ids(await self._get(parent_id)) if parent_id is not None else []
            before = await roles_of(self.s, ancestor_ids(unit, including_self=False))
            after = await roles_of(self.s, [i for i in new_above if i != node_id])
            await check_holds(self, await keys_of_roles(self.s, before ^ after), "org_unit.move_escalation",
                              "this move changes what the members below it hold")
            # §8.4: the rows the new units above give the members below (their roles' and their own cells)
            from uniops_base.identity.data_rules import check_rows
            gained = set(new_above) - set(ancestor_ids(unit, including_self=False)) - {node_id}
            await check_rows(self.s, roles=after - before, units=gained, code="org_unit.move_data_escalation",
                             what="this move")
            from uniops_base.identity.field_access import check_fields  # P1.4 §6: and the fields they show
            await check_fields(self.s, roles=after - before, units=gained, code="org_unit.move_field_escalation",
                               what="this move")
        from uniops_base.identity.lockout import guarded_held, still_managed
        before = await guarded_held(self.s)
        out = await super().move(node_id, parent_id)
        await still_managed(self.s, before)  # what the units above give may have been the last way to manage access
        return out

    async def _guard_members(self, node_id: int) -> None:
        unit = await self._get(node_id)
        if await actor_is_in_subtree(self.s, self.actor, unit):
            raise self_refused()
        if await has_live_members(self.s, node_id):
            await check_holds(self, await membership_keys(self.s, unit), "org_unit.archive_escalation",
                              "this changes what its members hold")

    async def deactivate(self, node_id: int) -> dict[str, Any]:
        await self._authorize(self.write_permission)
        await self._guard_members(node_id)
        from uniops_base.identity.lockout import guarded_held, still_managed
        before = await guarded_held(self.s)
        out = await super().deactivate(node_id)
        await still_managed(self.s, before)
        return out

    async def activate(self, node_id: int) -> dict[str, Any]:
        await self._authorize(self.write_permission)
        await self._guard_members(node_id)
        return await super().activate(node_id)
