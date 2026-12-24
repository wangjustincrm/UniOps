import { BooleanCell, DateCell, MoneyCell, NumberCell, StackedDateTimeCell, StatusCell } from '../primitives/cells'
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { Button } from '../primitives/shell'
import { HelpTip, TourMark } from '../help'
import { DataTable, type ColumnDef, type Grouping, type RemoteGroups } from '../primitives/DataTable'
import type { OwnRecord } from '../primitives/cellLink'
import { groupKey } from '../primitives/groupKey'
import type { MarkDef } from '../primitives/Mark'
import { MarkUsableContext, isMarkFilter, markUsable, sameFilterValue } from '../primitives/markDef'
import { formatMoney } from '../primitives/format'
import { columnMismatch, enumLabel, useListMeta, type FieldMeta, type ListMeta } from '../resource/listMeta'
import {
  MAX_GROUP_KEYS, clampPageSize, groupBy, removeGroup, removeSort, setFieldFilters, sortBy, type Filter, type GroupCount, type ListTotal, type QuerySpec,
} from '../resource/querySpec'
import { MAX_LOCKED, normalizeView, viewStateOf, type Layout, type ViewState } from '../resource/viewState'
import { errorText } from '../resource/businessError'
import { ColumnChooser } from '../primitives/ColumnChooser'
import { columnId, startsHidden } from '../primitives/columnMeta'
import { ViewActions, ViewPicker } from './ViewPicker'
import type { ViewPickerModel } from './views'
import { ColumnMenu } from './ColumnMenu'
import { QueryChips } from './QueryChips'
import { QUERY_KINDS } from './queryKinds'
import { SearchPanel } from './SearchPanel'
import { useNotices } from './notices'
import { cn } from '../lib/cn'
import type { PanelDraft } from './searchDraft'
import { FieldSearch } from './FieldSearch'
import { RefLink } from './RefLink'
import { filterText } from './listView'
import { Filter as FilterIcon } from 'lucide-react'
import { specFromSorting } from './sorting'
import { notSearched, searchHint, searchWords } from './fieldAccess'

export interface QueryTableProps<T> {
  /** The table's accessible name. */
  ariaLabel?: string
  columns: ColumnDef<T, unknown>[]
  /** Page columns shown only where a view names them, with those declared `startHidden`. Only for a choice that depends on the page (e.g. a channel's own columns). */
  defaultHidden?: string[]
  rows: T[]
  total: number
  /** The list response's `groups` / `groups_truncated` (when spec.group is set). */
  groups?: GroupCount[]
  groupsTruncated?: boolean
  /** Grouped, the groups read one by one (ListPage useGroupRows): every group shows, folded; no pages. */
  remoteGroups?: RemoteGroups
  /** The list response's `totals`: a footer row under the visible summable
   *  columns, and each group's totals in its header. */
  totals?: ListTotal[]
  /** Server-side paging / sorting / search / filters: the table only edits the spec. */
  spec: QuerySpec
  onSpecChange: (spec: QuerySpec) => void
  /** The resource whose `/meta` drives the column menus, chips and search
   *  panel (a ResourceClient). Without it the table has the page's columns only. */
  resource?: { basePath: string; meta: () => Promise<ListMeta>; suggest?: (field: string, query: string) => Promise<string[]>
    count?: (spec: QuerySpec) => Promise<{ total: number }> }
  /** A record's sheet is open over the list: the search panel closes and keeps its draft. */
  recordOpen?: boolean
  /** Fields the page filters on itself (not shown in the panel, not removable). */
  locked?: string[]
  /** Column ids the back end accepts as sort keys, beyond what /meta says. */
  sortable?: string[]
  searchable?: boolean
  loading?: boolean
  /** Fetching again over rows shown, and whether those rows are the previous query's (DataTable). */
  fetching?: boolean
  stale?: boolean
  /** The card's height (DataTable `fit`) and its status row (TableStatusBar, with the pages). */
  fit?: 'viewport' | number
  statusBar?: (pagination: ReactNode) => ReactNode
  /** A user's Refresh: the bar at once. */
  busyNow?: boolean
  /** Rows a refresh brought or changed (by rowKey): highlighted briefly. */
  highlight?: ReadonlySet<string | number>
  error?: unknown
  errorMessages?: Record<string, string>
  onRetry?: () => void
  rowKey: (row: T) => string | number
  onRowClick?: (row: T) => void
  /** The record each row is: a cell naming it is not a link (DataTable `rowRecord`). */
  rowRecord?: (row: T) => OwnRecord | undefined
  /** A row's detail under it, opened with its ▸ (DataTable `expand`); null: nothing to open. */
  expand?: (row: T) => ReactNode | null
  emptyTitle?: string
  emptyText?: string
  toolbar?: ReactNode
  /** Everything the view is, on every change. */
  onViewChange?: (view: ViewState) => void
  /** Controlled layout (column order and visibility), e.g. from useListView. */
  layout?: Layout
  onLayoutChange?: (layout: Layout) => void
  /** The list's saved views (useListView(...).picker): shown left of the toolbar. */
  picker?: ViewPickerModel
  /** First on the left, before the views and Search (a scoped list's lock). */
  lead?: ReactNode
  /** How many first columns stay in place while the table scrolls sideways when the view does not say
   *  (default 1; 0 none). The user changes it from a column's menu; it saves with the view. */
  defaultLocked?: number
  /** The visible columns an export can write, in their order: those /meta says each row carries and the page's own
   *  columns the server computes; and the names of those it cannot. Told on every change. */
  onExportColumns?: (columns: ExportColumns) => void
}

