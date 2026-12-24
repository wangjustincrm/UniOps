import { UnsavedBoundary, useUnsavedScope, whenDiscarded } from '../primitives/unsaved'
import { Lock } from 'lucide-react'
import { Fragment, useEffect, useMemo, useState, type ReactNode } from 'react'
import { keepPreviousData, useQuery, useQueryClient } from '@tanstack/react-query'
import type { ColumnDef } from '../primitives/DataTable'
import { PageHeader } from '../primitives/PageHeader'
import type { HelpId } from '../help'
import { listTools } from './listHelp'
import { TourMark, TourScope } from '../help'
import { useListMeta } from '../resource/listMeta'
import { usePageActive, usePageRefreshTick } from './pageActivity'
import { liveText, useLiveInterval } from './liveInterval'
import { Sheet } from '../primitives/Sheet'
import type { ListMeta } from '../resource/listMeta'
import { queryKeys } from '../resource/queryKeys'
import { takeOpenRequest, useOpenRequest } from '../resource/viewRequests'
import { filterParam, type Filter, type Page, type QuerySpec } from '../resource/querySpec'
import { ActionButton } from './ActionButton'
import { RefreshControl } from './RefreshControl'
import { compareRows, useRefresh } from './useRefresh'
import { NoticesContext, createNoticeStore, type NoticeStore } from './notices'
import { TableStatusBar } from './TableStatusBar'
import { errorText } from '../resource/businessError'
import { storeAutoRefresh, storedAutoRefresh } from './autoRefresh'
import { QueryTable, type ExportColumns } from './QueryTable'
import { useGroupRows } from './groupRows'
import { ExportMenu } from './ExportMenu'
import { actionIcon } from '../primitives/actionIcons'
import { RecordSheetHostContext, type RecordSheetHost, type RecordSheetSize } from './recordSheetHost'
import { useListView } from './views'
import { withoutHiddenColumns } from './fieldAccess'
import type { ResourceClient } from '../resource/ResourceClient'
import { ActionHostContext, type ActionHost, type RecordAction } from './recordActions'
import { useRowSelection } from './useRowSelection'
import type { RecordKey } from './recordNav'
import { NotFoundPage, useRecordRoute } from './recordRoute'
import { Button } from '../primitives/shell'

/** What a list needs from its resource client. */
export interface ListResource<T> {
  basePath: string
  list: (spec: QuerySpec) => Promise<Page<T>>
  meta: () => Promise<ListMeta>
  /** How many rows a query selects (the search panel's "Search (n)"). */
  count?: (spec: QuerySpec) => Promise<{ total: number }>
  /** One record by id: a record asked for from elsewhere opens with its data. */
  get?: (id: number) => Promise<T>
  /** A record action on one record or many (needed for `actions`). */
  action?: ResourceClient<T, unknown, unknown>['action']
  /** Saves the CSV of every row a query selects (the server's export.csv). `columns`: only those, in that order
   *  (the visible columns); none: the list's full export. */
  exportCsv?: (spec: QuerySpec, columns?: string[]) => Promise<void>
}

export interface ListContext<T> {
  spec: QuerySpec
  rows: T[]
  /** Fetch the list again (e.g. after an action). */
  refresh: () => Promise<void>
}

