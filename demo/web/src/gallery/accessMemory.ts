// The gallery's role screen back end (role-management-ux.md), beside identityMemory.ts (which owns the people, roles
// and keys and passes them in): GET / PATCH a role's access, a unit's access (its roles' keys, read-only), a person's
// effective access, and a role's clone — with the identity service's rules (R3: a key you give must be held; R14 / R5:
// the zone and Default need every key of the role; the version; one reason; all or nothing). The shop has one entity,
// Order; Books has none (its keys are a list, like Security & system).
import type { AccessLock, AccessModule, AccessRead, AccessSource, PermissionGroup, RoleRead, RoleAccessChange } from '@uniops/base-ui'

type Node = { key: string; label: string; parent: string | null; children: Node[] }
export interface AccessDeps {
  TREE: (Omit<PermissionGroup, 'permissions'> & { permissions: Node[] })[]
  roles: RoleRead[]
  roleKeys: Map<number, string[]>
  held: () => Set<string>
  refused: (code: string, message: string, details?: Record<string, unknown>) => Error
  unitRoles: (id: number) => { role_id: number; role_label: string }[]
  unitName: (id: number) => string
  userSources: (id: number) => { key: string; sources: AccessSource[] }[]
  userName: (id: number) => string
  zones: string[]
}

const ENTITIES = [{ record_type: 'shop.order', label: 'Order', group: 'shop', children: ['Order line'],
  keys: { view: 'shop.read', create: 'shop.operate', edit: 'shop.operate', delete: 'shop.operate', export: 'shop.read' } }]
const VERBS = ['view', 'create', 'edit', 'delete', 'export'] as const

