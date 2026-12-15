// An in-memory identity back end for the gallery's Users / Roles sample: an HttpClient answering the paths
// createIdentityClient asks, with the identity service's rules (nobody changes their own roles; a role is granted or
// revoked only by someone holding all its keys; a key added must be held). Nothing goes over the network.
import { createIdentityClient, type PermissionGroup, type RoleRead, type UserRead, type UserRoleGrant } from '@uniops/base-ui'

const AT = '2026-11-02T15:00:00Z'
const stamp = { version: 1, created_at: AT, created_by_name: 'SYSTEM', updated_at: null, updated_by_name: null }
const ME = 'gallery-me'

const users: UserRead[] = [
  { id: 1, user_id: ME, login: 'you', display_name: 'You (gallery)', email: null, active: true, ...stamp },
  { id: 2, user_id: 'u-dana', login: 'dana', display_name: 'Dana Clarke', email: 'dana@example.com', active: true, ...stamp },
  { id: 3, user_id: 'u-sam', login: 'sam', display_name: 'Sam Patel', email: null, active: true, ...stamp },
]
const roles: RoleRead[] = [
  { id: 1, key: 'user_admin', label: 'User administrator', description: null, system: true, active: true, ...stamp },
  { id: 2, key: 'clerk', label: 'Clerk', description: 'Reads and operates the shop', system: false, active: true, ...stamp },
  { id: 3, key: 'auditor', label: 'Auditor', description: 'Closes the books', system: false, active: true, ...stamp },
]
const roleKeys = new Map<number, string[]>([
  [1, ['identity.users.read', 'identity.users.roles', 'identity.roles.read', 'identity.roles.manage', 'shop.read', 'shop.operate']],
  [2, ['shop.read', 'shop.operate']],
  [3, ['books.close']],
])
const grants: (UserRoleGrant & { user: number })[] = [
  { id: 1, user: 1, role_id: 1, role_key: 'user_admin', role_label: 'User administrator', role_active: true, granted_at: AT, granted_by_name: 'SYSTEM', revoked_at: null, revoked_by_name: null },
  { id: 2, user: 2, role_id: 2, role_key: 'clerk', role_label: 'Clerk', role_active: true, granted_at: AT, granted_by_name: 'SYSTEM', revoked_at: null, revoked_by_name: null },
  { id: 3, user: 3, role_id: 3, role_key: 'auditor', role_label: 'Auditor', role_active: true, granted_at: AT, granted_by_name: 'SYSTEM', revoked_at: null, revoked_by_name: null },
]
const TREE: PermissionGroup[] = [
  { name: 'identity', label: 'Users and roles', permissions: [
    { key: 'identity.users.read', label: 'View users', parent: null, requires_feature: null, children: [
      { key: 'identity.users.roles', label: "Grant and revoke a person's roles", parent: 'identity.users.read', requires_feature: null, children: [] }] },
    { key: 'identity.roles.read', label: 'View roles', parent: null, requires_feature: null, children: [
      { key: 'identity.roles.manage', label: 'Manage roles', parent: 'identity.roles.read', requires_feature: null, children: [] }] },
  ] },
  { name: 'shop', label: 'Shop', permissions: [
    { key: 'shop.read', label: 'View the shop', parent: null, requires_feature: null, children: [
      { key: 'shop.operate', label: 'Operate the shop', parent: 'shop.read', requires_feature: null, children: [] }] },
  ] },
  { name: 'books', label: 'Books', permissions: [{ key: 'books.close', label: 'Close the books', parent: null, requires_feature: null, children: [] }] },
]
const META = { version: 1, searchable: true, default_sort: [], fields: [], views: [{ key: 'all', name: 'All', state: { version: 1 } }] }

