import { useLookup } from '../patterns/useRecord'
import type { IdentityClient, PermissionNode } from './client'

export interface KeyHolders {
  /** The live roles that hold each key: themselves, or through a broader key that includes it. */
  roles: Record<string, { id: number; label: string }[]>
  /** Each key's words. */
  labels: Map<string, string>
}
const flat = (nodes: PermissionNode[]): PermissionNode[] => nodes.flatMap((n) => [n, ...flat(n.children)])

/** Which live roles hold these keys, from the roles as they are now (null: nothing to ask yet). A key given to one
 *  person directly is not named here. */
export function useKeyHolders(client: IdentityClient, keys: string[] | null) {
  return useLookup(keys ? ['identity', 'key-holders', ...keys] : null, async (): Promise<KeyHolders> => {
    const [groups, roles] = await Promise.all([client.permissionTree(), client.roles.list({ page: 1, pageSize: 200 })])
    const nodes = new Map(groups.flatMap((g) => flat(g.permissions)).map((n) => [n.key, n]))
    const held = await Promise.all(roles.items.filter((r) => r.active).map(async (r) => ({ id: r.id, label: r.label, keys: new Set((await client.rolePermissions(r.id)).keys) })))
    return {
      roles: Object.fromEntries((keys ?? []).map((k) => {
        const enough = [k, ...(nodes.get(k)?.included_in ?? []).map((b) => b.key)]
        return [k, held.filter((r) => enough.some((x) => r.keys.has(x))).map(({ id, label }) => ({ id, label }))]
      })),
      labels: new Map([...nodes].map(([k, n]) => [k, n.label])),
    }
  }, { errors: 'inline' })
}
