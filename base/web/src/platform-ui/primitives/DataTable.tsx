import { useContext, Fragment, createElement, isValidElement, useEffect, useLayoutEffect, useMemo, useRef, useState, type ComponentType, type KeyboardEvent, type ReactNode } from 'react'
import {
  getCoreRowModel, useReactTable,
  type ColumnDef, type Row, type SortingState, type Updater,
} from '@tanstack/react-table'
import { ArrowUpDown, ChevronDown, ChevronLeft, ChevronRight, GripVertical } from 'lucide-react'
import { Button, Input, Pagination, Skeleton, SkeletonRow } from './shell'
import { DropdownMenu, type MenuItem } from './DropdownMenu'
import { useElementWidth } from './useResponsive'
import { HelpTip, TourMark, useTourStop } from '../help'
import { ColumnHeader, groupName, type ColumnHeaderProps } from './ColumnHeader'
import { cn } from '../lib/cn'
import { CellLinkContext, RowRecordContext, type CellRef, type OwnRecord } from './cellLink'
import { EmptyState, ErrorState } from './States'
import { useSynced } from './useSynced'
import { groupKey } from './groupKey'
import { TableCard } from './TableCard'
import { useDelayed } from './useDelayed'
import { clickOpensRow } from './rowClick'

export type { ColumnDef } from '@tanstack/react-table'

/** Rows arrive ordered by the group fields; this says which they are and how
 *  many rows each group has in the whole result (not just this page). */
export interface Grouping<T> {
  /** One per level, outermost first. */
  levels: { id: string; label: string }[]
  value: (row: T, id: string) => unknown
  /** Count per group: key = the values of levels 0…n as JSON (see groupKey). */
  counts: Map<string, number>
  format?: (id: string, value: unknown) => ReactNode
  /** More groups exist than the counts cover. */
  truncated?: boolean
  /** What a group header shows after its count (e.g. its totals), by the same key. */
  summary?: Map<string, ReactNode>
  /** The groups are read one by one (a server list, user 2026-12-23): every group's header shows, from `keys`,
   *  whatever rows are loaded; a group starts folded and its rows come when it is opened, a page at a time. */
  remote?: RemoteGroups
}

/** A grouped server list's groups (ListPage useGroupRows): all of them, each opened and read on its own. */
export interface RemoteGroups {
  /** Every innermost group's values, outermost first, in group order (the list's `groups`). */
  keys: unknown[][]
  /** Whether the group (key = groupKey of its first n values) is open. */
  isOpen: (key: string) => boolean
  toggle: (key: string) => void
  /** An open innermost group: its rows' ids (as getRowId gives them) read so far, in order; how many "more" reads. */
  loaded: (key: string) => { ids: string[]; loading: boolean; error: boolean; next?: number; more?: () => void; retry?: () => void } | undefined
}

export interface SortValue {
  id: string
  desc: boolean
}

export interface DataTableProps<T> {
  columns: ColumnDef<T, unknown>[]
  rows: T[]
  rowKey: (row: T) => string | number
  onRowClick?: (row: T) => void
  loading?: boolean
  /** Rows are being fetched again (a refresh, a new page / sort / filter): a bar
   *  on the card's top edge and aria-busy, after a short delay. */
  fetching?: boolean
  /** The rows shown belong to the previous query (kept while the new one loads): dimmed. */
  stale?: boolean
  /** A user's own Refresh: the bar at once (no delay), for as long as the caller keeps it on. */
  busyNow?: boolean
  /** Rows (by rowKey) a refresh brought or changed: a brief highlight. */
  highlight?: ReadonlySet<string | number>
  /** The card's height: 'viewport' fills what is left of the page's view (the rows scroll inside,
   *  the header and the totals stay; a short list shrinks to its rows), a number caps it in px. */
  fit?: 'viewport' | number
  /** The status row pinned to the card's bottom (TableStatusBar), given the pages to show on its right. */
  statusBar?: (pagination: ReactNode) => ReactNode
  /** Shown instead of the table when set. */
  errorMessage?: string | null
  onRetry?: () => void
  emptyTitle?: string
  /** Under the empty title: why it is empty and what to do. */
  emptyText?: string
  /** Under them: e.g. Clear filters. */
  emptyAction?: ReactNode
  /** The sort keys in priority order (one or several); only the `sortable`
   *  column ids get a header button, which sorts by that column alone. */
  sort?: SortValue | SortValue[] | null
  sortable?: string[]
  onSortChange?: (sort: SortValue) => void
  /** A column's tools (e.g. its menu, its search): shown with the header's other tools when it is pointed at or
   *  focused, over its right side (the user, 2026-11-30: quiet headers). */
  headerAddon?: (columnId: string) => ReactNode
  /** Grouping by a column from its header (a button beside the sort; grouped, its mark is the button): ColumnHeader's `group`. */
  columnGroup?: (columnId: string) => ColumnHeaderProps['group']
  /** What is on for a column (e.g. its search): always shown after its title, as its sort arrow is. */
  headerMarks?: (columnId: string) => ReactNode
  /** A sorted column's third state (none → ascending → descending → none): its sort removed. Absent: back to ascending. */
  onSortClear?: (columnId: string) => void
  /** Widths a person set, column id → content px (absent: the column fits its content). */
  widths?: Record<string, number>
  /** Given: columns can be resized (a header's right edge; ← → on it; double-click or Enter fits), the widths kept by
   *  the caller (a list's view). */
  onWidthsChange?: (widths: Record<string, number>) => void
  /** A narrow first header cell (e.g. the column chooser); its body cells stay empty. */
  leadingHeader?: ReactNode
  /** A row between the toolbar and the table (e.g. the active sort / filter chips). */
  chips?: ReactNode
  /** Nested, collapsible group header rows with their counts. */
  grouping?: Grouping<T>
  /** First in the toolbar row (e.g. the view picker). */
  leading?: ReactNode
  /** Right after the search box (e.g. the search panel, then the view's Save / Reset). */
  afterSearch?: ReactNode
  /** Columns can be dragged to a new place: `id` goes before `beforeId` (null = last).
   *  The keyboard way is the column chooser's ↑ ↓. */
  onColumnMove?: (id: string, beforeId: string | null) => void
  /** A header's grip is being dragged (its column id), or the drag ended (null): e.g. the Grouping row
   *  becomes a drop target. A drop on a header moves the column; a drop elsewhere is that target's. */
  onColumnDrag?: (id: string | null) => void
  /** A controlled search box, applied on Enter. */
  /** `hint`: the box's placeholder (what it looks in); default "Search…". */
  search?: { value: string; onSubmit: (value: string) => void; hint?: string }
  /** Controls placed after the search box (e.g. filters), and actions on the right. */
  filters?: ReactNode
  toolbar?: ReactNode
  pagination?: {
    page: number
    pageSize: number
    total: number
    onPageChange: (page: number) => void
    onPageSizeChange: (size: number) => void
  }
  /** The table's accessible name. */
  ariaLabel?: string
  /** `compact`: the tighter cells of a panel inside a page (LocalTable). */
  density?: 'normal' | 'compact'
  /** One cell per column under the rows (e.g. totals). */
  footer?: ReactNode[]
  /** Per-row class and data-* attributes (e.g. a highlighted row). */
  rowAttrs?: (row: T) => RowAttrs
  /** The record each row is (a list of items: the item). A cell naming it is not a link: the row itself opens it
   *  (a list never links a row to its own record). Only this table's rows: a table inside a row's sheet has its own. */
  rowRecord?: (row: T) => OwnRecord | undefined
  /** A row's detail under it, opened by the ▸ in its first cell; null = nothing to open. */
  expand?: (row: T) => ReactNode | null
  /** Under this width (px, the table's own box) each row is a card: its title, its badges and
   *  "label: value" lines (column meta `card`), and a Sort menu instead of the headers. Default
   *  640; false keeps the table at every width. */
  cardsBelow?: number | false
  /** The first N columns (whatever is first now) stay in place while the table scrolls sideways; default 1,
   *  0 none. Only as many as fit in half the table's width are frozen (the header's title says so). The table
   *  only, never the cards. */
  locked?: number
  /** How many of the locked columns are frozen now (fewer on a narrow window): e.g. for the column chooser's note. */
  onFrozenChange?: (frozen: number) => void
  /** In a card, at most this many lines when a row opens (the rest is in the record); every line otherwise. */
  cardLines?: number
}

