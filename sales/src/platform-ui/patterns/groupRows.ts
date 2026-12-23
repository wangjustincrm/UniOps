import { useQueries } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import type { RemoteGroups } from '../primitives/DataTable'
import { groupKey } from '../primitives/groupKey'
import { queryKeys } from '../resource/queryKeys'
import type { GroupCount, Page, QuerySpec } from '../resource/querySpec'

/** Rows a group reads at a time ("Show 50 more"). */
export const GROUP_PAGE = 50

/** The list's query without what the groups' reads set themselves: what, changed, folds every group again. */
const baseOf = (spec: QuerySpec) => ({ ...spec, page: 1, pageSize: GROUP_PAGE, within: undefined })

/** A grouped list's rows, a group at a time (user 2026-12-23): the list itself reads only its groups (their counts and
 *  totals over the whole result); each group starts folded and, opened, reads its own rows (`within`), GROUP_PAGE at
 *  a time. Every group is reachable whatever its size — no page of the list holds them all.
 *  Off (no grouping, or the groups not known yet): no reads, `remote` undefined, the rows are the list's own page. */
export function useGroupRows<T>(opts: {
  resource: { basePath: string; list: (spec: QuerySpec) => Promise<Page<T>> }
  spec: QuerySpec
  groups?: GroupCount[]
  rowKey: (row: T) => string | number
  enabled: boolean
  /** Following rows in progress, as the list's own read does. */
  refetchInterval?: (rows: T[]) => number | false
}): { rows: T[]; remote?: RemoteGroups; fetching: boolean } {
  const { resource, spec, groups, rowKey, enabled, refetchInterval } = opts
  const on = enabled && !!spec.group?.length && !!groups
  const base = baseOf(spec)
  const baseKey = JSON.stringify(base)
  // Which groups are open (any level) and how many pages each open innermost group shows; a new query folds them all.
  const [state, setState] = useState<{ base: string; open: Set<string>; pages: Map<string, number> }>(
    () => ({ base: baseKey, open: new Set(), pages: new Map() }))
  const cur = state.base === baseKey ? state : { base: baseKey, open: new Set<string>(), pages: new Map<string, number>() }
  if (cur !== state) setState(cur)

  const leaves = useMemo(() => (on ? groups!.map((g) => ({ values: g.key, key: groupKey(g.key), count: g.count })) : []), [on, groups])
  const openLeaves = leaves.filter((g) => g.values.every((_, l) => cur.open.has(groupKey(g.values.slice(0, l + 1)))))
  const reads = openLeaves.flatMap((g) => Array.from({ length: cur.pages.get(g.key) ?? 1 }, (_, i) => ({ g, page: i + 1 })))
  const results = useQueries({
    queries: reads.map(({ g, page }) => {
      const s: QuerySpec = { ...base, within: g.values, page }
      return {
        queryKey: [...queryKeys.list(resource), s],
        queryFn: () => resource.list(s),
        refetchInterval: (q: { state: { data?: Page<T> } }) => (refetchInterval?.(q.state.data?.items ?? []) || false),
        refetchIntervalInBackground: false,
      }
    }),
  })

  const byLeaf = new Map<string, { ids: string[]; rows: T[]; loading: boolean; error: boolean; retry: () => void }>()
  const seen = new Set<string>()  // a row that moved while the pages were read (a live list): once
  reads.forEach(({ g }, i) => {
    const r = results[i]
    const e = byLeaf.get(g.key) ?? { ids: [], rows: [], loading: false, error: false, retry: () => {} }
    for (const row of r.data?.items ?? []) {
      const id = String(rowKey(row))
      if (seen.has(id)) continue
      seen.add(id)
      e.rows.push(row)
      e.ids.push(id)
    }
    e.loading ||= r.isLoading
    e.error ||= r.isError
    const again = e.retry
    e.retry = () => { again(); if (r.isError) void r.refetch() }
    byLeaf.set(g.key, e)
  })

  if (!on) return { rows: [], fetching: false }
  const count = new Map(leaves.map((g) => [g.key, g.count]))
  const remote: RemoteGroups = {
    keys: leaves.map((g) => g.values),
    isOpen: (k) => cur.open.has(k),
    toggle: (k) => setState((s) => {
      const open = new Set(s.open)
      const pages = new Map(s.pages)
      if (open.has(k)) { open.delete(k); pages.delete(k) } else open.add(k)  // folded: back to its first page
      return { ...s, open, pages }
    }),
    loaded: (k) => {
      const e = byLeaf.get(k)
      if (!e) return undefined
      const shown = (cur.pages.get(k) ?? 1) * GROUP_PAGE
      const left = (count.get(k) ?? 0) - shown
      return {
        ids: e.ids, loading: e.loading, error: e.error, retry: e.retry,
        next: left > 0 ? Math.min(GROUP_PAGE, left) : undefined,
        more: left > 0 ? () => setState((s) => ({ ...s, pages: new Map(s.pages).set(k, (s.pages.get(k) ?? 1) + 1) })) : undefined,
      }
    },
  }
  return { rows: openLeaves.flatMap((g) => byLeaf.get(g.key)?.rows ?? []), remote, fetching: results.some((r) => r.isFetching) }
}
