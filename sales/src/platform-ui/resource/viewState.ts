import type { Filter, QuerySpec, SortKey } from './querySpec'
import { clampWidth } from '../lib/columnWidth'

// One JSON object holds everything a list view is: the query (filters, sort,
// group, search, paging, history) and the layout (column order and which
// columns show). Saved views (design §13.19) store exactly this — so it is
// versioned, and the server flags a stored view of another version.
//
// Layout: `columns` is the display order and also lists the extra columns
// (fields the page does not show by itself) that are switched on; `hidden`
// lists the page's own columns that are switched off.

export const VIEW_STATE_VERSION = 1

export interface ViewState {
  version: typeof VIEW_STATE_VERSION
  sort: SortKey[]
  group: SortKey[]
  filters: Filter[]
  search?: string
  pageSize: number
  columns: string[]
  hidden: string[]
  /** Auto-refresh every N seconds (absent: off). */
  refresh?: number
  /** The first N visible columns stay in place while the table scrolls sideways (absent: the page's default). */
  locked?: number
  /** Column widths a person set, column id → px (absent: the column fits its content). */
  widths?: Record<string, number>
}

/** At most this many locked columns (the server's MAX_LOCKED). */
export const MAX_LOCKED = 3

export interface Layout {
  columns: string[]
  hidden: string[]
  /** Auto-refresh every N seconds (absent: off). */
  refresh?: number
  /** Locked columns (absent: the page's default). */
  locked?: number
  /** Column widths set by resizing, column id → px (the server's MIN_WIDTH…MAX_WIDTH). */
  widths?: Record<string, number>
}

export { MIN_WIDTH, MAX_WIDTH } from '../lib/columnWidth'

/** The auto-refresh choices, in seconds (0 = off). */
export const AUTO_REFRESH = [0, 30, 60, 300] as const

export const emptyLayout = (): Layout => ({ columns: [], hidden: [] })

export function viewStateOf(spec: QuerySpec, layout: Layout): ViewState {
  return normalizeView({
    version: VIEW_STATE_VERSION, sort: spec.sort ?? [], group: spec.group ?? [], filters: spec.filters ?? [],
    search: spec.search, pageSize: spec.pageSize,
    columns: layout.columns, hidden: layout.hidden, refresh: layout.refresh, locked: layout.locked, widths: layout.widths,
  })
}

/** The query half of a view, on page 1. */
export function specOf(view: ViewState): QuerySpec {
  return {
    page: 1, pageSize: view.pageSize, sort: view.sort, group: view.group, filters: view.filters, search: view.search,
  }
}

export const layoutOf = (view: ViewState): Layout => ({ columns: view.columns, hidden: view.hidden,
  ...(view.refresh ? { refresh: view.refresh } : {}), ...(view.locked !== undefined ? { locked: view.locked } : {}),
  ...(view.widths ? { widths: view.widths } : {}) })

/** Every part present and in one shape, so two states compare as text. */
export function normalizeView(v: Partial<ViewState>): ViewState {
  const sortKey = (k: SortKey) => ({ field: k.field, desc: !!k.desc })
  return {
    version: VIEW_STATE_VERSION,
    sort: (v.sort ?? []).map(sortKey),
    group: (v.group ?? []).map(sortKey),
    filters: (v.filters ?? []).map((f) => ({ field: f.field, op: f.op, value: f.value ?? null })),
    ...(v.search?.trim() ? { search: v.search.trim() } : {}),
    pageSize: v.pageSize ?? 50,
    columns: v.columns ?? [],
    hidden: v.hidden ?? [],
    ...(v.refresh ? { refresh: v.refresh } : {}),
    ...(typeof v.locked === 'number' ? { locked: Math.max(0, Math.min(MAX_LOCKED, Math.floor(v.locked))) } : {}),  // 0 is a choice: none
    ...(widthsOf(v.widths) ? { widths: widthsOf(v.widths) } : {}),
  }
}

/** Widths in one shape (sorted by column, whole px within the limits); none: undefined. */
function widthsOf(w: Record<string, number> | undefined): Record<string, number> | undefined {
  const pairs = Object.entries(w ?? {}).filter(([, n]) => typeof n === 'number' && Number.isFinite(n))
    .map(([k, n]) => [k, clampWidth(n)] as const).sort(([a], [b]) => a.localeCompare(b))
  return pairs.length ? Object.fromEntries(pairs) : undefined
}

export const sameView = (a: Partial<ViewState>, b: Partial<ViewState>): boolean =>
  JSON.stringify(normalizeView(a)) === JSON.stringify(normalizeView(b))

export const serializeView = (view: ViewState): string => JSON.stringify(normalizeView(view))

/** A stored view, or null when it is not one this version can read. */
export function parseView(text: string): ViewState | null {
  try {
    const v = JSON.parse(text) as Partial<ViewState>
    if (v?.version !== VIEW_STATE_VERSION || !Array.isArray(v.sort) || !Array.isArray(v.filters)) return null
    return normalizeView(v)
  } catch {
    return null
  }
}
