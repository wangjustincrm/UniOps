import { api } from '@/lib/api'

// Sales by customer group / place (sales-api GET /reports/rollup, app/services/rollup.py): one level of a tree.

export type RollupTree = 'customer-groups' | 'places'

export interface Measures {
  orders: number
  /** Shipped EA net of returns. */
  ea: number
  /** The goods value when the range holds one currency; null when it holds several (then read `values`). */
  value: string | null
  values: Record<string, string>
  /** How many orders are online (their subtotal net of refunds) and retail (their lines at the PO price). */
  channels: { online: number; retail: number }
}
export interface RollupRow extends Measures {
  id: number
  name: string
  kind?: string
  child_count: number
  active?: boolean
}
export interface RollupLevel {
  tree: RollupTree
  from: string
  to: string
  currencies: string[]
  /** The Orders list's Received filter for the same days (both ends included). */
  received_between: [string, string]
  /** The Order statuses the report leaves out (Draft, Cancelled): the Orders list's filter for the same orders. */
  excluded_statuses: string[]
  parent: { id: number; name: string; kind: string } | null
  totals: Measures
  /** What is filed at the parent itself (not under one of its rows); null at the top. */
  here: Measures | null
  unfiled: Measures
  rows: RollupRow[]
}

/** No dates: the server's default, this year to today (the business day, Toronto). */
export function fetchRollup(tree: RollupTree, days: { from: string; to: string } | null, parent?: number): Promise<RollupLevel> {
  const p = new URLSearchParams({ tree, ...(days ?? {}) })
  if (parent != null) p.set('parent', String(parent))
  return api.get<RollupLevel>(`/reports/rollup?${p.toString()}`)
}

/** A level's rows, with what is filed at the parent itself as a row of its own first (id −parent: not a node), so the
 *  rows under a node add up to it. */
export function withHere(level: RollupLevel): RollupRow[] {
  const { here, parent } = level
  if (!here || !parent || here.orders === 0) return level.rows
  return [{ ...here, id: -parent.id, name: `(at ${parent.name} itself)`, child_count: 0 }, ...level.rows]
}
