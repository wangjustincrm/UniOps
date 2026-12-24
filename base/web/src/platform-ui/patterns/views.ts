import { createContext, useContext, useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useListMeta, type ListMeta, type SystemView } from '../resource/listMeta'
import type { Filter, QuerySpec } from '../resource/querySpec'
import type { MarkDef } from '../primitives/Mark'
import { isMarkFilter, markUsable } from '../primitives/markDef'
import { takeViewRequest, useViewRequest } from '../resource/viewRequests'
import { resourceKey, type SavedView, type ViewsClient } from '../resource/viewsApi'
import type { TableSettingsClient } from '../resource/tableSettingsApi'
import {
  layoutOf, normalizeView, sameView, specOf, viewStateOf, type Layout, type ViewState,
} from '../resource/viewState'

// Saved views of a list (design §13.19). The app provides the views client
// once (ViewsProvider); a list without it — or opened with views off — has
// no picker and keeps its own spec and layout.

export const ViewsContext = createContext<ViewsClient | null>(null)

export type CurrentView = { kind: 'system'; key: string; name: string } | { kind: 'mine'; id: number; name: string }

export interface ViewPickerModel {
  system: SystemView[]
  mine: SavedView[]
  current: CurrentView | null
  dirty: boolean
  stale: boolean
  busy: boolean
  error: unknown
  select: (v: CurrentView) => void
  save: () => Promise<void>
  saveAs: (name: string) => Promise<void>
  reset: () => void
  rename: (id: number, name: string) => Promise<void>
  remove: (id: number) => Promise<void>
  setDefault: (id: number, on: boolean) => Promise<void>
  /** The list's table settings, when this person may change them (/meta capabilities.table_settings.allowed). */
  tableSettings?: TableSettingsTarget
}

/** Whose table settings: the list (its resource key, without a scope) and where they are kept. */
export interface TableSettingsTarget {
  resource: string
  basePath: string
  client: TableSettingsClient
}

export interface ListView {
  spec: QuerySpec
  setSpec: (spec: QuerySpec) => void
  layout: Layout
  setLayout: (layout: Layout) => void
  /** False until the opening view is applied: lists wait, so they fetch once. */
  ready: boolean
  /** Absent when the list has no views. */
  picker?: ViewPickerModel
  /** Spread into QueryTable: spec, layout and the picker. */
  tableProps: {
    spec: QuerySpec
    onSpecChange: (spec: QuerySpec) => void
    layout: Layout
    onLayoutChange: (layout: Layout) => void
    picker?: ViewPickerModel
  }
}

const fullState = (partial: Partial<ViewState>, pageSize: number): ViewState => normalizeView({ pageSize, ...partial })
// The key of a requested view made on the spot: not one of the list's system views.
const AD_HOC = '__requested'

/** The list's query + layout, and its views when the app provides them.
 *  `fixed` filters (a list inside another record) are always kept and turn
 *  views off. */
