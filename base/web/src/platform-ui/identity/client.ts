// The base's identity API (uniops_base/identity), for any module: Users, Roles, a role's permissions, a person's roles
// and who is asking (/me). One factory over the module's own HttpClient, so the paths are relative to its base.
import type { WhyNot } from '../patterns/permissions'
import { createResourceClient, type HttpClient } from '../resource/ResourceClient'
import { createTreeClient } from '../resource/treeClient'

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
  /** The network zone its keys count from (null: anywhere); changed with changeRoleZone. */
  zone: string | null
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
export interface RolePermissions { role_id: number; role_active: boolean; role_zone: string | null; keys: string[]; history: PermissionGrant[] }
export interface UserRoleGrant extends GrantRow { role_id: number; role_key: string; role_label: string; role_active: boolean }
export interface UserRoles { user_id: number; live: UserRoleGrant[]; history: UserRoleGrant[] }
/** One key of the permission tree. A key whose feature is off is not in the tree at all. `held`: whether the person
 *  asking holds it — only a held key may be given (the server refuses the rest). */
export interface PermissionNode {
  key: string; label: string; parent: string | null; requires_feature: string | null
  /** The network zones it counts from (its definition's floor; null: anywhere). */
  zones: string[] | null
  held: boolean; children: PermissionNode[]
}
/** A delta: keys to grant, keys to revoke; every other key is untouched. */
export interface PermissionChanges { add: string[]; remove: string[] }
/** Where a person's key comes from: a direct grant, a role, or a role of an organization unit they are in or below
 *  (`org_unit_*`: the unit carrying the role). A role counts only from `role_zone`, when it has one. */
export interface KeySource {
  kind: 'direct' | 'role' | 'org_unit'; role_id: number | null; role_label: string | null; role_zone: string | null
  org_unit_id?: number | null; org_unit_name?: string | null
}
export interface UserKey { key: string; label: string | null; direct_grant_id: number | null; sources: KeySource[] }
export interface UserPermissions { user_id: number; user_active: boolean; keys: UserKey[]; history: PermissionGrant[] }
export interface PermissionGroup { name: string; label: string; permissions: PermissionNode[] }
/** Where a request comes from, as the server resolved it: its address, the edge's entry point it came in through
 *  (null: none trusted) and the network zones it is in. */
export interface RequestNetwork { ip: string | null; ingress?: string | null; zones: string[] }
/** GET /me: who is asking and every key that counts for them (BaseApp.me_router); `elsewhere`: the keys they hold
 *  that do not count from this network, with the zones they count from. */
export interface IdentityMe {
  user_id: string; name: string; permissions: string[]
  network?: RequestNetwork; elsewhere?: Record<string, string[]>
  /** A Login-as session: the real person behind this one, and when it ends (null / absent: none). */
  impersonator?: Impersonator | null
}
export interface Impersonator { user_id: string; name: string; session_id: string; expires_at: string }
/** A Login-as session as started: send `session_id` in X-Impersonation on every request until it ends. */
export interface ImpersonationStarted { session_id: string; expires_at: string; target_name: string }
export interface ImpersonationRead {
  id: string; actor_user_id: string; actor_name: string; target_user_id: string; target_name: string; reason: string
  started_at: string; expires_at: string; ended_at: string | null; end_cause: string | null
}
/** The header a module's HttpClient sends a Login-as session in (P1.3: in the token instead). */
export const IMPERSONATION_HEADER = 'X-Impersonation'

/** The shell's `whyNot` from /me: a key held elsewhere says where it counts and where this request came from. */
export function whyNotFromMe(me: Pick<IdentityMe, 'network' | 'elsewhere'>): WhyNot {
  const via = me.network?.ingress ? ` via ${me.network.ingress}` : ''
  const from = `${me.network?.ip ?? 'an unknown address'}${via}`
  return (key) => {
    const zones = me.elsewhere?.[key]
    return zones?.length ? `Available only from ${zones.join(' or ')}; this connection came from ${from}.` : null
  }
}