interface GroupHead { key: string; level: number; id: string; label: string; value: unknown; count?: number; summary?: ReactNode; open: boolean }
/** Under an open group of a remote grouping: how many of its rows are shown, and reading more (or again). */
interface GroupStatus { key: string; level: number; shown: number; count?: number; loading: boolean; error: boolean; next?: number; more?: () => void; retry?: () => void }
/** What comes between rows: a group's header, or a group's status line. */
type Between = { head: GroupHead } | { status: GroupStatus }

export type RowAttrs = { className?: string } & { [data: `data-${string}`]: string | boolean | undefined }

/** The table view: rows, a sortable header, a search box, paging and the
 *  empty / loading / error states. It knows nothing about the API or the
 *  query contract — QueryTable (patterns) adapts it to a QuerySpec. */
/** The frozen first column's right edge: a line, so the rows passing under it read apart. */
/** The leading cell (the chooser, a row's ▸): exactly 2rem wide, where the frozen first column starts. */
const LEAD = 'w-8 min-w-8 max-w-8 px-1.5'
/** A table's own column (a row's checkbox, its ⋯ menu), not a field's: its id starts with "__". */
const isOwnColumn = (id: string) => id.startsWith('__')
/** Under this box width, a header name with no set width may take two lines instead of widening its column. */
const NARROW_TABLE = 1024
const FROZEN_EDGE = 'shadow-[inset_-1px_0_0_0_var(--color-neutral-200,#e5e7eb)]'

