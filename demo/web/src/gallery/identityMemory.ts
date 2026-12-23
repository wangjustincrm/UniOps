// An in-memory identity back end for the gallery's Users / Roles sample: an HttpClient answering the paths
// createIdentityClient asks, with the identity service's rules (nobody changes their own roles; a role is granted or
// revoked only by someone holding all its keys; a key added to a role must be held; a person's direct key is given or
// taken only by someone holding it; a role's network zone is changed only by someone holding all its keys; a person
// joins or leaves a unit, and a unit gets or loses a role, only by someone holding every key that gives — R7/R8/R9). Nothing goes over the network; what nobody holds (GET /identity/unheld): unheldMemory.ts.
import { createIdentityClient, type PermissionChanges, type PermissionGroup, type PermissionNode, type RoleRead, type UserRead, type UserRoleGrant } from '@uniops/base-ui'
import { accessMemory } from './accessMemory'
import { explain } from './explainMemory'
import { orgUnitMemory } from './orgUnitMemory'
import { signInMemory } from './signInMemory'
import { unheldMemory } from './unheldMemory'  // the Roles screen's bands

const AT = '2026-11-02T15:00:00Z'
const stamp = { version: 1, created_at: AT, created_by_name: 'SYSTEM', updated_at: null, updated_by_name: null }
const ME = 'gallery-me'

