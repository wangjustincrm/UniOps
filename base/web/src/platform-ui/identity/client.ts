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
  /** Given to every new user when the user is created. */
  is_default: boolean
  active: boolean
  version: number
  created_at: string
  created_by_name: string
  updated_at: string | null
  updated_by_name: string | null
}
export interface RoleCreate { key: string; label: string; description: string | null; is_default: boolean }
export interface RoleUpdate { label: string; description: string | null; is_default: boolean }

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
/** One key of the permission tree. A key whose feature is off is not in the tree at all. `held`: whether the person
 *  asking holds it — only a held key may be given (the server refuses the rest). */
export interface PermissionNode { key: string; label: string; parent: string | null; requires_feature: string | null; held: boolean; children: PermissionNode[] }
/** A delta: keys to grant, keys to revoke; every other key is untouched. */
export interface PermissionChanges { add: string[]; remove: string[] }
/** Where a person's key comes from: a direct grant, or a role. */
export interface KeySource { kind: 'direct' | 'role'; role_id: number | null; role_label: string | null }
export interface UserKey { key: string; label: string | null; direct_grant_id: number | null; sources: KeySource[] }
export interface UserPermissions { user_id: number; user_active: boolean; keys: UserKey[]; history: PermissionGrant[] }
export interface PermissionGroup { name: string; label: string; permissions: PermissionNode[] }
/** GET /me: who is asking and every key that counts for them (BaseApp.me_router). */
export interface IdentityMe { user_id: string; name: string; permissions: string[] }

/** The identity screens send deltas (PATCH): the module's client must offer `patch` (createHttpClient does). */
export type IdentityHttp = HttpClient & { patch: NonNullable<HttpClient['patch']> }

export function createIdentityClient(http: IdentityHttp) {
  return {
    users: createResourceClient<UserRead, UserCreate, UserUpdate>(http, '/identity/users'),
    roles: createResourceClient<RoleRead, RoleCreate, RoleUpdate>(http, '/identity/roles'),
    me: () => http.get<IdentityMe>('/me'),
    permissionTree: () => http.get<PermissionGroup[]>('/identity/permissions'),
    rolePermissions: (id: number) => http.get<RolePermissions>(`/identity/roles/${id}/permissions`),
    changeRolePermissions: (id: number, changes: PermissionChanges) => http.patch<RolePermissions>(`/identity/roles/${id}/permissions`, changes),
    userPermissions: (id: number) => http.get<UserPermissions>(`/identity/users/${id}/permissions`),
    changeUserPermissions: (id: number, changes: PermissionChanges) => http.patch<UserPermissions>(`/identity/users/${id}/permissions`, changes),
    resetUserPermissions: (id: number) => http.post<UserPermissions>(`/identity/users/${id}/permissions/reset`),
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
  'role.default_escalation': 'A default role is given to every new user, so only someone holding all its permissions makes it default. You do not hold: {keys}.',
  'permission.add_and_remove': 'A permission cannot be both added and removed: {keys}.',
  'user_permission.self': 'You cannot change your own permissions; another administrator has to.',
  'user_permission.escalation': "You can only give or take away a person's permissions you hold yourself. You do not hold: {keys}.",
  'user_permission.unknown': 'These permissions do not exist: {keys}.',
  'user_role.held': 'This person already holds this role.',
  'user_role.revoked': 'This grant is already revoked.',
  'user_role.self': 'You cannot grant or revoke your own roles; another administrator has to.',
  'user_role.escalation': 'You can only grant or revoke a role whose permissions you all hold yourself. You do not hold: {keys}.',
}
