// GET /identity/unheld over the gallery's memory, worked out as the identity service does (identity/upgrade.py), from
// the people, roles and keys identityMemory.ts owns and passes in: keys no active person holds, and active roles no
// active person has (given to them or through a unit). Nothing is stored. In the gallery that is what "a release"
// added: the Period reviewer role and its key, Reopen a closed period.
import type { PermissionNode, RoleRead, Unheld, UserRead } from '@uniops/base-ui'

type Key = Pick<PermissionNode, 'key' | 'label' | 'parent'>
export interface UnheldDeps {
  you: number
  users: UserRead[]
  roles: RoleRead[]
  roleKeys: Map<number, string[]>
  grants: { user: number; role_id: number; revoked_at: string | null }[]
  direct: Map<number, string[]>
  unitsOf: (user: number) => { id: number }[]
  unitRoles: (unit: number) => { role_id: number }[]
  tree: { name: string; label: string; permissions: (Key & { children: Key[] })[] }[]
  label: (key: string) => string | null
}

export function unheldMemory({ you, users, roles, roleKeys, grants, direct, unitsOf, unitRoles, tree, label }: UnheldDeps) {
  /** A person's roles: given to them, or to a unit they are in or below. */
  const rolesOf = (u: number) => [...grants.filter((g) => g.user === u && !g.revoked_at).map((g) => g.role_id),
    ...unitsOf(u).flatMap((n) => unitRoles(n.id).map((r) => r.role_id))]
  /** Every key that counts for a person: from their roles, and given to them directly. */
  const heldBy = (u: number) => new Set([...rolesOf(u).flatMap((r) => roleKeys.get(r) ?? []), ...(direct.get(u) ?? [])])
  const unheld = (): Unheld => {
    const people = users.filter((u) => u.active).map((u) => u.id)
    const keys = new Set(people.flatMap((u) => [...heldBy(u)]))
    const had = new Set(people.flatMap(rolesOf))
    return {
      keys: tree.flatMap((g) => g.permissions.flatMap((n) => [n, ...n.children]).filter((n) => !keys.has(n.key)).map((n) => (
        { key: n.key, label: n.label, group: g.name, group_label: g.label, parent: n.parent, parent_label: n.parent && label(n.parent) }))),
      roles: roles.filter((r) => r.active && !had.has(r.id)).map((r) => ({ id: r.id, key: r.key, label: r.label, system: r.system, is_default: r.is_default })),
    }
  }
  /** GET /identity/roles/{id}/starting-set: the gallery declares no starting set (its roles are the whole sample). */
  const startingSet = (p: string) => {
    const m = p.match(/^\/identity\/roles\/(\d+)\/starting-set$/)
    const role = m ? roles.find((r) => r.id === Number(m[1])) : undefined
    return role ? { role_id: role.id, role_key: role.key, version: role.version, declared: false, missing: [] } : undefined
  }
  return { held: () => heldBy(you), unheld, startingSet }
}
