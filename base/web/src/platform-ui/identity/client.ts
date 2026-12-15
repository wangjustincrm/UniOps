// The base's identity API (uniops_base/identity), for any module: Users, Roles, a role's permissions, a person's roles
// and who is asking (/me). One factory over the module's own HttpClient, so the paths are relative to its base.
import { createResourceClient, type HttpClient } from '../resource/ResourceClient'

// Mirrors uniops_base/identity/schemas.py.
export interface UserRead {
  id: number
  /** Who the person is everywhere else (the actor's id, /me's user_id). */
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
/** GET /me: who is asking and every key that counts for them (BaseApp.me_router). */
export interface IdentityMe { user_id: string; name: string; permissions: string[] }

export function createIdentityClient(http: HttpClient) {
  return {
    users: createResourceClient<UserRead, UserCreate, UserUpdate>(http, '/identity/users'),
    roles: createResourceClient<RoleRead, RoleCreate, RoleUpdate>(http, '/identity/roles'),
    me: () => http.get<IdentityMe>('/me'),
    permissionTree: () => http.get<PermissionGroup[]>('/identity/permissions'),
    rolePermissions: (id: number) => http.get<RolePermissions>(`/identity/roles/${id}/permissions`),
    setRolePermissions: (id: number, keys: string[]) => http.put<RolePermissions>(`/identity/roles/${id}/permissions`, { keys }),
    userRoles: (id: number) => http.get<UserRoles>(`/identity/users/${id}/roles`),
    grantRole: (id: number, roleId: number) => http.post<UserRoles>(`/identity/users/${id}/roles`, { role_id: roleId }),
    revokeRole: (id: number, grantId: number) => http.post<UserRoles>(`/identity/users/${id}/roles/${grantId}/revoke`),
  }
}
export type IdentityClient = ReturnType<typeof createIdentityClient>

/** The identity service's refusals in the screens' words. `{keys}` is filled from the refusal's details (errorText). */
export const IDENTITY_ERRORS: Record<string, string> = {
  'user.login_taken': 'A user with this login already exists.',
  'user.deactivate_self': 'You cannot deactivate yourself.',
  'role.key_taken': 'A role with this key already exists.',
  'role.retired': 'This role is retired.',
  'role.system': 'A system role is never retired.',
  'role.permission_unknown': 'These permissions do not exist: {keys}.',
  'role.permission_escalation': 'You can only give a role permissions you hold yourself. You do not hold: {keys}.',
  'user_role.held': 'This person already holds this role.',
  'user_role.revoked': 'This grant is already revoked.',
  'user_role.self': 'You cannot grant or revoke your own roles; another administrator has to.',
  'user_role.escalation': 'You can only grant or revoke a role whose permissions you all hold yourself. You do not hold: {keys}.',
}
