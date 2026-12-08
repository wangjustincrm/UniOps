"""L4.2 access: permission definitions, roles, grants, effective permissions and ``authorize`` (CORE §4.4)."""

from .checker import EffectivePermissions, PermissionChecker
from .definitions import PLATFORM_PERMISSIONS, PLATFORM_ROLES, PermissionDef, permission_defs
from .models import Permission, Revocable, Role, RolePermission, UserRole
from .store import PermissionStore, SyncReport, provision_user

__all__ = ["EffectivePermissions", "PLATFORM_PERMISSIONS", "PLATFORM_ROLES", "Permission", "PermissionChecker",
           "PermissionDef", "PermissionStore", "Revocable", "Role", "RolePermission", "SyncReport", "UserRole",
           "permission_defs", "provision_user"]
