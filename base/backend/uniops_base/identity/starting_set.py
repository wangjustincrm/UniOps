"""A role's starting set (docs/design/permission-keys.md §4): the keys the code declares for a role
(`ModuleDef.starting_roles`), which a database made before a release may lack.

R3 says you give only what you hold, so a key a release added and nobody holds could never be given on screen. The
starting set is the one exception, and a narrow one:
- only the keys THIS role's declared starting set has and the role lacks pass without being held; any other key in the
  same request is refused whole (`role.permission_escalation`, R3's words, 403) and nothing is written;
- it is one action, "Apply the starting set" (all missing keys or a chosen few), with a reason, under
  `identity.roles.manage`; it is audited ("starting set: <role>: <reason>") and writes a security event
  (`starting_set_applied`), because it can raise the actor's own role: allowed on purpose, never silent;
- it gives keys to a role, never a role to anyone: granting a role keeps R3 as it is;
- a key behind a feature that is off is not offered and cannot be applied (it would count for nobody).
Nothing is applied by itself: a seed creates a role with its whole starting set once and never tops it up.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from sqlalchemy import select

from uniops_base.authorization import requires
from uniops_base.commands import check_version, require_reason, touch
from uniops_base.errors import BusinessError, NotFound
from uniops_base.identity.models import Role, RolePermission
from uniops_base.identity.permissions import ROLES_MANAGE, ROLES_READ
from uniops_base.identity.services import _live_role_keys, _not_held
from uniops_base.permissions import PermissionDefinitions
from uniops_base.services import Service
from uniops_base.starting_roles import StartingRole


def _feature_on(definitions: PermissionDefinitions, feature_on: Callable[[str], bool], key: str) -> bool:
    return all(not d.requires_feature or feature_on(d.requires_feature) for d in definitions.chain(key))


async def missing_keys(session: Any, definitions: PermissionDefinitions, feature_on: Callable[[str], bool],
                       starting: Mapping[str, StartingRole], role: Role) -> list[str]:
    """The keys of the role's declared starting set it does not have, its feature on (none: no starting set)."""
    declared = starting.get(role.key)
    if declared is None or not role.active:
        return []
    live = set(await _live_role_keys(session, role.id))
    return sorted(k for k in declared.keys if k not in live and _feature_on(definitions, feature_on, k))


async def roles_to_offer(session: Any, definitions: PermissionDefinitions, feature_on: Callable[[str], bool],
                         starting: Mapping[str, StartingRole]) -> dict[str, list[dict[str, Any]]]:
    """key → the active roles whose starting set has it and that lack it: where "Give to a role…" may apply it."""
    out: dict[str, list[dict[str, Any]]] = {}
    if not starting:
        return out
    roles = (await session.execute(select(Role).where(Role.key.in_(list(starting)), Role.active.is_(True))
                                   .order_by(Role.label))).scalars().all()
    for role in roles:
        for k in await missing_keys(session, definitions, feature_on, starting, role):
            out.setdefault(k, []).append({"id": role.id, "key": role.key, "label": role.label})
    return out


class StartingSetService(Service):
    """Read a role's missing starting keys; apply them (see the module)."""

    def __init__(self, uow: Any, definitions: PermissionDefinitions, starting: Mapping[str, StartingRole],
                 feature_on: Callable[[str], bool] = lambda _n: True) -> None:
        super().__init__(uow)
        self.definitions = definitions
        self.starting = starting
        self.feature_on = feature_on

    async def _role(self, role_id: int, *, lock: bool = False) -> Role:
        q = select(Role).where(Role.id == role_id)
        if lock:
            q = q.with_for_update().execution_options(populate_existing=True)
        role = (await self.s.execute(q)).scalar_one_or_none()
        if role is None:
            raise NotFound("Role", role_id)
        return role

    def _label(self, key: str) -> str:
        d = self.definitions.get(key)
        return d.label if d else key

    async def _read(self, role: Role) -> dict[str, Any]:
        missing = await missing_keys(self.s, self.definitions, self.feature_on, self.starting, role)
        return {"role_id": role.id, "role_key": role.key, "version": role.version,
                "declared": role.key in self.starting,
                "missing": [{"key": k, "label": self._label(k)} for k in missing]}

    @requires(ROLES_READ)
    async def starting_set(self, role_id: int) -> dict[str, Any]:
        return await self._read(await self._role(role_id))

    @requires(ROLES_MANAGE)
    async def apply(self, role_id: int, data: Any) -> dict[str, Any]:
        reason = require_reason(data.reason)
        role = await self._role(role_id, lock=True)  # one change of a role at a time
        if data.base_version is not None:
            check_version(role, data.base_version, "this role")
        if not role.active:
            raise BusinessError("role.retired", "a retired role is not changed")
        if role.key not in self.starting:
            raise BusinessError("role.no_starting_set", "the code declares no starting set for this role",
                                {"role": role.key}, status_code=422)
        missing = set(await missing_keys(self.s, self.definitions, self.feature_on, self.starting, role))
        chosen = set(data.keys) if data.keys is not None else set(missing)
        unknown = sorted(k for k in chosen if k not in self.definitions)
        if unknown:
            raise BusinessError("role.permission_unknown", f"not a permission: {', '.join(unknown)}",
                                {"keys": unknown}, status_code=422)
        live = set(await _live_role_keys(self.s, role.id))
        outside = sorted(chosen - missing - live)  # not this role's starting set (or its feature is off)
        if outside:  # refused whole: nothing outside the starting set rides along
            refused = await _not_held(self.uow, outside)
            if refused:
                raise BusinessError("role.permission_escalation",
                                    f"you cannot give a permission you do not hold: {', '.join(refused)}",
                                    {"keys": refused}, status_code=403)
            raise BusinessError("role.not_in_starting_set",
                                f"not in this role's starting set: {', '.join(outside)}; give it on the Access tab",
                                {"keys": outside}, status_code=422)
        adding = sorted(chosen & missing)
        if not adding:
            raise BusinessError("role.starting_set_nothing", "the role already has every key of its starting set",
                                status_code=422)
        self.audit_reason(f"starting set: {role.key}: {reason}")
        self.s.add_all(RolePermission(role_ref=role.id, permission_key=k) for k in adding)
        touch(self.uow, role)
        await self.s.flush()
        from uniops_base.identity.sign_in import _event
        await _event("starting_set_applied", user_id=self.actor.user_id, user_name=self.actor.name,
                     role=role.key, keys=adding, reason=reason)
        return await self._read(role)
