import type { HttpClient } from './ResourceClient'

/** A node as a tree's API gives it (platform tree_api.py). */
export interface TreeNode {
  id: number
  parent_id: number | null
  depth: number
  version: number | null
  kind?: string
  name?: string
  code?: string | null
  auto_created?: boolean
  active?: boolean
  child_count: number
}
export interface PathPart { id: number; name: string | null }
export interface FoundNode extends TreeNode { path: PathPart[] }
export interface TreeMeta {
  /** kind → the kinds it may sit under ("" = the top level). */
  kinds: Record<string, string[]>
  kind_order: string[]
  /** Kinds named by a code (a province: ON): kind → its codes (null: any). The code is required and fixed. */
  coded?: Record<string, string[] | null>
  /** Kinds a person never adds (seeded). */
  reserved?: string[]
  /** Kinds that are the node OF something (a partner, a GLN): its label, and the choices (null: typed). */
  refs?: Record<string, { label: string; options: { value: string; label: string }[] | null }>
  /** Whether nodes are ever made automatically (to review). False: TreePage offers no "To review". */
  reviewable?: boolean
}

export interface TreeClient {
  meta(): Promise<TreeMeta>
  children(parent: number | null): Promise<TreeNode[]>
  search(q: string, opts?: { limit?: number; autoCreated?: boolean }): Promise<FoundNode[]>
  paths(ids: number[]): Promise<Record<string, PathPart[]>>
  add(body: { parent_id: number | null; kind: string; name: string | null; code?: string | null; ref?: string | null }): Promise<TreeNode>
  rename(id: number, version: number | null, body: { name?: string; code?: string | null }): Promise<TreeNode>
  move(id: number, parentId: number | null): Promise<TreeNode>
  deactivate(id: number): Promise<TreeNode>
  activate(id: number): Promise<TreeNode>
  reviewed(id: number): Promise<TreeNode>
}

/** The client of one tree's API at `base` (e.g. "/trees/places"). */
export function createTreeClient(http: HttpClient, base: string): TreeClient {
  const b = base.replace(/\/$/, '')
  return {
    meta: () => http.get(`${b}/rules`),
    children: (parent) => http.get(`${b}/children${parent == null ? '' : `?parent=${parent}`}`),
    search: (q, opts) => {
      const p = new URLSearchParams({ q, limit: String(opts?.limit ?? 30) })
      if (opts?.autoCreated !== undefined) p.set('auto_created', String(opts.autoCreated))
      return http.get(`${b}/search?${p.toString()}`)
    },
    paths: (ids) => (ids.length ? http.get(`${b}/paths?ids=${ids.join(',')}`) : Promise.resolve({})),
    add: (body) => http.post(b, body),
    rename: (id, version, body) => http.put(`${b}/${id}${version == null ? '' : `?version=${version}`}`, body),
    move: (id, parentId) => http.post(`${b}/${id}/move`, { parent_id: parentId }),
    deactivate: (id) => http.post(`${b}/${id}/deactivate`),
    activate: (id) => http.post(`${b}/${id}/activate`),
    reviewed: (id) => http.post(`${b}/${id}/reviewed`),
  }
}

// Which client serves a tree a list's field is filed under (FieldMeta.tree, a record type key). The module registers
// its trees once; platform-ui never names them.
const SOURCES = new Map<string, TreeClient>()
export const registerTree = (key: string, client: TreeClient) => { SOURCES.set(key, client) }
export const treeClientOf = (key: string | undefined): TreeClient | undefined => (key ? SOURCES.get(key) : undefined)

/** "Retail › Loblaws › Ontario": a path's names, an unnamed (hidden) one as "…". */
export const pathText = (path: PathPart[], sep = ' › ') => path.map((p) => p.name ?? '…').join(sep)
