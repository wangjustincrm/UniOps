import { createResourceClient } from '@uniops/base-ui'
import { api } from '../api'

// Mirrors uniops_base/identity/schemas.py.
export interface UserRead {
  id: number
  user_id: string
  login: string
  display_name: string
  email: string | null
  active: boolean
  version: number
  created_at: string
  created_by_name: string
  updated_at: string | null
  updated_by_name: string | null
}
export interface UserCreate { login: string; display_name: string; email: string | null }
export interface UserUpdate { display_name: string; email: string | null; active: boolean }

export interface RoleRead {
  id: number
  key: string
  label: string
  description: string | null
  system: boolean
  active: boolean
  version: number
  created_at: string
  created_by_name: string
  updated_at: string | null
  updated_by_name: string | null
}
export interface RoleCreate { key: string; label: string; description: string | null }
export interface RoleUpdate { label: string; description: string | null }

/** One grant, live or revoked: who granted it and when, who revoked it and when. */
export interface GrantRow {
  id: number
  granted_at: string
  granted_by_name: string
  revoked_at: string | null
  revoked_by_name: string | null
}
export interface PermissionGrant extends GrantRow { key: string; label: string | null }
export interface RolePermissions { role_id: number; role_active: boolean; keys: string[]; history: PermissionGrant[] }
export interface UserRoleGrant extends GrantRow { role_id: number; role_key: string; role_label: string; role_active: boolean }
export interface UserRoles { user_id: number; live: UserRoleGrant[]; history: UserRoleGrant[] }
export interface PermissionNode { key: string; label: string; parent: string | null; requires_feature: string | null; children: PermissionNode[] }
export interface PermissionGroup { name: string; label: string; permissions: PermissionNode[] }

export const usersClient = createResourceClient<UserRead, UserCreate, UserUpdate>(api, '/identity/users')
export const rolesClient = createResourceClient<RoleRead, RoleCreate, RoleUpdate>(api, '/identity/roles')

export const identityApi = {
  permissionTree: () => api.get<PermissionGroup[]>('/identity/permissions'),
  rolePermissions: (id: number) => api.get<RolePermissions>(`/identity/roles/${id}/permissions`),
  setRolePermissions: (id: number, keys: string[]) => api.put<RolePermissions>(`/identity/roles/${id}/permissions`, { keys }),
  userRoles: (id: number) => api.get<UserRoles>(`/identity/users/${id}/roles`),
  grantRole: (id: number, roleId: number) => api.post<UserRoles>(`/identity/users/${id}/roles`, { role_id: roleId }),
  revokeRole: (id: number, grantId: number) => api.post<UserRoles>(`/identity/users/${id}/roles/${grantId}/revoke`),
}

export const IDENTITY_ERRORS: Record<string, string> = {
  'user.login_taken': 'A user with this login already exists.',
  'user.deactivate_self': 'You cannot deactivate yourself.',
  'role.key_taken': 'A role with this key already exists.',
  'role.retired': 'This role is retired.',
  'role.system': 'A system role is never retired.',
  'role.permission_unknown': 'One of these permissions does not exist.',
  'user_role.held': 'This person already holds this role.',
  'user_role.revoked': 'This grant is already revoked.',
}