export function accessMemory(d: AccessDeps) {
  const flat = (ns: Node[], depth = 0): (Node & { depth: number })[] => ns.flatMap((n) => [{ ...n, depth }, ...flat(n.children, depth + 1)])
  const label = (k: string) => d.TREE.flatMap((g) => flat(g.permissions)).find((n) => n.key === k)?.label ?? k
  const giveLock = (k: string): AccessLock | null => d.held().has(k) ? null
    : { code: 'not_held', message: `you don’t hold “${label(k)}”, so you can’t give it` }
  function modules(given: Set<string>, lock: AccessLock | null, sources?: Map<string, AccessSource[]>): AccessModule[] {
    const cell = (k: string, parent: string | null) => ({ key: k, key_label: label(k), given: given.has(k), parent, lock: lock ?? giveLock(k),
      ...(sources ? { sources: sources.get(k) ?? [] } : {}) })
    const out = d.TREE.map((g) => {
      const nodes = flat(g.permissions)
      const ents = ENTITIES.filter((e) => e.group === g.name)
      const used = new Set(ents.flatMap((e) => Object.values(e.keys)))
      const parentOf = (k: string) => nodes.find((n) => n.key === k)?.parent ?? null
      return {
        name: g.name, label: g.label, system: g.name === 'identity' || ents.length === 0,
        entities: ents.map((e) => ({ record_type: e.record_type, label: e.label, children: e.children, scope: null,
          cells: Object.fromEntries(VERBS.map((v) => [v, { ...cell(e.keys[v], parentOf(e.keys[v])),
            shared_with: VERBS.filter((x) => x !== v && e.keys[x] === e.keys[v]) }])) as AccessModule['entities'][number]['cells'] })),
        more: nodes.filter((n) => !used.has(n.key)).map((n) => ({ ...cell(n.key, n.parent), depth: n.depth })),
      }
    })
    return [...out.filter((m) => !m.system), ...out.filter((m) => m.system)]
  }
  const versions = new Map<number, number>()
  const notHeld = (ks: string[]) => ks.filter((k) => !d.held().has(k))
  function roleRead(id: number): AccessRead {
    const role = d.roles.find((r) => r.id === id)!
    const keys = d.roleKeys.get(id) ?? []
    const all = notHeld(keys).length ? { code: 'not_all_held', message: `you don't hold every permission of this role: ${notHeld(keys).join(', ')}` } : null
    return { owner: 'role', owner_id: id, owner_label: role.label, owner_key: role.key, owner_active: role.active, version: versions.get(id) ?? 1,
      zone: role.zone, is_default: role.is_default, system: role.system, zones: d.zones, scopes_shown: false, unknown: [],
      locks: { keys: null, zone: all, default: role.is_default ? null : all }, modules: modules(new Set(keys), null) }
  }
  function changeRole(id: number, b: RoleAccessChange): AccessRead {
    const role = d.roles.find((r) => r.id === id)!
    if (b.base_version !== (versions.get(id) ?? 1)) throw d.refused('entity.stale', 'this role was changed by someone else; reload it')
    if ((b.reason ?? '').trim().length < 3) throw d.refused('reason.required', 'say why (a few words)')
    const live = d.roleKeys.get(id) ?? []
    const cells: Record<string, unknown>[] = notHeld((b.keys?.add ?? []).filter((k) => !live.includes(k)))
      .map((k) => ({ part: 'key', key: k, code: 'role.permission_escalation', message: `you cannot give a permission you do not hold: ${k}` }))
    const next = [...new Set([...live, ...(b.keys?.add ?? [])])].filter((k) => !(b.keys?.remove ?? []).includes(k))
    const missing = notHeld(next)
    if ('zone' in b && b.zone !== role.zone && missing.length) cells.push({ part: 'zone', code: 'role.zone_escalation', message: 'you do not hold every permission of this role' })
    if (b.is_default && !role.is_default && missing.length) cells.push({ part: 'default', code: 'role.default_escalation', message: 'you do not hold every permission of this role' })
    if (cells.length) throw d.refused('role_access.refused', `nothing was saved: ${cells[0].message}`, { cells })
    d.roleKeys.set(id, next)
    if ('zone' in b) role.zone = b.zone ?? null
    if (b.is_default !== undefined) role.is_default = b.is_default
    versions.set(id, (versions.get(id) ?? 1) + 1)
    return roleRead(id)
  }
  function unitRead(id: number): AccessRead {
    const sources = new Map<string, AccessSource[]>()
    for (const r of d.unitRoles(id)) {
      for (const k of d.roleKeys.get(r.role_id) ?? []) sources.set(k, [...(sources.get(k) ?? []), { kind: 'role', role_id: r.role_id, role_label: r.role_label, role_zone: null }])
    }
    const lock = { code: 'by_roles', message: "a unit's permissions are its roles': change the roles, or give the unit others" }
    return { owner: 'org_unit', owner_id: id, owner_label: d.unitName(id), owner_key: '', owner_active: true, version: 1, zones: d.zones,
      scopes_shown: false, unknown: [], locks: { keys: lock, zone: lock, default: lock }, modules: modules(new Set(sources.keys()), lock, sources),
      roles: d.unitRoles(id).map((r) => ({ id: r.role_id, label: r.role_label })) }
  }
  function userRead(id: number): AccessRead {
    const rows = d.userSources(id)
    const lock = { code: 'person', message: "a person's access is read here: change their roles, units or own permissions" }
    return { owner: 'user', owner_id: id, owner_label: d.userName(id), owner_key: '', owner_active: true, version: 1, zones: d.zones,
      scopes_shown: false, unknown: [], locks: { keys: lock, zone: lock, default: lock },
      modules: modules(new Set(rows.map((r) => r.key)), lock, new Map(rows.map((r) => [r.key, r.sources]))) }
  }
  return {
    get(path: string): AccessRead | undefined {
      const m = path.match(/^\/identity\/(roles|org-units|users)\/(\d+)\/access$/)
      if (!m) return undefined
      const id = Number(m[2])
      return m[1] === 'roles' ? roleRead(id) : m[1] === 'org-units' ? unitRead(id) : userRead(id)
    },
    patch(path: string, body: unknown): AccessRead | undefined {
      const m = path.match(/^\/identity\/roles\/(\d+)\/access$/)
      return m ? changeRole(Number(m[1]), body as RoleAccessChange) : undefined
    },
  }
}