export interface ExportColumns { ids: string[]; left: string[] }
/** Columns of controls, not of data (checkbox, ⋯ menu, row buttons). */
const isControl = (id: string) => id.startsWith('__') || id === 'actions'

/** The chooser's two groups: the page's own columns, then every other field of the row. */
const COLUMN_GROUPS = [{ id: 'page', label: 'On this list' }, { id: 'more', label: 'More fields' }]

const headerText = <T,>(c: ColumnDef<T, unknown>, field?: FieldMeta): string =>
  typeof c.header === 'string' ? c.header : field?.label ?? columnId(c)

function formatValue(field: FieldMeta, v: unknown, row?: Record<string, unknown>): ReactNode {
  if (v === null || v === undefined || v === '') return ''
  // A field added from the chooser looks like the same kind of value in any list.
  if (field.money) return <MoneyCell amount={v as string | number} currency={field.currency_field && row ? row[field.currency_field] as string | null : undefined} />
  if (field.type === 'enum') return <StatusCell value={enumLabel(field, String(v))} />
  if (field.type === 'bool') return <BooleanCell value={Boolean(v)} />
  if (field.type === 'datetime') return <StackedDateTimeCell value={String(v)} />
  if (field.type === 'date') return <DateCell value={String(v)} />
  if (field.type === 'number') return <NumberCell value={v as string | number} />
  return String(v)
}

/** Totals in several lists of per-currency sums, added per currency. */
function mergeTotals(lists: ListTotal[][]): ListTotal[] {
  const by = new Map<string, ListTotal>()
  for (const t of lists.flat()) {
    const k = t.currency ?? ''
    const cur = by.get(k) ?? { currency: t.currency, count: 0, sums: {} }
    cur.count += t.count
    for (const [f, v] of Object.entries(t.sums)) cur.sums[f] = String(Number(cur.sums[f] ?? 0) + Number(v))
    by.set(k, cur)
  }
  return [...by.values()]
}

/** A sum: money in its currency; without a currency, a plain number (a quantity). */
const formatSum = (v: string, currency: string | null) =>
  currency ? formatMoney(v, currency) : Number(v).toLocaleString('en-CA', { maximumFractionDigits: 4 })

/** One field's sum in every currency: "35,988.00 CAD · 120.00 USD". */
const sumText = (totals: ListTotal[], field: string): string =>
  totals.filter((t) => field in t.sums).map((t) => formatSum(t.sums[field], t.currency)).join(' · ')

/** A column whose field names a record (/meta `ref`): its cell, as it is, inside a link to that record — for those
 *  who may read it (/meta `refs`); the others see the cell only. The column opts out with `meta.ref: false`. */
function linked<T>(c: ColumnDef<T, unknown>, fields: Map<string, FieldMeta>, meta: ListMeta | undefined): ColumnDef<T, unknown> {
  const ref = fields.get(columnId(c))?.ref
  if (!ref || c.meta?.ref === false || !meta?.refs?.[ref.type]?.readable) return c
  const inner = c.cell
  return {
    ...c,
    meta: { ...c.meta, ref: false },  // linked here, by the list's own /meta: not again by the app's column refs
    cell: (ctx) => {
      const content = (typeof inner === 'function' ? inner(ctx) : inner ?? ctx.renderValue()) as ReactNode
      const key = (ctx.row.original as Record<string, unknown>)[ref.key]
      if (key == null || key === '') return content
      return <RefLink record={{ type: ref.type, key: key as string | number }} className="whitespace-nowrap">{content}</RefLink>  // never broken (SMP-1030)
    },
  }
}

/** The DataTable view on the back end's list query contract (design §13.19):
 *  column menus (search · sort · hide), chips for what is active, a search
 *  panel over every filterable field, a column chooser, multi-sort, paging
 *  (clamped to MAX_PAGE_SIZE) and errors as their BusinessError text. The
 *  fields come from the resource's /meta; the page's columns keep their own
 *  titles and cells, and every other field can be shown from the chooser.
 *  Every change resets to page 1 except paging itself. */
export function QueryTable<T>(props: QueryTableProps<T>) {
  const { resource, ...rest } = props
  return resource ? <WithMeta {...rest} resource={resource} /> : <QueryTableView {...rest} meta={undefined} />
}

type ViewProps<T> = Omit<QueryTableProps<T>, 'resource'>

function WithMeta<T>({ resource, ...props }: ViewProps<T> & { resource: NonNullable<QueryTableProps<T>['resource']> }) {
  // A failed /meta leaves the plain table (the page's columns, header sort, search).
  return <QueryTableView {...props} meta={useListMeta(resource).data} suggest={resource.suggest} count={resource.count} />
}

