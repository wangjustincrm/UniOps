import { todayDate } from '@/platform-ui'
import { api } from '@/lib/api'

// Sales by customer group / place (sales-api GET /reports/rollup, app/services/rollup.py): one level of a tree.

export type RollupTree = 'customer-groups' | 'places'

/** How many orders took which value: an online order's own total, an invoice, or none yet (0). */
export interface ValueBasis { order_total: number; invoiced: number; not_invoiced: number }
export interface Measures { orders: number; ea: number; value: string; value_basis: ValueBasis }
export interface RollupRow extends Measures {
  id: number
  name: string
  kind: string
  child_count: number
  active?: boolean
}
export interface RollupLevel {
  tree: RollupTree
  from: string
  to: string
  /** The Orders list's Received filter for the same days (both ends included). */
  received_between: [string, string]
  parent: { id: number; name: string; kind: string } | null
  totals: Measures
  /** What is filed at the parent itself (not under one of its rows); null at the top. */
  here: Measures | null
  unfiled: Measures
  rows: RollupRow[]
}

export function fetchRollup(tree: RollupTree, from: string, to: string, parent?: number): Promise<RollupLevel> {
  const p = new URLSearchParams({ tree, from, to })
  if (parent != null) p.set('parent', String(parent))
  return api.get<RollupLevel>(`/reports/rollup?${p.toString()}`)
}

/** This year so far: 1 January to today (the viewer's calendar). */
export function thisYear(today = todayDate()): { from: string; to: string } {
  return { from: `${today.slice(0, 4)}-01-01`, to: today }
}
