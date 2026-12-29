"""Users, roles and grants: the screens' operations. Each checks its own key first (the one gate: module definitions +
grants in the database).

Grants are retire-only: `change_role_permissions`, `change_user_permissions` and `grant_role` add rows, a revoke
stamps one; nothing is updated
otherwise or deleted, so a role's or a person's history is the rows themselves.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from sqlalchemy import func, select

from uniops_base.actors import Actor
from uniops_base.authorization import may, requires
from uniops_base.clock import utc_now
from uniops_base.errors import BusinessError, NotFound
from uniops_base.identity.access import granted_keys, key_sources, live_role_keys, not_held
from uniops_base.data_rules import MANAGER_VARIABLES, tree_named, unit_attributes
from uniops_base.identity.data_rules import check_login_as_rows, check_rows, check_variable_rows
from uniops_base.identity.field_access import check_fields, check_login_as_fields
from uniops_base.identity.lockout import guarded_held, holdable, lacks, still_managed
from uniops_base.identity.org_units import (actor_is_in_subtree, ancestor_ids, check_holds, membership_keys, roles_of,
                                            self_refused)
from uniops_base.identity.models import (
    OrgUnit,
    OrgUnitAttribute,
    OrgUnitManager,
    OrgUnitMember,
    OrgUnitRole,
    Role,
    RolePermission,
    User,
    UserPermission,
    UserRole,
)
from uniops_base.identity.permissions import (
    ORG_UNITS_MANAGE,
    ORG_UNITS_MEMBERS,
    ORG_UNITS_READ,
    ROLES_MANAGE,
    ROLES_READ,
    USERS_MANAGE,
    USERS_PERMISSIONS,
    USERS_READ,
    USERS_ROLES,
)
from uniops_base.identity.schemas import (
    AddMember,
    ChangePermissions,
    GrantRole,
    InheritedRole,
    JoinOrgUnit,
    KeySource,
    OrgUnitMemberGrant,
    OrgUnitMembers,
    OrgUnitRoleGrant,
    OrgUnitRoles,
    PermissionGrant,
    RoleCreate,
    RolePermissions,
    RoleRead,
    RoleUpdate,
    RoleZone,
    SetManager,
    UnitAttributeValue,
    UserCreate,
    UserKey,
    UserPermissions,
    UserRead,
    UserRoleGrant,
    UserOrgUnits,
    UserRoles,
    UserUpdate,
)
from uniops_base.network import RequestNetwork
from uniops_base.permissions import PermissionDefinitions
from uniops_base.repository import Repository
from uniops_base.resource import Resource
from uniops_base.services import CrudService, Service
from uniops_base.views import Preset


def _app_definitions(uow: Any) -> tuple[PermissionDefinitions | None, Callable[[str], bool]]:
    """The application's definitions and features, for the CRUD services (built with the unit of work only): the
    unit's checker is the application's `check_permission`."""
    app = getattr(getattr(uow, "permissions", None), "__self__", None)
    definitions, feature_on = getattr(app, "permissions", None), getattr(app, "feature_on", None)
    if isinstance(definitions, PermissionDefinitions) and callable(feature_on):
        return definitions, feature_on
    return None, lambda _name: True


_ACTIVE = Preset("active", "Active", {"filters": [{"field": "active", "op": "eq", "value": "true"}]})


async def told(service: Any, action: str, whom: User | None = None, **what: Any) -> None:
    """#14: a security event beside the audit rows a change of access writes: who (and, during a Login-as, the real
    person), whom, what, and why (the change's audit reason). Sent once the change is committed (#14a): a later
    refusal in the same request, or an undone savepoint, undoes the rows and drops the event with them."""
    from uniops_base.security import event_of, login_as, send
    from uniops_base.uow import after_committed
    actor = service.uow.actor
    whom_ = {"target_user_id": str(whom.user_id), "target_name": whom.display_name} if whom is not None else {}
    e = event_of(action, user_id=actor.user_id, user_name=actor.name, reason=service.s.info.get("audit_reason"),
                 **login_as(actor), **whom_, **what)
    after_committed(service.s, lambda: send(e))


def role_named(role: Any) -> dict[str, Any]:
    """A role in an event: its key (the details) and its label (the sentence)."""
    return {"role_key": role.key, "role_label": role.label}


def owner_named(kind: str, owner: Any) -> dict[str, Any]:
    """#14b: whose access a data-access or field-level event is about: a role (its key and label) or a unit (its
    code)."""
    return role_named(owner) if kind == "role" else {"org_unit": owner.code}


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
    unique_constraints = {"identity_users_login_key": ("user.login_taken", "login"),
                          "uq_identity_users_email": ("user.email_taken", "email")}  # #12: any case

    _leaving: User | None = None
    _returning: User | None = None

    def _not_yourself(self, entity: User) -> None:
        if entity.user_id == self.actor.user_id:
            raise BusinessError("user.deactivate_self", "you cannot deactivate yourself")

    async def _signed_out(self, entity: User) -> None:
        """P1.3: a deactivated person's sign-in sessions are revoked and every Login-as by or of them ends, in this
        transaction (the session lookup refuses them anyway; this ends what they left open)."""
        from uniops_base.identity.impersonation import end_login_as_of
        from uniops_base.identity.sign_in import revoke_sessions
        await revoke_sessions(self.s, entity.user_id, "user_deactivated", by=self.uow.actor,
                              target_name=entity.display_name)
        await end_login_as_of(self.s, entity.user_id, "user_deactivated")

    async def _holds_person(self, entity: User, code: str, verb: str) -> None:
        """Deactivating or reactivating someone else needs every identity key they could hold (a defined
        `identity.*` key, from any zone, active or not): a lesser administrator neither locks out a stronger one nor
        brings one back. Only the identity keys count (lockout and takeover need them): someone leaving with a key
        nobody else holds (an auditor's) can still be deactivated; a dead key counts for nobody."""
        if entity.user_id == self.actor.user_id:
            return
        definitions, feature_on = _app_definitions(self.uow)
        keys = [k for k in holdable(await granted_keys(self.s, entity.user_id), definitions, feature_on)
                if k.startswith("identity.")]
        missing = await lacks(self.uow, keys)
        if missing:
            raise BusinessError(code, f"this person holds identity permissions you do not hold: you cannot {verb} "
                                f"them: {', '.join(missing)}", {"keys": missing}, status_code=403)

    async def before_update(self, entity: User, changes: dict[str, Any]) -> None:
        if "email" in changes and (changes["email"] or None) != (entity.email or None):
            await self._email_changes(entity, changes["email"])
        if changes.get("active") is False:
            self._not_yourself(entity)
            await self._holds_person(entity, "user.deactivate_escalation", "deactivate")
            self._leaving = entity  # signed out once the change is known to keep someone who manages access
        elif changes.get("active") is True and not entity.active:
            await self._holds_person(entity, "user.reactivate_escalation", "reactivate")
            self._returning = entity

    async def update(self, id: int, data: UserUpdate, version: int | None = None) -> UserRead:
        self._leaving = self._returning = None
        before = await guarded_held(self.s)
        out = await super().update(id, data, version)
        await still_managed(self.s, before)
        if self._leaving is not None:
            await self._signed_out(self._leaving)
            await told(self, "user_deactivated", self._leaving)
        if self._returning is not None:
            await told(self, "user_reactivated", self._returning)
        return out

    async def _email_changes(self, entity: User, new: str | None) -> None:
        """The e-mail address is where "Forgot password?" and the e-mailed code go: changing someone else's is
        refused when they hold a key you lack from any zone, active or not (`user.email_escalation`: you would sign in
        as them), or when they see rows or fields you do not
        (`impersonation.data_escalation` / `impersonation.field_escalation`, as Login-as). Then whatever was
        pending under the old one ends (links, codes, "choose a new password": the provider's hook), with a security
        event in words. (Login-as changes nothing in users: refused before here.)"""
        from uniops_base.security import emit
        from uniops_base.identity.sign_in import email_changed, recovery_changed
        actor = self.uow.actor
        if entity.user_id != actor.user_id:
            stronger = await granted_keys(self.s, entity.user_id) - await granted_keys(self.s, actor.user_id)
            if stronger:
                raise BusinessError("user.email_escalation",
                                    "this person holds permissions you do not hold: you cannot change their e-mail "
                                    "address", {"keys": sorted(stronger)}, status_code=403)
            # and no rows or fields past your own, as Login-as and linking an account (security read 2026-12-23): the
            # person as they could sign in, from every zone a role counts in
            zones = frozenset(z for z in (await self.s.scalars(select(Role.zone).where(Role.zone.is_not(None))
                                                               .distinct())).all())
            target = Actor(entity.user_id, entity.display_name, role=entity.login, network=RequestNetwork(None, zones))
            await check_login_as_rows(self.s, target)
            await check_login_as_fields(self.s, target)
        await recovery_changed(self.s, entity.user_id)
        # the OLD address is told (the provider's mail, once the change is committed): if it was not the person, they
        # hear of it where they still read
        await email_changed(self.s, entity.user_id, entity.email,
                            None if entity.user_id == actor.user_id else actor.name, removed=not new)
        if entity.user_id == actor.user_id:
            await emit("user_email_changed", user_id=actor.user_id, user_name=actor.name)
        else:
            await emit("user_email_changed", user_id=actor.user_id, user_name=actor.name,
                         target_name=entity.display_name, target_user_id=str(entity.user_id))

    async def deactivate(self, id: int) -> UserRead:
        await self._authorize(self.write_permission)
        entity = await self.repo.get(id)
        self._not_yourself(entity)
        await self._holds_person(entity, "user.deactivate_escalation", "deactivate")
        before = await guarded_held(self.s)
        out = await super().deactivate(id)
        await still_managed(self.s, before)
        await self._signed_out(entity)
        await told(self, "user_deactivated", entity)
        return out

    async def create(self, data: UserCreate) -> UserRead:
        """A new person, with every active default role (R6). The grants are the creator's write, kept with the reason
        "default role"; no escalation check applies: making a role default already needed every key it holds (R5)."""
        created = await super().create(data)
        defaults = (await self.s.execute(select(Role.id).where(Role.is_default, Role.active)
                                         .order_by(Role.id))).scalars().all()
        if defaults:
            self.audit_reason("default role")
            self.s.add_all(UserRole(user_ref=created.id, role_ref=rid) for rid in defaults)
            await self.s.flush()
        return created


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
        if changes.get("is_default") is True and not entity.is_default:
            # R5: every new user gets a default role, so making one default gives its keys away: hold them all
            missing = await not_held(self.uow, await live_role_keys(self.s, entity.id))
            if missing:
                raise BusinessError("role.default_escalation",
                                    f"you do not hold every permission of this role: {', '.join(missing)}",
                                    {"keys": missing}, status_code=403)
        if changes.get("is_default") is not None and changes["is_default"] != entity.is_default:
            # every new person gets a default role: switching it gives (or stops giving) its keys (sent after commit)
            await told(self, "role_default_changed", **role_named(entity), is_default=changes["is_default"])

    async def deactivate(self, id: int) -> RoleRead:
        await self._authorize(self.write_permission)
        role = await self.repo.get(id)
        if role.system:
            raise BusinessError("role.system", "a system role is never retired")
        if not role.active:
            raise BusinessError("role.retired", "this role is already retired")
        # retiring takes the role from everyone holding it: as revoking it (R2), every key it gives (a dead one gives
        # nothing) must be held
        definitions, feature_on = _app_definitions(self.uow)
        missing = await lacks(self.uow, holdable(await live_role_keys(self.s, role.id), definitions, feature_on))
        if missing:
            raise BusinessError("role.retire_escalation",
                                f"you do not hold every permission of this role: {', '.join(missing)}",
                                {"keys": missing}, status_code=403)
        before = await guarded_held(self.s)
        if role.is_default:
            role.is_default = False  # a retired role is never default (flushed now: deactivate reads the row again)
            await self.s.flush()
        out = await super().deactivate(id)
        await still_managed(self.s, before)
        await told(self, "role_retired", **role_named(role))
        return out


def _grant(row: Any) -> dict[str, Any]:
    return {"id": row.id, "granted_at": row.created_at, "granted_by_name": row.created_by_name,
            "revoked_at": row.revoked_at, "revoked_by_name": row.revoked_by_name}


class GrantService(Service):
    """A role's permissions and a person's roles. Reading needs the read key of the role or the user list; changing
    needs `identity.roles.manage` (a role's keys) or `identity.users.roles` (a person's roles), and on top of that
    nobody gives away what they do not hold themselves:
    - nobody grants or revokes their own roles (`user_role.self`);
    - granting or revoking a role needs every live key of that role (`user_role.escalation`);
    - a key added to a role or taken from it must be held (`role.permission_escalation`): taking one away removes
      it from everyone holding the role, as a revoke does — except a dead key (no module defines it, or its feature
      is off), which gives nothing and is taken away freely;
    - nothing leaves nobody active who can manage roles or give people roles (lockout.py, `identity.last_holder`).
    "Held" is the real gate's answer (`authorization.may` → the unit of work's checker: parent chain, features, an
    unknown key denied), never a second calculation. This fails closed: a role with a live key nobody holds (no module
    defines it any more, or its feature is off) cannot be granted or revoked by anyone — remove that key from the role
    first (a dead key is taken away without holding it), then revoke."""

    def __init__(self, uow: Any, definitions: PermissionDefinitions,
                 feature_on: Callable[[str], bool] = lambda _name: True,
                 zone_names: Iterable[str] = ()) -> None:
        super().__init__(uow)
        self.definitions = definitions
        self.feature_on = feature_on
        self.zone_names = frozenset(zone_names)  # the configured network zones (a role may name one)

    async def _get(self, model: type, id: int, *, lock: bool = False) -> Any:
        q = select(model).where(model.id == id)
        if lock:
            q = q.with_for_update().execution_options(populate_existing=True)
        row = (await self.s.execute(q)).scalar_one_or_none()
        if row is None:
            raise NotFound(model.__name__, id)
        return row

    async def _not_held(self, keys: Iterable[str]) -> list[str]:
        return await not_held(self.uow, keys)

    async def _live_keys(self, role_id: int) -> list[str]:
        return await live_role_keys(self.s, role_id)

    def _delta(self, data: ChangePermissions, code: str) -> tuple[set[str], set[str]]:
        add, remove = set(data.add), set(data.remove)
        both = sorted(add & remove)
        if both:
            raise BusinessError("permission.add_and_remove", f"both added and removed: {', '.join(both)}",
                                {"keys": both}, status_code=422)
        unknown = sorted(k for k in add if k not in self.definitions)
        if unknown:
            raise BusinessError(code, f"not a permission: {', '.join(unknown)}", {"keys": unknown}, status_code=422)
        return add, remove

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
        return RolePermissions(role_id=role.id, role_active=role.active, role_zone=role.zone,
                               keys=sorted(r.permission_key for r in rows if r.revoked_at is None), history=history)

    @requires(ROLES_MANAGE)
    async def change_role_permissions(self, role_id: int, data: ChangePermissions) -> RolePermissions:
        """Grant the keys in `add` and revoke those in `remove`; every other key is untouched (its grant keeps who
        gave it and when). An unknown key added is refused; a key added or taken away must be held by the actor (R3,
        and R4 for a removal) — a dead key taken away needs nothing."""
        role = await self._get(Role, role_id, lock=True)  # one change of a role's keys at a time
        if not role.active:
            raise BusinessError("role.retired", "a retired role's permissions are not changed")
        add, remove = self._delta(data, "role.permission_unknown")
        live = {r.permission_key: r for r in (await self.s.execute(select(RolePermission).where(
            RolePermission.role_ref == role_id, RolePermission.revoked_at.is_(None)))).scalars().all()}
        missing = await self._not_held(add - set(live))
        if missing:
            raise BusinessError("role.permission_escalation",
                                f"you cannot give a permission you do not hold: {', '.join(missing)}",
                                {"keys": missing}, status_code=403)
        removing = remove & set(live)
        missing = await lacks(self.uow, holdable(removing, self.definitions, self.feature_on))
        if missing:
            raise BusinessError("role.permission_escalation",
                                f"you cannot take away a permission you do not hold: {', '.join(missing)}",
                                {"keys": missing}, status_code=403)
        before = await guarded_held(self.s)
        self.audit_reason("change role permissions")
        for key in removing:
            self._revoke(live[key])
        self.s.add_all(RolePermission(role_ref=role_id, permission_key=k) for k in sorted(add - set(live)))
        await still_managed(self.s, before)
        if add - set(live) or removing:
            await told(self, "role_permissions_changed", **role_named(role), added=sorted(add - set(live)),
                       removed=sorted(removing))
        return await self.role_permissions(role_id)

    @requires(ROLES_MANAGE)
    async def change_role_zone(self, role_id: int, data: RoleZone) -> RoleRead:
        """Where the role's keys count from (None: anywhere). R14: either way it needs every live key of the role —
        widening gives the keys to more places, narrowing takes them from the people holding it (as a revoke does)."""
        role = await self._get(Role, role_id, lock=True)
        if not role.active:
            raise BusinessError("role.retired", "a retired role is not changed")
        if data.zone is not None and data.zone not in self.zone_names:
            raise BusinessError("role.zone_unknown", f"not a configured network zone: {data.zone}",
                                {"zone": data.zone, "zones": sorted(self.zone_names)}, status_code=422)
        if data.zone == role.zone:
            return RoleRead.model_validate(role)
        missing = await self._not_held(await self._live_keys(role_id))
        if missing:
            raise BusinessError("role.zone_escalation",
                                f"you do not hold every permission of this role: {', '.join(missing)}",
                                {"keys": missing}, status_code=403)
        self.audit_reason("change role zone")
        await told(self, "role_zone_changed", **role_named(role), zone_from=role.zone, zone_to=data.zone)
        role.zone = data.zone
        await self.s.flush()
        await self.s.refresh(role)
        return RoleRead.model_validate(role)

    # ── a person's own permissions (P1.1b) ──────────────────────────────────
    async def _user_permissions(self, user: User) -> UserPermissions:
        rows = (await self.s.execute(
            select(UserPermission).where(UserPermission.user_ref == user.id)
            .order_by(UserPermission.created_at.desc(), UserPermission.id.desc()))).scalars().all()
        by_key: dict[str, UserKey] = {}
        for src in await key_sources(self.s, user.user_id):
            d = self.definitions.get(src.key)
            k = by_key.setdefault(src.key, UserKey(key=src.key, label=d.label if d else None, direct_grant_id=None,
                                                   sources=[]))
            if src.kind == "direct":
                k.direct_grant_id = src.grant_id
            k.sources.append(KeySource(kind=src.kind, role_id=src.role_id, role_label=src.role_label,
                                       role_zone=src.role_zone, org_unit_id=src.org_unit_id,
                                       org_unit_name=src.org_unit_name))
        history = []
        for r in rows:
            d = self.definitions.get(r.permission_key)
            history.append(PermissionGrant(key=r.permission_key, label=d.label if d else None, **_grant(r)))
        return UserPermissions(user_id=user.id, user_active=user.active,
                               keys=[by_key[k] for k in sorted(by_key)], history=history)

    @requires(USERS_READ)
    async def user_permissions(self, user_id: int) -> UserPermissions:
        """Every key a live source gives the person, with its sources (direct, which roles), and the direct grants'
        history. A deactivated person holds nothing, so shows none."""
        return await self._user_permissions(await self._get(User, user_id))

    async def _live_direct(self, user_id: int) -> dict[str, UserPermission]:
        return {r.permission_key: r for r in (await self.s.execute(select(UserPermission).where(
            UserPermission.user_ref == user_id, UserPermission.revoked_at.is_(None)))).scalars().all()}

    def _not_own_permissions(self, user: User) -> None:
        if user.user_id == self.actor.user_id:
            raise BusinessError("user_permission.self", "you cannot change your own permissions", status_code=403)

    async def _holds_all(self, keys: Iterable[str]) -> None:
        missing = await self._not_held(keys)
        if missing:
            raise BusinessError("user_permission.escalation",
                                f"you do not hold these permissions: {', '.join(missing)}",
                                {"keys": missing}, status_code=403)

    @requires(USERS_PERMISSIONS)
    async def change_user_permissions(self, user_id: int, data: ChangePermissions) -> UserPermissions:
        """Grant and revoke a person's own keys. Never your own (R1); every key granted or revoked must be held by the
        actor (R4: revoking targets one person, as revoking a role does, so a lesser admin cannot strip a stronger
        one)."""
        user = await self._get(User, user_id, lock=True)  # one change of a person's grants at a time
        self._not_own_permissions(user)
        add, remove = self._delta(data, "user_permission.unknown")
        live = await self._live_direct(user_id)
        adding, revoking = add - set(live), remove & set(live)
        await self._holds_all(adding | revoking)
        before = await guarded_held(self.s)
        self.audit_reason("change user permissions")
        for key in revoking:
            self._revoke(live[key])
        self.s.add_all(UserPermission(user_ref=user_id, permission_key=k) for k in sorted(adding))
        await still_managed(self.s, before)
        if adding or revoking:
            await told(self, "user_permissions_changed", user, added=sorted(adding), removed=sorted(revoking))
        return await self._user_permissions(user)

    @requires(USERS_PERMISSIONS)
    async def reset_user_permissions(self, user_id: int) -> UserPermissions:
        """Back to what the roles give: every live direct grant is revoked (each must be held, R4)."""
        user = await self._get(User, user_id, lock=True)
        self._not_own_permissions(user)
        live = await self._live_direct(user_id)
        await self._holds_all(live)
        before = await guarded_held(self.s)
        self.audit_reason("reset user permissions")
        for row in live.values():
            self._revoke(row)
        await still_managed(self.s, before)
        if live:
            await told(self, "user_permissions_changed", user, added=[], removed=sorted(live))
        return await self._user_permissions(user)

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
        await check_fields(self.s, roles=[role.id], code="user_role.field_escalation", what="this role")  # P1.4 §6
        await check_rows(self.s, roles=[role.id], code="user_role.data_escalation", what="this role")  # §8.4
        live = await self.s.scalar(select(func.count()).select_from(UserRole).where(
            UserRole.user_ref == user_id, UserRole.role_ref == role.id, UserRole.revoked_at.is_(None)))
        if live:
            raise BusinessError("user_role.held", "this person already holds this role")
        self.audit_reason("grant role")
        self.s.add(UserRole(user_ref=user_id, role_ref=role.id))
        await self.s.flush()
        await told(self, "user_role_granted", user, **role_named(role))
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
        before = await guarded_held(self.s)
        self.audit_reason("revoke role")
        self._revoke(row)
        await still_managed(self.s, before)
        await told(self, "user_role_revoked", user, **role_named(await self._get(Role, row.role_ref)))
        return await self._user_roles(user_id)

    # ── organization units: members and roles (P1.1b slice 3; the rules: org_units.py) ─────────
    async def _paths(self, units: Iterable[OrgUnit]) -> dict[int, str]:
        ids = {i for u in units for i in ancestor_ids(u)}
        names = dict((await self.s.execute(select(OrgUnit.id, OrgUnit.name).where(OrgUnit.id.in_(ids)))).all()) \
            if ids else {}
        return {u.id: " › ".join(names.get(i, "…") for i in ancestor_ids(u)) for u in units}

    async def _members(self, where: Any) -> list[OrgUnitMemberGrant]:
        rows = (await self.s.execute(
            select(OrgUnitMember, OrgUnit, User).join(OrgUnit, OrgUnit.id == OrgUnitMember.org_unit_ref)
            .join(User, User.id == OrgUnitMember.user_ref).where(where)
            .order_by(OrgUnitMember.created_at.desc(), OrgUnitMember.id.desc()))).all()
        paths = await self._paths([u for _, u, _ in rows])
        managers = await self._managers({(m.org_unit_ref, m.user_ref) for m, _, _ in rows})
        return [OrgUnitMemberGrant(org_unit_id=u.id, org_unit_code=u.code, org_unit_name=u.name,
                                   org_unit_path=paths[u.id], org_unit_active=u.active, user_id=p.id,
                                   user_login=p.login, user_name=p.display_name, user_active=p.active,
                                   manager=m.revoked_at is None and (u.id, p.id) in managers, **_grant(m))
                for m, u, p in rows]

    async def _managers(self, pairs: set[tuple[int, int]]) -> set[tuple[int, int]]:
        """Which (unit, person) pairs have a live Manager grant (P1.2 §5.4)."""
        if not pairs:
            return set()
        units, people = {u for u, _ in pairs}, {p for _, p in pairs}
        rows = (await self.s.execute(select(OrgUnitManager.org_unit_ref, OrgUnitManager.user_ref).where(
            OrgUnitManager.org_unit_ref.in_(units), OrgUnitManager.user_ref.in_(people),
            OrgUnitManager.revoked_at.is_(None)))).all()
        return {(u, p) for u, p in rows} & pairs

    async def _unit_members(self, unit: OrgUnit) -> OrgUnitMembers:
        out = await self._members(OrgUnitMember.org_unit_ref == unit.id)
        return OrgUnitMembers(org_unit_id=unit.id, org_unit_active=unit.active,
                              live=[g for g in out if g.revoked_at is None], history=out)

    async def _user_units(self, user_id: int) -> UserOrgUnits:
        out = await self._members(OrgUnitMember.user_ref == user_id)
        return UserOrgUnits(user_id=user_id, live=[g for g in out if g.revoked_at is None], history=out)

    @requires(ORG_UNITS_READ)
    async def org_unit_members(self, unit_id: int) -> OrgUnitMembers:
        return await self._unit_members(await self._get(OrgUnit, unit_id))

    @requires(USERS_READ)
    async def user_org_units(self, user_id: int) -> UserOrgUnits:
        await self._get(User, user_id)
        return await self._user_units(user_id)

    def _not_own_units(self, user: User) -> None:
        if user.user_id == self.actor.user_id:
            raise self_refused()

    async def _holds_membership(self, unit: OrgUnit) -> None:
        await check_holds(self, await membership_keys(self.s, unit), "org_unit_member.escalation",
                          "a member holds every role of this unit and of the units above it")

    async def _add_member(self, unit_id: int, user_id: int) -> None:
        user = await self._get(User, user_id, lock=True)  # one change of a person's units at a time
        self._not_own_units(user)
        unit = await self._get(OrgUnit, unit_id)
        if not unit.active:
            raise BusinessError("org_unit.archived", "an archived unit takes no members")
        live = await self.s.scalar(select(func.count()).select_from(OrgUnitMember).where(
            OrgUnitMember.org_unit_ref == unit_id, OrgUnitMember.user_ref == user_id,
            OrgUnitMember.revoked_at.is_(None)))
        if live:
            raise BusinessError("org_unit_member.held", "this person is already in this unit")
        await self._holds_membership(unit)  # R8
        above = ancestor_ids(unit)  # what membership gives: the roles of the unit and above, and their units' rows
        await check_fields(self.s, roles=await roles_of(self.s, above), units=above,
                           code="org_unit_member.field_escalation", what="this unit")  # P1.4 §6
        await check_rows(self.s, roles=await roles_of(self.s, above), units=above,
                         code="org_unit_member.data_escalation", what="this unit")  # §8.4
        self.audit_reason("add org unit member")
        self.s.add(OrgUnitMember(org_unit_ref=unit_id, user_ref=user_id))
        await self.s.flush()
        await told(self, "org_unit_member_added", user, org_unit=unit.code)

    async def _remove_member(self, grant_id: int, *, unit_id: int | None = None, user_id: int | None = None) -> int:
        row = await self._get(OrgUnitMember, grant_id, lock=True)
        if (unit_id is not None and row.org_unit_ref != unit_id) or (user_id is not None and row.user_ref != user_id):
            raise NotFound("OrgUnitMember", grant_id)
        self._not_own_units(await self._get(User, row.user_ref, lock=True))
        if row.revoked_at is not None:
            raise BusinessError("org_unit_member.revoked", "this membership is already ended")
        await self._holds_membership(await self._get(OrgUnit, row.org_unit_ref))  # R8
        before = await guarded_held(self.s)
        manager = (await self.s.execute(select(OrgUnitManager).where(
            OrgUnitManager.org_unit_ref == row.org_unit_ref, OrgUnitManager.user_ref == row.user_ref,
            OrgUnitManager.revoked_at.is_(None)).with_for_update())).scalar_one_or_none()
        if manager is not None:  # leaving the unit ends managing it (§5.4: a manager is a member)
            await check_variable_rows(self.s, MANAGER_VARIABLES, "org_unit_manager.escalation",
                                      "ending this manager")
            self._revoke(manager)
        self.audit_reason("remove org unit member")
        self._revoke(row)
        await still_managed(self.s, before)
        await told(self, "org_unit_member_removed", await self._get(User, row.user_ref),
                   org_unit=(await self._get(OrgUnit, row.org_unit_ref)).code)
        return row.org_unit_ref

    @requires(ORG_UNITS_MEMBERS)
    async def add_org_unit_member(self, unit_id: int, data: AddMember) -> OrgUnitMembers:
        await self._add_member(unit_id, data.user_id)
        return await self._unit_members(await self._get(OrgUnit, unit_id))

    @requires(ORG_UNITS_MEMBERS)
    async def remove_org_unit_member(self, unit_id: int, grant_id: int) -> OrgUnitMembers:
        await self._remove_member(grant_id, unit_id=unit_id)
        return await self._unit_members(await self._get(OrgUnit, unit_id))

    @requires(ORG_UNITS_MEMBERS)
    async def join_org_unit(self, user_id: int, data: JoinOrgUnit) -> UserOrgUnits:
        await self._add_member(data.org_unit_id, user_id)
        return await self._user_units(user_id)

    @requires(ORG_UNITS_MEMBERS)
    async def leave_org_unit(self, user_id: int, grant_id: int) -> UserOrgUnits:
        await self._remove_member(grant_id, user_id=user_id)
        return await self._user_units(user_id)

    @requires(ORG_UNITS_MEMBERS)
    async def set_org_unit_manager(self, unit_id: int, grant_id: int, data: SetManager) -> OrgUnitMembers:
        """A member made the unit's manager, or no longer (P1.2 §5.4). Not yourself (R1), a live member of an active
        unit only, and — since it gives rows wherever a rule says `me.managed_units` / `me.managed_people` — only by
        someone whose own cell is All on each of those (§8.5, `org_unit_manager.escalation`); ending it needs the
        same (§8.3)."""
        row = await self._get(OrgUnitMember, grant_id, lock=True)
        if row.org_unit_ref != unit_id:
            raise NotFound("OrgUnitMember", grant_id)
        self._not_own_units(await self._get(User, row.user_ref, lock=True))
        unit = await self._get(OrgUnit, unit_id)
        if row.revoked_at is not None:
            raise BusinessError("org_unit_member.revoked", "this membership is already ended")
        if data.manager and not unit.active:
            raise BusinessError("org_unit.archived", "an archived unit takes no manager")
        live = (await self.s.execute(select(OrgUnitManager).where(
            OrgUnitManager.org_unit_ref == unit_id, OrgUnitManager.user_ref == row.user_ref,
            OrgUnitManager.revoked_at.is_(None)).with_for_update())).scalar_one_or_none()
        if data.manager != (live is not None):
            await check_variable_rows(self.s, MANAGER_VARIABLES, "org_unit_manager.escalation",
                                      "a manager of this unit")
            self.audit_reason("make org unit manager" if data.manager else "end org unit manager")
            if data.manager:
                self.s.add(OrgUnitManager(org_unit_ref=unit_id, user_ref=row.user_ref))
            else:
                self._revoke(live)
            await self.s.flush()
        return await self._unit_members(unit)

    # ── a unit's attributes (P1.2 N1) ──
    @requires(ORG_UNITS_READ)
    async def unit_attribute_types(self) -> list[dict[str, Any]]:
        """The attributes the application declares (what a unit may carry), with a tree's nodes to choose from."""
        out = []
        for a in unit_attributes().values():
            out.append({"name": a.name, "label": a.label, "kind": a.kind, "tree": a.tree,
                        "variable": a.variable.name, "variable_label": a.variable.label,
                        "choices": await self._attribute_choices(a)})
        return out

    async def _attribute_choices(self, a: Any) -> list[dict[str, Any]]:
        if a.kind == "enum":
            return [{"value": c, "label": lbl} for c, lbl in a.choices]
        tree = tree_named(a.tree) if a.kind == "tree" else None
        if tree is None:
            return []
        m = tree.model  # its attributes: only the nodes the person sees (never a node they cannot, by its name)
        label = m.name if "name" in m.__table__.c else m.id
        rows = (await self.s.execute(select(m.id, label, m.depth).order_by(m.path).limit(500))).all()
        return [{"value": r[0], "label": str(r[1]), "depth": r[2]} for r in rows]

    async def _unit_attributes(self, unit: OrgUnit) -> dict[str, Any]:
        """Per declared attribute: the unit's own value, else the one it takes from the nearest unit above (and
        which); with its words, and the history of the unit's own values."""
        chain = ancestor_ids(unit)
        rows = (await self.s.execute(select(OrgUnitAttribute).where(
            OrgUnitAttribute.org_unit_ref.in_(chain)).order_by(OrgUnitAttribute.created_at.desc(),
                                                               OrgUnitAttribute.id.desc()))).scalars().all()
        names = dict((await self.s.execute(select(OrgUnit.id, OrgUnit.name).where(OrgUnit.id.in_(chain)))).all())
        values = []
        for a in unit_attributes().values():
            choices = {c["value"]: c["label"] for c in await self._attribute_choices(a)}
            live = {r.org_unit_ref: r.value for r in rows if r.name == a.name and r.revoked_at is None}
            own = live.get(unit.id)
            source = next((u for u in reversed(chain) if u in live), None)
            value = live.get(source) if source is not None else None
            values.append({"name": a.name, "label": a.label, "kind": a.kind, "value": value,
                           "value_label": None if value is None else str(choices.get(value, value)),
                           "own": own is not None,
                           "from": None if source in (None, unit.id) else {"id": source, "name": names.get(source)}})
        history = [{"name": r.name, "value": r.value, **_grant(r)} for r in rows if r.org_unit_ref == unit.id]
        return {"org_unit_id": unit.id, "org_unit_active": unit.active, "values": values, "history": history}

    @requires(ORG_UNITS_READ)
    async def org_unit_attributes(self, unit_id: int) -> dict[str, Any]:
        return await self._unit_attributes(await self._get(OrgUnit, unit_id))

    @requires(ORG_UNITS_MANAGE)
    async def set_org_unit_attribute(self, unit_id: int, name: str, data: UnitAttributeValue) -> dict[str, Any]:
        """A unit's value of a declared attribute (null: none of its own; it then takes the one above). Not on a unit
        you are in or above (R1: it changes your own rows), and — since it changes what `me.unit_attr.<name>` means for
        everyone below — only by someone whose own cell is All wherever a rule names it (§8.5,
        `org_unit_attribute.escalation`)."""
        unit = await self._get(OrgUnit, unit_id, lock=True)
        attr = unit_attributes().get(name)
        if attr is None:
            raise BusinessError("org_unit_attribute.unknown", f"{name!r} is not a unit attribute", status_code=404)
        if not unit.active:
            raise BusinessError("org_unit.archived", "an archived unit is not changed")
        if await actor_is_in_subtree(self.s, self.actor, unit):
            raise self_refused()
        value = data.value
        if value is not None:
            ok = {c["value"] for c in await self._attribute_choices(attr)} if attr.kind != "text" else None
            if attr.kind == "text":
                value = str(value).strip()
                if not value or len(value) > 255:
                    raise BusinessError("org_unit_attribute.invalid", f"{attr.label}: text of 1 to 255 characters",
                                        status_code=422)
            elif value not in ok or isinstance(value, bool):
                raise BusinessError("org_unit_attribute.invalid", f"{attr.label}: not one of its choices",
                                    status_code=422)
        live = (await self.s.execute(select(OrgUnitAttribute).where(
            OrgUnitAttribute.org_unit_ref == unit_id, OrgUnitAttribute.name == name,
            OrgUnitAttribute.revoked_at.is_(None)).with_for_update())).scalar_one_or_none()
        if (live.value if live is not None else None) != value:
            await check_variable_rows(self.s, {attr.variable.name}, "org_unit_attribute.escalation",
                                      f"this unit's {attr.label.lower()}")
            self.audit_reason(f"set org unit {name}")
            if live is not None:
                self._revoke(live)
            if value is not None:
                self.s.add(OrgUnitAttribute(org_unit_ref=unit_id, name=name, value=value))
            await self.s.flush()
        return await self._unit_attributes(unit)

    async def _unit_roles(self, unit: OrgUnit) -> OrgUnitRoles:
        rows = (await self.s.execute(
            select(OrgUnitRole, Role).join(Role, Role.id == OrgUnitRole.role_ref)
            .where(OrgUnitRole.org_unit_ref == unit.id)
            .order_by(OrgUnitRole.created_at.desc(), OrgUnitRole.id.desc()))).all()
        out = [OrgUnitRoleGrant(role_id=r.id, role_key=r.key, role_label=r.label, role_active=r.active,
                                role_zone=r.zone, **_grant(g)) for g, r in rows]
        above = ancestor_ids(unit, including_self=False)
        inherited = []
        if above:
            for u, r in (await self.s.execute(
                    select(OrgUnit, Role).join(OrgUnitRole, OrgUnitRole.org_unit_ref == OrgUnit.id)
                    .join(Role, Role.id == OrgUnitRole.role_ref)
                    .where(OrgUnit.id.in_(above), OrgUnitRole.revoked_at.is_(None), Role.active)
                    .order_by(OrgUnit.depth, Role.label))).all():
                inherited.append(InheritedRole(org_unit_id=u.id, org_unit_name=u.name, role_id=r.id,
                                               role_label=r.label, role_zone=r.zone))
        return OrgUnitRoles(org_unit_id=unit.id, org_unit_active=unit.active,
                            live=[g for g in out if g.revoked_at is None], history=out, inherited=inherited)

    @requires(ORG_UNITS_READ)
    async def org_unit_roles(self, unit_id: int) -> OrgUnitRoles:
        return await self._unit_roles(await self._get(OrgUnit, unit_id))

    async def _holds_unit_role(self, role: Role) -> None:
        await check_holds(self, await self._live_keys(role.id), "org_unit_role.escalation",
                          "a unit's role is held by every member, now and later")

    @requires(ORG_UNITS_MANAGE)
    async def add_org_unit_role(self, unit_id: int, data: GrantRole) -> OrgUnitRoles:
        unit = await self._get(OrgUnit, unit_id, lock=True)  # one change of a unit's roles at a time
        if not unit.active:
            raise BusinessError("org_unit.archived", "an archived unit is not given roles")
        role = await self._get(Role, data.role_id)
        if not role.active:
            raise BusinessError("role.retired", "a retired role is not assigned")
        live = await self.s.scalar(select(func.count()).select_from(OrgUnitRole).where(
            OrgUnitRole.org_unit_ref == unit_id, OrgUnitRole.role_ref == role.id, OrgUnitRole.revoked_at.is_(None)))
        if live:
            raise BusinessError("org_unit_role.held", "this unit already has this role")
        await self._holds_unit_role(role)  # R7
        await check_fields(self.s, roles=[role.id], code="org_unit_role.field_escalation", what="this role")
        await check_rows(self.s, roles=[role.id], code="org_unit_role.data_escalation", what="this role")  # §8.4
        self.audit_reason("assign org unit role")
        self.s.add(OrgUnitRole(org_unit_ref=unit_id, role_ref=role.id))
        await self.s.flush()
        await told(self, "org_unit_role_added", org_unit=unit.code, **role_named(role))
        return await self._unit_roles(unit)

    @requires(ORG_UNITS_MANAGE)
    async def remove_org_unit_role(self, unit_id: int, grant_id: int) -> OrgUnitRoles:
        unit = await self._get(OrgUnit, unit_id, lock=True)
        row = await self._get(OrgUnitRole, grant_id, lock=True)
        if row.org_unit_ref != unit_id:
            raise NotFound("OrgUnitRole", grant_id)
        if row.revoked_at is not None:
            raise BusinessError("org_unit_role.revoked", "this role is already removed from the unit")
        await self._holds_unit_role(await self._get(Role, row.role_ref))  # R7
        before = await guarded_held(self.s)
        self.audit_reason("remove org unit role")
        self._revoke(row)
        await still_managed(self.s, before)
        await told(self, "org_unit_role_removed", org_unit=unit.code,
                   **role_named(await self._get(Role, row.role_ref)))
        return await self._unit_roles(unit)

    @requires(ROLES_MANAGE)
    async def unheld(self) -> dict[str, Any]:
        """Keys nobody holds and roles nobody has (docs/design/permission-keys.md §4): for whoever manages roles."""
        from uniops_base.identity.upgrade import roles_nobody_has, unheld_keys
        return {"keys": await unheld_keys(self.s, self.definitions, self.feature_on),
                "roles": await roles_nobody_has(self.s)}

    @requires(ROLES_READ)
    async def read_roles_key(self) -> None:
        """Only the check: the network zone names are shown to whoever may read roles."""

    # ── the definitions ─────────────────────────────────────────────────────
    @requires(ROLES_READ)
    async def definitions_tree(self) -> list[dict[str, Any]]:
        """The modules' permission definitions as groups of trees (what the permission editor shows). A key whose
        feature is off is left out, with everything under it (it counts for nobody and cannot be given; a role's or a
        person's live grant of it is kept, R10). `held`: whether the person asking holds it — what they may give."""
        def shown(d: Any) -> bool:
            return all(c.requires_feature is None or self.feature_on(c.requires_feature)
                       for c in self.definitions.chain(d.key))
        defs = [d for d in sorted(self.definitions, key=lambda d: (d.sort, d.key)) if shown(d)]
        zoned = self.definitions.zoned()
        nodes = {d.key: {"key": d.key, "label": d.label, "parent": d.parent, "requires_feature": d.requires_feature,
                         "zones": list(zoned[d.key]) if d.key in zoned else None,
                         "included_in": [{"key": b, "label": self.definitions.get(b).label}  # type: ignore[union-attr]
                                         for b in d.included_in],
                         "held": await may(self.uow, d.key), "children": []} for d in defs}
        groups: dict[str, list[dict[str, Any]]] = {name: [] for name in self.definitions.ctx.groups}
        for d in defs:
            (nodes[d.parent]["children"] if d.parent else groups[d.group]).append(nodes[d.key])
        return [{"name": n, "label": self.definitions.ctx.groups[n], "permissions": groups[n]} for n in groups
                if groups[n]]