function QueryTableView<T>({
  columns, defaultHidden, spec, onSpecChange, meta, locked = [], sortable = [], total, groups, groupsTruncated, remoteGroups, totals, searchable, error,
  errorMessages, toolbar, onViewChange, layout: layoutProp, onLayoutChange, picker, lead, suggest, onExportColumns, defaultLocked = 1, count, recordOpen, ...view
}: ViewProps<T> & { meta: ListMeta | undefined; suggest?: (field: string, query: string) => Promise<string[]>
  count?: (spec: QuerySpec) => Promise<{ total: number }> }) {
  const fields = useMemo(() => new Map((meta?.fields ?? []).map((f) => [f.name, f])), [meta])
  const [ownLayout, setOwnLayout] = useState<Layout>({ columns: [], hidden: [] })
  const layout = layoutProp ?? ownLayout
  const [panel, setPanel] = useState<{ open: boolean; focus: string | null }>({ open: false, focus: null })
  // One field's search, at its column or at one of its Search chips (#32 a / c): which field, and where.
  const [fieldSearch, setFieldSearch] = useState<{ field: string; at: string } | null>(null)
  // The panel's draft while a record sheet has it closed (#32 b): kept for the next open, dropped by Search or Esc.
  const [panelDraft, setPanelDraft] = useState<PanelDraft | null>(null)
  const kept = useRef<PanelDraft | null>(null)
  useEffect(() => {
    if (recordOpen && panel.open) { setPanelDraft(kept.current); setPanel({ open: false, focus: null }) }
  }, [recordOpen])  // eslint-disable-line react-hooks/exhaustive-deps -- only when a sheet opens
  // What Search found, said once its rows are here (#32 E): in the list's status row (a live region), else in one of its own.
  const notices = useNotices()
  const [said, setSaid] = useState('')
  const saying = useRef(false)
  const say = (n: number) => {
    const text = `${n} ${n === 1 ? 'row matches' : 'rows match'} the search.`
    if (notices.inScope) notices.notify({ tone: 'info', text, key: 'search' })
    else setSaid(text)
  }
  useEffect(() => {
    if (!saying.current) return
    saying.current = false
    say(total)
  }, [view.rows])  // eslint-disable-line react-hooks/exhaustive-deps -- the rows of the new search
  const [dragging, setDragging] = useState<string | null>(null)  // a header's column being dragged (grouping by drop)
  // Why a column cannot be grouped now (null: it can) — the one rule of the ▾ menu's Group by, a header dropped on the
  // chips and the header's group button: the field's own groupable, and MAX_GROUP_KEYS (a column already grouped by
  // is never refused for the second rule: its level is changed or removed).
  const groupRefusal = (id: string): string | null => {
    const f = fields.get(id)
    if (!f?.groupable) return `${f?.label ?? headerText(byId.get(id) ?? { id }, f)} cannot be grouped`
    const group = spec.group ?? []
    if (!group.some((g) => g.field === id) && group.length >= MAX_GROUP_KEYS) return `At most ${MAX_GROUP_KEYS} groupings: remove one first`
    return null
  }

  // The page's columns, then every other field /meta describes (hidden at first).
  const pageIds = useMemo(() => new Set(columns.map(columnId)), [columns])
  // In development: say when the page and its server's views disagree on a column id (a typo there
  // used to do nothing at all). Tests assert columnMismatch directly.
  useEffect(() => {
    if (!import.meta.env.DEV || !meta) return
    const composites = Object.fromEntries(columns.filter((c) => c.meta?.fields || c.meta?.sortBy).map((c) => [columnId(c), { fields: c.meta?.fields, sortBy: c.meta?.sortBy }]))
    for (const m of columnMismatch(meta, [...pageIds], composites)) console.warn(`[QueryTable ${view.ariaLabel ?? ''}] ${m}`)
  }, [meta, pageIds])  // eslint-disable-line react-hooks/exhaustive-deps
  const allColumns = useMemo<ColumnDef<T, unknown>[]>(() => [
    ...columns.map((c) => linked(c, fields, meta)),
    // Only what each row carries (`in_row`): a key the list only filters or sorts on would be an empty column.
    ...(meta?.fields ?? []).filter((f) => !pageIds.has(f.name) && f.in_row !== false).map((f): ColumnDef<T, unknown> => ({
      id: f.name, header: f.label,
      cell: ({ row }) => formatValue(f, (row.original as Record<string, unknown>)[f.name], row.original as Record<string, unknown>),
    })).map((c) => linked(c, fields, meta)),
  ], [columns, meta, pageIds, fields])
  // Layout (resource/viewState.ts): no `columns` = the page's order, its own
  // columns shown, the extra ones hidden; otherwise `columns` is the whole
  // order, and a column it does not name (added later) shows if it is the page's.
  const allIds = allColumns.map(columnId)
  const order = layout.columns.length
    ? [...layout.columns.filter((id) => allIds.includes(id)), ...allIds.filter((id) => !layout.columns.includes(id))]
    : allIds
  const startHidden = useMemo(() => new Set(startsHidden(columns, defaultHidden)), [columns, defaultHidden])
  const shownByDefault = (id: string) => pageIds.has(id) && !startHidden.has(id)
  const isHidden = (id: string) =>
    layout.hidden.includes(id) || (!shownByDefault(id) && !(layout.columns.length > 0 && layout.columns.includes(id)))
  const hidden = order.filter(isHidden)

  const setLayout = (next: Layout) => {
    if (onLayoutChange) onLayoutChange(next)
    else setOwnLayout(next)
    onViewChange?.(viewStateOf(spec, next))
  }
  // The spec as last asked for: two changes in one event (the pager sends the page size, then page 1)
  // build on each other, not both on the spec of this render — else the second undoes the first.
  const latest = useRef(spec)
  useEffect(() => { latest.current = spec }, [spec])
  const change = (next: QuerySpec) => {
    latest.current = next
    onSpecChange(next)
    onViewChange?.(viewStateOf(next, layout))
  }
  // Showing or hiding writes the whole order down, so an extra column shown
  // stays shown (named in `columns`, not in `hidden`).
  const setHidden = (ids: string[]) => setLayout({ ...layout, columns: order, hidden: ids })
  const move = (id: string, to: number) => {
    const next = order.filter((x) => x !== id)
    next.splice(Math.max(0, Math.min(to, next.length)), 0, id)
    setLayout({ ...layout, columns: next, hidden })
  }

  // A composite column's sort (meta.sortBy): the one field it sorts by, shown on the column.
  const sortByOf = (id: string): string | undefined => {
    const by = fields.has(id) ? undefined : allColumns.find((c) => columnId(c) === id)?.meta?.sortBy
    return by && fields.get(by)?.sortable ? by : undefined
  }
  const composites = new Map(allColumns.map((c) => [columnId(c), sortByOf(columnId(c))] as const).filter(([, by]) => by !== undefined) as [string, string][])
  const columnOfSort = (field: string) => [...composites].find(([, by]) => by === field)?.[0] ?? field
  const fieldOfSort = (id: string) => composites.get(id) ?? id
  const sortableIds = [...sortable, ...(meta?.fields ?? []).filter((f) => f.sortable).map((f) => f.name), ...composites.keys()]
  const panelFields = (meta?.fields ?? []).filter((f) => f.filterable && !locked.includes(f.name))
  // A column drawn from several fields (meta.fields; e.g. a state made of a payment and a delivery): the ones a person may search, and the one
  // it sorts by (meta.sortBy). Its header gets the column search with a field picker; its chips name each field.
  const membersOf = (id: string): FieldMeta[] => (fields.has(id) ? [] : (byId.get(id)?.meta?.fields ?? [])
    .map((n) => panelFields.find((p) => p.name === n)).filter((f): f is FieldMeta => !!f))
  const byId = new Map(allColumns.map((c) => [columnId(c), c]))
  // A field the user added (not one the page shows by default): marked, so a phone card always shows it.
  // The same object each render (a new column definition would remount its cells).
  const asChosen = useMemo(() => new Map(allColumns.map((c) => [columnId(c), { ...c, meta: { ...c.meta, chosen: true } }])), [allColumns])
  const visible = order.filter((id) => !isHidden(id)).map((id) => (shownByDefault(id) ? byId.get(id)! : asChosen.get(id)!))

  const computed = new Set(meta?.capabilities?.export?.computed.map((c) => c.id))
  const canExport = (id: string) => !!fields.get(id)?.in_row || computed.has(id)
  const exportIds = visible.map(columnId).filter(canExport).join(',')
  const leftOut = visible.filter((c) => !canExport(columnId(c)) && !isControl(columnId(c))).map((c) => headerText(c, fields.get(columnId(c)))).join('\n')
  useEffect(() => {
    onExportColumns?.({ ids: exportIds ? exportIds.split(',') : [], left: leftOut ? leftOut.split('\n') : [] })
  }, [exportIds, leftOut])  // eslint-disable-line react-hooks/exhaustive-deps

  const visibleIds = visible.map(columnId)
  const lockedCount = Math.min(layout.locked ?? defaultLocked, MAX_LOCKED, visibleIds.length)
  const lockedIds = visibleIds.slice(0, lockedCount)
  const [frozen, setFrozen] = useState(lockedCount)  // how many DataTable could freeze (fewer on a narrow window)
  /** Lock: the column joins the end of the locked group; Unlock: it leaves to the first place after the group.
   *  The others keep their place and order; `locked` stays the count of the first visible columns. */
  const toggleLock = (id: string) => {
    const isLocked = lockedIds.includes(id)
    if (!isLocked && lockedCount >= MAX_LOCKED) return
    const keep = lockedIds.filter((x) => x !== id)                 // the locked group without this column
    const rest = order.filter((x) => x !== id)
    const after = keep.length ? rest.indexOf(keep[keep.length - 1]) + 1 : 0
    rest.splice(after, 0, id)
    setLayout({ ...layout, columns: rest, hidden, locked: isLocked ? keep.length : keep.length + 1 })
  }
  /** The widths without this column's: it fits its content again (none left: no widths). */
  const withoutWidth = (w: Record<string, number> | undefined, id: string) => {
    const next = Object.fromEntries(Object.entries(w ?? {}).filter(([k]) => k !== id))
    return Object.keys(next).length ? next : undefined
  }
  const shownKey = visibleIds.join(',')
  const shownIds = shownKey.split(',')

  // The summed fields, in the response's order; labelled when there are several.
  const summed = useMemo(() => [...new Set((totals ?? []).flatMap((t) => [...Object.keys(t.sums), ...Object.keys(t.withheld ?? {})]))], [totals])
  // A total withheld from this person (a field they see masked): its cell says why, in words, instead of a number.
  const withheld = useMemo(() => Object.assign({}, ...(totals ?? []).map((t) => t.withheld ?? {})) as Record<string, string>, [totals])

  // Counts (and totals) per group prefix (level 0…n), from the whole-result group list.
  const grouping = useMemo<Grouping<T> | undefined>(() => {
    const levels = spec.group ?? []
    if (levels.length === 0 || !groups) return undefined
    const counts = new Map<string, number>()
    const sums = new Map<string, ListTotal[][]>()
    for (const g of groups) {
      for (let i = 0; i < levels.length; i++) {
        const k = groupKey(g.key.slice(0, i + 1))
        counts.set(k, (counts.get(k) ?? 0) + g.count)
        if (g.totals) sums.set(k, [...(sums.get(k) ?? []), g.totals])
      }
    }
    // A group's header: the list's declared sums, and any other amount the user shows as a column.
    const inHeader = summed.filter((f) => fields.get(f)?.summable || shownIds.includes(f))
    const label = (f: string) => inHeader.length > 1 ? `${fields.get(f)?.label ?? f} ` : 'Total '
    const summary = new Map<string, ReactNode>()
    for (const [k, lists] of sums) {
      const merged = mergeTotals(lists)
      summary.set(k, inHeader.map((f) => `${label(f)}${sumText(merged, f)}`).join(' · '))
    }
    return {
      summary,
      levels: levels.map((g) => ({ id: g.field, label: fields.get(g.field)?.label ?? g.field })),
      value: (row, id) => (row as Record<string, unknown>)[id],
      counts,
      truncated: groupsTruncated,
      remote: remoteGroups,
      format: (id, v) => {
        const f = fields.get(id)
        if (v === null || v === undefined || v === '') return '(empty)'
        return f ? formatValue(f, v) : String(v)
      },
    }
  }, [spec.group, groups, groupsTruncated, remoteGroups, fields, summed, shownKey])  // eslint-disable-line react-hooks/exhaustive-deps

  // The footer: each visible summed column's total over the whole filtered
  // result (one line per currency); the first column says what the row is.
  // A column's filter-icon button: one of its header tools (faint, shown with them), or — searched — a header mark,
  // always there, solid, named by its search.
  // A column's marks (column meta `marks`, Mark `of`): searchable as choices of its search; on = its filter is in the spec.
  const marksOf = (id: string) => byId.get(id)?.meta?.marks ?? []
  const isMark = isMarkFilter
  // Only a mark this person can search by is offered (markUsable); its cells read the same answer (MarkUsableContext).
  const usable = (def: MarkDef) => markUsable(def, meta)
  const markChoices = (id: string) => marksOf(id).filter(usable).map((def) => ({ def, on: (spec.filters ?? []).some((x) => isMark(x, def)) }))
  const markFilters = (id: string) => (spec.filters ?? []).filter((x) => marksOf(id).some((def) => usable(def) && isMark(x, def)))
  // Only the mark's own filter goes on or off: another search on the same field (a range of it) stays.
  const onMark = (def: MarkDef, on: boolean) => {
    if (!usable(def)) return
    const rest = (spec.filters ?? []).filter((x) => !isMark(x, def))
    change({ ...spec, page: 1, filters: on ? [...rest, def.filter as Filter] : rest })
  }
  // A mark's filter says the mark's name (a saved view keeps no labels: normalizeView), wherever it is written.
  const allMarks = allColumns.flatMap((c) => c.meta?.marks ?? [])
  const markLabel = (x: Filter) => x.label ?? allMarks.find((def) => isMark(x, def))?.label
  const searchMark = (id: string, f: FieldMeta, searched: Filter[]) => {
    // A plain column's search says its header's words; a composite's, each field's own ("Payment: paid").
    const words = searched.map((x) => markLabel(x) ?? filterText(x, x.field === id ? f : (fields.get(x.field) ?? f))).join('; ')
    return (
      <button type="button" data-column-search={id} aria-label={searched.length ? `Edit search: ${words}` : `Search ${f.label}`}
        title={searched.length ? words : `Search ${f.label}`}
        onClick={(e) => { e.stopPropagation(); e.currentTarget.focus(); setFieldSearch({ field: id, at: 'column' }) }}  // focused: it gets it back (Safari does not focus a clicked button)
        onKeyDown={(e) => e.stopPropagation()} onPointerDown={(e) => e.stopPropagation()} draggable={false}
        className={cn('inline-flex h-6 w-6 items-center justify-center rounded-full focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-600',
          searched.length ? 'text-primary-700' : 'text-neutral-500 hover:bg-neutral-200 hover:text-neutral-800')}>
        <FilterIcon aria-hidden className="h-3 w-3" fill={searched.length ? 'currentColor' : 'none'} />
      </button>
    )
  }

  // A column's own search, opened from its filter icon (or its menu's Search), beside that icon.
  const columnSearch = (id: string, f: FieldMeta, searched: Filter[], anchor: ReactNode) => (
    <FieldSearch field={f} filters={searched.filter((x) => x.field === id)} suggest={suggest} marks={markChoices(id)} onMark={onMark}
      open={fieldSearch?.field === id && fieldSearch.at === 'column'}
      onOpenChange={(open) => setFieldSearch(open ? { field: id, at: 'column' } : null)}
      onApply={(next) => change(setFieldFilters(spec, id, next))}
      onAllFields={() => { setFieldSearch(null); setPanel({ open: true, focus: id }) }}>
      {anchor}
    </FieldSearch>
  )

  // A composite column's search: the same column search, with a field picker (the first one searched, else the first).
  const compositeSearch = (id: string, title: string, members: FieldMeta[], searched: Filter[], anchor: ReactNode) => {
    const of = (name: string) => (spec.filters ?? []).filter((x) => x.field === name)
    const first = members.find((m) => searched.some((x) => x.field === m.name)) ?? members[0]
    return (
      <FieldSearch field={first} choices={members} title={title} filters={of(first.name)} filtersOf={of} suggest={suggest} marks={markChoices(id)} onMark={onMark}
        open={fieldSearch?.field === id && fieldSearch.at === 'column'}
        onOpenChange={(open) => setFieldSearch(open ? { field: id, at: 'column' } : null)}
        onApply={(next, name) => change(setFieldFilters(spec, name, next))}
        onAllFields={() => { setFieldSearch(null); setPanel({ open: true, focus: first.name }) }}>
        {anchor}
      </FieldSearch>
    )
  }

  // A column's field as its header names it: its tools (sort, search, menu) and its search say the header's own words
  // ("Search Customer PO / ref."), not the field's label in /meta ("Source no.").
  const shown = (id: string): FieldMeta | undefined => {
    const f = fields.get(id)
    const c = byId.get(id)
    return f && c ? { ...f, label: headerText(c, f) } : f
  }

  const rowsCounted = (totals ?? []).reduce((n, t) => n + t.count, 0)
  const footer = totals && totals.length > 0 && visible.some((c) => summed.includes(columnId(c)))
    ? visible.map((c, i) => {
      const id = columnId(c)
      if (withheld[id]) return <span data-total={id} className="whitespace-normal text-xs text-neutral-500">{withheld[id]}</span>
      if (summed.includes(id)) {
        return <span data-total={id} className="flex flex-col">
          {totals.filter((t) => id in t.sums).map((t) => <span key={t.currency ?? ''}>{formatSum(t.sums[id], t.currency)}</span>)}
        </span>
      }
      if (i !== 0) return null
      const label = `Total · ${rowsCounted} ${rowsCounted === 1 ? 'row' : 'rows'}`
      // The first cell is often the row's checkbox column: the label lies across it and the next cell, on one line,
      // and never widens it — unless the next column has a total of its own (then it stays in its cell).
      const next = visible[1] ? columnId(visible[1]) : undefined
      return next !== undefined && summed.includes(next)
        ? <span className="whitespace-nowrap text-neutral-600">{label}</span>
        : <span data-total-label className="absolute left-3 top-1/2 z-[3] -translate-y-1/2 whitespace-nowrap bg-neutral-50 pr-2 text-neutral-600">{label}</span>
    })
    : undefined

  // Empty because of a filter, a search or a view's filters (the page's own fixed ones don't count): the
  // list's "why it is empty" would mislead; say what narrows it and offer to clear it.
  const own = (spec.filters ?? []).filter((f) => !locked.includes(f.field))
  const narrowed = !!spec.search || own.length > 0
  // ...unless all that narrows it is the active view's own filters and search (e.g. Open, On hold): then
  // the view is simply empty, and "Clear filters" would only mean leaving it (the user's choice, 2026-11-17).
  const viewState = picker?.current
    ? (picker.current.kind === 'system' ? picker.system.find((v) => v.key === (picker.current as { key: string }).key)
      : picker.mine.find((v) => v.id === (picker.current as { id: number }).id))?.state
    : undefined
  const narrowing = (v: { filters?: Filter[]; search?: string }) => {  // in the views' one shape (normalizeView, as `dirty` compares)
    const n = normalizeView({ filters: (v.filters ?? []).filter((f) => !locked.includes(f.field)), search: v.search })
    return JSON.stringify([n.filters, n.search ?? ''])
  }
  const sameAsView = !!viewState && narrowing({ filters: spec.filters, search: spec.search }) === narrowing(viewState)
  // Empty in a view with filters of its own while the person's search finds rows outside it (2026-12-23: a value whose
  // rows the view's filters leave out found nothing): say how many, and offer the same search without the view's
  // filters. Counted once per such empty search (the list's count), and only on the list's own answer: not while a
  // new search still loads over the last one (stale).
  const viewFilters = (viewState?.filters ?? []).filter((f) => !locked.includes(f.field))
  const sameFilter = (a: Filter, b: Filter) => a.field === b.field && a.op === b.op && sameFilterValue(a.value, b.value)
  const outsideFilters = own.filter((f) => !viewFilters.some((v) => sameFilter(v, f)))
  const outsideSpec: QuerySpec = { ...spec, page: 1, filters: [...(spec.filters ?? []).filter((f) => locked.includes(f.field)), ...outsideFilters] }
  const askOutside = !view.loading && !view.stale && !error && total === 0 && narrowed && !sameAsView && !!count
    && outsideFilters.length < own.length && (outsideFilters.length > 0 || !!spec.search)
  const outsideKey = askOutside ? JSON.stringify(outsideSpec) : null
  const [outside, setOutside] = useState<{ key: string; n: number } | null>(null)
  useEffect(() => {
    if (!outsideKey || !count) return
    let live = true
    count(outsideSpec).then((r) => { if (live) setOutside({ key: outsideKey, n: r.total }) }, () => {})
    return () => { live = false }
  }, [outsideKey])  // eslint-disable-line react-hooks/exhaustive-deps
  const outsideN = outside && outside.key === outsideKey ? outside.n : 0
  const clearFilters = (
    <Button variant="secondary" size="sm" onClick={() => change({ ...spec, page: 1, search: undefined, filters: (spec.filters ?? []).filter((f) => locked.includes(f.field)) })}>
      Clear filters
    </Button>
  )
  const empty = narrowed && sameAsView ? { emptyTitle: 'Nothing in this view', emptyText: undefined, emptyAction: undefined } : narrowed && outsideN > 0 ? {
    emptyTitle: `No rows match in "${picker?.current?.name ?? 'this view'}"`,
    emptyText: `${outsideN} ${outsideN === 1 ? 'row matches' : 'rows match'} outside this view (its own filters leave ${outsideN === 1 ? 'it' : 'them'} out).`,
    emptyAction: (
      <span className="inline-flex flex-wrap justify-center gap-2">
        <Button size="sm" onClick={() => change(outsideSpec)}>Search all ({outsideN})</Button>
        {clearFilters}
      </span>
    ),
  } : narrowed ? {
    emptyTitle: 'No rows match the current filters',
    // UX round 4 H1: a search that finds nothing says what it did not look in, and where those are searched
    emptyText: spec.search && notSearched(meta) ? `The search does not look in ${notSearched(meta)}.` : undefined,
    emptyAction: (
      <span className="inline-flex flex-wrap justify-center gap-2">
        {spec.search && notSearched(meta) && panelFields.length > 0 && (
          <Button variant="secondary" size="sm" onClick={() => setPanel({ open: true, focus: panelFields[0]!.name })}>Search a field</Button>
        )}
        {clearFilters}
      </span>
    ),
  } : {}
  return (
    <MarkUsableContext.Provider value={usable}>
      <DataTable<T>
        {...view}
        {...empty}
        columns={visible}
        locked={lockedCount}
        onFrozenChange={setFrozen}
        grouping={grouping}
        footer={footer}
        errorMessage={error ? errorText(error, errorMessages) : null}
        sort={(spec.sort ?? []).map((s) => ({ id: columnOfSort(s.field), desc: !!s.desc }))}
        sortable={sortableIds}
        onSortChange={(s) => change(specFromSorting(spec, [{ ...s, id: fieldOfSort(s.id) }]))}
        onSortClear={(id) => change(removeSort(spec, fieldOfSort(id)))}
        widths={layout.widths}
        onWidthsChange={(w) => setLayout({ ...layout, columns: order, hidden, widths: Object.keys(w).length ? w : undefined })}
        onColumnMove={meta ? (id, beforeId) => move(id, beforeId === null ? order.length : order.filter((x) => x !== id).indexOf(beforeId)) : undefined}
        onColumnDrag={meta ? setDragging : undefined}
        leading={lead}
        columnGroup={meta ? (id) => {
          // Only a list field (never the selection or row-tools columns: their header is not a column of data).
          if (!fields.has(id)) return undefined
          const at = (spec.group ?? []).findIndex((g) => g.field === id)
          const level = at + 1
          const desc = level > 0 && !!spec.group![at].desc
          // Not grouped → ascending → descending → not grouped, like the sort (user 2026-12-17).
          return { level, desc, refusal: groupRefusal(id), icon: QUERY_KINDS.group.icon,
            onToggle: () => change(level === 0 ? groupBy(spec, id, false) : !desc ? groupBy(spec, id, true) : removeGroup(spec, id)) }
        } : undefined}
        headerAddon={(id) => {
          const members = membersOf(id)
          if (members.length > 0) {
            const c = byId.get(id)!
            const title = headerText(c)
            const names = new Set(members.map((m) => m.name))
            const searched = [...(spec.filters ?? []).filter((x) => names.has(x.field) && !markFilters(id).includes(x)), ...markFilters(id)]
            const by = sortByOf(id)
            const self: FieldMeta = { ...members[0], name: id, label: title, filterable: true, sortable: !!by, groupable: false }
            const helpId = c.meta?.help
            const help = helpId ? <HelpTip id={helpId} /> : null
            const menu = (
              <ColumnMenu field={self} onSearch={() => setFieldSearch({ field: id, at: 'column' })}
                onSort={(desc) => { if (by) change(sortBy(spec, by, desc)) }}
                onHide={() => setHidden([...hidden, id])}
                lock={{ locked: lockedIds.includes(id), full: lockedCount >= MAX_LOCKED, max: MAX_LOCKED, onToggle: () => toggleLock(id) }}
                width={{ set: layout.widths?.[id] !== undefined, any: !!layout.widths && Object.keys(layout.widths).length > 0,
                  onFit: () => setLayout({ ...layout, columns: order, hidden, widths: withoutWidth(layout.widths, id) }),
                  onResetAll: () => setLayout({ ...layout, columns: order, hidden, widths: undefined }) }}
                hasHelp={!!helpId} />
            )
            return compositeSearch(id, title, members, searched, <>{searched.length === 0 && searchMark(id, self, searched)}{help}{menu}</>)
          }
          const f = shown(id)
          const searched = [...(spec.filters ?? []).filter((x) => x.field === id), ...markFilters(id)]
          const helpId = byId.get(id)?.meta?.help
          const help = helpId ? <HelpTip id={helpId} /> : null  // its ? (the menu's "What this column means" opens it)
          const menu = f ? (
            <ColumnMenu
              field={f}
              onSearch={() => (panelFields.some((p) => p.name === id) ? setFieldSearch({ field: id, at: 'column' }) : setPanel({ open: true, focus: id }))}
              onSort={(desc) => change(sortBy(spec, id, desc))}
              onGroup={(desc) => change(groupBy(spec, id, desc))}
              canGroup={groupRefusal(id) === null}
              onHide={() => setHidden([...hidden, id])}
              lock={{ locked: lockedIds.includes(id), full: lockedCount >= MAX_LOCKED, max: MAX_LOCKED, onToggle: () => toggleLock(id) }}
              width={{ set: layout.widths?.[id] !== undefined, any: !!layout.widths && Object.keys(layout.widths).length > 0,
                onFit: () => setLayout({ ...layout, columns: order, hidden, widths: withoutWidth(layout.widths, id) }),
                onResetAll: () => setLayout({ ...layout, columns: order, hidden, widths: undefined }) }}
              hasHelp={!!byId.get(id)?.meta?.help}
            />
          ) : null
          // The header's filter icon opens the column's own search (user 2026-11-26). Not searched: one of the header's
          // tools, shown with them; searched: a header mark (headerMarks), always there. The search itself stays here, at
          // the menu, whichever opens it (one per column, kept while the column becomes searched).
          if (!f || !panelFields.some((p) => p.name === id)) return help || menu ? <>{help}{menu}</> : null
          return columnSearch(id, f, searched, <>{searched.length === 0 && searchMark(id, f, searched)}{help}{menu}</>)
        }}
        headerMarks={(id) => {
          const members = membersOf(id)
          if (members.length > 0) {
            const names = new Set(members.map((m) => m.name))
            const searched = [...(spec.filters ?? []).filter((x) => names.has(x.field) && !markFilters(id).includes(x)), ...markFilters(id)]
            const title = headerText(byId.get(id)!)
            return searched.length > 0 ? searchMark(id, { ...members[0], name: id, label: title }, searched) : null
          }
          const f = shown(id)
          const searched = [...(spec.filters ?? []).filter((x) => x.field === id), ...markFilters(id)]
          // A lock is not a mark: no lock icon in the headers (user 2026-11-18); Lock / Unlock column is in the menu.
          return f && searched.length > 0 && panelFields.some((p) => p.name === id) ? searchMark(id, f, searched) : null
        }}
        leadingHeader={meta ? (
          <ColumnChooser
            columns={order.map((id) => ({ id, label: headerText(byId.get(id)!, fields.get(id)), group: pageIds.has(id) ? 'page' : 'more',
              locked: lockedIds.includes(id) }))}
            locking={{ onToggle: toggleLock, full: lockedCount >= MAX_LOCKED, max: MAX_LOCKED,
              note: frozen < lockedCount ? `${frozen} of ${lockedCount} locked columns frozen: the window is too narrow` : null }}
            groups={COLUMN_GROUPS}
            hidden={hidden}
            onChange={setHidden}
            onMove={(id, delta) => move(id, order.indexOf(id) + delta)}
          />
        ) : undefined}
        chips={meta ? (
          <QueryChips spec={{ ...spec, filters: (spec.filters ?? []).map((x) => (x.label ? x : { ...x, label: markLabel(x) })) }} onSpecChange={change} fields={fields} locked={locked} searchIn={searchWords(meta)}
            count={view.loading ? undefined : { total }}
            editor={(field, at, chip) => {
              const f = fields.get(field)
              if (!f || !panelFields.some((p) => p.name === field)) return chip
              return (
                <FieldSearch key={at} field={f} filters={(spec.filters ?? []).filter((x) => x.field === field)} suggest={suggest}
                  open={fieldSearch?.field === field && fieldSearch.at === at}
                  onOpenChange={(open) => setFieldSearch(open ? { field, at } : null)}
                  onApply={(next) => change(setFieldFilters(spec, field, next))}
                  onAllFields={() => { setFieldSearch(null); setPanel({ open: true, focus: field }) }}>
                  {chip}
                </FieldSearch>
              )
            }}
            onEdit={(field, at) => setFieldSearch({ field, at })}
            groupDrop={{
              dragging,
              // The column menu's rules (groupRefusal); a drop also refuses a column already grouped by.
              refuse: (id) => groupRefusal(id)
                ?? ((spec.group ?? []).some((g) => g.field === id) ? `Already grouped by ${fields.get(id)?.label ?? id}` : null),
              onGroup: (id) => { setDragging(null); change(groupBy(spec, id, false)) },
            }}
            labelOf={(f) => { const c = columns.find((x) => columnId(x) === f); return c ? headerText(c) : f }} />
        ) : undefined}
        search={searchable ? {
          value: spec.search ?? '',
          hint: searchHint(meta),
          onSubmit: (v) => change({ ...spec, page: 1, search: v || undefined }),
        } : undefined}
        afterSearch={(panelFields.length > 0 || picker) ? (
          <>
            {panelFields.length > 0 && (
              <SearchPanel
                open={panel.open}
                onOpenChange={(open, how) => {
                  if (!open && how !== 'kept') setPanelDraft(null)  // Esc, ✕ or the icon: the draft goes
                  setPanel((p) => ({ open, focus: open ? p.focus : null }))
                }}
                fields={panelFields}
                filters={(spec.filters ?? []).filter((f) => !locked.includes(f.field))}
                draft={panelDraft}
                onDraftChange={(dr) => { kept.current = dr }}
                focusField={panel.focus}
                suggest={suggest}
                groups={meta?.groups}
                shown={order.filter((id) => !hidden.includes(id))}
                viewFilters={viewState ? (viewState.filters ?? []).filter((f) => !locked.includes(f.field)) : null}
                count={count ? (next) => count({ ...spec, page: 1, filters: [...(spec.filters ?? []).filter((f) => locked.includes(f.field)
                  || !panelFields.some((p) => p.name === f.field)), ...next] }).then((r) => r.total) : undefined}
                onApply={(next: Filter[]) => {
                  const keep = (spec.filters ?? []).filter((f) => locked.includes(f.field) || !panelFields.some((p) => p.name === f.field))
                  setPanelDraft(null)
                  const filters = [...keep, ...next]
                  if (JSON.stringify(filters) === JSON.stringify(spec.filters ?? [])) say(total)  // nothing changes: no new rows to wait for
                  else saying.current = true
                  change({ ...spec, page: 1, filters })
                }}
              />
            )}
            {/* The view, right after Search and its filters, then what its changes can become (the user, 2026-11-27). */}
            {picker && <TourMark help="list.views" slot="list.views" className="inline-flex"><ViewPicker model={picker} /></TourMark>}
            {picker && <span data-help="list.saveView" className="inline-flex empty:hidden"><ViewActions model={picker} /></span>}
          </>
        ) : undefined}
        toolbar={toolbar}
        pagination={remoteGroups ? undefined : {
          page: spec.page,
          pageSize: clampPageSize(spec.pageSize),
          total,
          onPageChange: (page) => change({ ...latest.current, page }),
          onPageSizeChange: (size) => change({ ...latest.current, page: 1, pageSize: clampPageSize(size) }),
        }}
      />
      {!notices.inScope && said && <div role="status" className="sr-only">{said}</div>}
    </MarkUsableContext.Provider>
  )
}