/** The platform's error shape, so IDENTITY_ERRORS reads it (and fills {keys}). */
class Refused extends Error {
  body: { error: { code: string; message: string; details: Record<string, unknown> } }
  constructor(code: string, message: string, details: Record<string, unknown> = {}) {
    super(message)
    this.body = { error: { code, message, details } }
  }
}
const held = () => new Set(grants.filter((g) => g.user === 1 && !g.revoked_at).flatMap((g) => roleKeys.get(g.role_id) ?? []))
const notHeld = (keys: string[]) => keys.filter((k) => !held().has(k)).sort()
const userRoles = (id: number) => {
  const mine = grants.filter((g) => g.user === id).toReversed()
  return { user_id: id, live: mine.filter((g) => !g.revoked_at), history: mine }
}
function mayChange(userId: number, roleId: number) {
  if (userId === 1) throw new Refused('user_role.self', 'you cannot change your own roles')
  const missing = notHeld(roleKeys.get(roleId) ?? [])
  if (missing.length) throw new Refused('user_role.escalation', 'you do not hold every permission of this role', { keys: missing })
}
const notHere = (): never => { throw new Refused('gallery.not_available', 'Users and roles are not created or edited in the gallery') }

function get(path: string): unknown {
  const p = path.split('?')[0]
  const m = p.match(/^\/identity\/(users|roles)(?:\/(\w+))?(?:\/(\w+))?$/)
  if (p === '/me') return { user_id: ME, name: 'You (gallery)', permissions: [...held()] }
  if (p === '/identity/permissions') return TREE
  if (!m) return notHere()
  const [, kind, id, sub] = m
  const rows: (UserRead | RoleRead)[] = kind === 'users' ? users : roles
  if (id === undefined) return { items: rows, total: rows.length }
  if (id === 'meta') return META
  if (sub === 'roles') return userRoles(Number(id))
  if (sub === 'audit') return []
  if (sub === 'permissions') return { role_id: Number(id), role_active: true, keys: roleKeys.get(Number(id)) ?? [], history: [] }
  return rows.find((r) => r.id === Number(id)) ?? notHere()
}

function post(path: string, body?: unknown): unknown {
  const grant = path.match(/^\/identity\/users\/(\d+)\/roles$/)
  if (grant) {
    const [userId, roleId] = [Number(grant[1]), (body as { role_id: number }).role_id]
    mayChange(userId, roleId)
    const role = roles.find((r) => r.id === roleId)!
    grants.push({ id: grants.length + 1, user: userId, role_id: roleId, role_key: role.key, role_label: role.label, role_active: true,
      granted_at: AT, granted_by_name: 'You (gallery)', revoked_at: null, revoked_by_name: null })
    return userRoles(userId)
  }
  const revoke = path.match(/^\/identity\/users\/(\d+)\/roles\/(\d+)\/revoke$/)
  if (revoke) {
    const g = grants.find((x) => x.id === Number(revoke[2]))!
    mayChange(g.user, g.role_id)
    Object.assign(g, { revoked_at: AT, revoked_by_name: 'You (gallery)' })
    return userRoles(g.user)
  }
  return notHere()
}

function put(path: string, body: unknown): unknown {
  const m = path.match(/^\/identity\/roles\/(\d+)\/permissions$/)
  if (!m) return notHere()
  const id = Number(m[1])
  const keys = (body as { keys: string[] }).keys
  const missing = notHeld(keys.filter((k) => !(roleKeys.get(id) ?? []).includes(k)))
  if (missing.length) throw new Refused('role.permission_escalation', 'you cannot give a permission you do not hold', { keys: missing })
  roleKeys.set(id, keys)
  return get(path)
}

const later = <T,>(f: () => unknown) => new Promise<T>((res, rej) => setTimeout(() => { try { res(f() as T) } catch (e) { rej(e) } }, 60))

export const galleryIdentity = createIdentityClient({
  get: <T,>(path: string) => later<T>(() => get(path)),
  post: <T,>(path: string, body?: unknown) => later<T>(() => post(path, body)),
  put: <T,>(path: string, body: unknown) => later<T>(() => put(path, body)),
})