export interface ListPageProps<T extends { id: number }> {
  resource: ListResource<T>
  /** With a title the page has its header; without, the list is a part of a page. */
  title?: string
  columns: ColumnDef<T, unknown>[]
  /** Columns shown only where a view names them (see QueryTable). */
  defaultHidden?: string[]
  /** The open record — always as the list now has it — as a RecordSheet (the
   *  list is its host: open / close, previous / next, the tab, refresh). */
  renderDetail?: (row: T, close: () => void) => ReactNode
  /** The detail's default width (default lg). */
  detailSize?: RecordSheetSize
  /** Opening a row: by default the detail sheet (when renderDetail is given). */
  onRowClick?: (row: T) => void
  /** The record each row is (CrudPage's `recordKey`): a cell naming it is not a link — the row opens it. */
  rowRecord?: (row: T) => RecordKey | undefined
  /** A row's detail under it, opened with its ▸ in the list (e.g. an item's lots). */
  expand?: (row: T) => ReactNode | null
  /** Per-row buttons in a last column (a click there never opens the row). */
  rowActions?: (row: T) => ReactNode
  /** The list's record actions (defineActions): 'row' in a "⋯" menu, 'bulk' on selected rows (a checkbox column
   *  only for those who hold a group action), 'header' in the record's action bar (useRecordActionItems). */
  actions?: RecordAction<T & { version: number }>[]
  /** How a record is named in an action's results (default "#id"). */
  recordName?: (row: T) => string
  /** Filters the page sets itself (a record's own list): kept, not removable; no views. */
  fixed?: Filter[]
  /** A record's own list as a scope (user 2026-11-27: an item's Orders): filters the person cannot remove here, shown
   *  as 🔒 Scope apart from Search and never in the search panel, that the server applies to everything the list does
   *  — its rows, its count, its export, its selection's actions. Its saved views are general to the scope's kind. */
  scope?: ListScope
  /** Whether a record asked for from elsewhere (openRecord, a Task Inbox link) opens here. Default:
   *  only a list without `fixed` filters, the resource's own page; one inside another page (e.g. the
   *  orders waiting for delivery) shares the resource and must not take the order page's requests. */
  takesOpenRequests?: boolean
  emptyTitle?: string
  /** Under the empty title: why the list is empty and what to do. */
  emptyText?: string
  /** The page's help (its ? beside the title opens the help panel). */
  help?: HelpId
  searchable?: boolean
  errorMessages?: Record<string, string>
  toolbar?: (ctx: ListContext<T>) => ReactNode
  /** How many first columns stay in place while the table scrolls sideways when the view does not say
   *  (default 1; 0 none). The user changes it from a column's menu ("Lock column" / "Unlock column") or the chooser. */
  defaultLocked?: number
  /** The Export button's icon: default the platform's (actionIcons.ts). */
  exportIcon?: ReactNode
  /** One line at the foot of the Export menu (CrudPage with import: what a re-import can check). */
  exportHint?: string
  /** Export CSV in the toolbar: every row as filtered and sorted now. Shown when the server offers it to this person
   *  (/meta capabilities) on a list that is a page (it has a title). False: never; true: in a part of a page too. */
  exportable?: boolean
  /** Between the header and the table (e.g. a page-level error). */
  notice?: ReactNode
  /** Poll while something is running, e.g. rows => rows.some(running) ? 3000 : false. Rarely needed: by default a list
   *  follows its rows "in progress" as its table settings say (/meta table_settings.live, useLiveInterval); given, this wins. */
  refetchInterval?: (rows: T[]) => number | false
  /** The table card's height: 'viewport' (default) fills what is left of the page's view, the status
   *  row always on screen; a number caps it (a list inside another page). */
  fit?: 'viewport' | number
  /** The list's notice scope, when the page around it reports too (CrudPage's import / export); else its own. */
  notices?: NoticeStore
  /** Extra parts that need the list (dialogs, a second sheet). */
  children?: (ctx: ListContext<T> & { open: T | null; setOpen: (row: T | null) => void }) => ReactNode
  /** The one way to make a record (the user's rule, 2026-11-02): the New button
   *  at the end of the toolbar, the form in the standard sheet. `render` gets
   *  `done(created)` — the sheet closes, the list refreshes and the new record's
   *  detail opens — and `cancel`. Never a form on the page itself. */
  create?: ListCreate<T>
}

export interface ListScope {
  /** What the scope is of (item, lot): its views are this list's views of any such scope. */
  kind: string
  /** How it reads, e.g. "Item = CF0093". */
  label: string
  filters: Filter[]
}

export interface ListCreate<T> {
  label: string
  /** Its icon before the label: default the platform's New icon (actionIcons.ts); another, or false for none. */
  icon?: ReactNode | false
  permission: string
  /** The sheet's title (default: the label). */
  title?: string
  className?: string
  /** Why this person cannot create one here though they hold the permission (the server's /meta says): the button
   *  stays, greyed, with the reason (DisabledReason) — never hidden silently. */
  disabledReason?: string | null
  render: (done: (created?: T) => void, cancel: () => void) => ReactNode
}

