"""The identity module's own permission keys: who may see and change users, roles and grants. Nothing here is special:
the same gate (definitions + grants in the database) as any module's keys, no built-in administrator."""
from __future__ import annotations

from uniops_base.features import FeatureDefinition
from uniops_base.permissions import PermissionDefinitionProvider

USERS_READ = "identity.users.read"
USERS_MANAGE = "identity.users.manage"
USERS_ROLES = "identity.users.roles"
USERS_PERMISSIONS = "identity.users.permissions"
USERS_IMPERSONATE = "identity.users.impersonate"
USERS_SIGN_IN = "identity.users.sign_in"
USERS_SESSIONS = "identity.users.sessions"
ROLES_READ = "identity.roles.read"
ROLES_MANAGE = "identity.roles.manage"
ORG_UNITS_READ = "identity.org_units.read"
ORG_UNITS_MANAGE = "identity.org_units.manage"
ORG_UNITS_MEMBERS = "identity.org_units.members"
DATA_RULES_READ = "identity.data_rules.read"
DATA_RULES_MANAGE = "identity.data_rules.manage"

# Login-as is off unless the server's environment turns it on (env ceiling; a stored value can only turn it off). Off,
# identity.users.impersonate counts for nobody and is not in the permission tree.
IMPERSONATION = FeatureDefinition("IDENTITY_IMPERSONATION", "Login-as",
                                  "An administrator may act as a weaker person for 30 minutes, with a reason.",
                                  default=False, env_is_ceiling=True)


class IdentityPermissions(PermissionDefinitionProvider):
    def define(self, ctx):
        g = ctx.group("identity", "Users and roles")
        users = g.add(USERS_READ, "View users and their roles", sort=1)
        users.child(USERS_MANAGE, "Add, change and deactivate users", sort=2)
        users.child(USERS_ROLES, "Grant and revoke a person's roles", sort=3)
        users.child(USERS_PERMISSIONS, "Grant and revoke a person's own permissions", sort=4)
        users.child(USERS_IMPERSONATE, "Log in as a person who holds no key you lack (Login-as)", sort=5,
                    requires_feature=IMPERSONATION.name)
        # P1.3 slice 4: one key per action
        users.child(USERS_SIGN_IN, "View, link and unlink a person's sign-in accounts (provider and subject)",
                    sort=5)
        users.child(USERS_SESSIONS, "View a person's sign-in sessions and sign them out everywhere", sort=5)
        roles = g.add(ROLES_READ, "View roles, their permissions and the permission list", sort=5)
        roles.child(ROLES_MANAGE, "Create, rename and retire roles; set their permissions and the Default flag", sort=6)
        units = g.add(ORG_UNITS_READ, "View organization units, their members and roles", sort=7)
        units.child(ORG_UNITS_MANAGE, "Add, rename, move and archive organization units; assign their roles", sort=8)
        units.child(ORG_UNITS_MEMBERS, "Add and remove the members of organization units", sort=9)
        rules = roles.child(DATA_RULES_READ, "View data access (which rows a role or a unit gives) and preview it",
                            sort=10)
        rules.child(DATA_RULES_MANAGE, "Change data access of roles and units you could give yourself", sort=11)
