"""The base's identity (phase 1): users, roles, grants with history, and the gate that reads them.

An application adds the module and wires the gate:

    from uniops_base import identity

    app = BaseApp(..., modules=[identity.MODULE, *mine], actor=<sign-in>, grants=identity.grants,
                  roles=identity.role_names)

and creates `identity.IdentityBase.metadata` beside its own tables. The sign-in (the demo's picker today, OIDC in
P1.3: `identity.sign_in.OidcSignIn`, its sessions and its `/auth/*` routes) resolves the request to a person with `principal_by_login` / `principal_by_id`, per request. Login-as
(slice 4) is the module's actor resolver: the session named in `X-Impersonation`, re-checked per request
(identity/impersonation.py); it exists only where the environment sets IDENTITY_IMPERSONATION=1. Data access (P1.2) is
the module's data filter policy: the rules of roles and units, read per unit of work (identity/data_rules.py).
"""
from uniops_base.app import ModuleDef
from uniops_base.identity.access import (grants, held_keys, key_sources, principal_by_id, principal_by_login,
                                         role_names)
from uniops_base.identity.directory import IdentityDirectory
from uniops_base.identity.data_rules import POLICY_INSTANCE, DataRuleService, opt_in, prepare_rules
from uniops_base.identity.field_access import prepare_fields
from uniops_base.identity.impersonation import impersonation_resolver
from uniops_base.identity.models import (
    DataRule,
    DataRuleOptIn,
    FieldAccessLevel,
    IdentityBase,
    Impersonation,
    OrgUnit,
    OrgUnitMember,
    OrgUnitRole,
    Role,
    RolePermission,
    User,
    UserPermission,
    UserRole,
)
from uniops_base.identity.migrations import CHAIN
from uniops_base.identity.permissions import IMPERSONATION, IdentityPermissions
from uniops_base.identity.role_access import RoleAccessService
from uniops_base.identity.role_people import role_people_router
from uniops_base.identity.routes import (data_rules_router, identity_router, impersonation_router, org_units_router,
                                         role_access_router)
from uniops_base.identity.services import GrantService, RoleService, UserService
from uniops_base.identity.sign_in_admin import SignInAdminService, sign_in_admin_router
from uniops_base.identity.move_from_uniops import move_router


def prepare_identity(app):
    """What the data filter reads for a person, once per unit of work: their data rules (P1.2) and field plans
    (P1.4)."""
    rules, fields = prepare_rules(app), prepare_fields(app)

    async def prepare(uow) -> None:
        await rules(uow)
        await fields(uow)
    return prepare


MODULE = ModuleDef(name="identity", services=(UserService, RoleService),
                   app_routers=(identity_router, org_units_router, impersonation_router, data_rules_router,
                                role_access_router, sign_in_admin_router, role_people_router, move_router),
                   permissions=IdentityPermissions(), features=(IMPERSONATION,),
                   actor_resolvers=(impersonation_resolver,),
                   scope_policy=POLICY_INSTANCE, scope_prepare=prepare_identity, tables=IdentityBase.metadata,
                   chains=(CHAIN,), directory=IdentityDirectory())

__all__ = ["IMPERSONATION", "MODULE", "DataRule", "DataRuleOptIn", "DataRuleService", "FieldAccessLevel",
           "GrantService", "IdentityBase",
           "Impersonation", "OrgUnit", "OrgUnitMember",
           "OrgUnitRole", "Role", "RoleAccessService", "RolePermission", "RoleService", "SignInAdminService",
           "User", "UserRole",
           "UserPermission",
           "UserService", "grants", "held_keys", "key_sources", "opt_in", "principal_by_id", "principal_by_login",
           "role_names"]