/** A person in an organization unit (seen from the unit, or from the person). */
export interface OrgUnitMemberGrant extends GrantRow {
  org_unit_id: number; org_unit_code: string | null; org_unit_name: string
  /** "North › Toronto": the unit and the units above it. */
  org_unit_path: string; org_unit_active: boolean
  user_id: number; user_login: string; user_name: string; user_active: boolean
}
export interface OrgUnitRoleGrant extends GrantRow { role_id: number; role_key: string; role_label: string; role_active: boolean; role_zone: string | null }
/** A role a unit above gives to this unit's members. */
export interface InheritedRole { org_unit_id: number; org_unit_name: string; role_id: number; role_label: string; role_zone: string | null }
export interface OrgUnitMembers { org_unit_id: number; org_unit_active: boolean; live: OrgUnitMemberGrant[]; history: OrgUnitMemberGrant[] }
export interface OrgUnitRoles {
  org_unit_id: number; org_unit_active: boolean; live: OrgUnitRoleGrant[]; history: OrgUnitRoleGrant[]; inherited: InheritedRole[]
}
export interface UserOrgUnits { user_id: number; live: OrgUnitMemberGrant[]; history: OrgUnitMemberGrant[] }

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
    /** Where the role's keys count from (null: anywhere). */
    changeRoleZone: (id: number, zone: string | null) => http.patch<RoleRead>(`/identity/roles/${id}/zone`, { zone }),
    /** The configured network zones (what a role's zone may be). */
    network: () => http.get<{ zones: string[] }>('/identity/network'),
    userPermissions: (id: number) => http.get<UserPermissions>(`/identity/users/${id}/permissions`),
    changeUserPermissions: (id: number, changes: PermissionChanges) => http.patch<UserPermissions>(`/identity/users/${id}/permissions`, changes),
    resetUserPermissions: (id: number) => http.post<UserPermissions>(`/identity/users/${id}/permissions/reset`),
    userRoles: (id: number) => http.get<UserRoles>(`/identity/users/${id}/roles`),
    grantRole: (id: number, roleId: number) => http.post<UserRoles>(`/identity/users/${id}/roles`, { role_id: roleId }),
    revokeRole: (id: number, grantId: number) => http.post<UserRoles>(`/identity/users/${id}/roles/${grantId}/revoke`),
    /** The organization units as a tree (the base tree API). */
    orgUnits: createTreeClient(http, '/identity/org-units'),
    orgUnitMembers: (id: number) => http.get<OrgUnitMembers>(`/identity/org-units/${id}/members`),
    addOrgUnitMember: (id: number, userId: number) => http.post<OrgUnitMembers>(`/identity/org-units/${id}/members`, { user_id: userId }),
    removeOrgUnitMember: (id: number, grantId: number) => http.post<OrgUnitMembers>(`/identity/org-units/${id}/members/${grantId}/revoke`),
    orgUnitRoles: (id: number) => http.get<OrgUnitRoles>(`/identity/org-units/${id}/roles`),
    addOrgUnitRole: (id: number, roleId: number) => http.post<OrgUnitRoles>(`/identity/org-units/${id}/roles`, { role_id: roleId }),
    removeOrgUnitRole: (id: number, grantId: number) => http.post<OrgUnitRoles>(`/identity/org-units/${id}/roles/${grantId}/revoke`),
    userOrgUnits: (id: number) => http.get<UserOrgUnits>(`/identity/users/${id}/org-units`),
    joinOrgUnit: (id: number, unitId: number) => http.post<UserOrgUnits>(`/identity/users/${id}/org-units`, { org_unit_id: unitId }),
    leaveOrgUnit: (id: number, grantId: number) => http.post<UserOrgUnits>(`/identity/users/${id}/org-units/${grantId}/revoke`),
    /** Login-as (R11): needs identity.users.impersonate, a reason, and a person holding no key you lack. */
    impersonate: (id: number, reason: string) => http.post<ImpersonationStarted>(`/identity/users/${id}/impersonate`, { reason }),
    /** "Back to my account": ends the caller's Login-as session. */
    endImpersonation: () => http.post<{ ended: number }>('/identity/impersonation/end'),
    impersonations: () => http.get<ImpersonationRead[]>('/identity/impersonations'),
  }
}
export type IdentityClient = ReturnType<typeof createIdentityClient>

/** The identity service's refusals in the screens' words. `{keys}` is filled from the refusal's details (errorText). */
export const IDENTITY_ERRORS: Record<string, string> = {
  'impersonation.self': 'You cannot log in as yourself.',
  'impersonation.escalation': 'This person holds permissions you do not hold, so you cannot log in as them: {keys}.',
  'impersonation.nested': 'You are already logged in as someone: go back to your account first.',
  'impersonation.reason_required': 'Say why you log in as this person.',
  'impersonation.identity_write': 'While logged in as someone, users, roles and units are not changed: go back to your account first.',
  'impersonation.ended': 'The Login-as session has ended: you are yourself again.',
  'user.inactive': 'This person is deactivated.',
  'user.login_taken': 'A user with this login already exists.',
  'user.deactivate_self': 'You cannot deactivate yourself.',
  'role.key_taken': 'A role with this key already exists.',
  'role.retired': 'This role is retired.',
  'role.system': 'A system role is never retired.',
  'role.permission_unknown': 'These permissions do not exist: {keys}.',
  'role.permission_escalation': 'You can only give a role permissions you hold yourself. You do not hold: {keys}.',
  'role.default_escalation': 'A default role is given to every new user, so only someone holding all its permissions makes it default. You do not hold: {keys}.',
  'role.zone_escalation': "Changing where a role counts changes what its holders may do, so it needs every permission of the role. You do not hold: {keys}.",
  'role.zone_unknown': 'This network zone is not configured.',
  'org_unit.self': 'You cannot change your own organization units, nor move or archive a unit you are in; another administrator has to.',
  'org_unit.archived': 'This organization unit is archived.',
  'org_unit_member.held': 'This person is already in this unit.',
  'org_unit_member.revoked': 'This membership has already ended.',
  'org_unit_member.escalation': 'A member holds every role of this unit and of the units above it, so you must hold all their permissions. You do not hold: {keys}.',
  'org_unit_role.held': 'This unit already has this role.',
  'org_unit_role.revoked': 'This role was already removed from the unit.',
  'org_unit_role.escalation': "A unit's role is held by every member, now and later, so you must hold all its permissions. You do not hold: {keys}.",
  'org_unit.move_escalation': 'This move changes what the members below it hold. You do not hold: {keys}.',
  'org_unit.archive_escalation': 'This changes what its members hold. You do not hold: {keys}.',
  'permission.add_and_remove': 'A permission cannot be both added and removed: {keys}.',
  'user_permission.self': 'You cannot change your own permissions; another administrator has to.',
  'user_permission.escalation': "You can only give or take away a person's permissions you hold yourself. You do not hold: {keys}.",
  'user_permission.unknown': 'These permissions do not exist: {keys}.',
  'user_role.held': 'This person already holds this role.',
  'user_role.revoked': 'This grant is already revoked.',
  'user_role.self': 'You cannot grant or revoke your own roles; another administrator has to.',
  'user_role.escalation': 'You can only grant or revoke a role whose permissions you all hold yourself. You do not hold: {keys}.',
}
