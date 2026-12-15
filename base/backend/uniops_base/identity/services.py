"""Users, roles and grants: the screens' operations. Each checks its own key first (the one gate: module definitions +
grants in the database).

Grants are retire-only: `set_role_permissions` and `grant_role` add rows, `revoke` stamps one; nothing is updated
otherwise or deleted, so a role's or a person's history is the rows themselves.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import func, select

from uniops_base.authorization import may, requires
from uniops_base.clock import utc_now
from uniops_base.errors import BusinessError, NotFound
from uniops_base.identity.models import Role, RolePermission, User, UserRole
from uniops_base.identity.permissions import ROLES_MANAGE, ROLES_READ, USERS_MANAGE, USERS_READ, USERS_ROLES
from uniops_base.identity.schemas import (
    GrantRole,
    PermissionGrant,
    RoleCreate,
    RolePermissions,
    RoleRead,
    RoleUpdate,
    SetPermissions,
    UserCreate,
    UserRead,
    UserRoleGrant,
    UserRoles,
    UserUpdate,
)
from uniops_base.permissions import PermissionDefinitions
from uniops_base.repository import Repository
from uniops_base.resource import Resource
from uniops_base.services import CrudService, Service
from uniops_base.views import Preset

_ACTIVE = Preset("active", "Active", {"filters": [{"field": "active", "op": "eq", "value": "true"}]})


class UserRepository(Repository[User]):
    model = User
    search_fields = ("login", "display_name", "email")
    list_fields = ("display_name", "login", "email", "active", "updated_at")
    default_sort = ("display_name",)
    groupable = ("active",)
    presets = (_ACTIVE, Preset("all", "All"))


class UserService(CrudService[User, UserRead, UserCreate, UserUpdate]):
    repo_cls = UserRepository
    read_schema = UserRead
    create_schema = UserCreate
    update_schema = UserUpdate
    read_permission = USERS_READ
    write_permission = USERS_MANAGE
    resource = Resource(path="/identity/users", tags=("identity",), history=True)
    unique_constraints = {"identity_users_login_key": ("user.login_taken", "login")}

    def _not_yourself(self, entity: User) -> None:
        if entity.user_id == self.actor.user_id:
            raise BusinessError("user.deactivate_self", "you cannot deactivate yourself")

    async def before_update(self, entity: User, changes: dict[str, Any]) -> None:
        if changes.get("active") is False:
            self._not_yourself(entity)

    async def deactivate(self, id: int) -> UserRead:
        await self._authorize(self.write_permission)
        self._not_yourself(await self.repo.get(id))
        return await super().deactivate(id)


class RoleRepository(Repository[Role]):
    model = Role
    search_fields = ("key", "label")
    list_fields = ("label", "key", "system", "active", "updated_at")
    default_sort = ("label",)
    groupable = ("active", "system")
    presets = (_ACTIVE, Preset("all", "All"))


class RoleService(CrudService[Role, RoleRead, RoleCreate, RoleUpdate]):
    """Create, rename, retire (the deactivate route). A retired role stays retired and is not renamed; a system role
    is never retired."""
    repo_cls = RoleRepository
    read_schema = RoleRead
    create_schema = RoleCreate
    update_schema = RoleUpdate
    read_permission = ROLES_READ
    write_permission = ROLES_MANAGE
    resource = Resource(path="/identity/roles", tags=("identity",), history=True)
    unique_constraints = {"identity_roles_key_key": ("role.key_taken", "key")}

    async def before_update(self, entity: Role, changes: dict[str, Any]) -> None:
        if not entity.active:
            raise BusinessError("role.retired", "this role is retired")

    async def deactivate(self, id: int) -> RoleRead:
        await self._authorize(self.write_permission)
        role = await self.repo.get(id)
        if role.system:
            raise BusinessError("role.system", "a system role is never retired")
        if not role.active:
            raise BusinessError("role.retired", "this role is already retired")
        return await super().deactivate(id)


def _grant(row: Any) -> dict[str, Any]:
    return {"id": row.id, "granted_at": row.created_at, "granted_by_name": row.created_by_name,
            "revoked_at": row.revoked_at, "revoked_by_name": row.revoked_by_name}


class GrantService(Service):
    """A role's permissions and a person's roles. Reading needs the read key of the role or the user list; changing
    needs `identity.roles.manage` (a role's keys) or `identity.users.roles` (a person's roles), and on top of that
    nobody gives away what they do not hold themselves:
    - nobody grants or revokes their own roles (`user_role.self`);
    - granting or revoking a role needs every live key of that role (`user_role.escalation`);
    - a key added to a role must be held (`role.permission_escalation`); taking a key away is always allowed.
    "Held" is the real gate's answer (`authorization.may` → the unit of work's checker: parent chain, features, an
    unknown key denied), never a second calculation. This fails closed: a role with a live key nobody holds (no module
    defines it any more, or its feature is off) cannot be granted or revoked by anyone — remove that key from the role
    first (taking a key away needs no holding), then revoke."""

    def __init__(self, uow: Any, definitions: PermissionDefinitions) -> None:
        super().__init__(uow)
        self.definitions = definitions

    async def _get(self, model: type, id: int, *, lock: bool = False) -> Any:
        q = select(model).where(model.id == id)
        if lock:
            q = q.with_for_update().execution_options(populate_existing=True)
        row = (await self.s.execute(q)).scalar_one_or_none()
        if row is None:
            raise NotFound(model.__name__, id)
        return row

    async def _not_held(self, keys: Any) -> list[str]:
        """The keys the actor does not hold, by the same gate every operation is checked by."""
        return [k for k in sorted(set(keys)) if not await may(self.uow, k)]

    async def _live_keys(self, role_id: int) -> list[str]:
        return list((await self.s.execute(select(RolePermission.permission_key).where(
            RolePermission.role_ref == role_id, RolePermission.revoked_at.is_(None)))).scalars().all())

    def _not_own(self, user: User) -> None:
        if user.user_id == self.actor.user_id:
            raise BusinessError("user_role.self", "you cannot change your own roles", status_code=403)

    async def _holds_role(self, role: Role) -> None:
        missing = await self._not_held(await self._live_keys(role.id))
        if missing:
            raise BusinessError("user_role.escalation",
                                f"you do not hold every permission of this role: {', '.join(missing)}",
                                {"keys": missing}, status_code=403)

    def _revoke(self, row: Any) -> None:
        row.revoked_at = utc_now()
        row.revoked_by = self.actor.user_id
        row.revoked_by_name = self.actor.name

    # ── a role's permissions ────────────────────────────────────────────────
    @requires(ROLES_READ)
    async def role_permissions(self, role_id: int) -> RolePermissions:
        role = await self._get(Role, role_id)
        rows = (await self.s.execute(select(RolePermission).where(RolePermission.role_ref == role_id)
                                     .order_by(RolePermission.created_at.desc(), RolePermission.id.desc()))).scalars().all()
        history = []
        for r in rows:
            d = self.definitions.get(r.permission_key)
            history.append(PermissionGrant(key=r.permission_key, label=d.label if d else None, **_grant(r)))
        return RolePermissions(role_id=role.id, role_active=role.active,
                               keys=sorted(r.permission_key for r in rows if r.revoked_at is None), history=history)

    @requires(ROLES_MANAGE)
    async def set_role_permissions(self, role_id: int, data: SetPermissions) -> RolePermissions:
        """The role grants exactly `keys` afterwards: a key added is a new grant row, a key taken away is revoked,
        a key kept is untouched (its grant keeps who gave it and when). An unknown key is refused, and so is a key
        added that the actor does not hold (a key kept or taken away is not checked)."""
        role = await self._get(Role, role_id, lock=True)  # one change of a role's keys at a time
        if not role.active:
            raise BusinessError("role.retired", "a retired role's permissions are not changed")
        wanted = set(data.keys)
        unknown = sorted(k for k in wanted if k not in self.definitions)
        if unknown:
            raise BusinessError("role.permission_unknown", f"not a permission: {', '.join(unknown)}",
                                {"keys": unknown}, status_code=422)
        self.audit_reason("set role permissions")
        live = (await self.s.execute(select(RolePermission).where(
            RolePermission.role_ref == role_id, RolePermission.revoked_at.is_(None)))).scalars().all()
        held = {r.permission_key: r for r in live}
        missing = await self._not_held(wanted - set(held))
        if missing:
            raise BusinessError("role.permission_escalation",
                                f"you cannot give a permission you do not hold: {', '.join(missing)}",
                                {"keys": missing}, status_code=403)
        for key, row in held.items():
            if key not in wanted:
                self._revoke(row)
        self.s.add_all(RolePermission(role_ref=role_id, permission_key=k) for k in sorted(wanted - set(held)))
        await self.s.flush()
        return await self.role_permissions(role_id)

    # ── a person's roles ────────────────────────────────────────────────────
    async def _user_roles(self, user_id: int) -> UserRoles:
        await self._get(User, user_id)
        rows = (await self.s.execute(
            select(UserRole, Role).join(Role, Role.id == UserRole.role_ref).where(UserRole.user_ref == user_id)
            .order_by(UserRole.created_at.desc(), UserRole.id.desc()))).all()
        out = [UserRoleGrant(role_id=role.id, role_key=role.key, role_label=role.label, role_active=role.active,
                             **_grant(ur)) for ur, role in rows]
        return UserRoles(user_id=user_id, live=[g for g in out if g.revoked_at is None], history=out)

    @requires(USERS_READ)
    async def user_roles(self, user_id: int) -> UserRoles:
        return await self._user_roles(user_id)

    @requires(USERS_ROLES)
    async def grant_role(self, user_id: int, data: GrantRole) -> UserRoles:
        user = await self._get(User, user_id, lock=True)  # one change of a person's roles at a time
        self._not_own(user)
        role = await self._get(Role, data.role_id)
        if not role.active:
            raise BusinessError("role.retired", "a retired role is not granted")
        await self._holds_role(role)
        live = await self.s.scalar(select(func.count()).select_from(UserRole).where(
            UserRole.user_ref == user_id, UserRole.role_ref == role.id, UserRole.revoked_at.is_(None)))
        if live:
            raise BusinessError("user_role.held", "this person already holds this role")
        self.audit_reason("grant role")
        self.s.add(UserRole(user_ref=user_id, role_ref=role.id))
        await self.s.flush()
        return await self._user_roles(user_id)

    @requires(USERS_ROLES)
    async def revoke_role(self, user_id: int, grant_id: int) -> UserRoles:
        user = await self._get(User, user_id, lock=True)
        self._not_own(user)
        row = await self._get(UserRole, grant_id, lock=True)
        if row.user_ref != user_id:
            raise NotFound("UserRole", grant_id)
        if row.revoked_at is not None:
            raise BusinessError("user_role.revoked", "this grant is already revoked")
        await self._holds_role(await self._get(Role, row.role_ref))
        self.audit_reason("revoke role")
        self._revoke(row)
        await self.s.flush()
        return await self._user_roles(user_id)

    # ── the definitions ─────────────────────────────────────────────────────
    @requires(ROLES_READ)
    async def definitions_tree(self) -> list[dict[str, Any]]:
        """The modules' permission definitions as groups of trees (what a role's permission picker shows)."""
        defs = sorted(self.definitions, key=lambda d: (d.sort, d.key))
        nodes = {d.key: {"key": d.key, "label": d.label, "parent": d.parent, "requires_feature": d.requires_feature,
                         "children": []} for d in defs}
        groups: dict[str, list[dict[str, Any]]] = {name: [] for name in self.definitions.ctx.groups}
        for d in defs:
            (nodes[d.parent]["children"] if d.parent else groups[d.group]).append(nodes[d.key])
        return [{"name": n, "label": self.definitions.ctx.groups[n], "permissions": groups[n]} for n in groups]