/** A list page on the platform's list contract (design §13.15 / §13.19): its
 *  query (keyed by the resource), saved views, the column menus and search,
 *  the open row taken from the refreshed list, and the detail sheet. A new
 *  read-only list is this component plus its columns. */
export function ListPage<T extends { id: number }>(props: ListPageProps<T>) {
  const { resource, fixed = [], columns, rowActions, renderDetail } = props
  const qc = useQueryClient()
  const detailScope = useUnsavedScope()  // the open record's unsaved input: prev / next asks about it
  const scope = props.scope
  const view = useListView(resource, { fixed, scopeKind: scope?.kind, marks: columns.flatMap((c) => c.meta?.marks ?? []) })
  // Search on any field shows when the list has a filterable field the page didn't fix (as QueryTable decides).
  const meta = useListMeta(resource).data
  const canExport = (props.exportable ?? !!props.title) && !!meta?.capabilities?.export?.allowed && !!resource.exportCsv
  const hasPanel = (meta?.fields ?? []).some((f) => f.filterable && !fixed.some((x) => x.field === f.name))
  // The scope rides in the spec: every read, count, export and "all matching" action carries it (?scope=).
  const spec: QuerySpec = scope ? { ...view.spec, scope: scope.filters } : view.spec
  // What the table changes (page, sort, search) goes back to the view without the scope: never saved with a view.
  const tableProps = scope ? { ...view.tableProps, spec, onSpecChange: (s: QuerySpec) => view.tableProps.onSpecChange({ ...s, scope: undefined }) } : view.tableProps
  const [open, setOpenRaw] = useState<T | null>(null)
  // The detail's tab: kept from record to record; a linked one replaces it.
  const [tab, setTab] = useState<string | undefined>(undefined)
  const [opening, setOpening] = useState(0)  // a new open request remounts the sheet
  const [creating, setCreating] = useState(false)
  // Auto-refresh: the view's (saved with it), else what this user chose for the list.
  const [storedAuto, setStoredAuto] = useState(() => storedAutoRefresh(resource.basePath))
  const auto = view.layout.refresh ?? storedAuto
  const setAuto = (seconds: number) => {
    storeAutoRefresh(resource.basePath, seconds)
    setStoredAuto(seconds)
    view.setLayout({ ...view.layout, refresh: seconds || undefined })
  }
  // Grouped: the list reads its groups only (counts and totals over the whole result); each open group reads its own
  // rows (useGroupRows), so no group is cut off by a page (user 2026-12-23).
  const grouped = !!spec.group?.length
  const listSpec: QuerySpec = grouped ? { ...spec, page: 1, pageSize: 1 } : spec
  const listKey = [...queryKeys.list(resource), listSpec]
  const pageActive = usePageActive()
  // Following the rows in progress (the list's table settings), unless the page polls by itself.
  const live = useLiveInterval<T>(meta?.table_settings?.live)
  const poll = props.refetchInterval ?? live
  const list = useQuery({
    queryKey: listKey,
    queryFn: () => resource.list(listSpec),
    placeholderData: keepPreviousData,
    enabled: view.ready,
    // Only the page's own polling (something running) is TanStack's interval — an
    // incidental fetch, quiet unless something changed. Auto-refresh is useRefresh's.
    refetchInterval: (q) => (pageActive && poll(q.state.data?.items ?? [])) || false,  // not while its tab is hidden
    refetchIntervalInBackground: false,
    // Back to the window: refetch only rows older than 30 s (or a failed load).
    refetchOnWindowFocus: (q) => q.state.status === 'error' || Date.now() - q.state.dataUpdatedAt > 30_000,
  })
  // THE list's notices (its status row) and THE refresh: the button, the auto ticks, what changed, the highlight.
  const [exportCols, setExportCols] = useState<ExportColumns>({ ids: [], left: [] })  // what of the visible columns an export writes (QueryTable)
  const [ownNotices] = useState(createNoticeStore)
  const notices = props.notices ?? ownNotices
  const read = useRefresh(list, { queryKey: listKey, compare: compareRows<T>((r) => r.id), auto, setAuto, notices })
  // A Refresh, the page's own Refresh, or coming back to the page: rows still in progress are followed again.
  const refresh = { ...read, refresh: () => { live.reset(); return read.refresh() } }
  const pageTick = usePageRefreshTick()
  useEffect(() => { if (pageActive) live.reset() }, [pageActive, pageTick])  // eslint-disable-line react-hooks/exhaustive-deps
  // A new page / sort / filter / view on its way, and a load that failed over rows already shown: in the status row.
  const stale = list.isPlaceholderData && list.isFetching
  useEffect(() => {
    if (stale) notices.notify({ key: 'refresh', tone: 'info', text: 'Updating…', sticky: true })
    else if (!refresh.busy) notices.clear('refresh')
  }, [stale])  // eslint-disable-line react-hooks/exhaustive-deps
  const loadError = list.error && list.data ? list.error : null
  useEffect(() => {
    // The same key as a refresh's: one failure shown, and the next load that works clears it.
    if (loadError) notices.notify({ key: 'refresh', tone: 'error', text: `Could not load the list: ${errorText(loadError, props.errorMessages)}`,
      action: { label: 'Try again', onClick: () => { void refresh.refresh() } } })
  }, [loadError])  // eslint-disable-line react-hooks/exhaustive-deps
  const groupRows = useGroupRows<T>({ resource, spec, groups: list.data?.groups, rowKey: (r) => r.id, enabled: view.ready && grouped,
    refetchInterval: (r) => (pageActive && poll(r)) || false })
  const rows = grouped ? groupRows.rows : (list.data?.items ?? [])
  // The status row while rows are followed: "2 in progress · refreshing", then, once quiet, "Still in progress · Refresh".
  const liveNow = props.refetchInterval || !pageActive ? { kind: 'off' as const } : live.status(rows)
  const liveSaid = liveText(liveNow)
  useEffect(() => {
    if (!liveSaid) { notices.clear('live'); return }
    notices.notify({ key: 'live', tone: 'info', text: liveSaid, sticky: true, state: true,
      ...(liveNow.kind === 'quiet' ? { action: { label: 'Refresh', onClick: () => { void refresh.refresh() } } } : {}) })
  }, [liveSaid])  // eslint-disable-line react-hooks/exhaustive-deps
  // A record asked for from elsewhere (a Task Inbox link): fetched by its id
  // when the client can, then opened like a clicked row.
  const asked = useOpenRequest(resource.basePath)
  const takes = props.takesOpenRequests ?? (fixed.length === 0 && !scope)
  useEffect(() => {
    if (asked === undefined || !renderDetail || !takes) return
    const req = takeOpenRequest(resource.basePath)
    if (req === undefined) return
    const stub = { id: req.id } as T
    const show = (row: T) => {
      setTab(req.tab)
      setOpening((n) => n + 1)
      setOpenRaw(row)
    }
    ;(resource.get ? resource.get(req.id) : Promise.resolve(stub)).then(show, () => show(stub))
  }, [asked, renderDetail, resource, takes])
  // UX round 4 M2: on a record route the open record is in the address (/contacts/42): opening, prev / next and
  // closing change it; an address (a reload, a link, Back) opens its record; one that cannot be read says so.
  const address = useRecordRoute()
  const inAddress = !!address && !!renderDetail && takes
  const [missing, setMissing] = useState<string | null>(null)
  const wanted = inAddress ? address.id : undefined
  const show = (row: T) => { setMissing(null); setOpening((n) => n + 1); setOpenRaw(row) }
  // A new address is followed while rendering (state adjusted from what changed): no address closes the record, one
  // this page lists opens it, one that is no record key says so. Only a record to read goes to the effect below.
  const [followed, setFollowed] = useState<{ inAddress: boolean; wanted?: string } | null>(null)
  if (followed?.inAddress !== inAddress || followed.wanted !== wanted) {
    setFollowed({ inAddress, wanted })
    if (inAddress && wanted === undefined) { setMissing(null); setOpenRaw(null) }
    else if (inAddress && !(open && String(open.id) === wanted)) {
      const listed = rows.find((r) => String(r.id) === wanted)
      if (listed) show(listed)
      else if (!Number.isSafeInteger(Number(wanted)) || !resource.get) setMissing(wanted!)
    }
  }
  useEffect(() => {
    if (!inAddress || wanted === undefined) return
    if (open && String(open.id) === wanted) return
    const id = Number(wanted)
    if (!Number.isSafeInteger(id) || !resource.get || rows.some((r) => String(r.id) === wanted)) return  // done above
    let live = true
    resource.get(id).then((row) => { if (live) show(row) }, () => { if (live) { setOpenRaw(null); setMissing(wanted) } })
    return () => { live = false }
  }, [wanted, inAddress])  // eslint-disable-line react-hooks/exhaustive-deps
  const setOpen = (row: T | null) => {
    setOpenRaw(row)
    if (inAddress && (row ? String(row.id) : undefined) !== wanted) address.go(row ? row.id : null)
  }
  // The open record as the list now has it: an action, a re-check or another
  // user may have changed it since it was clicked.
  // One that is not on this page of the list (opened by its address, or an action took it out of the filter) is read
  // by itself whenever what is on screen is read again; opening it asks nothing more.
  const alone = useQuery<T>({ queryKey: [...queryKeys.detail(resource, open?.id ?? 0), 'open'], queryFn: () => resource.get!(open!.id),
    enabled: open !== null && !!renderDetail && !!resource.get, initialData: open ?? undefined, staleTime: Infinity, gcTime: 0 })
  const current = open ? (rows.find((r) => r.id === open.id) ?? (alone.data?.id === open.id ? alone.data : open)) : null
  const ctx: ListContext<T> = {
    spec, rows, refresh: () => qc.invalidateQueries({ queryKey: queryKeys.list(resource) }),
  }
  const actionHost = useMemo<ActionHost<T>>(() => ({
    run: (id, body) => {
      if (!resource.action) throw new Error('this list has no record actions')
      // Chosen records: the scope goes with them, and the server refuses any outside it.
      return resource.action(id, scope && body.ids ? { ...body, scope: scope.filters.map(filterParam) } : body)
    },
    name: props.recordName ?? ((r: T) => `#${r.id}`),
    sends: (id) => meta?.capabilities?.actions?.find((a) => a.id === id)?.sends ?? undefined,
  }), [resource, props.recordName, meta, scope])
  const selection = useRowSelection({ actions: props.actions as RecordAction<T & { version: number }>[] | undefined,
    rows: rows as (T & { version: number })[], spec, total: list.data?.total ?? 0, host: actionHost as ActionHost<T & { version: number }> })
  const ownColumns = [...(selection.lead as ColumnDef<T, unknown>[]), ...withoutHiddenColumns(columns, meta),
    ...(selection.menuColumn ? [selection.menuColumn as ColumnDef<T, unknown>] : [])]
  const allColumns: ColumnDef<T, unknown>[] = rowActions
    ? [...ownColumns, {
        id: 'actions', header: 'Actions',
        cell: ({ row }) => <div className="flex gap-1">{rowActions(row.original)}</div>,
      }]
    : ownColumns
  const close = () => setOpen(null)
  const at = current ? rows.findIndex((r) => r.id === current.id) : -1
  const host: RecordSheetHost = {
    open: current !== null, close, say: notices.notify, tab, onTabChange: setTab, size: props.detailSize,
    prev: at > 0 ? () => whenDiscarded(detailScope, () => setOpen(rows[at - 1])) : undefined,
    next: at >= 0 && at < rows.length - 1 ? () => whenDiscarded(detailScope, () => setOpen(rows[at + 1])) : undefined,
    position: at >= 0 ? (grouped ? `${at + 1} of ${rows.length} shown` : `${(spec.page - 1) * spec.pageSize + at + 1} of ${list.data?.total ?? rows.length}`) : undefined,
    refresh, auto, autoTick: refresh.tick,
  }
  const created = async (row?: T) => {
    setCreating(false)
    await ctx.refresh()
    if (row && renderDetail) setOpen(row)
  }
  const create = props.create
  const toolbar = (
    <>
      <TourMark help="list.refresh" slot="list.refresh" className="inline-flex"><RefreshControl state={refresh} /></TourMark>
      {canExport && <ExportMenu columns={exportCols} run={(columns) => resource.exportCsv!(spec, columns)} notices={notices} errorMessages={props.errorMessages} icon={props.exportIcon} hint={props.exportHint} />}
      {props.toolbar?.(ctx)}
      {create && <ActionButton size="sm" permission={create.permission} disabled={!!create.disabledReason}
        disabledReason={create.disabledReason ?? undefined} onAction={() => setCreating(true)}>{actionIcon('create', create.icon)}{create.label}</ActionButton>}
    </>
  )

  return (
    <NoticesContext.Provider value={notices}>
    <ActionHostContext.Provider value={actionHost as ActionHost<unknown>}>
    <TourScope id={props.title ?? 'list'}>
    <div className="flex flex-col gap-4">
      {props.title && <PageHeader title={props.title} help={props.help}
        helpSections={[{ title: 'Using lists', ids: listTools({ search: props.searchable ?? true, panel: hasPanel, views: !!view.tableProps.picker, export: canExport, select: selection.lead.length > 0,
          links: (meta?.fields ?? []).some((f) => f.ref && meta?.refs?.[f.ref.type]?.readable), scope: !!scope,
          tableSettings: !!view.tableProps.picker?.tableSettings }) }]} />}
      {props.notice}
      {missing !== null && address ? (
        <NotFoundPage action={<Button variant="secondary" size="sm" onClick={() => { setMissing(null); address.go(null) }}>
          Back to {props.title ?? 'the list'}</Button>} />
      ) : <QueryTable<T>
        ariaLabel={props.title}
        columns={allColumns}
        defaultHidden={props.defaultHidden}
        resource={resource}
        locked={[...fixed, ...(scope?.filters ?? [])].map((f) => f.field)}
        rows={rows}
        total={list.data?.total ?? 0}
        groups={list.data?.groups}
        groupsTruncated={list.data?.groups_truncated}
        remoteGroups={groupRows.remote}
        totals={list.data?.totals}
        onExportColumns={setExportCols}
        defaultLocked={props.defaultLocked}
        {...tableProps}
        lead={scope ? <ScopeChip label={scope.label} /> : undefined}
        searchable={props.searchable ?? true}
        loading={list.isLoading || !view.ready}
        fetching={list.isFetching || groupRows.fetching}
        stale={list.isPlaceholderData}
        busyNow={refresh.busy}
        highlight={refresh.highlight}
        error={list.data ? undefined : list.error}  // the first load: its error in place of the rows; later: in the status row
        errorMessages={props.errorMessages}
        onRetry={() => { void refresh.refresh() }}
        fit={props.fit ?? 'viewport'}
        statusBar={(pager) => <TableStatusBar store={notices} right={pager} />}
        rowKey={(r) => r.id}
        onRowClick={props.onRowClick ?? (renderDetail ? setOpen : undefined)}
        rowRecord={props.rowRecord}
        expand={props.expand}
        emptyTitle={props.emptyTitle}
        emptyText={props.emptyText}
        toolbar={selection.bar ?? toolbar}
        recordOpen={!!current}
      />}
      {renderDetail && current && (
        <RecordSheetHostContext.Provider value={host}>
          <Fragment key={`${opening}:${current.id}`}><UnsavedBoundary scope={detailScope}>{renderDetail(current, close)}</UnsavedBoundary></Fragment>
        </RecordSheetHostContext.Provider>
      )}
      {create && (
        <Sheet open={creating} onOpenChange={setCreating} title={create.title ?? create.label} className={create.className} focusFirstField>
          {creating && create.render(created, () => setCreating(false))}
        </Sheet>
      )}
      {props.children?.({ ...ctx, open: current, setOpen })}
    </div>
    </TourScope>
    </ActionHostContext.Provider>
    </NoticesContext.Provider>
  )
}

/** The scope of a record's own list: set by its page, not removable here (no ✕, not in the search panel). */
function ScopeChip({ label }: { label: string }) {
  return (
    <span role="note" aria-label={`Scope: ${label}`} title="Set by this page: it cannot be removed here"
      className="inline-flex h-8 items-center gap-1 rounded-full border border-primary-200 bg-primary-50 px-3 text-xs font-medium text-primary-800">
      <Lock aria-hidden className="h-3.5 w-3.5" />Scope: {label}
    </span>
  )
}