const users: UserRead[] = [
  { id: 1, user_id: ME, login: 'you', display_name: 'You (gallery)', email: null, active: true, ...stamp },
  { id: 2, user_id: 'u-dana', login: 'dana', display_name: 'Dana Clarke', email: 'dana@example.com', active: true, ...stamp },
  { id: 3, user_id: 'u-sam', login: 'sam', display_name: 'Sam Patel', email: null, active: true, ...stamp },
]
const roles: RoleRead[] = [
  { id: 1, key: 'user_admin', label: 'User administrator', description: null, system: true, is_default: false, zone: null, active: true, ...stamp },
  { id: 2, key: 'clerk', label: 'Clerk', description: 'Reads and operates the shop', system: false, is_default: true, zone: 'intranet', active: true, ...stamp },
  { id: 3, key: 'auditor', label: 'Auditor', description: 'Closes the books', system: false, is_default: false, zone: null, active: true, ...stamp }, { id: 4, key: 'period_reviewer', label: 'Period reviewer', description: 'Reopens a closed period', system: false, is_default: false, zone: null, active: true, ...stamp },
]
const roleKeys = new Map<number, string[]>([
  [1, ['identity.users.read', 'identity.users.roles', 'identity.users.sign_in', 'identity.users.sessions', 'identity.roles.read', 'identity.roles.manage', 'identity.org_units.read',
    'identity.org_units.manage', 'identity.org_units.members', 'shop.read', 'shop.operate']],
  [2, ['shop.read', 'shop.operate']],
  [3, ['books.close']], [4, ['books.reopen']],  // 4: unheldMemory.ts
])
const grants: (UserRoleGrant & { user: number })[] = [
  { id: 1, user: 1, role_id: 1, role_key: 'user_admin', role_label: 'User administrator', role_active: true, granted_at: AT, granted_by_name: 'SYSTEM', revoked_at: null, revoked_by_name: null },
  { id: 2, user: 2, role_id: 2, role_key: 'clerk', role_label: 'Clerk', role_active: true, granted_at: AT, granted_by_name: 'SYSTEM', revoked_at: null, revoked_by_name: null },
  { id: 3, user: 3, role_id: 3, role_key: 'auditor', role_label: 'Auditor', role_active: true, granted_at: AT, granted_by_name: 'SYSTEM', revoked_at: null, revoked_by_name: null },
]
type Node = Omit<PermissionNode, 'held' | 'children'> & { children: Node[] }
const TREE: (Omit<PermissionGroup, 'permissions'> & { permissions: Node[] })[] = [
  { name: 'identity', label: 'Users and roles', permissions: [
    { key: 'identity.users.read', label: 'View users', parent: null, zones: null, requires_feature: null, children: [
      { key: 'identity.users.roles', label: "Grant and revoke a person's roles", parent: 'identity.users.read', zones: null, requires_feature: null, children: [] },
      { key: 'identity.users.sign_in', label: "Link and unlink a person's sign-in accounts", parent: 'identity.users.read', zones: null, requires_feature: null, children: [] },
      { key: 'identity.users.sessions', label: 'Sign a person out everywhere', parent: 'identity.users.read', zones: null, requires_feature: null, children: [] }] },
    { key: 'identity.roles.read', label: 'View roles', parent: null, zones: null, requires_feature: null, children: [
      { key: 'identity.roles.manage', label: 'Manage roles', parent: 'identity.roles.read', zones: null, requires_feature: null, children: [] }] },
    { key: 'identity.org_units.read', label: 'View organization units', parent: null, zones: null, requires_feature: null, children: [
      { key: 'identity.org_units.manage', label: 'Manage organization units', parent: 'identity.org_units.read', zones: null, requires_feature: null, children: [] },
      { key: 'identity.org_units.members', label: "Change a unit's members", parent: 'identity.org_units.read', zones: null, requires_feature: null, children: [] }] },
  ] },
  { name: 'shop', label: 'Shop', permissions: [
    { key: 'shop.read', label: 'View the shop', parent: null, zones: null, requires_feature: null, children: [
      { key: 'shop.operate', label: 'Operate the shop', parent: 'shop.read', zones: null, requires_feature: null, children: [] }] },
  ] },
  { name: 'books', label: 'Books', permissions: [{ key: 'books.close', label: 'Close the books', parent: null, zones: ['intranet'], requires_feature: null, children: [] }, { key: 'books.reopen', label: 'Reopen a closed period', parent: null, zones: null, requires_feature: null, children: [] }] },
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
const ou = orgUnitMemory({ AT, users, roles, roleKeys, refused: (c, m, d) => new Refused(c, m, d), notHeld: (k) => notHeld(k), notHere: () => notHere() })
const { units, unitsOf, unitRoles, treeGet, orgUnitPost, orgUnitPut, unitMembers, rolesOfUnit, userUnits } = ou
const direct = new Map<number, string[]>([[2, ['shop.read']]])  // Dana: shop.read given directly, beside her role
const { held, unheld, startingSet } = unheldMemory({ you: 1, users, roles, roleKeys, grants, direct, unitsOf, unitRoles, tree: TREE, label: (k) => label(k) })
const withHeld = (ns: Node[]): PermissionNode[] => ns.map((n) => ({ ...n, held: held().has(n.key), children: withHeld(n.children) }))
const label = (key: string) => {
  const find = (ns: Node[]): Node | undefined => ns.flatMap((n) => [n, ...n.children]).find((n) => n.key === key)
  return TREE.map((g) => find(g.permissions)).find(Boolean)?.label ?? null
}
type Source = { kind: 'direct' | 'role' | 'org_unit'; role_id: number | null; role_label: string | null; role_zone: string | null
  org_unit_id?: number; org_unit_name?: string }
function userPermissions(id: number) {
  const keys = new Map<string, { key: string; label: string | null; direct_grant_id: number | null; sources: Source[] }>()
  const add = (key: string, src: Source) => {
    const k = keys.get(key) ?? { key, label: label(key), direct_grant_id: null, sources: [] }
    if (src.kind === 'direct') k.direct_grant_id = 1
    k.sources.push(src)
    keys.set(key, k)
  }
  for (const key of direct.get(id) ?? []) add(key, { kind: 'direct', role_id: null, role_label: null, role_zone: null })
  for (const g of grants.filter((x) => x.user === id && !x.revoked_at)) {
    for (const key of roleKeys.get(g.role_id) ?? []) add(key, { kind: 'role', role_id: g.role_id, role_label: g.role_label, role_zone: roles.find((r) => r.id === g.role_id)?.zone ?? null })
  }
  for (const u of unitsOf(id)) {
    for (const r of unitRoles(u.id)) {
      const carrier = units.find((x) => x.id === r.unit)!
      for (const key of roleKeys.get(r.role_id) ?? []) add(key, { kind: 'org_unit', role_id: r.role_id, role_label: r.role_label, role_zone: r.role_zone, org_unit_id: carrier.id, org_unit_name: carrier.name })
    }
  }
  return { user_id: id, user_active: true, keys: [...keys.values()].sort((a, b) => a.key.localeCompare(b.key)), history: [] }
}
const notHeld = (keys: string[]) => keys.filter((k) => !held().has(k)).sort()
const signIn = signInMemory({ me: 1, myName: 'You (gallery)', keysOf: (id) => userPermissions(id).keys.map((k) => k.key), notHeld, refused: (c, m, d) => new Refused(c, m, d) })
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
  const [p, q = ''] = path.split('?')
  if (p === '/identity/unit-attributes') return []  // no unit attribute in the gallery: no Attributes tab
  if (p === '/identity/data-rules/types') return []  // data access (P1.2): no entity opts in in the gallery
  const cells = p.match(/^\/identity\/(roles|org-units)\/(\d+)\/data-rules$/)
  if (cells) return { owner: cells[1] === 'roles' ? 'role' : 'org_unit', owner_id: Number(cells[2]), owner_label: '', owner_active: true, cells: [] }
  const acc = access.get(p)
  if (acc) return acc
  const tree = p.match(/^\/identity\/org-units\/(rules|children|search|paths)$/)
  if (tree) return treeGet(tree[1], new URLSearchParams(q))
  const unitSub = p.match(/^\/identity\/org-units\/(\d+)\/(members|roles)$/)
  if (unitSub) return unitSub[2] === 'members' ? unitMembers(Number(unitSub[1])) : rolesOfUnit(Number(unitSub[1]))
  const m = p.match(/^\/identity\/(users|roles)(?:\/(\w+))?(?:\/([\w-]+))?$/)
  if (p === '/me') return { user_id: ME, name: 'You (gallery)', permissions: [...held()] }
  if (p === '/identity/network' || p === '/identity/unheld') return p.endsWith('network') ? { zones: ZONES } : unheld()
  if (p === '/identity/permissions') return TREE.map((g) => ({ ...g, permissions: withHeld(g.permissions) }))
  const sign = startingSet(p) ?? signIn.get(p)  // startingSet: undefined but for its own path
  if (sign !== undefined) return sign
  if (!m) return notHere()
  const [, kind, id, sub] = m
  const rows: (UserRead | RoleRead)[] = kind === 'users' ? users : roles
  if (id === undefined) return { items: rows, total: rows.length }
  if (id === 'meta') return META
  if (sub === 'roles') return userRoles(Number(id))
  if (sub === 'org-units') return userUnits(Number(id))
  if (sub === 'permissions' && kind === 'users') return userPermissions(Number(id))
  if (sub === 'audit') return []
  if (sub === 'permissions') return { role_id: Number(id), role_active: true, role_zone: roles.find((r) => r.id === Number(id))?.zone ?? null, keys: roleKeys.get(Number(id)) ?? [], history: [] }
  return rows.find((r) => r.id === Number(id)) ?? notHere()
}