export function DataTable<T>({
  columns, rows, rowKey, onRowClick, loading, fetching, stale, busyNow, highlight, fit, statusBar, errorMessage, onRetry, emptyTitle = 'Nothing here yet', emptyText, emptyAction,
  sort, sortable = [], onSortChange, onSortClear, widths, onWidthsChange, headerAddon, columnGroup, headerMarks, leadingHeader, chips, grouping, leading, afterSearch, onColumnMove, onColumnDrag, search, filters,
  toolbar, pagination, ariaLabel, density = 'normal', footer, rowAttrs, rowRecord, expand, cardsBelow = 640, cardLines = 6, locked = 1, onFrozenChange,
}: DataTableProps<T>) {
  const rootRef = useRef<HTMLDivElement>(null)
  const searchStop = useTourStop({ help: 'list.search', slot: 'list.search' })
  const phoneStop = useTourStop({ help: 'list.phone', slot: 'list.phone' })
  // The table's own tips: its first row (open it), the first row's ▸, the first group, the totals.
  const rowStop = useTourStop({ help: 'list.rowOpen', slot: 'list.rowOpen' })
  const detailStop = useTourStop({ help: 'list.rowDetails', slot: 'list.rowDetails' })
  const groupStop = useTourStop({ help: 'list.groups', slot: 'list.groups' })
  const totalsStop = useTourStop({ help: 'list.totals', slot: 'list.totals' })
  const width = useElementWidth(rootRef)
  const cards = cardsBelow !== false && width !== null && width > 0 && width < cardsBelow
  const cellPad = density === 'compact' ? 'px-2 py-1' : 'px-3 py-2'
  const [dragging, setDragging] = useState<string | null>(null)
  // A column being resized: its width while the edge is dragged (kept by the caller once let go).
  const [draft, setDraft] = useState<{ id: string; px: number } | null>(null)
  const widthOf = (id: string): number | undefined => (draft?.id === id ? draft.px : widths?.[id])
  const cycleSort = (id: string, dir: false | 'asc' | 'desc') => {
    if (!onSortChange) return
    if (dir === 'asc') onSortChange({ id, desc: true })
    else if (dir === 'desc' && onSortClear) onSortClear(id)
    else onSortChange({ id, desc: false })
  }
  const [dropOn, setDropOn] = useState<string | null>(null)
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set())
  const [expanded, setExpanded] = useState<Set<string>>(new Set())
  // Cards whose lines past `cardLines` are shown (nothing is ever out of reach on a phone).
  const [allLines, setAllLines] = useState<Set<string>>(new Set())
  const toggleRow = (k: string) => setExpanded((s) => {
    const next = new Set(s)
    if (next.has(k)) next.delete(k)
    else next.add(k)
    return next
  })
  // The leading cell: the header's (e.g. the column chooser) and each row's ▸.
  const leadCell = leadingHeader !== undefined || !!expand
  // Locked columns: each one's left = the leading cell (2rem) + the measured widths of the locked ones before it;
  // only as many as fit in half the table's visible width (a narrow window keeps room to scroll the rest).
  const headRow = useRef<HTMLTableRowElement>(null)
  const [lockWidths, setLockWidths] = useState<number[]>([])
  const want = Math.max(0, Math.min(locked, columns.length))
  // Measured after every render on purpose (a column's width follows its rows, not only `want`); the state is set only
  // when a width moved, so it settles at once.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useLayoutEffect(() => {
    const ths = [...(headRow.current?.querySelectorAll<HTMLElement>('th[data-col]') ?? [])].slice(0, want)
    const next = ths.map((th) => th.getBoundingClientRect().width)
    setLockWidths((prev) => (prev.length === next.length && prev.every((w, i) => Math.abs(w - next[i]) < 0.5) ? prev : next))
  })
  const leadPx = leadCell ? 32 : 0
  let frozenCount = 0
  for (let i = 0, used = leadPx; i < want; i++) {
    const w = lockWidths[i] ?? 0
    if (i > 0 && width && used + w > width / 2) break  // the first always stays (as before); the next only if it fits
    used += w
    frozenCount++
  }
  const freezeLead = want > 0
  useEffect(() => { onFrozenChange?.(cards ? want : frozenCount) }, [frozenCount, want, cards])  // eslint-disable-line react-hooks/exhaustive-deps
  const leftOf = (i: number) => leadPx + lockWidths.slice(0, i).reduce((a, b) => a + b, 0)
  const frozenAt = (i: number) => i < frozenCount
  const frozenStyle = (i: number) => (frozenAt(i) ? { left: leftOf(i) } : undefined)
  const edgeAt = (i: number) => i === frozenCount - 1
  const toggle = (k: string) => setCollapsed((s) => {
    const next = new Set(s)
    if (next.has(k)) next.delete(k)
    else next.add(k)
    return next
  })
  const [searchDraft, setSearchDraft] = useSynced(search?.value ?? '')
  const sorting: SortingState = useMemo(() => (Array.isArray(sort) ? sort : sort ? [sort] : []), [sort])
  const sortableSet = useMemo(() => new Set(sortable), [sortable])
  // A refetch over rows already shown: the bar (after 200 ms); the first load keeps its skeleton rows.
  // A remote grouping has content with no row read yet: its (folded) group headers.
  const hasRows = grouping?.remote ? grouping.remote.keys.length > 0 : rows.length > 0
  const delayed = useDelayed(!!fetching && !(loading && rows.length === 0) && hasRows)
  const busy = delayed || (!!busyNow && hasRows)
  // Rows of the previous query (another page / sort / filter) while the new one loads: dimmed.
  const dim = busy && !!stale

  // TanStack Table hands back functions that change in place: the React compiler leaves this component as written.
  // eslint-disable-next-line react-hooks/incompatible-library
  const table = useReactTable({
    data: rows,
    columns,
    state: { sorting },
    manualSorting: true,
    manualPagination: true,
    enableMultiSort: true,
    rowCount: pagination?.total ?? rows.length,
    getCoreRowModel: getCoreRowModel(),
    getRowId: (row) => String(rowKey(row)),
    onSortingChange: (u: Updater<SortingState>) => {
      const next = typeof u === 'function' ? u(sorting) : u
      if (next[0]) onSortChange?.({ id: next[0].id, desc: next[0].desc })
    },
  })

  // Group headers that start at row i (each level whose value changes there), and whether
  // the row itself is under a collapsed group. Rows (and deeper headers) under a collapsed group are left out.
  const groupsAt = (i: number, all: { original: T }[]): { heads: GroupHead[]; rowHidden: boolean } => {
    if (!grouping) return { heads: [], rowHidden: false }
    const values = grouping.levels.map((l) => grouping.value(all[i].original, l.id))
    const prev = i > 0 ? grouping.levels.map((l) => grouping.value(all[i - 1].original, l.id)) : null
    const first = prev === null ? 0 : values.findIndex((v, j) => String(v ?? null) !== String(prev[j] ?? null))
    const heads: GroupHead[] = []
    if (first !== -1) {
      for (let level = first; level < values.length; level++) {
        const key = groupKey(values.slice(0, level + 1))
        const hiddenByParent = values.slice(0, level).some((_, j) => collapsed.has(groupKey(values.slice(0, j + 1))))
        if (hiddenByParent) break
        const { id, label } = grouping.levels[level]
        heads.push({ key, level, id, label, value: values[level], count: grouping.counts.get(key), summary: grouping.summary?.get(key), open: !collapsed.has(key) })
      }
    }
    return { heads, rowHidden: values.some((_, j) => collapsed.has(groupKey(values.slice(0, j + 1)))) }
  }
  const isOpenKey = (k: string) => (grouping?.remote ? grouping.remote.isOpen(k) : !collapsed.has(k))
  const headOf = (values: unknown[], level: number): GroupHead => {
    const key = groupKey(values.slice(0, level + 1))
    const { id, label } = grouping!.levels[level]
    return { key, level, id, label, value: values[level], count: grouping!.counts.get(key), summary: grouping!.summary?.get(key), open: isOpenKey(key) }
  }
  // The rows in the order shown, and what comes before each (group headers, a group's status line) or after the last.
  // A local grouping: from the rows' own values (groupsAt). A remote one: every group from its keys, each open
  // innermost group's rows as it read them, then its status line while it has more (or is loading, or failed).
  const planOf = (all: Row<T>[]) => {
    const before = new Map<string, Between[]>()
    const hidden = new Set<string>()
    let pending: Between[] = []
    const put = (id: string) => { if (pending.length) { before.set(id, pending); pending = [] } }
    if (!grouping) return { order: all, before, hidden, tail: pending }
    if (!grouping.remote) {
      all.forEach((r, i) => {  // a folded group's header stays before its first row (hidden), as it was
        const { heads, rowHidden } = groupsAt(i, all)
        if (heads.length) before.set(r.id, heads.map((head) => ({ head })))
        if (rowHidden) hidden.add(r.id)
      })
      return { order: all, before, hidden, tail: pending }
    }
    const remote = grouping.remote
    const byId = new Map(all.map((r) => [r.id, r]))
    const order: Row<T>[] = []
    const placed = new Set<string>()
    let prev: string[] = []
    for (const values of remote.keys) {
      const keys = values.map((_, l) => groupKey(values.slice(0, l + 1)))
      let shown = true
      for (let l = 0; l < values.length; l++) {
        if (keys[l] !== prev[l]) pending.push({ head: headOf(values, l) })
        if (!isOpenKey(keys[l])) { shown = false; break }
      }
      prev = keys
      const leaf = keys[keys.length - 1]
      const st = shown ? remote.loaded(leaf) : undefined
      if (!st) continue
      let n = 0
      for (const id of st.ids) {
        const r = byId.get(id)
        if (!r || placed.has(id)) continue  // a row that moved between this group's pages while they were read: once
        placed.add(id)
        put(id)
        order.push(r)
        n++
      }
      const count = grouping.counts.get(leaf)
      if (st.loading || st.error || (count ?? 0) > n) pending.push({ status: { key: leaf, level: values.length - 1, shown: n, count, ...st } })
    }
    return { order, before, hidden, tail: pending }
  }
  const plan = planOf(table.getRowModel().rows)
  const firstHead = [...plan.before.values(), plan.tail].flat().find((b): b is { head: GroupHead } => 'head' in b)?.head.key
  const statusText = (s: GroupStatus) => (
    <>
      {s.loading ? <span>Loading…</span> : s.error ? <span>Could not load these rows.</span>
        : s.count !== undefined && <span className="tabular-nums">{s.shown} of {s.count}</span>}
      {!s.loading && s.error && s.retry && <Button variant="ghost" size="sm" onClick={s.retry}>Try again</Button>}
      {!s.loading && !s.error && s.more && <Button variant="secondary" size="sm" onClick={s.more}>Show {s.next ?? ''} more</Button>}
    </>
  )
  const groupButton = (g: GroupHead) => (
    <button type="button" aria-expanded={g.open} onClick={() => (grouping?.remote ? grouping.remote.toggle(g.key) : toggle(g.key))}
      className="inline-flex items-center gap-1.5 text-sm font-medium text-neutral-800 hover:text-neutral-950">
      {g.open ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
      <span className="text-xs uppercase tracking-wide text-neutral-600">{g.label}:</span>
      {grouping?.format ? grouping.format(g.id, g.value) : String(g.value ?? '(empty)')}
      {g.count !== undefined && <span className="rounded-full bg-neutral-200 px-1.5 text-xs text-neutral-600">{g.count}</span>}
    </button>
  )

  // The tips' rows: the first row shown (a folded group's rows are not), the first shown one with details.
  const shownRows = plan.order.filter((r) => !plan.hidden.has(r.id))
  const firstRowId = shownRows[0]?.id
  // UX round 4 M4: the rows are one Tab stop (a roving tabindex): the last row focused, else the first; the arrows,
  // Home and End move between rows, Enter opens one.
  const [activeRow, setActiveRow] = useState<string | null>(null)
  const rovingRow = activeRow !== null && shownRows.some((r) => r.id === activeRow) ? activeRow : firstRowId
  const firstDetailId = expand ? shownRows.find((r) => expand(r.original) !== null)?.id : undefined
  const pager = pagination && pagination.total > 0 ? (cards ? <TourMark help="list.pages" slot="list.pages" className="inline-flex"><CompactPager {...pagination} /></TourMark> : (<TourMark help="list.pages" slot="list.pages" className="inline-flex">
    {/* The shell's pager: its "Per page" select still has no label (reported to the shell's owners; left out of the
        accessibility check until they change it). Its text reads by itself since the shell's tokens (fg-muted, 4.8:1). */}
    <span data-shell-pagination className="contents">
      <Pagination
        page={pagination.page}
        pageSize={pagination.pageSize}
        total={pagination.total}
        onPageChange={pagination.onPageChange}
        onPageSizeChange={pagination.onPageSizeChange}
        busy={fetching}
      />
    </span>
  </TourMark>)) : null
  const headerById = new Map((table.getHeaderGroups()[0]?.headers ?? []).map((h) => [h.column.id, h]))
  const headerIds = (table.getHeaderGroups()[0]?.headers ?? []).map((h) => h.column.id)
  const headerLabel = (id: string) => {
    const def = headerById.get(id)?.column.columnDef.header
    return typeof def === 'string' ? def : id
  }
  const sortItems: MenuItem[] = cards && onSortChange ? sortable.filter((id) => headerById.has(id)).map((id) => {
    const cur = sorting[0]?.id === id ? sorting[0] : null
    return { label: `${headerLabel(id)}${cur ? (cur.desc ? ' ↓' : ' ↑') : ''}`, onSelect: () => onSortChange({ id, desc: cur ? !cur.desc : false }) }
  }) : []
  // the cards have no headers, so their Group by is here too (UX 19): the header's own toggle; a column that cannot be
  // grouped is left out (a phone menu of refusals is noise; the wide header still says why)
  const groupItems: MenuItem[] = cards && columnGroup ? headerIds.flatMap((id) => {
    const g = columnGroup(id)
    if (!g || (g.level === 0 && g.refusal !== null)) return []
    return [{ label: groupName(headerLabel(id), g.level, !!g.desc), onSelect: g.onToggle }]
  }) : []
  if (sortItems.length && groupItems.length) groupItems[0] = { ...groupItems[0], separated: true }
  const menuName = groupItems.length ? (sortItems.length ? 'Sort or group by' : 'Group by') : 'Sort by'
  const sortMenu = sortItems.length || groupItems.length ? (
    <DropdownMenu label={menuName} align="start" items={[...sortItems, ...groupItems]}
      trigger={<Button variant="secondary" size="sm" aria-label={menuName} ref={phoneStop.attach} data-help="list.phone"><ArrowUpDown className="h-3.5 w-3.5" aria-hidden />{groupItems.length ? (sortItems.length ? 'Sort, group' : 'Group') : 'Sort'}</Button>} />
  ) : null
  const cardLead = cards && leadingHeader !== undefined ? leadingHeader : null

  // A group's header row, or its status line, in the table.
  const tableBetween = (b: Between) => {
    const span = columns.length + (leadCell ? 1 : 0)
    if ('status' in b) return (
      <tr key={`s:${b.status.key}`} data-group-status className="border-t border-neutral-100">
        <td colSpan={span} className="py-1.5 pr-3 text-xs text-neutral-600" style={{ paddingLeft: `${0.75 + (b.status.level + 1) * 1.25}rem` }}>
          <span className={cn('inline-flex items-center gap-2', freezeLead && 'sticky left-3')}>{statusText(b.status)}</span>
        </td>
      </tr>
    )
    const g = b.head
    return (
      <tr key={`g:${g.key}`} ref={g.key === firstHead ? groupStop.attach : undefined} data-help={g.key === firstHead ? 'list.groups' : undefined} className="border-t border-neutral-200 bg-neutral-50/70">
        <td colSpan={span} className="py-1.5 pr-3" style={{ paddingLeft: `${0.75 + g.level * 1.25}rem` }}>
          {/* in view while the table scrolls sideways */}
          <span className={cn('inline-flex items-center', freezeLead && 'sticky left-3')}>
            {groupButton(g)}
            {g.summary && <span data-group-summary className="ml-3 text-xs font-medium text-neutral-600">{g.summary}</span>}
          </span>
        </td>
      </tr>
    )
  }

  // The card view: one card per row (title, badges, "label: value" lines), group headers between
  // them, the totals under them. Same rows, clicks, keys, highlight and details as the table.
  const renderCards = () => {
    // A column's ? shows once per list in the cards: on the first card where a label with that help id
    // is shown (a collapsed card's hidden lines don't count; an opened one picks them up), once per id
    // even when several columns share it, never on every card. The totals block has its own.
    const label = (id: string, help: Set<string> | null) => {
      const h = headerById.get(id)
      if (!h) return id
      const key = h.column.columnDef.meta?.help
      const show = !!key && !!help && !help.has(key)
      if (show) help!.add(key!)
      return <><Render def={h.column.columnDef.header} ctx={h.getContext()} />{show && <HelpTip id={key} className="ml-0.5 h-4 w-4" />}</>
    }
    const cardBetween = (b: Between) => ('head' in b ? (
      <li key={`g:${b.head.key}`} ref={b.head.key === firstHead ? groupStop.attach : undefined} data-help={b.head.key === firstHead ? 'list.groups' : undefined} data-group-head className="bg-neutral-50/70 py-1.5 pr-3" style={{ paddingLeft: `${0.75 + b.head.level * 1}rem` }}>
        {groupButton(b.head)}
        {b.head.summary && <div data-group-summary className="mt-0.5 text-xs font-medium text-neutral-600">{b.head.summary}</div>}
      </li>
    ) : (
      <li key={`s:${b.status.key}`} data-group-status className="flex flex-wrap items-center gap-2 py-1.5 pr-3 text-xs text-neutral-600" style={{ paddingLeft: `${0.75 + (b.status.level + 1) * 1}rem` }}>
        {statusText(b.status)}
      </li>
    ))
    const totalsHelp = new Set<string>()
    const listHelp = new Set<string>()  // each help id once in the list, on the first card that shows its label
    return (
      <>
        <ul aria-label={ariaLabel} aria-busy={busy || (loading && rows.length === 0) || undefined} data-stale={dim || undefined}
          className={cn('divide-y divide-neutral-100 transition-opacity', density === 'compact' ? 'text-xs' : 'text-sm', dim && 'opacity-60')}>
          {loading && rows.length === 0
            ? Array.from({ length: 4 }, (_, i) => <li key={i} className="px-3 py-3"><Skeleton className="h-12" /></li>)
            : plan.order.map((r) => {
              const { className: rowClass, ...rowData } = rowAttrs?.(r.original) ?? {}
              const flash = !!highlight?.has(rowKey(r.original))
              const detail = expand?.(r.original) ?? null
              const isOpen = detail !== null && expanded.has(r.id)
              const cells = r.getVisibleCells()
              const role = (c: (typeof cells)[number]) => c.column.columnDef.meta?.card
              const title = cells.find((c) => role(c) === 'title') ?? cells.find((c) => !role(c))
              const badges = cells.filter((c) => role(c) === 'badge')
              const lead = cells.find((c) => role(c) === 'select')
              const lines = cells.filter((c) => c !== title && !role(c))
              const showAll = !onRowClick || lines.length <= cardLines + 1 || allLines.has(r.id)
              let kept = 0  // a column the user added is always a line; the page's own fold after cardLines
              const shownLines = showAll ? lines : lines.filter((c) => c.column.columnDef.meta?.chosen || kept++ < cardLines)
              const rowHidden = plan.hidden.has(r.id)
              return (
                <Fragment key={r.id}>
                  {(plan.before.get(r.id) ?? []).map(cardBetween)}
                  {!rowHidden && (
                    <li ref={r.id === firstRowId && onRowClick ? rowStop.attach : undefined} data-help={r.id === firstRowId && onRowClick ? 'list.rowOpen' : undefined} {...rowData} data-row-id={r.id} data-row-card data-highlight={flash || undefined}
                      onClick={onRowClick ? (e) => { if (clickOpensRow(e)) onRowClick(r.original) } : undefined}
                      tabIndex={onRowClick ? (r.id === rovingRow ? 0 : -1) : undefined}
                      onFocus={onRowClick ? (e) => { if (e.target === e.currentTarget) setActiveRow(r.id) } : undefined}
                      onKeyDown={onRowClick ? (e) => {
                        if (e.target !== e.currentTarget) return
                        if (e.key === 'Enter') { e.preventDefault(); onRowClick(r.original) } else moveRowFocus(e)
                      } : undefined}
                      className={cn('flex min-w-0 flex-col gap-1.5 px-3 py-2.5',
                        onRowClick && 'cursor-pointer hover:bg-neutral-50 focus-visible:outline focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-primary-500',
                        rowClass, flash && 'bg-primary-50 animate-[platform-flash_2s_ease-out_forwards] motion-reduce:animate-none')}>
                      <div className="flex min-w-0 items-start justify-between gap-2">
                        {lead && <div data-card-select className="pt-0.5"><Render def={lead.column.columnDef.cell} ctx={lead.getContext()} /></div>}
                        <div data-card-title className="min-w-0 flex-1 break-words font-medium text-neutral-900">
                          {title && <Render def={title.column.columnDef.cell} ctx={title.getContext()} />}
                        </div>
                        {badges.length > 0 && (
                          <div className="flex shrink-0 flex-wrap justify-end gap-1">
                            {badges.map((c) => <Fragment key={c.id}><Render def={c.column.columnDef.cell} ctx={c.getContext()} /></Fragment>)}
                          </div>
                        )}
                      </div>
                      {shownLines.length > 0 && (
                        <dl className="grid grid-cols-[fit-content(45%)_minmax(0,1fr)] gap-x-3 gap-y-0.5 text-xs">
                          {shownLines.map((c) => (
                            <div key={c.id} className="contents">
                              <dt className="text-neutral-600 wrap-anywhere">{label(c.column.id, listHelp)}</dt>
                              <dd className="min-w-0 break-words text-neutral-700"><Render def={c.column.columnDef.cell} ctx={c.getContext()} /></dd>
                            </div>
                          ))}
                        </dl>
                      )}
                      {onRowClick && lines.length > cardLines + 1 ? (
                        <button type="button" aria-expanded={allLines.has(r.id)}
                          onClick={() => setAllLines((s) => { const n = new Set(s); if (n.has(r.id)) n.delete(r.id); else n.add(r.id); return n })}
                          className="self-start rounded py-0.5 text-xs text-primary-700 hover:underline">
                          {allLines.has(r.id) ? 'Fewer fields' : `${lines.length - shownLines.length} more fields`}
                        </button>
                      ) : null}
                      {detail !== null && (
                        <div>
                          <button type="button" ref={r.id === firstDetailId ? detailStop.attach : undefined} data-help={r.id === firstDetailId ? 'list.rowDetails' : undefined} aria-expanded={isOpen} onClick={() => toggleRow(r.id)}
                            className="inline-flex items-center gap-1 rounded py-0.5 text-xs text-neutral-600 hover:text-neutral-900">
                            {isOpen ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
                            {isOpen ? 'Hide details' : 'Show details'}
                          </button>
                          {isOpen && <div data-row-detail className="mt-1 rounded bg-neutral-50 p-2">{detail}</div>}
                        </div>
                      )}
                    </li>
                  )}
                </Fragment>
              )
            })}
          {!(loading && rows.length === 0) && plan.tail.map(cardBetween)}
        </ul>
        {footer && hasRows && (
          <div ref={totalsStop.attach} data-help="list.totals" data-card-totals data-stale={dim || undefined}
            className={cn('sticky bottom-0 z-[1] border-t border-neutral-200 bg-neutral-50 px-3 py-2 text-xs font-medium text-neutral-800', dim && 'opacity-60')}>
            {footer[0] && <div className="mb-0.5">{footer[0]}</div>}
            <dl className="grid grid-cols-[fit-content(45%)_minmax(0,1fr)] gap-x-3 gap-y-0.5">
              {footer.map((f, i) => (i === 0 || f === null || f === undefined ? null : (
                <div key={i} className="contents">
                  <dt className="text-neutral-600">{headerIds[i] ? label(headerIds[i], totalsHelp) : null}</dt>
                  <dd>{f}</dd>
                </div>
              )))}
            </dl>
          </div>
        )}
      </>
    )
  }

  return (
    <RowRecordContext.Provider value={(rowRecord as ((row: unknown) => OwnRecord | undefined) | undefined) ?? null}>
    <div ref={rootRef} data-cards={cards || undefined} className="flex min-w-0 flex-col gap-3">
      {(search || toolbar || filters || leading || afterSearch || cardLead || sortMenu) && (
        <div className="flex flex-wrap items-center gap-2">
          {leading}
          {cardLead}
          {sortMenu}
          {search && (
            <Input
              ref={searchStop.attach}
              data-help="list.search"
              aria-label="Search"
              placeholder={search.hint ?? 'Search…'}
              value={searchDraft}
              className="min-w-0 flex-1 basis-40 sm:max-w-xs"
              onChange={(e) => setSearchDraft(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') search.onSubmit(searchDraft.trim())
              }}
            />
          )}
          {afterSearch}
          {filters}
          <div className="ml-auto flex flex-wrap gap-2">{toolbar}</div>
        </div>
      )}

      {chips}

      {errorMessage ? (
        <ErrorState message={errorMessage} onRetry={onRetry} />
      ) : (
        <TableCard busy={busy} fit={fit} highlight={highlight} bar={statusBar?.(pager)}>
          {cards ? renderCards() : (
          <table aria-label={ariaLabel} aria-busy={busy || (loading && rows.length === 0) || undefined} className={cn('w-full', density === 'compact' ? 'text-xs' : 'text-sm')}>
            <thead data-sticky-head className="sticky top-0 z-[1] bg-neutral-50 text-left text-xs uppercase tracking-wide text-neutral-600 shadow-[inset_0_-1px_0_0_var(--color-neutral-200,#e5e7eb)]">
              {table.getHeaderGroups().map((hg) => (
                <tr key={hg.id} ref={headRow}>
                  {leadCell && <th className={cn(LEAD, 'py-2', freezeLead && 'sticky left-0 z-[2] bg-neutral-50')}>{leadingHeader}</th>}
                  {hg.headers.map((h, hi) => {
                    // The table's own columns (a row's checkbox, its ⋯; ids "__…"): no sort, grouping, tools, help or
                    // resizing — their header holds a control of its own (the select-all box), never inside a name button.
                    const own = isOwnColumn(h.column.id)
                    const canSort = !own && sortableSet.has(h.column.id) && !!onSortChange
                    const dir = h.column.getIsSorted()
                    const priority = sorting.length > 1 ? sorting.findIndex((s) => s.id === h.column.id) + 1 : 0
                    return (
                      <ColumnHeader
                        key={h.id}
                        cell={{
                          style: frozenStyle(hi),
                          'data-col': h.column.id,
                          'data-frozen': frozenAt(hi) || undefined,
                          'data-locked': hi < want ? (frozenAt(hi) ? 'frozen' : 'unfrozen') : undefined,
                          title: hi < want && !frozenAt(hi) ? `${frozenCount} of ${want} locked columns frozen: the window is too narrow` : undefined,
                          className: cn(cellPad, 'relative whitespace-nowrap font-medium', frozenAt(hi) && cn('sticky z-[2] bg-neutral-50', edgeAt(hi) && FROZEN_EDGE),
                          dragging === h.column.id && 'opacity-40', dropOn === h.column.id && dragging !== h.column.id && 'shadow-[inset_2px_0_0_0_var(--color-primary-600,#0a7c7c)]'),
                          'aria-sort': dir ? (dir === 'desc' ? 'descending' : 'ascending') : undefined,
                          onDragOver: onColumnMove ? (e) => { if (dragging) { e.preventDefault(); setDropOn(h.column.id) } } : undefined,
                          onDragLeave: onColumnMove ? () => setDropOn((d) => (d === h.column.id ? null : d)) : undefined,
                          onDrop: onColumnMove ? (e) => {
                            e.preventDefault()
                            const id = e.dataTransfer.getData('text/x-column') || dragging
                            if (id && id !== h.column.id) onColumnMove(id, h.column.id)
                            setDragging(null); setDropOn(null); onColumnDrag?.(null)
                          } : undefined,
                          onDragEnd: onColumnMove ? () => { setDragging(null); setDropOn(null); onColumnDrag?.(null) } : undefined,
                        }}
                        id={h.column.id}
                        name={h.isPlaceholder ? null : <Render def={h.column.columnDef.header} ctx={h.getContext()} />}
                        label={titleOf(h.column)}
                        marks={headerMarks?.(h.column.id)}
                        group={own ? undefined : columnGroup?.(h.column.id)}
                        sort={canSort ? { dir, priority, onCycle: () => cycleSort(h.column.id, dir) } : undefined}
                        tools={own ? undefined : headerAddon?.(h.column.id)}
                        help={own || headerAddon ? undefined : h.column.columnDef.meta?.help}
                        width={widthOf(h.column.id)}
                        narrow={width !== null && width > 0 && width < NARROW_TABLE}
                        least={own ? 0 : undefined}  // the checkbox and ⋯ columns: as narrow as they are
                        resize={onWidthsChange && !own ? {  // not the selection or actions column
                          draft: (px) => setDraft(px === null ? null : { id: h.column.id, px }),
                          commit: (px) => onWidthsChange(withWidth(widths, h.column.id, px)),
                        } : undefined}
                        grip={onColumnMove ? (
                          // The grip is what is dragged (a press on the name never starts a drag); the keyboard way is the
                          // column chooser's ↑ ↓.
                          <span
                            draggable
                            aria-hidden
                            data-column-grip={h.column.id}
                            title={onColumnDrag ? 'Drag to move the column, or onto Grouping to group by it' : 'Drag to move the column'}
                            className="block cursor-grab text-neutral-400 hover:text-neutral-600 active:cursor-grabbing"
                            onDragStart={(e) => {
                              e.dataTransfer.setData('text/x-column', h.column.id)
                              e.dataTransfer.effectAllowed = 'move'
                              setDragging(h.column.id)
                              onColumnDrag?.(h.column.id)
                            }}
                          >
                            <GripVertical className="h-3 w-3" />
                          </span>
                        ) : undefined}
                      />
                    )
                  })}
                </tr>
              ))}
            </thead>
            <tbody data-stale={dim || undefined} className={cn('transition-opacity', dim && 'opacity-60')}>
              {loading && rows.length === 0
                ? Array.from({ length: 5 }, (_, i) => <SkeletonRow key={i} cols={columns.length + (leadCell ? 1 : 0)} />)
                : plan.order.map((r) => {
                  const { className: rowClass, ...rowData } = rowAttrs?.(r.original) ?? {}
                  const flash = !!highlight?.has(rowKey(r.original))
                  const detail = expand?.(r.original) ?? null
                  const isOpen = detail !== null && expanded.has(r.id)
                  const row = (
                    <Fragment key={r.id}>
                    <tr
                      key={r.id}
                      ref={r.id === firstRowId && onRowClick ? rowStop.attach : undefined} data-help={r.id === firstRowId && onRowClick ? 'list.rowOpen' : undefined}
                      {...rowData}
                      data-row-id={r.id}
                      data-highlight={flash || undefined}
                      onClick={onRowClick ? (e) => { if (clickOpensRow(e)) onRowClick(r.original) } : undefined}
                      tabIndex={onRowClick ? (r.id === rovingRow ? 0 : -1) : undefined}
                      onFocus={onRowClick ? (e) => { if (e.target === e.currentTarget) setActiveRow(r.id) } : undefined}
                      onKeyDown={onRowClick ? (e) => {
                        if (e.target !== e.currentTarget) return
                        if (e.key === 'Enter') { e.preventDefault(); onRowClick(r.original) } else moveRowFocus(e)
                      } : undefined}
                      className={cn('border-t border-neutral-100', freezeLead && 'bg-white', onRowClick && 'cursor-pointer hover:bg-neutral-50 focus-visible:outline focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-primary-500', rowClass,
                        flash && 'bg-primary-50 animate-[platform-flash_2s_ease-out_forwards] motion-reduce:animate-none')}
                    >
                      {leadCell && (
                        <td className={cn(LEAD, freezeLead && 'sticky left-0 bg-inherit')}>
                          {detail !== null && (
                            <button type="button" ref={r.id === firstDetailId ? detailStop.attach : undefined} data-help={r.id === firstDetailId ? 'list.rowDetails' : undefined} aria-expanded={isOpen} aria-label={isOpen ? 'Hide details' : 'Show details'}
                              onClick={() => toggleRow(r.id)}
                              className="rounded p-0.5 text-neutral-500 hover:bg-neutral-200 hover:text-neutral-800">
                              {isOpen ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
                            </button>
                          )}
                        </td>
                      )}
                      {r.getVisibleCells().map((c, ci) => (
                        <td key={c.id} style={frozenStyle(ci)}
                          className={cn(cellPad, 'text-neutral-700', frozenAt(ci) && cn('sticky bg-inherit', edgeAt(ci) && FROZEN_EDGE))}>
                          {widthOf(c.column.id) === undefined ? <Render def={c.column.columnDef.cell} ctx={c.getContext()} />
                            : <div className="overflow-hidden text-ellipsis" style={{ width: widthOf(c.column.id) }}><Render def={c.column.columnDef.cell} ctx={c.getContext()} /></div>}
                        </td>
                      ))}
                    </tr>
                    {isOpen && (
                      <tr data-row-detail className="bg-neutral-50/60">
                        <td colSpan={columns.length + 1} className="px-3 py-2 pl-10">{detail}</td>
                      </tr>
                    )}
                    </Fragment>
                  )
                  if (!grouping) return row
                  return <Fragment key={r.id}>{(plan.before.get(r.id) ?? []).map(tableBetween)}{!plan.hidden.has(r.id) && row}</Fragment>
                })}
              {!(loading && rows.length === 0) && plan.tail.map(tableBetween)}
            </tbody>
            {footer && hasRows && (
              <tfoot ref={totalsStop.attach} data-help="list.totals" data-stale={dim || undefined} className={cn('sticky bottom-0 z-[1] bg-neutral-50 font-medium shadow-[inset_0_1px_0_0_var(--color-neutral-200,#e5e7eb)] transition-opacity', dim && 'opacity-60')}>
                <tr>
                  {leadCell && <td className={cn(LEAD, freezeLead && 'sticky left-0 bg-neutral-50')} />}
                  {footer.map((f, i) => <td key={i} style={frozenStyle(i)}
                    // The first cell above the others: what it says (Total · N rows) may lie across the next cells.
                    className={cn(cellPad, 'relative text-neutral-800', i === 0 && 'z-[2]', frozenAt(i) && cn('sticky bg-neutral-50', edgeAt(i) && FROZEN_EDGE))}>{f}</td>)}
                </tr>
              </tfoot>
            )}
          </table>
          )}
          {!loading && !hasRows && <EmptyState title={emptyTitle} description={emptyText} action={emptyAction} className="border-0" />}
          {grouping?.truncated && (
            <p className="border-t border-neutral-100 px-3 py-2 text-xs text-neutral-500">
              {grouping.remote ? 'More groups not shown (only the first 500 are listed): narrow the filter to reach them.'
                : 'Too many groups to count them all: counts are shown for the first 500.'}
            </p>
          )}
        </TableCard>
      )}

      {!statusBar && pager}
    </div>
    </RowRecordContext.Provider>
  )
}

/** The pages in a narrow (card) view: ‹ 1–50 of 116 › on one short line; the page size stays as chosen. */
function CompactPager({ page, pageSize, total, onPageChange }: { page: number; pageSize: number; total: number; onPageChange: (page: number) => void }) {
  const last = Math.max(1, Math.ceil(total / pageSize))
  const from = (page - 1) * pageSize + 1
  const to = Math.min(page * pageSize, total)
  const btn = 'inline-flex h-8 w-8 items-center justify-center rounded-md text-neutral-600 hover:bg-neutral-100 disabled:opacity-30 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-600'
  return (
    <nav aria-label="Pages" data-compact-pager className="flex items-center gap-1 text-xs tabular-nums text-neutral-600">
      <button type="button" aria-label="Previous page" disabled={page <= 1} onClick={() => onPageChange(page - 1)} className={btn}>
        <ChevronLeft className="h-4 w-4" aria-hidden />
      </button>
      <span>{from}–{to} of {total}</span>
      <button type="button" aria-label="Next page" disabled={page >= last} onClick={() => onPageChange(page + 1)} className={btn}>
        <ChevronRight className="h-4 w-4" aria-hidden />
      </button>
    </nav>
  )
}

/** A column's header or cell. TanStack's flexRender makes a function a
 *  component type, and pages build their columns on every render: each render
 *  was a new type, so the cell remounted and lost its state (an open
 *  Autocomplete closed when the list behind it refetched). Here the function
 *  is called inside one stable component instead: same cell, same state. */
/** The widths with this column's set (or, null, taken off: it fits its content again). */
const withWidth = (widths: Record<string, number> | undefined, id: string, px: number | null): Record<string, number> => {
  const next = { ...(widths ?? {}) }
  if (px === null) delete next[id]
  else next[id] = px
  return next
}

/** A column's title for a control's name ("Sort Order ref ascending"): its header when it is text, else its id. */
const titleOf = (c: { id: string; columnDef: { header?: unknown } }) => (typeof c.columnDef.header === 'string' ? c.columnDef.header : c.id)

function Render<C>({ def, ctx }: { def: unknown; ctx: C }) {
  const link = useContext(CellLinkContext)
  const own = useContext(RowRecordContext)
  const content = <RenderDef def={def} ctx={ctx} />
  // A cell whose column names a record is a link to it (CellLinkContext), unless the column opts out.
  const c = ctx as { column?: { id: string; columnDef: { meta?: { ref?: false | CellRef<never>; refRow?: (o: unknown) => unknown } } }; row?: { original: unknown } }
  const meta = c.column?.columnDef.meta
  if (!link || !c.column || !c.row || meta?.ref === false) return content
  const row = meta?.refRow ? meta.refRow(c.row.original) : c.row.original
  return <>{link(c.column.id, row, content, meta?.ref, own?.(c.row.original)) ?? content}</>
}

function RenderDef<C>({ def, ctx }: { def: unknown; ctx: C }) {
  if (def === null || def === undefined) return null
  if (typeof def === 'function') {
    const proto = (def as { prototype?: { isReactComponent?: unknown } }).prototype
    if (proto?.isReactComponent) return createElement(def as ComponentType<C & object>, ctx as C & object)  // a class component
    return <>{(def as (c: C) => ReactNode)(ctx)}</>
  }
  if (typeof def === 'object' && !isValidElement(def) && '$$typeof' in (def as object)) {
    return createElement(def as ComponentType<C & object>, ctx as C & object)  // memo / forwardRef
  }
  return <>{def as ReactNode}</>
}

/** Arrow keys, Home and End on a focused row: the focus moves to that row of the same list (rows are the siblings
 *  that carry data-row-id and a tabindex; a group head or a detail line is skipped). */
function moveRowFocus(e: KeyboardEvent<HTMLElement>) {
  const rows = Array.from(e.currentTarget.parentElement?.querySelectorAll<HTMLElement>(':scope > [data-row-id][tabindex]') ?? [])
  const at = rows.indexOf(e.currentTarget)
  const to = e.key === 'ArrowDown' ? at + 1 : e.key === 'ArrowUp' ? at - 1 : e.key === 'Home' ? 0 : e.key === 'End' ? rows.length - 1 : null
  if (to === null || at < 0) return
  e.preventDefault()
  rows[Math.max(0, Math.min(rows.length - 1, to))]?.focus()
}
