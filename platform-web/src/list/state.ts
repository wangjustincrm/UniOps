// What one list instance shows: search, sort, page, page size and the filter bar's rules (FE §4.1.6, row 9a).
//
// `state: "local"` keeps it in the instance; `state: "url"` (a page's main list) keeps it in the page URL, written as
// the API's own query string (contract §6.2: `q`, `sort`, `page`, `size`, repeated `filter=<field>:<op>:<JSON>`), so a
// link or a reload opens the same list. Read back from a URL, only what this list offers is kept: an unknown field,
// operator or value form is dropped, never sent. A personal field is never in a filter bar (defineList refuses it), so
// a personal value never reaches the URL (contract §6.6).
import { useEffect, useState } from 'react'

import type { FieldMeta, FilterOp, ResourceDef } from '../defs/types'
import type { SortDescriptor } from '../ui'

export interface FilterRule { readonly field: string; readonly op: FilterOp; readonly value: unknown }

export interface ListState {
  readonly q: string
  readonly sort: SortDescriptor | undefined
  readonly page: number
  readonly size: number
  readonly filters: readonly FilterRule[]
  /** The record the list opened in its sheet (a page list: `open` in the URL, so a link opens it too). */
  readonly open?: string
}

export type StateMode = 'local' | 'url'

export const ruleText = (r: FilterRule): string => `${r.field}:${r.op}:${JSON.stringify(r.value)}`

export function sortText(sort: SortDescriptor | undefined): string | undefined {
  return sort ? `${sort.direction === 'descending' ? '-' : ''}${String(sort.column)}` : undefined
}

/** The state as URL parameters, defaults left out so a plain list has a plain URL. */
export function toParams(s: ListState, defaults: ListState): URLSearchParams {
  const p = new URLSearchParams()
  if (s.q) p.set('q', s.q)
  const sort = sortText(s.sort)
  if (sort && sort !== sortText(defaults.sort)) p.set('sort', sort)
  if (s.page > 1) p.set('page', String(s.page))
  if (s.size !== defaults.size) p.set('size', String(s.size))
  for (const r of s.filters) p.append('filter', ruleText(r))
  if (s.open) p.set('open', s.open)
  return p
}

/** A URL's parameters as state; only fields, operators and sizes this list offers survive. */
export function fromParams(p: URLSearchParams, res: ResourceDef, filterable: readonly string[], defaults: ListState): ListState {
  const size = Number(p.get('size'))
  const page = Number(p.get('page'))
  const sortRaw = p.get('sort') ?? ''
  const sortField = sortRaw.replace(/^-/, '')
  const filters: FilterRule[] = []
  const open = p.get('open')
  for (const raw of p.getAll('filter')) {
    const [field, op, ...rest] = raw.split(':')
    const meta = res.fields[field]
    if (!meta || !filterable.includes(field) || !meta.ops.includes(op as FilterOp)) continue
    try {
      const value: unknown = JSON.parse(rest.join(':'))
      if (valueFits(meta, value)) filters.push({ field, op: op as FilterOp, value })
    } catch { /* not JSON: dropped */ }
  }
  return {
    q: (p.get('q') ?? '').slice(0, MAX_Q),
    sort: sortField && res.source.sort.includes(sortField)
      ? { column: sortField, direction: sortRaw.startsWith('-') ? 'descending' : 'ascending' } : defaults.sort,
    page: Number.isInteger(page) && page >= 1 ? page : 1,
    size: res.source.limits.pageSizes.includes(size) ? size : defaults.size,
    filters,
    ...(open && open.length <= MAX_KEY ? { open } : {}),
  }
}

export const RANGE: ReadonlySet<string> = new Set(['INT', 'DECIMAL', 'MONEY', 'QTY', 'PERCENT', 'DATE', 'INSTANT'])

/** The controls a field gets, as (op, slot) pairs; none when the server offers none of them. */
export function controlsOf(meta: FieldMeta): readonly { readonly op: FilterOp; readonly slot: 'from' | 'to' | 'is' }[] {
  if (RANGE.has(meta.kind)) {
    return ([['>=', 'from'], ['<=', 'to']] as const).filter(([op]) => meta.ops.includes(op)).map(([op, slot]) => ({ op, slot }))
  }
  return meta.ops.includes('=') ? [{ op: '=', slot: 'is' }] : []
}

const MAX_Q = 200  // contract §6.2 maxQ
const MAX_KEY = 200
const NUMBER_TEXT = /^-?(0|[1-9][0-9]*)(\.[0-9]+)?$/
const DAY_TEXT = /^[0-9]{4}-[0-9]{2}-[0-9]{2}$/

/** A value the server would take for this field's kind (contract §6.4), in the forms the filter bar writes. */
export function valueFits(meta: FieldMeta, value: unknown): boolean {
  switch (meta.kind) {
    case 'INT': return Number.isInteger(value)
    case 'DECIMAL': case 'MONEY': case 'QTY': case 'PERCENT': return typeof value === 'string' && NUMBER_TEXT.test(value)
    case 'DATE': return typeof value === 'string' && DAY_TEXT.test(value)
    case 'INSTANT': return typeof value === 'object' && value !== null && typeof (value as { day?: unknown }).day === 'string'
      && DAY_TEXT.test((value as { day: string }).day) && Object.keys(value).length === 1
    case 'BOOL': return typeof value === 'boolean'
    case 'ENUM': return typeof value === 'string' && (meta.enum ?? []).some((o) => o.value === value)
    default: return typeof value === 'string'
  }
}

/** The instance's state; in `url` mode it is read from and written to the page URL (replaceState: no history entry
 *  per keystroke), and Back or Forward to another URL of the page reads it again. */
export function useListState(mode: StateMode, defaults: ListState, read: (p: URLSearchParams) => ListState) {
  const [state, setState] = useState<ListState>(() =>
    mode === 'url' ? read(new URLSearchParams(window.location.search)) : defaults)
  useEffect(() => {
    if (mode !== 'url') return
    const again = () => setState(read(new URLSearchParams(window.location.search)))
    window.addEventListener('popstate', again)
    return () => window.removeEventListener('popstate', again)
  }, [mode])  // `read` comes from the same definition each render
  const update = (next: ListState) => {
    setState(next)
    if (mode === 'url') {
      const search = toParams(next, defaults).toString()
      const url = `${window.location.pathname}${search ? `?${search}` : ''}${window.location.hash}`
      if (url !== `${window.location.pathname}${window.location.search}${window.location.hash}`) {
        window.history.replaceState(window.history.state, '', url)  // the router's own state object is kept
      }
    }
  }
  return [state, update] as const
}