function post(path: string, body?: unknown): unknown {
  if (path === '/identity/data-rules/explain') return explain(users, body as { user_id: number; action: string })
  const unit = orgUnitPost(path, body)
  if (unit !== undefined) return unit
  const sign = signIn.post(path, body)
  if (sign !== undefined) return sign
  const grant = path.match(/^\/identity\/users\/(\d+)\/roles$/)
  if (grant) {
    const [userId, roleId] = [Number(grant[1]), (body as { role_id: number }).role_id]
    mayChange(userId, roleId)
    const role = roles.find((r) => r.id === roleId)!
    grants.push({ id: grants.length + 1, user: userId, role_id: roleId, role_key: role.key, role_label: role.label, role_active: true,
      granted_at: AT, granted_by_name: 'You (gallery)', revoked_at: null, revoked_by_name: null })
    return userRoles(userId)
  }
  const reset = path.match(/^\/identity\/users\/(\d+)\/permissions\/reset$/)
  if (reset) return patch(`/identity/users/${reset[1]}/permissions`, { add: [], remove: direct.get(Number(reset[1])) ?? [] })
  const revoke = path.match(/^\/identity\/users\/(\d+)\/roles\/(\d+)\/revoke$/)
  if (revoke) {
    const g = grants.find((x) => x.id === Number(revoke[2]))!
    mayChange(g.user, g.role_id)
    Object.assign(g, { revoked_at: AT, revoked_by_name: 'You (gallery)' })
    return userRoles(g.user)
  }
  return notHere()
}

