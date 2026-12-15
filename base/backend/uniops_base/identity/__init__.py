"""The base's identity (phase 1): users, roles, grants with history, and the gate that reads them.

An application adds the module and wires the gate:

    from uniops_base import identity

    app = BaseApp(..., modules=[identity.MODULE, *mine], actor=<sign-in>, grants=identity.grants)

and creates `identity.IdentityBase.metadata` beside its own tables. The sign-in (the demo's picker today, OIDC in
P1.3) resolves the request to a person with `principal_by_login` / `principal_by_id`, per request.
"""
from uniops_base.app import ModuleDef
from uniops_base.identity.access import grants, held_keys, key_sources, principal_by_id, principal_by_login
from uniops_base.identity.models import (
    IdentityBase,
    OrgUnit,
    OrgUnitMember,
    OrgUnitRole,
    Role,
    RolePermission,
    User,
    UserPermission,
    UserRole,
)
from uniops_base.identity.permissions import IdentityPermissions
from uniops_base.identity.routes import identity_router, org_units_router
from uniops_base.identity.services import GrantService, RoleService, UserService

MODULE = ModuleDef(name="identity", services=(UserService, RoleService),
                   app_routers=(identity_router, org_units_router),
                   permissions=IdentityPermissions())

__all__ = ["MODULE", "GrantService", "IdentityBase", "OrgUnit", "OrgUnitMember", "OrgUnitRole", "Role",
           "RolePermission", "RoleService", "User", "UserRole", "UserPermission", "UserService", "grants", "held_keys",
           "key_sources", "principal_by_id", "principal_by_login"]