export function useListView(
  resource: { basePath: string; meta: () => Promise<ListMeta> },
  { pageSize = 50, fixed = [], scopeKind, marks = [] }: { pageSize?: number; fixed?: Filter[]; scopeKind?: string; marks?: MarkDef[] } = {},
): ListView {
  const client = useContext(ViewsContext)
  const enabled = !!client && fixed.length === 0
  // A list inside a scope keeps its own views, general to the scope's kind ("orders@item": the Orders of any item).
  const key = resourceKey(resource.basePath) + (scopeKind ? `@${scopeKind}` : '')
  const qc = useQueryClient()
  const meta = useListMeta(enabled ? resource : undefined)
  const mineQ = useQuery({
    queryKey: ['platform-views', key], queryFn: () => client!.list(key), enabled, staleTime: 30_000,
  })
  const [spec, setSpecRaw] = useState<QuerySpec>({ page: 1, pageSize, filters: fixed })
  const [layout, setLayout] = useState<Layout>({ columns: [], hidden: [] })
  const [current, setCurrent] = useState<CurrentView | null>(null)
  const [baseline, setBaseline] = useState<ViewState | null>(null)
  const [opened, setOpened] = useState(!enabled)
  const setSpec = (s: QuerySpec) => setSpecRaw(fixed.length
    ? { ...s, filters: [...fixed, ...(s.filters ?? []).filter((f) => !fixed.some((x) => x.field === f.field))] }
    : s)

  // A view's filter that is a mark this person cannot search by (markUsable) is dropped on opening, as the server
  // drops a hidden field's: never sent, and the view is not "changed" by it.
  const full = (partial: Partial<ViewState>): ViewState => {
    const s = fullState(partial, pageSize)
    const gone = marks.filter((d) => !markUsable(d, meta.data))
    return gone.length ? { ...s, filters: (s.filters ?? []).filter((f) => !gone.some((d) => isMarkFilter(f, d))) } : s
  }
  const system = useMemo(() => meta.data?.views ?? [], [meta.data])
  const mine = useMemo(() => mineQ.data ?? [], [mineQ.data])
  const apply = (v: CurrentView, state: ViewState) => {
    setCurrent(v)
    setBaseline(state)
    setSpecRaw(specOf(state))
    setLayout(layoutOf(state))
  }
  const stateOf = (v: CurrentView): ViewState | null => {
    if (v.kind === 'system') {
      const s = system.find((x) => x.key === v.key)
      return s ? full(s.state) : null
    }
    const m = mine.find((x) => x.id === v.id)
    return m ? full(m.state) : null
  }

  // Opening: a requested system view, else the user's default, else the
  // list's first system view — once both lists of views have arrived (or
  // failed). Done while rendering (state adjusted from data that arrived), so
  // the list's first request already carries the view.
  const settled = (meta.isSuccess || meta.isError) && (mineQ.isSuccess || mineQ.isError)
  const request = useViewRequest(key)
  if (enabled && settled) {
    const asked = typeof request === 'string' ? system.find((s) => s.key === request) : undefined
    if (asked) {
      takeViewRequest(key)  // taken once, here; a request for an unknown view stays until one exists
      apply({ kind: 'system', key: asked.key, name: asked.name }, full(asked.state))
      if (!opened) setOpened(true)
    } else if (request && typeof request !== 'string') {  // a view made on the spot (a dashboard card)
      takeViewRequest(key)
      apply({ kind: 'system', key: AD_HOC, name: request.name }, full(request.state))
      if (!opened) setOpened(true)
    } else if (!opened && scopeKind) {
      // Inside a scope (an item's Orders) the list opens on all of the scope's rows, as the record's tab counts them:
      // the list's own default view (Open) would show fewer with no hint why. Its views are still a click away.
      const all = system.find((s) => !(s.state.filters?.length) && !s.state.search)
      if (all) apply({ kind: 'system', key: all.key, name: all.name }, full(all.state))
      setOpened(true)
    } else if (!opened) {
      const def = mine.find((m) => m.is_default)
      if (def) apply({ kind: 'mine', id: def.id, name: def.name }, full(def.state))
      else if (system[0]) apply({ kind: 'system', key: system[0].key, name: system[0].name }, full(system[0].state))
      setOpened(true)
    }
  }

  const now = viewStateOf(spec, layout)
  const dirty = !!baseline && !sameView(now, baseline)
  const refresh = () => qc.invalidateQueries({ queryKey: ['platform-views', key] })
  const m = useMutation({ mutationFn: (fn: () => Promise<unknown>) => fn(), onSuccess: refresh })
  const run = (fn: () => Promise<unknown>) => m.mutateAsync(fn).then(() => undefined)

  const tableSettings = client?.tableSettings && meta.data?.capabilities?.table_settings?.allowed
    ? { resource: resourceKey(resource.basePath), basePath: resource.basePath, client: client.tableSettings } : undefined
  const picker: ViewPickerModel | undefined = enabled ? {
    system, mine, current, dirty, busy: m.isPending, error: m.error, tableSettings,
    stale: current?.kind === 'mine' && !!mine.find((x) => x.id === current.id)?.stale,
    select: (v) => { const s = stateOf(v); if (s) apply(v, s) },
    reset: () => { if (current && baseline) apply(current, baseline) },
    save: async () => {
      if (current?.kind !== 'mine') return
      const row = mine.find((x) => x.id === current.id)
      await run(async () => {
        const saved = await client!.update(current.id, { state: now }, row?.version)
        setBaseline(full(saved.state))
      })
    },
    saveAs: async (name) => {
      await run(async () => {
        const saved = await client!.create(key, name, now)
        setCurrent({ kind: 'mine', id: saved.id, name: saved.name })
        setBaseline(full(saved.state))
      })
    },
    rename: async (id, name) => {
      await run(async () => {
        const saved = await client!.update(id, { name })
        if (current?.kind === 'mine' && current.id === id) setCurrent({ ...current, name: saved.name })
      })
    },
    remove: async (id) => {
      await run(() => client!.remove(id))
      if (current?.kind === 'mine' && current.id === id && system[0]) {
        apply({ kind: 'system', key: system[0].key, name: system[0].name }, full(system[0].state))
      }
    },
    setDefault: (id, on) => run(() => client!.setDefault(id, on)),
  } : undefined

  return {
    spec, setSpec, layout, setLayout, ready: opened, picker,
    tableProps: { spec, onSpecChange: setSpec, layout, onLayoutChange: setLayout, picker },
  }
}