const ZONES = ['intranet', 'vpn']  // placeholders: the gallery's network zones
const access = accessMemory({ TREE, roles, roleKeys, held, refused: (c, m, d) => new Refused(c, m, d), zones: ZONES,
  unitRoles, unitName: (id) => units.find((u) => u.id === id)!.name, userName: (id) => users.find((u) => u.id === id)!.display_name,
  userSources: (id) => userPermissions(id).keys })

function patch(path: string, body: unknown): unknown {
  const acc = access.patch(path, body)
  if (acc) return acc
  const zone = path.match(/^\/identity\/roles\/(\d+)\/zone$/)
  if (zone) {
    const role = roles.find((r) => r.id === Number(zone[1]))!
    const next = (body as { zone: string | null }).zone
    if (next !== null && !ZONES.includes(next)) throw new Refused('role.zone_unknown', 'not a configured network zone', { zone: next })
    const missing = notHeld(roleKeys.get(role.id) ?? [])
    if (next !== role.zone && missing.length) throw new Refused('role.zone_escalation', 'you do not hold every permission of this role', { keys: missing })
    role.zone = next
    return role
  }
  const { add, remove } = body as PermissionChanges
  const role = path.match(/^\/identity\/roles\/(\d+)\/permissions$/)
  if (role) {
    const id = Number(role[1])
    const live = roleKeys.get(id) ?? []
    const missing = notHeld(add.filter((k) => !live.includes(k)))
    if (missing.length) throw new Refused('role.permission_escalation', 'you cannot give a permission you do not hold', { keys: missing })
    roleKeys.set(id, [...new Set([...live, ...add])].filter((k) => !remove.includes(k)))
    return get(path)
  }
  const user = path.match(/^\/identity\/users\/(\d+)\/permissions$/)
  if (!user) return notHere()
  const id = Number(user[1])
  if (id === 1) throw new Refused('user_permission.self', 'you cannot change your own permissions')
  const live = direct.get(id) ?? []
  const missing = notHeld([...add.filter((k) => !live.includes(k)), ...remove.filter((k) => live.includes(k))])
  if (missing.length) throw new Refused('user_permission.escalation', 'you do not hold these permissions', { keys: missing })
  direct.set(id, [...new Set([...live, ...add])].filter((k) => !remove.includes(k)))
  return userPermissions(id)
}

const later = <T,>(f: () => unknown) => new Promise<T>((res, rej) => setTimeout(() => { try { res(f() as T) } catch (e) { rej(e) } }, 60))

export const galleryIdentity = createIdentityClient({
  get: <T,>(path: string) => later<T>(() => get(path)),
  post: <T,>(path: string, body?: unknown) => later<T>(() => post(path, body)),
  put: <T,>(path: string, body?: unknown) => later<T>(() => orgUnitPut(path, body)),
  patch: <T,>(path: string, body: unknown) => later<T>(() => patch(path, body)),
})

