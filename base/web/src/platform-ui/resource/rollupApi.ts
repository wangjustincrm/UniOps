import type { HttpClient } from './ResourceClient'

// The server's rollup_router (uniops_base/rollup.py): one level of a tree, measured over a list's records — each node's
// records filed at it or below it, the parent's total, what is filed at the parent itself and what is filed nowhere.

export interface RollupMeasures {
  count: number
  /** field → sum, as text (only the fields this person may see whole). */
  sums: Record<string, string>
  /** The records counted apart by one field (in the order the server declares its values). */
  split?: { value: unknown; count: number }[]
}

export interface RollupRow extends RollupMeasures {
  id: number
  name: string
  kind: string | null
  /** Whether a level below this node has anything to show. */
  more: boolean
}

export interface RollupLevel {
  parent: { id: number; name: string } | null
  /** The person reads the tree: every node is listed, empty ones too (else only those with records). */
  every_node: boolean
  rows: RollupRow[]
  total: RollupMeasures
  /** Filed at the parent itself (null at the top). */
  here: RollupMeasures | null
  unfiled: RollupMeasures
  /** field → why its sum is not given to this person, in words. */
  withheld: Record<string, string> | null
  split_field: string | null
}

export interface RollupClient {
  /** A key for the queries (the path). */
  path: string
  level: (parent: number | null) => Promise<RollupLevel>
}

export function createRollupClient(http: HttpClient, path: string): RollupClient {
  return { path, level: (parent) => http.get<RollupLevel>(parent === null ? path : `${path}?parent=${parent}`) }
}
